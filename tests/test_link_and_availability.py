from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas.auth import AvailabilityUpsert
from tests.conftest import login_as


def _pk_date(days: int) -> str:
    return ((datetime.now(timezone.utc) + timedelta(hours=5)).date() + timedelta(days=days)).isoformat()


def test_accept_links_child_in_one_write_and_closes_other_requests(client, db):
    headers = login_as(db, "approved", "doc-1")
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "pending", "patient_name": "Ali"},
        {"id": "r2", "doctor_id": "doc-2", "patient_uid": "kid-1", "status": "pending", "patient_name": "Ali"},
    ]
    res = client.post("/api/requests/r1/respond", headers=headers, json={"accept": True})
    assert res.status_code == 200
    patients = db.tables["patients"]
    assert len(patients) == 1 and patients[0]["patient_uid"] == "kid-1" and patients[0]["doctor_id"] == "doc-1"
    status = {r["id"]: r["status"] for r in db.tables["patient_requests"]}
    assert status == {"r1": "accepted", "r2": "declined"}


def test_accept_refuses_child_already_linked(client, db):
    headers = login_as(db, "approved", "doc-1")
    db.tables["patients"] = [{"id": "p0", "doctor_id": "doc-2", "patient_uid": "kid-1", "name": "Ali"}]
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "pending", "patient_name": "Ali"},
    ]
    res = client.post("/api/requests/r1/respond", headers=headers, json={"accept": True})
    assert res.status_code == 409
    assert len(db.tables["patients"]) == 1
    assert db.tables["patient_requests"][0]["status"] == "pending"


def test_removing_patient_cancels_only_their_upcoming_sessions(client, db):
    headers = login_as(db, "approved", "doc-1")
    db.tables["patients"] = [{"id": "p1", "doctor_id": "doc-1", "patient_uid": "kid-1", "name": "Ali"}]
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "accepted"},
    ]
    db.tables["appointments"] = [
        {"id": "a1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "confirmed", "appointment_date": _pk_date(2)},
        {"id": "a2", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "completed", "appointment_date": _pk_date(-3)},
        {"id": "a3", "doctor_id": "doc-1", "patient_uid": "kid-9", "status": "pending", "appointment_date": _pk_date(2)},
    ]
    res = client.delete("/api/patients/p1", headers=headers)
    assert res.status_code == 200
    appts = {a["id"]: a for a in db.tables["appointments"]}
    assert appts["a1"]["status"] == "cancelled" and appts["a1"]["cancelled_by"] == "unlink"
    assert appts["a2"]["status"] == "completed"
    assert appts["a3"]["status"] == "pending"
    assert db.tables["patient_requests"][0]["status"] == "cancelled"


def test_therapist_decline_is_marked_as_theirs(client, db):
    headers = login_as(db, "approved", "doc-1")
    db.tables["appointments"] = [{"id": "a1", "doctor_id": "doc-1", "status": "pending"}]
    res = client.post("/api/appointments/a1/respond", headers=headers, json={"confirm": False})
    assert res.status_code == 200
    assert db.tables["appointments"][0]["cancelled_by"] == "therapist"


@pytest.mark.parametrize("day,stored", [("Monday", "Monday"), ("monday", "Monday"), (" mon ", "Monday"), ("SUN", "Sunday")])
def test_availability_day_is_normalised(day, stored):
    assert AvailabilityUpsert(day=day, start_time="09:00", end_time="17:00").day == stored


@pytest.mark.parametrize(
    "day,start,end",
    [("Funday", "09:00", "17:00"), ("Monday", "9:00 AM", "17:00"), ("Monday", "17:00", "09:00"),
     ("Monday", "10:00", "10:00"), ("Monday", "25:00", "26:00")],
)
def test_availability_bad_input_is_422_not_500(day, start, end):
    with pytest.raises(ValidationError):
        AvailabilityUpsert(day=day, start_time=start, end_time=end)


def test_availability_endpoint_rejects_bad_time(client, db):
    headers = login_as(db, "approved")
    res = client.post("/api/availability", headers=headers, json={"day": "Monday", "start_time": "9:00 AM", "end_time": "17:00"})
    assert res.status_code == 422


def test_accept_sends_push_to_the_parent(client, db, monkeypatch):
    from app.api.routes import patients

    sent = []
    monkeypatch.setattr(patients, "send_to_patient", lambda uid, **kw: sent.append((uid, kw)) or True)
    headers = login_as(db, "approved", "doc-1")
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "pending", "patient_name": "Ali"},
    ]
    assert client.post("/api/requests/r1/respond", headers=headers, json={"accept": True}).status_code == 200
    assert len(sent) == 1 and sent[0][0] == "kid-1"
    assert sent[0][1]["data"]["type"] == "doctor_linked"


def test_decline_sends_no_push(client, db, monkeypatch):
    from app.api.routes import patients

    sent = []
    monkeypatch.setattr(patients, "send_to_patient", lambda uid, **kw: sent.append(uid) or True)
    headers = login_as(db, "approved", "doc-1")
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-1", "patient_uid": "kid-1", "status": "pending", "patient_name": "Ali"},
    ]
    assert client.post("/api/requests/r1/respond", headers=headers, json={"accept": False}).status_code == 200
    assert sent == []


def test_push_without_firebase_config_is_skipped(monkeypatch):
    from app.services import push_service

    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    assert push_service.send_to_patient("kid-1", title="t", body="b") is False
    assert push_service.patient_topic("ab:c/d") == "patient_ab_c_d"
