from __future__ import annotations

import secrets
from base64 import b64decode
from typing import Annotated, Optional

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBasic, HTTPBasicCredentials, HTTPBearer
from fastapi.security.utils import get_authorization_scheme_param
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .errors import fail
from .limiter import clear, client_ip, register_attempt
from .models import User
from .security import decode_token, password_fingerprint


class Utf8Basic(HTTPBasic):
    """HTTPBasic reads the credentials as ASCII and so refuses a password in Cyrillic."""

    async def __call__(self, request: Request) -> Optional[HTTPBasicCredentials]:
        scheme, param = get_authorization_scheme_param(request.headers.get("Authorization"))
        if scheme.lower() != "basic":
            return None
        try:
            username, separator, password = b64decode(param).decode("utf-8").partition(":")
        except ValueError:  # not base64 or not UTF-8
            return None
        return HTTPBasicCredentials(username=username, password=password) if separator else None


bearer = HTTPBearer(auto_error=False)
basic = Utf8Basic(auto_error=False, scheme_name="HTTPBasic")


def get_current_user(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    if credentials is None or not credentials.credentials:
        raise fail("auth_required")

    try:
        payload = decode_token(credentials.credentials)
        user_id = int(payload["sub"])
        fingerprint = str(payload["pv"]).encode()
        if not 0 < user_id < 2**63:  # SQLite cannot take a larger id
            raise ValueError("user id out of range")
    except Exception:
        raise fail("bad_token")

    user = db.get(User, user_id)
    if user and not secrets.compare_digest(fingerprint, password_fingerprint(user.password_hash).encode()):
        raise fail("bad_token")
    if not user or not user.is_active:
        raise fail("user_disabled")
    return user


def require_admin(
    request: Request,
    creds: Annotated[Optional[HTTPBasicCredentials], Depends(basic)],
) -> str:
    if creds is None:
        raise fail("admin_auth_required")

    register_attempt(f"admin:{creds.username}", request)
    ok_login = secrets.compare_digest(creds.username.encode(), settings.admin_login.encode())
    ok_pass = secrets.compare_digest(creds.password.encode(), settings.admin_password.encode())
    if not (ok_login and ok_pass):
        raise fail("bad_admin_credentials")

    clear(f"admin:{creds.username}", request)
    return client_ip(request)
