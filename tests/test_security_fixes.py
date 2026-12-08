from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.auth import RegisterRequest
from tests.conftest import login_as

DATA_ROUTES = [
    ("get", "/api/patients"),
    ("get", "/api/patients/former"),
    ("post", "/api/patients"),
    ("get", "/api/requests"),
    ("get", "/api/availability"),
    ("get", "/api/appointments"),
    ("post", "/api/appointments/x/cancel"),
    ("post", "/api/requests/x/respond"),
    ("get", "/api/patients/x/progress"),
]


@pytest.mark.parametrize("status", ["pending", "rejected", "suspended", "Suspended", ""])
@pytest.mark.parametrize("method,path", DATA_ROUTES)
def test_not_approved_doctor_is_refused(client, db, status, method, path):
    headers = login_as(db, status)
    kwargs = {"json": {"name": "Ali", "accept": True}} if method == "post" else {}
    res = getattr(client, method)(path, headers=headers, **kwargs)
    assert res.status_code == 403
    assert res.json()["detail"] == "Your therapist account is not approved."


@pytest.mark.parametrize("status", ["approved", "Approved"])
def test_approved_doctor_can_use_data_routes(client, db, status):
    headers = login_as(db, status)
    assert client.get("/api/patients", headers=headers).status_code == 200
    assert client.get("/api/requests", headers=headers).status_code == 200
    assert client.get("/api/appointments", headers=headers).status_code == 200


def test_not_approved_doctor_can_still_open_own_profile(client, db):
    headers = login_as(db, "pending")
    res = client.get("/api/me", headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == "pending"


def test_no_login_is_401(client, db):
    assert client.get("/api/patients").status_code == 401


def test_approved_doctor_sees_only_own_request(client, db):
    headers = login_as(db, "approved", "doc-1")
    db.tables["patient_requests"] = [
        {"id": "r1", "doctor_id": "doc-2", "status": "pending", "patient_name": "Other"},
    ]
    res = client.post("/api/requests/r1/respond", headers=headers, json={"accept": True})
    assert res.status_code == 404
    assert db.tables["patient_requests"][0]["status"] == "pending"


def _register(email: str) -> RegisterRequest:
    return RegisterRequest(email=email, password="secret12", full_name="Dr Ali")


@pytest.mark.parametrize("email", ["dr.ali.khan@gmail.com", "drali123@gmail.com", "  DrAli.Khan@Gmail.com "])
def test_register_accepts_full_gmail(email):
    assert _register(email).email == email.strip().lower()


@pytest.mark.parametrize(
    "email",
    ["ab@g", "abdullah@gmail", "abdullah@gmail.co", "abdullah@yahoo.com", "abc@gmail.com",
     ".abdullah@gmail.com", "abdullah.@gmail.com", "abd..ullah@gmail.com", "abdul_lah@gmail.com"],
)
def test_register_rejects_bad_gmail(email):
    with pytest.raises(ValidationError):
        _register(email)


def test_register_endpoint_rejects_non_gmail(client, db):
    res = client.post(
        "/api/auth/register",
        json={"email": "someone@yahoo.com", "password": "secret12", "full_name": "Dr Ali"},
    )
    assert res.status_code == 422
    assert "therapists" not in db.tables


def test_errors_do_not_leak_internal_text(client, db, monkeypatch):
    headers = login_as(db, "approved")

    def boom(*_a, **_k):
        raise RuntimeError("relation patients does not exist SECRET-DB-DETAIL")

    monkeypatch.setattr(db, "insert", boom)
    res = client.post("/api/patients", headers=headers, json={"name": "Ali"})
    assert res.status_code == 400
    assert "SECRET-DB-DETAIL" not in res.text
