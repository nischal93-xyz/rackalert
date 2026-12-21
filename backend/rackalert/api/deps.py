"""FastAPI dependencies shared by routers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import audit
from ..clock import utcnow
from ..context import AppContext
from ..domain import Priority, SafetyAction
from ..models import User, UserSession
from ..security import sessions
from ..security.mfa import SecondFactorError, verify_second_factor


def api_error(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def get_db(ctx: Ctx) -> Iterator[Session]:
    yield from ctx.db.session()


DB = Annotated[Session, Depends(get_db)]


def client_ip(request: Request) -> str | None:
    """Peer address, or the real client from X-Forwarded-For behind trusted proxies.

    ``trusted_proxy_hops`` counts the reverse proxies in front of the API that append
    to X-Forwarded-For (Caddy in front of Next.js = 1; Next only passes it on).
    Entries further left are client-controlled and are never trusted.
    """
    peer = request.client.host if request.client else None
    hops = request.app.state.ctx.settings.trusted_proxy_hops
    if hops <= 0:
        return peer
    chain = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    return chain[-hops] if len(chain) >= hops else peer


def get_current_session(request: Request, ctx: Ctx, db: DB) -> UserSession:
    token = request.cookies.get(ctx.settings.session_cookie)
    s = sessions.lookup(db, token, idle_minutes=ctx.settings.session_idle_minutes)
    if s is None:
        raise api_error(401, "not_authenticated", "Sign in required")
    request.state.session = s
    return s


CurrentSession = Annotated[UserSession, Depends(get_current_session)]


def get_current_user(s: CurrentSession) -> User:
    return s.user


CurrentUser = Annotated[User, Depends(get_current_user)]

ROLE_RANK = {"viewer": 0, "engineer": 1, "admin": 2}


def require_role(minimum: str):
    def dep(user: CurrentUser) -> User:
        if ROLE_RANK.get(user.role, -1) < ROLE_RANK[minimum]:
            raise api_error(403, "forbidden", f"{minimum} role required")
        return user

    return dep


def enforce_step_up(
    ctx: AppContext,
    db: Session,
    user: User,
    request: Request,
    code: str | None,
    *,
    action: SafetyAction,
    target: str,
    priority: Priority | None = None,
) -> bool:
    """Raise unless ``code`` is a fresh second factor (when policy requires one).

    Returns True if step-up was performed, so callers can flag their audit entry.
    """
    if not ctx.step_up_policy.requires_step_up(action, priority):
        return False
    if not user.totp_enabled:
        raise api_error(
            403, "2fa_enrollment_required", "Enable two-factor authentication to perform this"
        )
    if not code:
        raise api_error(
            428, "step_up_required", "Confirm with your authenticator code", action=str(action)
        )
    try:
        method = verify_second_factor(
            db,
            user,
            code,
            box=ctx.box,
            now=utcnow(),
            max_failures=ctx.settings.totp_max_failures,
            lockout_seconds=ctx.settings.totp_lockout_seconds,
        )
    except SecondFactorError as e:
        audit.record(
            db,
            actor=user.email,
            action="auth.step_up",
            target=target,
            outcome="failure",
            step_up=True,
            ip=client_ip(request),
            details={"for": str(action), "reason": e.code},
        )
        raise api_error(403, e.code, e.message) from None
    audit.record(
        db,
        actor=user.email,
        action="auth.step_up",
        target=target,
        step_up=True,
        ip=client_ip(request),
        details={"for": str(action), "method": method},
    )
    return True
