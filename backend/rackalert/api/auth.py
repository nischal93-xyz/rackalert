"""Signup / login / logout, TOTP enrollment, recovery codes, sessions."""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from .. import audit
from ..clock import utcnow
from ..domain import SafetyAction
from ..models import RecoveryCode, User, UserSession
from ..security import recovery, sessions, totp
from ..security.mfa import SecondFactorError, verify_second_factor
from ..security.passwords import WeakPassword, check_policy
from .deps import (
    DB,
    Ctx,
    CurrentSession,
    CurrentUser,
    api_error,
    client_ip,
    enforce_step_up,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


# ----------------------------------------------------------------- schemas
class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(min_length=1, max_length=80)
    invite_code: str | None = Field(default=None, max_length=256)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    code: str | None = Field(default=None, max_length=32)


class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: str
    totp_enabled: bool
    recovery_codes_left: int = 0
    ntfy_topic: str | None = None


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class SessionOut(BaseModel):
    id: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip: str | None
    user_agent: str | None
    current: bool


def user_out(db, user: User) -> UserOut:
    left = db.execute(
        select(func.count(RecoveryCode.id)).where(
            RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None)
        )
    ).scalar_one()
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        totp_enabled=user.totp_enabled,
        recovery_codes_left=left,
        ntfy_topic=user.ntfy_topic,
    )


def _set_session_cookies(response: Response, ctx, token: str) -> None:
    st = ctx.settings
    max_age = st.session_absolute_hours * 3600
    response.set_cookie(
        st.session_cookie,
        token,
        max_age=max_age,
        httponly=True,
        secure=st.cookie_secure,
        samesite="lax",
        path="/",
    )
    # Double-submit CSRF token: readable by JS, echoed in X-CSRF-Token.
    response.set_cookie(
        st.csrf_cookie,
        secrets.token_urlsafe(24),
        max_age=max_age,
        httponly=False,
        secure=st.cookie_secure,
        samesite="strict",
        path="/",
    )


def _clear_cookies(response: Response, ctx) -> None:
    for name in (ctx.settings.session_cookie, ctx.settings.csrf_cookie):
        response.delete_cookie(name, path="/", secure=ctx.settings.cookie_secure)


# ----------------------------------------------------------------- routes
@router.get("/options")
def options(ctx: Ctx) -> dict:
    """Public, unauthenticated: tells the login page which signup fields to show."""
    st = ctx.settings
    return {"signup": st.allow_signup, "invite_code_required": st.signup_code is not None}


@router.post("/signup", status_code=201)
def signup(body: SignupIn, request: Request, ctx: Ctx, db: DB) -> UserOut:
    if not ctx.settings.allow_signup:
        raise api_error(403, "signup_disabled", "Self-service signup is disabled")
    if not ctx.ip_limiter.hit(f"signup:{client_ip(request)}"):
        raise api_error(429, "rate_limited", "Too many attempts")
    expected = ctx.settings.signup_code
    if expected is not None and not hmac.compare_digest(
        (body.invite_code or "").strip().encode(), expected.get_secret_value().encode()
    ):
        raise api_error(403, "invalid_invite_code", "That invite code is not valid")
    email = body.email.lower()
    try:
        check_policy(body.password, email)
    except WeakPassword as e:
        raise api_error(422, "weak_password", str(e)) from None
    if db.execute(select(User.id).where(User.email == email)).first():
        raise api_error(409, "email_taken", "An account with this email already exists")
    first = db.execute(select(func.count(User.id))).scalar_one() == 0
    user = User(
        email=email,
        display_name=body.display_name.strip(),
        password_hash=ctx.passwords.hash(body.password),
        role="admin" if first else "engineer",
    )
    db.add(user)
    db.commit()
    audit.record(
        db,
        actor=email,
        action="auth.signup",
        target=f"user:{user.id}",
        ip=client_ip(request),
        details={"role": user.role},
    )
    return user_out(db, user)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, ctx: Ctx, db: DB) -> UserOut:
    ip = client_ip(request)
    email = body.email.lower()
    key = f"login:{ip}:{email}"
    if not ctx.login_limiter.hit(key) or not ctx.ip_limiter.hit(f"login-ip:{ip}"):
        audit.record(db, actor=email, action="auth.login", outcome="rate_limited", ip=ip)
        raise api_error(
            429,
            "rate_limited",
            "Too many login attempts",
            retry_after=ctx.login_limiter.retry_after(key),
        )
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if not ctx.passwords.verify(user.password_hash if user else None, body.password):
        audit.record(
            db,
            actor=email,
            action="auth.login",
            outcome="failure",
            ip=ip,
            details={"reason": "bad_credentials"},
        )
        raise api_error(401, "bad_credentials", "Invalid email or password")
    assert user is not None
    mfa = False
    if user.totp_enabled:
        if not body.code:
            raise api_error(401, "mfa_required", "Enter your authenticator code")
        try:
            method = verify_second_factor(
                db,
                user,
                body.code,
                box=ctx.box,
                now=utcnow(),
                max_failures=ctx.settings.totp_max_failures,
                lockout_seconds=ctx.settings.totp_lockout_seconds,
            )
        except SecondFactorError as e:
            audit.record(
                db,
                actor=email,
                action="auth.login",
                outcome="failure",
                ip=ip,
                details={"reason": e.code},
            )
            raise api_error(401, e.code, e.message) from None
        mfa = True
    else:
        method = "password"
    if ctx.passwords.needs_rehash(user.password_hash):
        user.password_hash = ctx.passwords.hash(body.password)
        db.commit()
    ctx.login_limiter.reset(key)
    token, s = sessions.create(
        db,
        user,
        absolute_hours=ctx.settings.session_absolute_hours,
        ip=ip,
        user_agent=request.headers.get("user-agent"),
        mfa_verified=mfa,
    )
    _set_session_cookies(response, ctx, token)
    audit.record(
        db,
        actor=email,
        action="auth.login",
        target=f"session:{s.public_id}",
        ip=ip,
        step_up=mfa,
        details={"method": method},
    )
    return user_out(db, user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, s: CurrentSession, ctx: Ctx, db: DB) -> None:
    sessions.revoke(db, s)
    _clear_cookies(response, ctx)
    audit.record(
        db,
        actor=s.user.email,
        action="auth.logout",
        target=f"session:{s.public_id}",
        ip=client_ip(request),
    )


@router.get("/me")
def me(user: CurrentUser, db: DB) -> UserOut:
    return user_out(db, user)


class ProfileIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    ntfy_topic: str | None = Field(default=None, max_length=128, pattern=r"^[A-Za-z0-9_-]*$")


@router.patch("/me")
def update_me(body: ProfileIn, request: Request, user: CurrentUser, db: DB) -> UserOut:
    changes = body.model_dump(exclude_unset=True)
    if "display_name" in changes and changes["display_name"]:
        user.display_name = changes["display_name"].strip()
    if "ntfy_topic" in changes:
        user.ntfy_topic = changes["ntfy_topic"] or None
    db.commit()
    audit.record(
        db,
        actor=user.email,
        action="user.profile_update",
        target=f"user:{user.id}",
        ip=client_ip(request),
        details={"fields": sorted(changes)},
    )
    return user_out(db, user)


# ------------------------------------------------------------------ 2FA
@router.post("/2fa/setup")
def totp_setup(request: Request, user: CurrentUser, ctx: Ctx, db: DB) -> dict:
    if user.totp_enabled:
        raise api_error(409, "2fa_already_enabled", "Two-factor authentication is already on")
    secret = totp.new_secret()
    user.totp_pending_enc = ctx.box.seal(secret)
    db.commit()
    uri = totp.provisioning_uri(secret, user.email, ctx.settings.totp_issuer)
    audit.record(db, actor=user.email, action="auth.2fa_setup_started", ip=client_ip(request))
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": totp.qr_svg_data_uri(uri)}


def _issue_recovery_codes(db, user: User) -> list[str]:
    for rc in list(user.recovery_codes):
        db.delete(rc)
    codes = recovery.generate()
    for c in codes:
        db.add(RecoveryCode(user_id=user.id, code_hash=recovery.digest(c)))
    return codes


@router.post("/2fa/enable")
def totp_enable(body: CodeIn, request: Request, s: CurrentSession, ctx: Ctx, db: DB) -> dict:
    user = s.user
    if user.totp_enabled:
        raise api_error(409, "2fa_already_enabled", "Two-factor authentication is already on")
    if not user.totp_pending_enc:
        raise api_error(400, "2fa_setup_missing", "Start 2FA setup first")
    secret = ctx.box.open(user.totp_pending_enc)
    res = totp.verify(secret, body.code, None, utcnow())
    if not res.ok:
        audit.record(
            db,
            actor=user.email,
            action="auth.2fa_enable",
            outcome="failure",
            ip=client_ip(request),
        )
        raise api_error(400, "invalid_code", "Code did not match; check your device clock")
    user.totp_secret_enc = user.totp_pending_enc
    user.totp_pending_enc = None
    user.totp_enabled = True
    user.totp_last_step = res.step
    s.mfa_verified = True
    codes = _issue_recovery_codes(db, user)
    db.commit()
    # Other sessions were established with password only: revoke them.
    sessions.revoke_all_for_user(db, user.id, except_id=s.id)
    audit.record(
        db,
        actor=user.email,
        action="auth.2fa_enabled",
        target=f"user:{user.id}",
        ip=client_ip(request),
        step_up=True,
    )
    return {"recovery_codes": codes}


class StepUpCodeIn(BaseModel):
    code: str | None = Field(default=None, max_length=32)


@router.post("/2fa/recovery-codes")
def regenerate_recovery_codes(
    body: StepUpCodeIn, request: Request, user: CurrentUser, ctx: Ctx, db: DB
) -> dict:
    enforce_step_up(
        ctx,
        db,
        user,
        request,
        body.code,
        action=SafetyAction.SECURITY_CHANGE,
        target=f"user:{user.id}",
    )
    codes = _issue_recovery_codes(db, user)
    db.commit()
    audit.record(
        db,
        actor=user.email,
        action="auth.recovery_codes_regenerated",
        target=f"user:{user.id}",
        ip=client_ip(request),
        step_up=True,
    )
    return {"recovery_codes": codes}


@router.post("/2fa/disable")
def totp_disable(
    body: StepUpCodeIn, request: Request, user: CurrentUser, ctx: Ctx, db: DB
) -> UserOut:
    enforce_step_up(
        ctx,
        db,
        user,
        request,
        body.code,
        action=SafetyAction.SECURITY_CHANGE,
        target=f"user:{user.id}",
    )
    user.totp_enabled = False
    user.totp_secret_enc = None
    user.totp_last_step = None
    for rc in list(user.recovery_codes):
        db.delete(rc)
    db.commit()
    audit.record(
        db,
        actor=user.email,
        action="auth.2fa_disabled",
        target=f"user:{user.id}",
        ip=client_ip(request),
        step_up=True,
    )
    return user_out(db, user)


# --------------------------------------------------------------- sessions
@router.get("/sessions")
def list_sessions(s: CurrentSession, db: DB) -> list[SessionOut]:
    now = utcnow()
    rows = db.execute(
        select(UserSession)
        .where(
            UserSession.user_id == s.user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
        .order_by(UserSession.last_seen_at.desc())
    ).scalars()
    return [
        SessionOut(
            id=r.public_id,
            created_at=r.created_at,
            last_seen_at=r.last_seen_at,
            expires_at=r.expires_at,
            ip=r.ip,
            user_agent=r.user_agent,
            current=r.id == s.id,
        )
        for r in rows
    ]


@router.delete("/sessions/{public_id}", status_code=204)
def revoke_session(public_id: str, request: Request, s: CurrentSession, db: DB) -> None:
    target = db.execute(
        select(UserSession).where(
            UserSession.public_id == public_id, UserSession.user_id == s.user_id
        )
    ).scalar_one_or_none()
    if target is None:
        raise api_error(404, "not_found", "Session not found")
    sessions.revoke(db, target)
    audit.record(
        db,
        actor=s.user.email,
        action="auth.session_revoked",
        target=f"session:{public_id}",
        ip=client_ip(request),
    )
