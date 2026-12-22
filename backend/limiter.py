"""A small in-memory limit on sign-in attempts, per account and client address.

It lives in the process: a restart clears it, and several workers each count alone.
"""
from __future__ import annotations

import threading
import time

from fastapi import Request

from .config import settings
from .errors import fail

MAX_ATTEMPTS = 10
WINDOW_SECONDS = 15 * 60
_MAX_KEYS = 10_000

_attempts: dict[tuple[str, str], list[float]] = {}
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """The caller's address. X-Forwarded-For counts only when a trusted proxy sent it."""
    peer = request.client.host if request.client else ""
    trusted = {p.strip() for p in settings.trusted_proxies.split(",") if p.strip()}
    if peer not in trusted:
        return peer
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    return next((hop for hop in reversed(hops) if hop not in trusted), peer)


def register_attempt(account: str, request: Request) -> None:
    """Counts an attempt before the password is checked; refuses when there were too many."""
    key = (account.strip().lower(), client_ip(request))
    now = time.monotonic()
    with _lock:
        if len(_attempts) >= _MAX_KEYS:
            for stale in [k for k, times in _attempts.items() if now - times[-1] >= WINDOW_SECONDS]:
                del _attempts[stale]
        recent = [t for t in _attempts.get(key, []) if now - t < WINDOW_SECONDS]
        if len(recent) >= MAX_ATTEMPTS:
            wait = int(WINDOW_SECONDS - (now - recent[0])) + 1
            _attempts[key] = recent
            error = fail("too_many_attempts", minutes=(wait + 59) // 60)
            error.headers = {"Retry-After": str(wait)}
            raise error
        _attempts[key] = [*recent, now]


def clear(account: str, request: Request) -> None:
    with _lock:
        _attempts.pop((account.strip().lower(), client_ip(request)), None)


def reset() -> None:
    with _lock:
        _attempts.clear()
