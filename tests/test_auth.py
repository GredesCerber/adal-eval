from __future__ import annotations

import base64
import time

from conftest import ADMIN, PASSWORD

from backend.security import create_access_token, decode_token


def test_health_and_pages_are_served(client):
    assert client.get("/api/health").json() == {"ok": True}
    for page in ("/", "/login.html", "/register.html", "/admin.html", "/js/app.js", "/css/style.css"):
        assert client.get(page).status_code == 200, page


def test_register_login_and_me(client, api):
    alice = api.register("alice", "Alice Example", " G - 1 ")
    me = client.get("/api/me", headers=alice["headers"]).json()
    assert (me["nickname"], me["full_name"], me["group"]) == ("alice", "Alice Example", "G-1")
    assert "password_hash" not in me


def test_wrong_password_and_missing_token_are_rejected(client, api):
    api.register("alice")
    r = client.post("/api/auth/login", json={"nickname": "alice", "password": "wrong-password"})
    assert r.status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_admin_routes_need_admin_credentials(client, api):
    alice = api.register("alice")
    for url in ("/api/admin/users", "/api/admin/criteria", "/api/admin/events",
                "/api/admin/evaluations", "/api/admin/audit-logs"):
        assert client.get(url).status_code == 401, url
        assert client.get(url, headers=alice["headers"]).status_code == 401, url
        assert client.get(url, auth=(ADMIN[0], "nope")).status_code == 401, url
        assert client.get(url, auth=ADMIN).status_code == 200, url


def test_freed_nickname_does_not_hand_over_the_account(client, api):
    """A token must stay tied to its account, not to whoever holds the nickname now."""
    mallory = api.register("shared-name")
    r = client.patch("/api/me", headers=mallory["headers"], json={"nickname": "mallory"})
    assert r.status_code == 200
    api.register("shared-name", "Victim Example")

    r = client.get("/api/me", headers=mallory["headers"])
    assert r.status_code == 401 or r.json()["full_name"] != "Victim Example"


def test_token_of_deleted_user_does_not_open_a_new_account(client, api):
    old = api.register("alice")
    assert api.admin("DELETE", f"/api/admin/users/{old['id']}").status_code == 200
    api.register("alice", "Someone Else")  # SQLite hands out the same id again
    assert client.get("/api/me", headers=old["headers"]).status_code == 401


def test_password_change_revokes_old_tokens(client, api):
    alice = api.register("alice")
    r = client.post("/api/me/password", headers=alice["headers"],
                    json={"old_password": PASSWORD, "new_password": "another-password-2"})
    assert r.status_code == 200
    assert client.get("/api/me", headers=alice["headers"]).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/me", headers=fresh).status_code == 200


def test_admin_password_reset_revokes_tokens_and_stays_out_of_the_url(client, api):
    alice = api.register("alice")
    url = f"/api/admin/users/{alice['id']}/reset-password"
    assert api.admin("POST", url, params={"new_password": "from-query-string"}).status_code == 422
    assert api.admin("POST", url, json={"new_password": "brand-new-password"}).status_code == 200
    assert client.get("/api/me", headers=alice["headers"]).status_code == 401
    api.login("alice", "brand-new-password")


def test_token_lifetime_does_not_depend_on_the_server_timezone(monkeypatch):
    if hasattr(time, "tzset"):
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        time.tzset()
    try:
        claims = decode_token(create_access_token(subject="1", minutes=60, claims={"pv": "x"}))
        assert abs(claims["exp"] - (time.time() + 3600)) < 60
        assert abs(claims["iat"] - time.time()) < 60
    finally:
        monkeypatch.undo()
        if hasattr(time, "tzset"):
            time.tzset()


def test_nickname_taken_with_surrounding_spaces_is_a_clean_400(client, api):
    api.register("alice")
    body = {"nickname": " alice ", "full_name": "Other", "group": "G-1", "password": PASSWORD}
    assert client.post("/api/auth/register", json=body).status_code == 400
    assert api.admin("POST", "/api/admin/users", json=body).status_code == 400
    bob = api.register("bob")
    r = api.admin("PATCH", f"/api/admin/users/{bob['id']}", json={"nickname": " alice "})
    assert r.status_code == 400


def test_blank_fields_are_rejected(client):
    for field in ("nickname", "full_name", "group"):
        body = {"nickname": "carol", "full_name": "Carol", "group": "G-1", "password": PASSWORD}
        body[field] = "     "
        assert client.post("/api/auth/register", json=body).status_code == 422, field


def test_empty_secrets_are_refused():
    import pytest
    from pydantic import ValidationError

    from backend.config import Settings

    for field in ("jwt_secret", "admin_login", "admin_password"):
        values = {"jwt_secret": "s", "admin_login": "a", "admin_password": "p", field: ""}
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **values)


def test_password_with_nul_byte_is_not_a_server_error(client):
    body = {"nickname": "carol", "full_name": "Carol", "group": "G-1", "password": "abc\u0000defgh"}
    assert client.post("/api/auth/register", json=body).status_code == 422


def test_validation_errors_do_not_echo_the_password(client):
    body = {"nickname": "carol", "full_name": "Carol", "group": "G-1", "password": "s3cr3"}
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 422
    assert "s3cr3" not in r.text


def test_admin_password_may_use_any_alphabet(client, monkeypatch):
    from backend.config import settings

    password = "\u043f\u0430\u0440\u043e\u043b\u044c-1"
    monkeypatch.setattr(settings, "admin_password", password)

    def sign_in(raw: bytes) -> int:
        header = "Basic " + base64.b64encode(raw).decode()
        return client.get("/api/admin/users", headers={"Authorization": header}).status_code

    assert sign_in(f"{ADMIN[0]}:{password}".encode("utf-8")) == 200
    # Another password, another encoding and a value without the separator are refused.
    assert sign_in(f"{ADMIN[0]}:{password}x".encode("utf-8")) == 401
    assert sign_in(f"{ADMIN[0]}:{password}".encode("cp1251")) == 401
    assert sign_in(b"no-separator") == 401
    assert client.get("/api/admin/users", headers={"Authorization": "Basic %%%"}).status_code == 401
