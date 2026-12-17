"""Phone push notifications to the Parent app through Firebase Cloud Messaging.

Each signed-in parent phone listens on the topic ``patient_<uid>`` (see the
app's NotificationService), so the server needs no stored device tokens.

Needs the env var FIREBASE_SERVICE_ACCOUNT_JSON: the whole service-account
JSON of the Firebase project the Parent app uses (finalyearproj-88e7c).
Without it nothing is sent and nothing fails: a push is never a reason to
fail a request.
"""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any

import requests

from app.core.logging import get_logger

log = get_logger("push")

_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_TIMEOUT_S = 6
_lock = threading.Lock()
_credentials: Any = None

# Must match the channel id the Parent app creates (NotificationService).
ANDROID_CHANNEL = "therapist_updates"


def patient_topic(patient_uid: str) -> str:
    """FCM topic of one parent account (topics allow [a-zA-Z0-9-_.~%])."""
    return "patient_" + re.sub(r"[^a-zA-Z0-9\-_.~%]", "_", patient_uid.strip())


def _load_credentials() -> Any:
    global _credentials
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        return None
    with _lock:
        if _credentials is None:
            from google.oauth2 import service_account

            _credentials = service_account.Credentials.from_service_account_info(
                json.loads(raw), scopes=[_SCOPE]
            )
        if not _credentials.valid:
            from google.auth.transport.requests import Request

            _credentials.refresh(Request())
        return _credentials


def send_to_patient(
    patient_uid: str,
    *,
    title: str,
    body: str,
    data: dict[str, str] | None = None,
    validate_only: bool = False,
) -> bool:
    """Push a notification to every phone signed in as this parent.

    Returns True when Firebase accepted it. Never raises.
    """
    uid = (patient_uid or "").strip()
    if not uid:
        return False
    try:
        creds = _load_credentials()
        if creds is None:
            log.info("PUSH SKIPPED | FIREBASE_SERVICE_ACCOUNT_JSON not set")
            return False
        message = {
            "topic": patient_topic(uid),
            "notification": {"title": title, "body": body},
            "data": data or {},
            "android": {"priority": "high", "notification": {"channel_id": ANDROID_CHANNEL}},
        }
        res = requests.post(
            f"https://fcm.googleapis.com/v1/projects/{creds.project_id}/messages:send",
            headers={"Authorization": f"Bearer {creds.token}"},
            json={"message": message, "validate_only": validate_only},
            timeout=_TIMEOUT_S,
        )
        if res.status_code != 200:
            log.warning("PUSH FAILED | %s | %s", res.status_code, res.text[:300])
            return False
        log.info("PUSH SENT | topic=%s", message["topic"])
        return True
    except Exception as exc:  # a push must never break the request
        log.warning("PUSH ERROR | %s", exc)
        return False
