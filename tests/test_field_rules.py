"""Doctor and patient name / phone rules on the server (same as the apps)."""

import pytest
from pydantic import ValidationError

from app.schemas.auth import PatientCreate, PatientUpdate, RegisterRequest, ResetPasswordRequest, TherapistUpdate


def register(**kw):
    data = dict(email="drali.khan@gmail.com", password="abc12345", full_name="Ali Khan", phone="03001234567")
    data.update(kw)
    return RegisterRequest(**data)


def test_register_values_cleaned():
    r = register(full_name="  Ali   Khan ", phone="+923001234567")
    assert r.full_name == "Ali Khan"
    assert r.phone == "03001234567"


@pytest.mark.parametrize("name", ["Dr. Ali", "Ali2", "A", "Ali@Khan", "a" * 62])
def test_bad_doctor_names_rejected(name):
    with pytest.raises(ValidationError):
        register(full_name=name)


@pytest.mark.parametrize("phone", ["0300123456", "030012345678", "0421234567", "0300abc4567"])
def test_bad_doctor_phones_rejected(phone):
    with pytest.raises(ValidationError):
        register(phone=phone)


def test_update_and_patient_rules():
    assert TherapistUpdate(full_name=None).full_name is None
    assert TherapistUpdate(phone="").phone == ""
    with pytest.raises(ValidationError):
        TherapistUpdate(full_name="Ali.")
    assert PatientCreate(name="احمد علی").name == "احمد علی"
    with pytest.raises(ValidationError):
        PatientCreate(name="Patient 1")


def test_profile_fields_cleaned():
    r = register(qualification=" MS  SLP, Ph.D ", license_number="12345-p", languages_spoken="Urdu ,  English", consultation_fee=1500)
    assert r.qualification == "MS SLP, Ph.D"
    assert r.license_number == "12345-P"
    assert r.languages_spoken == "Urdu, English"


@pytest.mark.parametrize("field,value", [
    ("qualification", "MBBS 2020!"), ("qualification", "@@"),
    ("license_number", "ABC"), ("license_number", "12 34"), ("license_number", "1" * 21), ("license_number", "12#4"),
    ("languages_spoken", "Urdu, , English"), ("languages_spoken", "Urdu2"), ("languages_spoken", "U"),
    ("consultation_fee", -1), ("consultation_fee", 100001), ("consultation_fee", 1500.5),
    ("password", "abcdefgh"), ("password", "abc 12345"), ("password", "abc12"),
])
def test_bad_profile_fields_rejected(field, value):
    with pytest.raises(ValidationError):
        register(**{field: value})


def test_new_password_and_patient_age():
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="t", new_password="abcdefgh")
    assert ResetPasswordRequest(token="t", new_password="abc12345").new_password == "abc12345"
    with pytest.raises(ValidationError):
        PatientCreate(name="Ali Khan", age=30)
    with pytest.raises(ValidationError):
        PatientUpdate(age=0)
