"""Opaque server-side sessions. Only a SHA-256 of the cookie token is stored."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..models import User, UserSession


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(
    db: Session,
    user: User,
    *,
    absolute_hours: int,
    ip: str | None,
    user_agent: str | None,
    mfa_verified: bool,
) -> tuple[str, UserSession]:
    token = secrets.token_urlsafe(32)
    now = utcnow()
    s = UserSession(
        public_id=secrets.token_hex(8),
        token_hash=_digest(token),
        user_id=user.id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=absolute_hours),
        ip=ip,
        user_agent=(user_agent or "")[:255],
        mfa_verified=mfa_verified,
    )
    db.add(s)
    db.commit()
    return token, s


def lookup(db: Session, token: str | None, *, idle_minutes: int) -> UserSession | None:
    if not token:
        return None
    s = db.execute(
        select(UserSession).where(UserSession.token_hash == _digest(token))
    ).scalar_one_or_none()
    if s is None or s.revoked_at is not None:
        return None
    now = utcnow()
    if now >= s.expires_at or now - s.last_seen_at > timedelta(minutes=idle_minutes):
        return None
    if (now - s.last_seen_at).total_seconds() > 30:
        s.last_seen_at = now
        db.commit()
    return s


def revoke(db: Session, s: UserSession) -> None:
    s.revoked_at = utcnow()
    db.commit()


def revoke_all_for_user(db: Session, user_id: int, except_id: int | None = None) -> int:
    rows = db.execute(
        select(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    ).scalars()
    n = 0
    now = utcnow()
    for s in rows:
        if s.id != except_id:
            s.revoked_at = now
            n += 1
    db.commit()
    return n
