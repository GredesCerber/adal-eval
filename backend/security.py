from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from typing import Optional

import jwt
from passlib.context import CryptContext

from .config import settings


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(password, password_hash)
    except ValueError:  # e.g. a NUL byte, which bcrypt cannot take
        return False


def password_fingerprint(password_hash: str) -> str:
    """Ties a token to the current password, so changing it signs out old tokens."""
    return hmac.new(settings.jwt_secret.encode(), password_hash.encode(), hashlib.sha256).hexdigest()[:32]


def create_access_token(*, subject: str, minutes: Optional[int] = None, claims: Optional[dict] = None) -> str:
    expires_minutes = minutes if minutes is not None else settings.jwt_expires_min
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        **(claims or {}),
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int((now + dt.timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_alg)


def create_user_token(*, user_id: int, password_hash: str) -> str:
    return create_access_token(subject=str(user_id), claims={"pv": password_fingerprint(password_hash)})


def decode_token(token: str) -> dict:
    """Claims of a valid token; anything else raises a ``jwt.PyJWTError``."""
    return jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_alg],
        options={
            "require": ["exp", "sub", "pv"],
            # PyJWT refuses an "iat" in the future. Nothing here relies on "iat", and the check
            # would sign people out whenever the server clock is set back a little.
            "verify_iat": False,
        },
    )
