"""TOTP (RFC 6238, SHA-1, 6 digits, 30 s) with replay protection.

A code is accepted for the current time step or one step either side (clock drift),
but only if that step is *strictly greater* than the last step successfully used by
the same user. This makes every code single-use, including across login and step-up.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime

import pyotp
import segno

PERIOD = 30
DIGITS = 6
DRIFT_STEPS = 1


def new_secret() -> str:
    return pyotp.random_base32(length=32)  # 160-bit secret


def provisioning_uri(secret: str, account: str, issuer: str) -> str:
    return pyotp.TOTP(secret, digits=DIGITS, interval=PERIOD).provisioning_uri(
        name=account, issuer_name=issuer
    )


def qr_svg_data_uri(uri: str) -> str:
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=2)


def code_at(secret: str, when: datetime) -> str:
    return pyotp.TOTP(secret, digits=DIGITS, interval=PERIOD).at(when)


@dataclass(frozen=True)
class TotpResult:
    ok: bool
    step: int | None = None
    replay: bool = False


def normalise(code: str) -> str:
    return "".join(ch for ch in (code or "") if not ch.isspace())


def verify(secret: str, code: str, last_step: int | None, now: datetime) -> TotpResult:
    code = normalise(code)
    if len(code) != DIGITS or not code.isdigit():
        return TotpResult(False)
    totp = pyotp.TOTP(secret, digits=DIGITS, interval=PERIOD)
    current = int(now.timestamp()) // PERIOD
    replay = False
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if hmac.compare_digest(totp.at(step * PERIOD), code):
            if last_step is not None and step <= last_step:
                replay = True
                continue
            return TotpResult(True, step)
    return TotpResult(False, replay=replay)
