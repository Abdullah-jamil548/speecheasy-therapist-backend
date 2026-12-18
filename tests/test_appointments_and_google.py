from __future__ import annotations

import pytest

from tests.conftest import login_as


def _add_appointment(db, status: str, appointment_id: str = "appt-1") -> None:
    db.tables.setdefault("appointments", []).append(
        {"id": appointment_id, "doctor_id": "doc-1", "patient_name": "Ali", "status": status}
    )


@pytest.mark.parametrize("confirm,expected", [(True, "confirmed"), (False, "cancelled")])
def test_respond_works_from_pending(client, db, confirm, expected):
    headers = login_as(db, "approved")
    _add_appointment(db, "pending")
    res = client.post("/api/appointments/appt-1/respond", json={"confirm": confirm}, headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == expected


@pytest.mark.parametrize("status", ["confirmed", "cancelled", "completed"])
def test_respond_refused_when_not_pending(client, db, status):
    headers = login_as(db, "approved")
    _add_appointment(db, status)
    res = client.post("/api/appointments/appt-1/respond", json={"confirm": True}, headers=headers)
    assert res.status_code == 409
    assert db.tables["appointments"][0]["status"] == status


@pytest.mark.parametrize("status", ["pending", "confirmed"])
def test_cancel_works_from_pending_or_confirmed(client, db, status):
    headers = login_as(db, "approved")
    _add_appointment(db, status)
    res = client.post("/api/appointments/appt-1/cancel", headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"


@pytest.mark.parametrize("status", ["cancelled", "completed"])
def test_cancel_refused_when_finished(client, db, status):
    headers = login_as(db, "approved")
    _add_appointment(db, status)
    res = client.post("/api/appointments/appt-1/cancel", headers=headers)
    assert res.status_code == 409
    if status == "cancelled":
        assert res.json()["detail"] == "This appointment was already cancelled."


def _fake_google(monkeypatch, email: str) -> None:
    from app.api.routes import auth

    monkeypatch.setattr(
        auth,
        "_verify_google_id_token",
        lambda token: {"email": email, "email_verified": True, "name": "Dr Google"},
    )


def test_google_creates_account_for_gmail(client, db, monkeypatch):
    _fake_google(monkeypatch, "new.doctor@gmail.com")
    res = client.post("/api/auth/google", json={"id_token": "x"})
    assert res.status_code == 200
    assert db.tables["therapists"][0]["email"] == "new.doctor@gmail.com"


@pytest.mark.parametrize("email", ["someone@company.com", "abc@gmail.com"])
def test_google_refuses_new_non_gmail_account(client, db, monkeypatch, email):
    _fake_google(monkeypatch, email)
    res = client.post("/api/auth/google", json={"id_token": "x"})
    assert res.status_code == 400
    assert res.json()["detail"] == "Only Gmail accounts can sign in."
    assert not db.tables.get("therapists")


def test_google_existing_non_gmail_account_can_still_sign_in(client, db, monkeypatch):
    db.tables["therapists"] = [
        {"id": "doc-9", "email": "old@company.com", "full_name": "Dr Old",
         "status": "approved", "email_verified": True}
    ]
    _fake_google(monkeypatch, "old@company.com")
    res = client.post("/api/auth/google", json={"id_token": "x"})
    assert res.status_code == 200
    assert res.json()["access_token"]


def _capture_push(monkeypatch):
    from app.api.routes import schedule

    sent = []
    monkeypatch.setattr(schedule, "send_to_patient", lambda uid, **kw: sent.append((uid, kw)) or True)
    return sent


def _add_booked(db, status: str) -> None:
    db.tables.setdefault("appointments", []).append({
        "id": "appt-1", "doctor_id": "doc-1", "patient_uid": "kid-1", "patient_name": "Ali",
        "status": status, "appointment_date": "2026-12-20", "start_time": "15:00:00",
    })


def test_confirm_sends_push_to_the_parent(client, db, monkeypatch):
    sent = _capture_push(monkeypatch)
    headers = login_as(db, "approved")
    _add_booked(db, "pending")
    assert client.post("/api/appointments/appt-1/respond", json={"confirm": True}, headers=headers).status_code == 200
    assert len(sent) == 1 and sent[0][0] == "kid-1"
    assert sent[0][1]["title"] == "Session confirmed"
    assert "Sun 20 Dec at 3:00 PM" in sent[0][1]["body"]
    assert sent[0][1]["data"]["type"] == "appointment"


def test_decline_and_cancel_tell_the_parent(client, db, monkeypatch):
    sent = _capture_push(monkeypatch)
    headers = login_as(db, "approved")
    _add_booked(db, "pending")
    client.post("/api/appointments/appt-1/respond", json={"confirm": False}, headers=headers)
    assert sent[-1][1]["title"] == "Session not confirmed"

    db.tables["appointments"] = []
    _add_booked(db, "confirmed")
    client.post("/api/appointments/appt-1/cancel", headers=headers)
    assert sent[-1][1]["title"] == "Session cancelled"
    assert len(sent) == 2


def test_refused_change_sends_no_push(client, db, monkeypatch):
    sent = _capture_push(monkeypatch)
    headers = login_as(db, "approved")
    _add_booked(db, "completed")
    assert client.post("/api/appointments/appt-1/respond", json={"confirm": True}, headers=headers).status_code == 409
    assert sent == []


def test_appointment_without_parent_uid_sends_no_push(client, db, monkeypatch):
    sent = _capture_push(monkeypatch)
    headers = login_as(db, "approved")
    _add_appointment(db, "pending")
    assert client.post("/api/appointments/appt-1/respond", json={"confirm": True}, headers=headers).status_code == 200
    assert sent == []

