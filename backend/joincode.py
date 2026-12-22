"""Codes that let a student join an event: short, easy to read aloud."""
from __future__ import annotations

import re
import secrets

# No I, L, O, 0 or 1: they are mistaken for each other on a board or in speech.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LENGTH = 6


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))


def normalize_code(text: str) -> str:
    """Case, spaces and hyphens do not matter."""
    return re.sub(r"[\s-]", "", text or "").upper()


def valid_code(code: str) -> bool:
    """A code the administrator typed: already normalized."""
    return bool(re.fullmatch(r"[A-Z0-9]{6,12}", code))
