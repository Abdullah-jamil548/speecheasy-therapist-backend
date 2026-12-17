from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.schemas.auth import PatientCreate, PatientUpdate, RequestRespond
from app.core.security import get_approved_doctor
from app.repositories.supabase_client import get_db
from app.core.logging import get_logger
from app.api.routes.schedule import cancel_future_appointments
from app.services.email_service import send_simple_notice
from app.services.push_service import send_to_patient

router = APIRouter(tags=["patients"])
log = get_logger("patients")


def _who(doctor: dict[str, Any]) -> str:
    return f"{doctor.get('full_name') or '?'} <{doctor.get('email')}>"


@router.get("/patients")
def list_patients(doctor: dict[str, Any] = Depends(get_approved_doctor)) -> list[dict[str, Any]]:
    db = get_db()
    return db.select(
        "patients",
        filters={"doctor_id": f"eq.{doctor['id']}"},
        order="created_at.desc",
    )


@router.post("/patients")
def create_patient(
    body: PatientCreate,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    db = get_db()
    payload: dict[str, Any] = {
        "doctor_id": doctor["id"],
        "name": body.name.strip(),
    }
    if body.age is not None:
        payload["age"] = body.age
    if body.condition:
        payload["condition"] = body.condition.strip()
    if body.phone:
        payload["phone"] = body.phone.strip()
    if body.parent_email:
        payload["parent_email"] = body.parent_email.strip()
    if body.notes:
        payload["notes"] = body.notes.strip()

    try:
        rows = db.insert("patients", payload)
        log.info("CREATE PATIENT | by %s | patient=%s", _who(doctor), body.name.strip())
        return rows[0]
    except Exception as exc:
        log.exception("CREATE PATIENT FAILED | by %s", _who(doctor))
        raise HTTPException(status_code=400, detail="Could not add the patient. Please try again.") from exc


@router.patch("/patients/{patient_id}")
def update_patient(
    patient_id: str,
    body: PatientUpdate,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail="Nothing to update")
    db = get_db()
    rows = db.update(
        "patients",
        {"id": f"eq.{patient_id}", "doctor_id": f"eq.{doctor['id']}"},
        patch,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Patient not found")
    log.info("UPDATE PATIENT | by %s | id=%s", _who(doctor), patient_id)
    return rows[0]


def _cancel_request(db: Any, doctor_id: str, request_id: str) -> None:
    try:
        db.update(
            "patient_requests",
            {"id": f"eq.{request_id}", "doctor_id": f"eq.{doctor_id}"},
            {"status": "cancelled"},
        )
    except Exception as exc:
        msg = str(exc)
        if "check_patient_request_status" in msg or "status" in msg.lower():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Database does not allow status 'cancelled' on patient_requests. "
                    "Update the patient_requests status check in Supabase to allow 'cancelled', then remove again."
                ),
            ) from exc
        log.exception("END LINK FAILED | doctor=%s | request=%s", doctor_id, request_id)
        raise HTTPException(status_code=400, detail="Could not end the link. Please try again.") from exc


def _accepted_requests_for_patient(db: Any, doctor_id: str, patient: dict[str, Any]) -> list[dict[str, Any]]:
    """Find accepted request rows for this patient (uid first, then name/email/phone)."""
    found: dict[str, dict[str, Any]] = {}

    uid = str(patient.get("patient_uid") or "").strip()
    if uid:
        for row in db.select(
            "patient_requests",
            filters={
                "doctor_id": f"eq.{doctor_id}",
                "patient_uid": f"eq.{uid}",
                "status": "eq.accepted",
            },
        ):
            found[str(row.get("id"))] = row

    name = str(patient.get("name") or "").strip()
    if name:
        filters: dict[str, str] = {
            "doctor_id": f"eq.{doctor_id}",
            "patient_name": f"eq.{name}",
            "status": "eq.accepted",
        }
        email = str(patient.get("parent_email") or "").strip()
        phone = str(patient.get("phone") or "").strip()
        if email:
            filters["parent_email"] = f"eq.{email}"
        if phone:
            filters["phone"] = f"eq.{phone}"
        for row in db.select("patient_requests", filters=filters):
            found[str(row.get("id"))] = row

    return list(found.values())


def _appointment_brief(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "doctor_id": row.get("doctor_id"),
        "patient_uid": row.get("patient_uid"),
        "patient_name": row.get("patient_name"),
        "appointment_date": row.get("appointment_date"),
        "start_time": row.get("start_time"),
        "end_time": row.get("end_time"),
        "status": row.get("status"),
        "created_at": row.get("created_at"),
    }


def _former_patient(req: dict[str, Any], appointments: list[dict[str, Any]]) -> dict[str, Any]:
    uid = str(req.get("patient_uid") or "").strip()
    name = str(req.get("patient_name") or "").strip()
    matched: list[dict[str, Any]] = []
    for row in appointments:
        row_uid = str(row.get("patient_uid") or "").strip()
        row_name = str(row.get("patient_name") or "").strip()
        if uid and row_uid == uid:
            matched.append(_appointment_brief(row))
        elif not uid and name and row_name == name:
            matched.append(_appointment_brief(row))
    return {
        "id": req.get("id"),
        "doctor_id": req.get("doctor_id"),
        "name": name or "Patient",
        "age": req.get("age"),
        "phone": req.get("phone"),
        "parent_email": req.get("parent_email"),
        "patient_uid": uid or None,
        "created_at": req.get("updated_at") or req.get("created_at"),
        "link_status": "cancelled",
        "appointments": matched,
    }


@router.get("/patients/former")
def list_former_patients(doctor: dict[str, Any] = Depends(get_approved_doctor)) -> list[dict[str, Any]]:
    db = get_db()
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests_job = pool.submit(
            db.select,
            "patient_requests",
            filters={"doctor_id": f"eq.{doctor['id']}", "status": "eq.cancelled"},
            order="updated_at.desc",
        )
        appointments_job = pool.submit(
            db.select,
            "appointments",
            filters={"doctor_id": f"eq.{doctor['id']}"},
            order="appointment_date.desc,start_time.desc",
        )
        requests = requests_job.result()
        appointments = appointments_job.result()
    return [_former_patient(req, appointments) for req in requests]


@router.delete("/patients/{patient_id}")
def delete_patient(
    patient_id: str,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, str]:
    db = get_db()
    rows = db.select(
        "patients",
        filters={"id": f"eq.{patient_id}", "doctor_id": f"eq.{doctor['id']}"},
        limit=1,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Patient not found")
    patient = rows[0]
    requests = _accepted_requests_for_patient(db, doctor["id"], patient)
    for req in requests:
        _cancel_request(db, doctor["id"], str(req["id"]))

    filters = {"id": f"eq.{patient_id}", "doctor_id": f"eq.{doctor['id']}"}
    # Keep the patients row only when there is appointment/history value via uid;
    # otherwise delete. Former list is driven by cancelled patient_requests.
    db.delete("patients", filters)
    uid = str(patient.get("patient_uid") or "").strip()
    if uid:
        cancel_future_appointments(db, doctor["id"], uid)

    log.info(
        "END PATIENT LINK | by %s | id=%s | requests_cancelled=%s | moved_to=previous",
        _who(doctor),
        patient_id,
        len(requests),
    )
    return {
        "message": "Patient removed from your active list",
        "moved_to": "previous" if requests else "removed",
        "requests_cancelled": str(len(requests)),
    }


def _patient_owned_by_doctor(
    db: Any, doctor_id: str, patient_id: str
) -> dict[str, Any]:
    rows = db.select(
        "patients",
        filters={"id": f"eq.{patient_id}", "doctor_id": f"eq.{doctor_id}"},
        limit=1,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Patient not found")
    return rows[0]


@router.get("/patients/{patient_id}/progress")
def get_patient_progress(
    patient_id: str,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
    limit: int = 200,
) -> dict[str, Any]:
    """
    Linked child's practice progress from the user/speech app.

    Reads the same Supabase tables the user app writes:
    - attempts: best score per (item_id, alphabet, level); score >= 70 = passed
    - focus_sound: active phoneme + overall progress 0..1
    - progress_events: first-pass milestones only (optional, for trends)

    After a user-side reset, attempts/events are empty and focus returns to bay.
    """
    db = get_db()
    patient = _patient_owned_by_doctor(db, doctor["id"], patient_id)
    uid = str(patient.get("patient_uid") or "").strip()
    if not uid:
        return {
            "patient_id": patient_id,
            "patient_uid": None,
            "attempts": [],
            "focus_sound": None,
            "progress_events": [],
            "summary": {
                "total_attempts": 0,
                "passed_items": 0,
                "average_score": None,
                "best_score": None,
                "latest_score": None,
            },
        }

    # Cap limit defensively (PostgREST range)
    limit = max(1, min(int(limit or 200), 500))

    # The three reads don't depend on each other: run them together so the
    # screen waits for one database round trip instead of three.
    def read_attempts() -> list[dict[str, Any]]:
        try:
            return db.select(
                "attempts",
                filters={"patient_uid": f"eq.{uid}"},
                order="attempted_at.desc",
                limit=limit,
            )
        except Exception as exc:
            log.warning("attempts read failed for %s: %s", uid, exc)
            return []

    def read_focus() -> dict[str, Any] | None:
        try:
            focus_rows = db.select(
                "focus_sound",
                filters={"patient_uid": f"eq.{uid}"},
                limit=5,
            )
            return focus_rows[0] if focus_rows else None
        except Exception as exc:
            log.warning("focus_sound unavailable for %s: %s", uid, exc)
            return None

    def read_events() -> list[dict[str, Any]]:
        try:
            return db.select(
                "progress_events",
                filters={"patient_uid": f"eq.{uid}"},
                order="earned_at.desc",
                limit=limit,
            )
        except Exception as exc:
            # Table may not exist on older DBs; attempts still work.
            log.warning("progress_events unavailable for %s: %s", uid, exc)
            return []

    with ThreadPoolExecutor(max_workers=3) as pool:
        attempts_job = pool.submit(read_attempts)
        focus_job = pool.submit(read_focus)
        events_job = pool.submit(read_events)
        attempts = attempts_job.result()
        focus = focus_job.result()
        events = events_job.result()
    for row in attempts:
        if not row.get("attempted_at"):
            row["attempted_at"] = row.get("created_at")

    scored = [
        float(a["score"])
        for a in attempts
        if a.get("score") is not None and str(a.get("score")).strip() != ""
    ]
    passed = sum(1 for s in scored if s >= 70)
    avg = round(sum(scored) / len(scored), 2) if scored else None
    best = max(scored) if scored else None
    latest = scored[0] if scored else None

    log.info(
        "PATIENT PROGRESS | by %s | patient=%s | uid=%s | attempts=%s | passed=%s",
        _who(doctor),
        patient_id,
        uid,
        len(attempts),
        passed,
    )
    return {
        "patient_id": patient_id,
        "patient_uid": uid,
        "attempts": attempts,
        "focus_sound": focus,
        "progress_events": events,
        "summary": {
            "total_attempts": len(attempts),
            "passed_items": passed,
            "average_score": avg,
            "best_score": best,
            "latest_score": latest,
        },
    }


@router.get("/requests")
def list_requests(doctor: dict[str, Any] = Depends(get_approved_doctor)) -> list[dict[str, Any]]:
    db = get_db()
    return db.select(
        "patient_requests",
        filters={"doctor_id": f"eq.{doctor['id']}", "status": "eq.pending"},
        order="created_at.desc",
    )


@router.post("/requests/{request_id}/respond")
def respond_request(
    request_id: str,
    body: RequestRespond,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    db = get_db()
    rows = db.select(
        "patient_requests",
        filters={"id": f"eq.{request_id}", "doctor_id": f"eq.{doctor['id']}"},
        limit=1,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Request not found")
    req = rows[0]
    if req.get("status") != "pending":
        raise HTTPException(status_code=400, detail="Request already handled")

    if body.accept:
        request_uid = str(req.get("patient_uid") or "").strip()
        # A child has one therapist at a time (the parent app shows only one).
        if request_uid and db.select(
            "patients", filters={"patient_uid": f"eq.{request_uid}"}, limit=1
        ):
            raise HTTPException(status_code=409, detail="This child is already linked to a therapist.")
        payload: dict[str, Any] = {
            "doctor_id": doctor["id"],
            "name": (req.get("patient_name") or "Patient").strip() or "Patient",
        }
        for key in ("age", "condition", "phone", "parent_email"):
            if req.get(key) not in (None, ""):
                payload[key] = req.get(key)
        if request_uid:
            # Linked in the same write, so a failure can't leave a half-linked row.
            payload["patient_uid"] = request_uid
        try:
            patient = db.insert("patients", payload)[0]
        except Exception as exc:
            log.exception("ACCEPT REQUEST FAILED | by %s | request=%s", _who(doctor), request_id)
            raise HTTPException(status_code=400, detail="Could not accept the request. Please try again.") from exc
        db.update(
            "patient_requests",
            {"id": f"eq.{request_id}"},
            {"status": "accepted"},
        )
        # The parent's other open requests (to other therapists) are closed.
        if request_uid:
            for other in db.select(
                "patient_requests",
                filters={"patient_uid": f"eq.{request_uid}", "status": "eq.pending"},
            ):
                try:
                    db.update("patient_requests", {"id": f"eq.{other['id']}"}, {"status": "declined"})
                except Exception:
                    log.warning("Could not close other request %s", other.get("id"))
        email = (req.get("parent_email") or "").strip()
        if email:
            try:
                send_simple_notice(
                    to_email=email,
                    subject="SpeakEasy — request accepted",
                    message=f"Your request was accepted by {doctor.get('full_name') or 'your therapist'}.",
                )
            except Exception:
                pass
        if request_uid:
            name = (doctor.get("full_name") or "").strip() or "Your therapist"
            send_to_patient(
                request_uid,
                title="Therapist request accepted",
                body=f"{name} accepted your request. You can now book sessions.",
                data={"type": "doctor_linked", "doctor_id": str(doctor.get("id") or "")},
            )
        log.info(
            "REQUEST ACCEPTED | by %s | request=%s | patient=%s",
            _who(doctor),
            request_id,
            req.get("patient_name"),
        )
        return {"status": "accepted", "patient": patient}

    db.update("patient_requests", {"id": f"eq.{request_id}"}, {"status": "declined"})
    log.info(
        "REQUEST DECLINED | by %s | request=%s | patient=%s",
        _who(doctor),
        request_id,
        req.get("patient_name"),
    )
    return {"status": "declined"}
