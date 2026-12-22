"""Test setup: every run uses a throwaway SQLite file and generated credentials.

Settings, the engine and the app are built at import time, so the environment is
prepared here, before anything imports ``backend``.
"""
from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_TMP = tempfile.TemporaryDirectory(prefix="adal-eval-tests-", ignore_cleanup_errors=True)
DB_PATH = Path(_TMP.name) / "test.db"

os.environ.update(
    DATABASE_URL=f"sqlite:///{DB_PATH.as_posix()}",
    JWT_SECRET=secrets.token_urlsafe(32),
    JWT_ALG="HS256",
    JWT_EXPIRES_MIN="60",
    ADMIN_LOGIN="test-admin",
    ADMIN_PASSWORD=secrets.token_urlsafe(16),
    CORS_ORIGINS="",
    ANOMALY_ZSCORE="2.0",
    ANOMALY_MIN_SAMPLES="3",
)
os.chdir(ROOT)  # the app serves the "frontend" directory relative to the cwd

from fastapi.testclient import TestClient  # noqa: E402

from backend.database import SessionLocal, engine  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import Base  # noqa: E402
from backend.security import pwd_context  # noqa: E402

assert engine.url.database == DB_PATH.as_posix(), "tests must never touch a real database"

# Cheap hashing keeps the suite fast; the app itself keeps the passlib default.
pwd_context.update(bcrypt__rounds=4)

PASSWORD = "test-password-1"
ADMIN = (os.environ["ADMIN_LOGIN"], os.environ["ADMIN_PASSWORD"])


class Api:
    """Small helper around TestClient for the calls most tests need."""

    def __init__(self, client: TestClient):
        self.client = client

    def register(self, nickname: str, full_name: str | None = None, group: str = "G-1") -> dict:
        r = self.client.post(
            "/api/auth/register",
            json={"nickname": nickname, "full_name": full_name or f"{nickname.title()} Example",
                  "group": group, "password": PASSWORD},
        )
        assert r.status_code == 200, r.text
        return {"id": r.json()["id"], "headers": self.login(nickname)}

    def login(self, nickname: str, password: str = PASSWORD) -> dict:
        r = self.client.post("/api/auth/login", json={"nickname": nickname, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def admin(self, method: str, url: str, **kwargs):
        return self.client.request(method, url, auth=ADMIN, **kwargs)

    def event(self, name: str = "Demo event", criteria: tuple = ("Quality", "Teamwork"), join_code: str = "") -> dict:
        r = self.admin("POST", "/api/admin/events", json={"name": name, "join_code": join_code})
        assert r.status_code == 200, r.text
        event_id = r.json()["id"]
        ids = []
        for crit in criteria:
            r = self.admin("POST", "/api/admin/criteria",
                           json={"event_id": event_id, "name": crit, "max_score": 10})
            assert r.status_code == 200, r.text
            ids.append(r.json()["id"])
        return {"id": event_id, "criteria": ids}

    def join(self, event: dict, *users: dict) -> None:
        for user in users:
            r = self.client.post(f"/api/events/{event['id']}/join", headers=user["headers"])
            assert r.status_code == 200, r.text

    def evaluate(self, rater: dict, target: dict, event: dict, score: int = 8, comment: str = ""):
        return self.client.post(
            f"/api/students/{target['id']}/evaluate",
            headers=rater["headers"],
            json={"event_id": event["id"], "comment": comment,
                  "scores": [{"criterion_id": c, "score": score} for c in event["criteria"]]},
        )

    def evaluate_name(self, rater: dict, name: str, event: dict, score: int = 8, comment: str = ""):
        return self.client.post(
            f"/api/events/{event['id']}/evaluate",
            headers=rater["headers"],
            json={"target_name": name, "comment": comment,
                  "scores": [{"criterion_id": c, "score": score} for c in event["criteria"]]},
        )

    def evaluations(self, **params) -> list:
        r = self.admin("GET", "/api/admin/evaluations", params=params)
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture()
def api(client):
    return Api(client)


@pytest.fixture()
def db(client):
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def room(api):
    """An event with two joined students."""
    event = api.event()
    alice = api.register("alice", "Alice Example")
    bob = api.register("bob", "Bob Example")
    api.join(event, alice, bob)
    return {"event": event, "alice": alice, "bob": bob}
