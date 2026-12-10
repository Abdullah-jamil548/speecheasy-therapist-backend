from __future__ import annotations

from typing import Any, Optional
import re

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.core.field_rules import PARENT_NAME_MAX, check_password, clean_name, clean_phone

_LETTER = re.compile(r"[^\W\d_]")
_QUALIFICATION = re.compile(r"^(?:[^\W\d_]|[ .,()\-/&])+$")
_LICENSE = re.compile(r"^[A-Za-z0-9]+(?:[\-/][A-Za-z0-9]+)*$")
_LANGUAGES = re.compile(r"^(?:[^\W\d_]|[ ,])+$")


def _qualification(value: Optional[str]) -> Optional[str]:
    # Empty = not filled in yet (Google sign-up completes it later).
    if value is None or not value.strip():
        return value
    v = re.sub(r"\s+", " ", value.strip())
    if not _QUALIFICATION.match(v):
        raise ValueError("Qualification can only contain letters and . , ( ) - / &")
    if len(_LETTER.findall(v)) < 2:
        raise ValueError("Qualification must have at least 2 letters.")
    if len(v) > 100:
        raise ValueError("Qualification can be at most 100 characters.")
    return v


def _license(value: Optional[str]) -> Optional[str]:
    if value is None or not value.strip():
        return value
    v = value.strip().upper()
    if not _LICENSE.match(v):
        raise ValueError("License number can only contain letters, numbers, - and /.")
    if not _DIGITS.search(v):
        raise ValueError("License number must contain a number.")
    if not 3 <= len(v) <= 20:
        raise ValueError("License number must be 3 to 20 characters.")
    return v


def _fee(value: Optional[float]) -> Optional[float]:
    if value is None:
        return value
    if value < 0 or value > 100000:
        raise ValueError("Fee must be between Rs. 0 and 100000.")
    if value != int(value):
        raise ValueError("Enter the fee in whole rupees.")
    return value


def _name(value: Optional[str], label: str) -> Optional[str]:
    return None if value is None else clean_name(value, label, PARENT_NAME_MAX)


def _phone(value: Optional[str]) -> Optional[str]:
    # Empty = not given; otherwise a valid mobile number, saved as 03001234567.
    if value is None or not value.strip():
        return value
    return clean_phone(value)


_DIGITS = re.compile(r"\d")
_GMAIL_USER = re.compile(r"^[a-z0-9](?:[a-z0-9.]*[a-z0-9])?$")


def validate_gmail(value: str) -> str:
    """A complete Gmail address (Gmail's own username rules: 6-30 letters,
    numbers or dots, no dot at the start/end, no two dots in a row)."""
    email = (value or "").strip().lower()
    user, sep, domain = email.rpartition("@")
    if not sep or domain != "gmail.com":
        raise ValueError("Only Gmail is allowed. The email must end with @gmail.com")
    if not 6 <= len(user) <= 30:
        raise ValueError("The part before @gmail.com must be 6 to 30 characters.")
    if not _GMAIL_USER.match(user) or ".." in user:
        raise ValueError("Use only letters, numbers and dots before @gmail.com.")
    return email


def _validate_languages(value: str | None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", value.strip())
    if not text:
        return text
    if _DIGITS.search(text):
        raise ValueError("Languages spoken cannot contain numbers.")
    if not _LANGUAGES.match(text):
        raise ValueError("Languages can only contain letters, separated by commas.")
    parts = [p.strip() for p in text.split(",")]
    if any(not p for p in parts):
        raise ValueError("Remove the extra comma between languages.")
    if any(len(_LETTER.findall(p)) < 2 for p in parts):
        raise ValueError("Each language must be at least 2 letters.")
    if len(text) > 120:
        raise ValueError("Languages can be at most 120 characters.")
    return ", ".join(parts)


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=64)
    full_name: str = Field(min_length=2, max_length=80)
    phone: str = ""
    qualification: str = ""
    license_number: str = ""
    years_of_experience: int = Field(default=0, ge=0, le=50)
    languages_spoken: str = ""
    consultation_fee: float = Field(default=0, ge=0)

    @field_validator("email")
    @classmethod
    def email_must_be_gmail(cls, value: str) -> str:
        return validate_gmail(value)

    @field_validator("full_name")
    @classmethod
    def full_name_letters_only(cls, value: str) -> str:
        return _name(value, "Full name")

    @field_validator("phone")
    @classmethod
    def phone_is_mobile(cls, value: str) -> str:
        return _phone(value)

    @field_validator("password")
    @classmethod
    def password_rules(cls, value: str) -> str:
        return check_password(value)

    @field_validator("qualification")
    @classmethod
    def qualification_rules(cls, value):
        return _qualification(value)

    @field_validator("license_number")
    @classmethod
    def license_rules(cls, value):
        return _license(value)

    @field_validator("consultation_fee")
    @classmethod
    def fee_rules(cls, value):
        return _fee(value)

    @field_validator("languages_spoken")
    @classmethod
    def languages_no_digits(cls, value: str) -> str:
        return _validate_languages(value) or ""


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    doctor: dict[str, Any]


class MessageResponse(BaseModel):
    message: str


class VerifyEmailRequest(BaseModel):
    token: str | None = None
    email: EmailStr | None = None
    code: str | None = None


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str | None = None
    email: EmailStr | None = None
    code: str | None = None
    new_password: str = Field(min_length=8, max_length=64)


    @field_validator("new_password")
    @classmethod
    def new_password_rules(cls, value: str) -> str:
        return check_password(value)

class GoogleLoginRequest(BaseModel):
    id_token: str


class TherapistUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    qualification: Optional[str] = None
    license_number: Optional[str] = None
    years_of_experience: Optional[int] = None
    languages_spoken: Optional[str] = None
    consultation_fee: Optional[float] = None

    @field_validator("full_name")
    @classmethod
    def full_name_letters_only(cls, value: str | None) -> str | None:
        return _name(value, "Full name")

    @field_validator("phone")
    @classmethod
    def phone_is_mobile(cls, value: str | None) -> str | None:
        return _phone(value)

    @field_validator("qualification")
    @classmethod
    def qualification_rules(cls, value):
        return _qualification(value)

    @field_validator("license_number")
    @classmethod
    def license_rules(cls, value):
        return _license(value)

    @field_validator("consultation_fee")
    @classmethod
    def fee_rules(cls, value):
        return _fee(value)

    @field_validator("languages_spoken")
    @classmethod
    def languages_no_digits(cls, value: str | None) -> str | None:
        return _validate_languages(value)


class SetPasswordRequest(BaseModel):
    """Set password (Google accounts) or update with current password."""
    new_password: str = Field(min_length=8, max_length=64)
    current_password: Optional[str] = None

    @field_validator("new_password")
    @classmethod
    def new_password_rules(cls, value: str) -> str:
        return check_password(value)


class PatientCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    age: Optional[int] = Field(default=None, ge=1, le=17)
    condition: Optional[str] = None
    phone: Optional[str] = None
    parent_email: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("name")
    @classmethod
    def name_letters_only(cls, value: str) -> str:
        return _name(value, "Patient name")

    @field_validator("phone")
    @classmethod
    def phone_is_mobile(cls, value: str | None) -> str | None:
        return _phone(value)


class PatientUpdate(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = Field(default=None, ge=1, le=17)
    phone: Optional[str] = None
    parent_email: Optional[str] = None
    notes: Optional[str] = None
    condition: Optional[str] = None

    @field_validator("name")
    @classmethod
    def name_letters_only(cls, value: str | None) -> str | None:
        return _name(value, "Patient name")

    @field_validator("phone")
    @classmethod
    def phone_is_mobile(cls, value: str | None) -> str | None:
        return _phone(value)


class RequestRespond(BaseModel):
    accept: bool


_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(:[0-5]\d)?$")


class AvailabilityUpsert(BaseModel):
    day: str
    start_time: str  # HH:MM (24 hour)
    end_time: str
    is_active: bool = True
    id: Optional[str] = None

    @field_validator("day")
    @classmethod
    def day_name(cls, value: str) -> str:
        # Stored exactly as "Monday".."Sunday": the parent app looks slots up
        # by that name, so "monday" or "Mon" would hide every slot.
        text = (value or "").strip().lower()
        for day in _DAYS:
            if text in (day.lower(), day[:3].lower()):
                return day
        raise ValueError("Day must be Monday to Sunday.")

    @field_validator("start_time", "end_time")
    @classmethod
    def time_hhmm(cls, value: str) -> str:
        if not _HHMM.match((value or "").strip()):
            raise ValueError("Time must be HH:MM in 24-hour format, e.g. 09:00 or 17:30.")
        return value.strip()

    @model_validator(mode="after")
    def start_before_end(self) -> "AvailabilityUpsert":
        def minutes(t: str) -> int:
            h, m = t.split(":")[:2]
            return int(h) * 60 + int(m)
        if minutes(self.start_time) >= minutes(self.end_time):
            raise ValueError("Start time must be before end time.")
        return self


class AppointmentRespond(BaseModel):
    confirm: bool


class AppointmentCancel(BaseModel):
    reason: Optional[str] = None
