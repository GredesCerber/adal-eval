"""Repeated wrong passwords are refused for one account from one address."""
from __future__ import annotations

import pytest

from conftest import ADMIN, PASSWORD


@pytest.fixture(autouse=True)
def fresh_limiter():
    from backend import limiter

    limiter.reset()
    yield
    limiter.reset()


def login(client, nickname, password, forwarded=None):
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    return client.post("/api/auth/login", json={"nickname": nickname, "password": password}, headers=headers)


def test_too_many_wrong_passwords_are_refused_even_with_the_right_one(client, api):
    api.register("alice")
    api.register("bob")
    for _ in range(10):
        assert login(client, "alice", "wrong-password").status_code == 401
    r = login(client, "alice", PASSWORD)
    assert r.status_code == 429
    assert r.json()["code"] == "too_many_attempts" and int(r.headers["Retry-After"]) > 0
    assert login(client, "bob", PASSWORD).status_code == 200


def test_a_forged_forwarded_address_does_not_reset_the_count(client, api):
    api.register("alice")
    for i in range(10):
        login(client, "alice", "wrong-password", f"203.0.113.{i}")
    assert login(client, "alice", PASSWORD, "203.0.113.99").status_code == 429


def test_behind_a_trusted_proxy_each_client_address_counts_alone(client, api, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "trusted_proxies", "testclient")
    api.register("alice")
    for _ in range(10):
        login(client, "alice", "wrong-password", "203.0.113.1")
    # The left part of the header is whatever the client sent; only the proxy's own entry counts.
    assert login(client, "alice", PASSWORD, "198.51.100.7, 203.0.113.1").status_code == 429
    assert login(client, "alice", PASSWORD, "203.0.113.2").status_code == 200


def test_a_successful_sign_in_clears_the_count(client, api):
    api.register("alice")
    for _ in range(3):
        for _ in range(9):
            login(client, "alice", "wrong-password")
        assert login(client, "alice", PASSWORD).status_code == 200


def test_administrator_sign_in_is_limited_too(client):
    for _ in range(10):
        assert client.get("/api/admin/users", auth=(ADMIN[0], "wrong")).status_code == 401
    assert client.get("/api/admin/users", auth=ADMIN).status_code == 429


def test_one_address_cannot_try_many_accounts(client):
    for i in range(100):
        assert login(client, f"nobody{i}", "wrong-password").status_code == 401
    assert login(client, "nobody-else", "wrong-password").status_code == 429


def test_successful_sign_ins_do_not_use_up_the_address_allowance(client, api):
    api.register("alice")
    for _ in range(120):
        assert login(client, "alice", PASSWORD).status_code == 200


def test_the_current_password_cannot_be_guessed_without_limit(client, api):
    alice = api.register("alice")
    change = lambda old: client.post("/api/me/password", headers=alice["headers"],
                                     json={"old_password": old, "new_password": "another-password-1"})
    for _ in range(10):
        assert change("wrong-password").status_code == 400
    assert change(PASSWORD).status_code == 429


def test_every_forwarded_header_from_a_proxy_is_read(client, api, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "trusted_proxies", "testclient")
    api.register("alice")
    body = {"nickname": "alice", "password": "wrong-password"}
    for i in range(10):
        client.post("/api/auth/login", json=body,
                    headers=[("X-Forwarded-For", f"198.51.100.{i}"), ("X-Forwarded-For", "203.0.113.1")])
    assert login(client, "alice", PASSWORD, "203.0.113.1").status_code == 429


def test_an_unconfigured_proxy_is_reported_once(client, caplog, monkeypatch):
    from backend import limiter

    monkeypatch.setattr(limiter, "_warned", False, raising=False)
    for _ in range(3):
        login(client, "nobody", "wrong-password", "203.0.113.5")
    assert [r for r in caplog.records if "TRUSTED_PROXIES" in r.getMessage()].__len__() == 1
