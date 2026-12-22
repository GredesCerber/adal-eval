"""A small in-memory limit on sign-in attempts, per account and client address.

It lives in the process: a restart clears it, and several workers each count alone.
"""
from __future__ import annotations

import logging
import threading
import time

from fastapi import Request

from .config import settings
from .errors import fail

MAX_ATTEMPTS = 10
MAX_PER_ADDRESS = 100  # failures for any accounts: a class may share one address
WINDOW_SECONDS = 15 * 60
_MAX_KEYS = 10_000

_attempts: dict[tuple[str, str], list[float]] = {}
_lock = threading.Lock()
_warned = False


def client_ip(request: Request) -> str:
    """The caller's address. X-Forwarded-For counts only when a trusted proxy sent it."""
    peer = request.client.host if request.client else ""
    trusted = {p.strip() for p in settings.trusted_proxies.split(",") if p.strip()}
    if peer not in trusted:
        _warn_about_proxy(request, trusted)
        return peer
    # A proxy may add its own header instead of extending the client's: read them all.
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    return next((hop for hop in reversed(hops) if hop not in trusted), peer)


def _warn_about_proxy(request: Request, trusted: set[str]) -> None:
    """Behind a proxy that is not listed, every visitor shares one address and one allowance."""
    global _warned
    if not _warned and not trusted and "x-forwarded-for" in request.headers:
        _warned = True
        logging.getLogger("uvicorn.error").warning(
            "X-Forwarded-For received but TRUSTED_PROXIES is empty: behind a reverse proxy set it "
            "to the proxy address, or all visitors share one sign-in allowance.")


def _keys(account: str, request: Request) -> tuple[tuple[str, str], tuple[str, str]]:
    address = client_ip(request)
    return (account.strip().lower()[:80], address), ("", address)


def register_attempt(account: str, request: Request) -> None:
    """Counts an attempt before the password is checked; refuses when there were too many."""
    now = time.monotonic()
    limits = zip(_keys(account, request), (MAX_ATTEMPTS, MAX_PER_ADDRESS))
    with _lock:
        if len(_attempts) >= _MAX_KEYS:
            for stale in [k for k, times in _attempts.items() if not times or now - times[-1] >= WINDOW_SECONDS]:
                del _attempts[stale]
            while len(_attempts) >= _MAX_KEYS:  # still full: forget the oldest entries
                del _attempts[next(iter(_attempts))]
        counted = []
        for key, limit in limits:
            recent = [t for t in _attempts.get(key, []) if now - t < WINDOW_SECONDS]
            if len(recent) >= limit:
                wait = int(WINDOW_SECONDS - (now - recent[0])) + 1
                error = fail("too_many_attempts", minutes=(wait + 59) // 60)
                error.headers = {"Retry-After": str(wait)}
                raise error
            counted.append((key, recent))
        for key, recent in counted:
            _attempts[key] = [*recent, now]


def clear(account: str, request: Request) -> None:
    """After a right password: forget the account's attempts and the one just counted for the address."""
    own, address = _keys(account, request)
    with _lock:
        _attempts.pop(own, None)
        if _attempts.get(address):
            _attempts[address].pop()


def reset() -> None:
    with _lock:
        _attempts.clear()
