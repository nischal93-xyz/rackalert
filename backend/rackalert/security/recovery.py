"""Single-use recovery codes.

Codes carry 50 bits of CSPRNG entropy, so a fast SHA-256 digest is sufficient
(brute force is infeasible and attempts are rate-limited); plain codes are shown
to the user exactly once and never stored.
"""

from __future__ import annotations

import hashlib
import secrets

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o/1/l/i
COUNT = 10


def generate(count: int = COUNT) -> list[str]:
    out = []
    for _ in range(count):
        raw = "".join(secrets.choice(ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def normalise(code: str) -> str:
    return "".join(ch for ch in (code or "").lower() if ch.isalnum())


def looks_like_recovery_code(code: str) -> bool:
    n = normalise(code)
    return len(n) == 10 and not n.isdigit()


def digest(code: str) -> str:
    return hashlib.sha256(("rackalert-rc:" + normalise(code)).encode()).hexdigest()
