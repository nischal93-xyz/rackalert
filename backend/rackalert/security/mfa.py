"""Second-factor verification shared by login and step-up confirmation."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import RecoveryCode, User
from . import recovery, totp
from .crypto import SecretBox


class SecondFactorError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def verify_second_factor(
    db: Session,
    user: User,
    code: str,
    *,
    box: SecretBox,
    now: datetime,
    max_failures: int,
    lockout_seconds: int,
) -> str:
    """Verify a TOTP or recovery code. Returns the method used. Commits."""
    if not user.totp_enabled or not user.totp_secret_enc:
        raise SecondFactorError("2fa_not_enabled", "Two-factor authentication is not enabled")
    if user.totp_locked_until and now < user.totp_locked_until:
        raise SecondFactorError("2fa_locked", "Too many failed codes; try again later")

    method: str | None = None
    replay = False
    if recovery.looks_like_recovery_code(code):
        rc = db.execute(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == recovery.digest(code),
            )
        ).scalar_one_or_none()
        if rc is not None and rc.used_at is None:
            rc.used_at = now
            method = "recovery_code"
        elif rc is not None:
            replay = True
    else:
        res = totp.verify(box.open(user.totp_secret_enc), code, user.totp_last_step, now)
        if res.ok:
            user.totp_last_step = res.step
            method = "totp"
        replay = res.replay

    if method is None:
        user.totp_failures = (user.totp_failures or 0) + 1
        if user.totp_failures >= max_failures:
            user.totp_locked_until = now + timedelta(seconds=lockout_seconds)
            user.totp_failures = 0
        db.commit()
        if replay:
            raise SecondFactorError("code_replayed", "This code was already used")
        raise SecondFactorError("invalid_code", "Invalid verification code")

    user.totp_failures = 0
    user.totp_locked_until = None
    db.commit()
    return method
