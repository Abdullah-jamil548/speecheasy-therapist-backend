from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.schemas.auth import AppointmentRespond, AvailabilityUpsert
from app.core.security import get_approved_doctor
from app.repositories.supabase_client import get_db
from app.core.logging import get_logger
from app.services.push_service import send_to_patient

router = APIRouter(tags=["schedule"])
log = get_logger("schedule")


def _who(doctor: dict[str, Any]) -> str:
    return f"{doctor.get('full_name') or '?'} <{doctor.get('email')}>"


def _to_db_time(hhmm: str) -> str:
    raw = (hhmm or "").strip()
    if not raw:
        return "09:00:00"
    parts = raw.split(":")
    h = int(parts[0]) if parts else 9
    m = int(parts[1]) if len(parts) > 1 else 0
    return f"{h:02d}:{m:02d}:00"


@router.get("/availability")
def list_availability(doctor: dict[str, Any] = Depends(get_approved_doctor)) -> list[dict[str, Any]]:
    db = get_db()
    return db.select("availability", filters={"doctor_id": f"eq.{doctor['id']}"})


@router.post("/availability")
def upsert_availability(
    body: AvailabilityUpsert,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    db = get_db()
    payload = {
        "doctor_id": doctor["id"],
        "day": body.day,
        "start_time": _to_db_time(body.start_time),
        "end_time": _to_db_time(body.end_time),
        "is_active": body.is_active,
    }
    if body.id:
        rows = db.update(
            "availability",
            {"id": f"eq.{body.id}", "doctor_id": f"eq.{doctor['id']}"},
            payload,
        )
        if rows:
            return rows[0]

    existing = db.select(
        "availability",
        filters={"doctor_id": f"eq.{doctor['id']}", "day": f"eq.{body.day}"},
        limit=1,
    )
    if existing:
        rows = db.update("availability", {"id": f"eq.{existing[0]['id']}"}, payload)
        log.info(
            "AVAILABILITY UPDATE | by %s | day=%s | %s-%s | active=%s",
            _who(doctor),
            body.day.strip(),
            payload["start_time"],
            payload["end_time"],
            body.is_active,
        )
        return rows[0]
    rows = db.insert("availability", payload)
    log.info(
        "AVAILABILITY CREATE | by %s | day=%s | %s-%s | active=%s",
        _who(doctor),
        body.day.strip(),
        payload["start_time"],
        payload["end_time"],
        body.is_active,
    )
    return rows[0]


@router.get("/appointments")
def list_appointments(doctor: dict[str, Any] = Depends(get_approved_doctor)) -> list[dict[str, Any]]:
    db = get_db()
    return db.select(
        "appointments",
        filters={"doctor_id": f"eq.{doctor['id']}"},
        order="appointment_date.asc,start_time.asc",
    )


_CONFLICT_MESSAGES = {
    "pending": "This appointment is still pending.",
    "confirmed": "This appointment was already confirmed.",
    "cancelled": "This appointment was already cancelled.",
    "declined": "This appointment was already declined.",
    "completed": "This appointment is already completed.",
}


def _status_conflict_message(current: str) -> str:
    return _CONFLICT_MESSAGES.get(current, f"This appointment can't be changed (status: {current}).")


def _set_cancelled_by(db: Any, appointment_id: str, who: str) -> None:
    """Notes who cancelled ('therapist' / 'unlink'), so the parent app's
    "too many cancellations" limit counts only the parent's own. The column
    exists only after sql/003 is run; until then this is skipped."""
    try:
        db.update("appointments", {"id": f"eq.{appointment_id}"}, {"cancelled_by": who})
    except Exception:
        pass


def cancel_future_appointments(db: Any, doctor_id: str, patient_uid: str) -> int:
    """When a therapist link ends, the pair's upcoming sessions are cancelled."""
    today = (datetime.now(timezone.utc) + timedelta(hours=5)).date().isoformat()  # Pakistan date
    count = 0
    for appt in db.select(
        "appointments",
        filters={"doctor_id": f"eq.{doctor_id}", "patient_uid": f"eq.{patient_uid}"},
    ):
        status = str(appt.get("status") or "").lower()
        if status in ("pending", "confirmed") and str(appt.get("appointment_date") or "") >= today:
            db.update("appointments", {"id": f"eq.{appt['id']}"}, {"status": "cancelled"})
            _set_cancelled_by(db, str(appt["id"]), "unlink")
            count += 1
    return count


def _patch_appointment_status(
    *,
    appointment_id: str,
    doctor: dict[str, Any],
    new_status: str,
    allowed_from: tuple[str, ...],
) -> dict[str, Any]:
    db = get_db()
    rows = db.select(
        "appointments",
        filters={"id": f"eq.{appointment_id}", "doctor_id": f"eq.{doctor['id']}"},
        limit=1,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Appointment not found")
    current = str(rows[0].get("status") or "pending").lower()
    if current not in allowed_from:
        raise HTTPException(status_code=409, detail=_status_conflict_message(current))
    try:
        updated = db.update(
            "appointments",
            {"id": f"eq.{appointment_id}"},
            {"status": new_status},
        )
    except RuntimeError as exc:
        msg = str(exc)
        log.exception(
            "APPOINTMENT UPDATE FAILED | by %s | id=%s | %s",
            _who(doctor),
            appointment_id,
            msg,
        )
        if "updated_at" in msg:
            raise HTTPException(
                status_code=500,
                detail=(
                    "Appointments table is missing updated_at. "
                    "Add an updated_at column on appointments in Supabase, then try again."
                ),
            ) from exc
        raise HTTPException(status_code=500, detail="Could not update the appointment. Please try again.") from exc
    if new_status == "cancelled":
        _set_cancelled_by(db, appointment_id, "therapist")
    return updated[0] if updated else {**rows[0], "status": new_status}


def _when(appt: dict[str, Any]) -> str:
    """'Sat 20 Dec at 3:00 PM' from the appointment's Pakistan date/time;
    an empty string if they can't be read."""
    try:
        day = datetime.strptime(str(appt.get("appointment_date") or "")[:10], "%Y-%m-%d")
        out = f"{day.strftime('%a')} {day.day} {day.strftime('%b')}"
    except ValueError:
        return ""
    try:
        hh, mm = str(appt.get("start_time") or "").split(":")[:2]
        t = datetime(2000, 1, 1, int(hh), int(mm))
        out += f" at {t.strftime('%I:%M %p').lstrip('0')}"
    except (ValueError, TypeError):
        pass
    return out


def _notify_parent(appt: dict[str, Any], doctor: dict[str, Any], new_status: str, *, declined: bool) -> None:
    """Tells the parent's phone (even with the app closed) that the therapist
    confirmed, declined or cancelled a session. Never fails the request."""
    uid = str(appt.get("patient_uid") or "").strip()
    if not uid:
        return
    name = (doctor.get("full_name") or "").strip() or "Your therapist"
    when = _when(appt)
    on = f" on {when}" if when else ""
    if new_status == "confirmed":
        title = "Session confirmed"
        body = f"{name} confirmed your session{on}."
    elif declined:
        title = "Session not confirmed"
        body = f"{name} could not take your session{on}. Please book another time."
    else:
        title = "Session cancelled"
        body = f"{name} cancelled your session{on}."
    send_to_patient(
        uid,
        title=title,
        body=body,
        data={"type": "appointment", "status": new_status, "appointment_id": str(appt.get("id") or "")},
    )


@router.post("/appointments/{appointment_id}/respond")
def respond_appointment(
    appointment_id: str,
    body: AppointmentRespond,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    # Schema allows: pending | confirmed | cancelled | completed (no declined)
    new_status = "confirmed" if body.confirm else "cancelled"
    result = _patch_appointment_status(
        appointment_id=appointment_id,
        doctor=doctor,
        new_status=new_status,
        allowed_from=("pending",),
    )
    log.info(
        "APPOINTMENT %s | by %s | id=%s",
        new_status.upper(),
        _who(doctor),
        appointment_id,
    )
    _notify_parent(result, doctor, new_status, declined=not body.confirm)
    return result


@router.post("/appointments/{appointment_id}/cancel")
def cancel_appointment(
    appointment_id: str,
    doctor: dict[str, Any] = Depends(get_approved_doctor),
) -> dict[str, Any]:
    result = _patch_appointment_status(
        appointment_id=appointment_id,
        doctor=doctor,
        new_status="cancelled",
        allowed_from=("pending", "confirmed"),
    )
    log.info("APPOINTMENT CANCELLED | by %s | id=%s", _who(doctor), appointment_id)
    _notify_parent(result, doctor, "cancelled", declined=False)
    return result
