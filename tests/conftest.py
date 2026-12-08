"""Test setup: an in-memory fake of the Supabase tables, so tests never touch
the real database."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("JWT_SECRET", "test-secret-only-for-tests-0123456789")


class FakeDb:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def _match(row: dict[str, Any], filters: dict[str, str] | None) -> bool:
        for key, cond in (filters or {}).items():
            op, _, value = cond.partition(".")
            if op == "eq" and str(row.get(key)) != value:
                return False
        return True

    def select(self, table, *, filters=None, columns="*", order=None, limit=None, single=False):
        rows = [dict(r) for r in self.tables.get(table, []) if self._match(r, filters)]
        return rows[:limit] if limit else rows

    def insert(self, table, row):
        rows = row if isinstance(row, list) else [row]
        out = []
        for r in rows:
            r = {"id": f"{table}-{len(self.tables.get(table, [])) + 1}", **r}
            self.tables.setdefault(table, []).append(r)
            out.append(dict(r))
        return out

    def update(self, table, filters, patch):
        out = []
        for r in self.tables.get(table, []):
            if self._match(r, filters):
                r.update(patch)
                out.append(dict(r))
        return out

    def delete(self, table, filters):
        self.tables[table] = [r for r in self.tables.get(table, []) if not self._match(r, filters)]


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    import app.core.security as security
    from app.api.routes import auth, patients, profile, schedule

    for mod in (security, auth, patients, profile, schedule):
        monkeypatch.setattr(mod, "get_db", lambda: fake)
    return fake


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


def login_as(db: FakeDb, status: str, doctor_id: str = "doc-1") -> dict[str, str]:
    from app.core.security import create_access_token

    db.tables.setdefault("therapists", []).append(
        {"id": doctor_id, "email": f"{doctor_id}@gmail.com", "full_name": "Dr Test", "status": status}
    )
    token = create_access_token(doctor_id=doctor_id, email=f"{doctor_id}@gmail.com")
    return {"Authorization": f"Bearer {token}"}
