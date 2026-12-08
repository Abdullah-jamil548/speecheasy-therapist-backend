from __future__ import annotations

from typing import Any, Optional
import re

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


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
    text = value.strip()
    if not text:
        return text
    if _DIGITS.search(text):
        raise ValueError("Languages spoken cannot contain numbers.")
    if len(text) > 120:
        raise ValueError("Languages spoken is too long.")
    return text


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=72)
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
    new_password: str = Field(min_length=6, max_length=72)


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

    @field_validator("languages_spoken")
    @classmethod
    def languages_no_digits(cls, value: str | None) -> str | None:
        return _validate_languages(value)


class SetPasswordRequest(BaseModel):
    """Set password (Google accounts) or update with current password."""
    new_password: str = Field(min_length=6, max_length=72)
    current_password: Optional[str] = None


class PatientCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    age: Optional[int] = Field(default=None, ge=0, le=120)
    condition: Optional[str] = None
    phone: Optional[str] = None
    parent_email: Optional[str] = None
    notes: Optional[str] = None


class PatientUpdate(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    phone: Optional[str] = None
    parent_email: Optional[str] = None
    notes: Optional[str] = None
    condition: Optional[str] = None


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
