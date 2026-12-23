"""What the API accepts as a sign-in token.

Each bad token is a good one with a single thing changed, and the good one is checked
first, so a refusal can only come from that one change.
"""
from __future__ import annotations

import base64
import json
import time

import jwt
import pytest
from pydantic import ValidationError

from backend.config import Settings, settings
from backend.models import User
from backend.security import create_user_token, decode_token, password_fingerprint

# Made by python-jose 3.5.0 with the code before the move to PyJWT: user 1, a throwaway secret
# and password hash used nowhere else, valid until the end of 2099.
OLD_SECRET = "throwaway-test-secret-made-only-for-this-test"
OLD_PASSWORD_HASH = "throwaway-password-hash"
OLD_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJwdiI6IjI3YTcwM2I5NWUzYjNlOGJiZjg0MzA4MzAxMDkxNmVlIiwic3ViIjoiMSIsImlhdCI6MTc5ODAzNzUxNCwiZXhwIjo0MTAyNDQ0Nzk0fQ."
    "dnK-Aum0wt4Rrtsmy_HG_ULOyGTBmk91Kq4CbWQ7ikg"
)


def sign(claims: dict, key: str | None = None, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, settings.jwt_secret if key is None else key, algorithm=algorithm)


def segment(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.fixture()
def me(client):
    def call(token: str):
        return client.get("/api/me", headers={"Authorization": f"Bearer {token}".encode("latin-1")})
    return call


@pytest.fixture()
def claims(api, db, me):
    """Claims of a token that works for a registered student."""
    user = db.get(User, api.register("alice")["id"])
    now = int(time.time())
    good = {"sub": str(user.id), "iat": now, "exp": now + 600, "pv": password_fingerprint(user.password_hash)}
    assert me(sign(good)).status_code == 200
    return good


def assert_refused(me, token: str, error: type[Exception], match: str | None = None) -> None:
    with pytest.raises(error, match=match) as caught:
        decode_token(token)
    assert caught.type is error  # not a more specific reason hiding behind the base class
    r = me(token)
    assert (r.status_code, r.json()["code"]) == (401, "bad_token")


def test_token_contents(client):
    token = create_user_token(user_id=7, password_hash="some-hash")
    assert jwt.get_unverified_header(token) == {"alg": "HS256", "typ": "JWT"}
    claims = decode_token(token)
    assert set(claims) == {"sub", "iat", "exp", "pv"}
    assert (claims["sub"], claims["pv"]) == ("7", password_fingerprint("some-hash"))
    assert claims["exp"] - claims["iat"] == settings.jwt_expires_min * 60


def test_expired_token(me, claims):
    assert_refused(me, sign({**claims, "exp": int(time.time()) - 1}), jwt.ExpiredSignatureError)


def test_token_signed_with_another_secret(me, claims):
    assert_refused(me, sign(claims, key="x" * 43), jwt.InvalidSignatureError)


def test_changed_claims_with_the_old_signature(me, claims):
    header, _, signature = sign(claims).split(".")
    forged = f"{header}.{segment({**claims, 'sub': '2'})}.{signature}"
    assert_refused(me, forged, jwt.InvalidSignatureError)


@pytest.mark.parametrize("algorithm", ["HS384", "HS512"])
@pytest.mark.filterwarnings("ignore::jwt.InsecureKeyLengthWarning")
def test_token_signed_with_another_algorithm(me, claims, algorithm):
    """The secret is the right one: only the algorithm differs from the settings."""
    assert_refused(me, sign(claims, algorithm=algorithm), jwt.InvalidAlgorithmError)


@pytest.mark.parametrize("name", ["none", "None", "NONE", "", None])
def test_unsigned_token(me, claims, name):
    body = f"{segment({'alg': name, 'typ': 'JWT'})}.{segment(claims)}"
    signature = sign(claims).split(".")[2]
    assert_refused(me, f"{body}.", jwt.InvalidAlgorithmError)
    assert_refused(me, f"{body}.{signature}", jwt.InvalidAlgorithmError)


def test_token_with_an_empty_signature(me, claims):
    assert_refused(me, sign(claims).rsplit(".", 1)[0] + ".", jwt.InvalidSignatureError)


@pytest.mark.parametrize("claim", ["exp", "sub", "pv"])
def test_token_without_a_required_claim(me, claims, claim):
    del claims[claim]
    assert_refused(me, sign(claims), jwt.MissingRequiredClaimError, f'"{claim}"')


@pytest.mark.parametrize("change, error", [
    ({"sub": 1}, jwt.exceptions.InvalidSubjectError),
    ({"exp": "tomorrow"}, jwt.DecodeError),
    ({"exp": [1]}, jwt.DecodeError),
])
def test_token_with_a_claim_of_the_wrong_type(me, claims, change, error):
    assert_refused(me, sign({**claims, **change}), error)


@pytest.mark.parametrize("change", [
    {"sub": "alice"}, {"sub": str(2**63)}, {"sub": str(-2**63 - 1)}, {"sub": "9" * 5000},
    {"pv": 5}, {"pv": "\u00e9"}, {"pv": "\ud800"},
])
def test_signed_token_that_names_no_account(me, claims, change):
    r = me(sign({**claims, **change}))
    assert (r.status_code, r.json()["code"]) == (401, "bad_token")


@pytest.mark.parametrize("token", [
    "garbage", ".", "..", "a.b.c", "!!!.???.***", "e30.e30.e30x.e30", "\u00e9\u00e9.\u00e9.\u00e9", "x" * 20000,
])
def test_garbage_instead_of_a_token(me, token):
    with pytest.raises(jwt.DecodeError):
        decode_token(token)
    r = me(token)
    assert (r.status_code, r.json()["code"]) == (401, "bad_token")


def test_server_clock_set_back_does_not_sign_people_out(me, claims):
    assert me(sign({**claims, "iat": int(time.time()) + 300})).status_code == 200


def test_token_made_by_python_jose_still_works(client, db, me, monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", OLD_SECRET)
    db.add(User(id=1, nickname="alice", full_name="Alice Example", group="G-1", password_hash=OLD_PASSWORD_HASH))
    db.commit()
    r = me(OLD_TOKEN)
    assert (r.status_code, r.json().get("nickname")) == (200, "alice")

    monkeypatch.setattr(settings, "jwt_secret", OLD_SECRET + "x")
    assert_refused(me, OLD_TOKEN, jwt.InvalidSignatureError)


@pytest.mark.filterwarnings("ignore::jwt.InsecureKeyLengthWarning")
def test_short_secret_of_an_existing_server_still_works(api, monkeypatch, me):
    """PyJWT only warns about secrets under 32 bytes; an update must not lock such a server."""
    monkeypatch.setattr(settings, "jwt_secret", "short")
    api.register("alice")  # signs in too
    assert me("garbage").status_code == 401
    assert decode_token(create_user_token(user_id=1, password_hash="h"))["sub"] == "1"


def test_only_hmac_algorithms_are_accepted_in_settings():
    values = {"jwt_secret": "s", "admin_login": "a", "admin_password": "p"}
    for name in ("HS256", "HS384", "HS512"):
        assert Settings(_env_file=None, jwt_alg=name, **values).jwt_alg == name
    for name in ("none", "", "hs256", "RS256", "HS256,HS512"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, jwt_alg=name, **values)
