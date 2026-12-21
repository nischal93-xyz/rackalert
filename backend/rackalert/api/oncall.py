"""On-call roster, escalation policies, push subscriptions, test alerts."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from .. import audit
from ..domain import SafetyAction
from ..models import (
    EscalationPolicy,
    EscalationStepRow,
    NotificationLog,
    PushSubscription,
    User,
)
from ..notify.webpush import endpoint_allowed
from ..oncall import OnCallService
from .deps import DB, Ctx, CurrentUser, api_error, client_ip, enforce_step_up, require_role

router = APIRouter(prefix="/api", tags=["oncall"])

Admin = Annotated[User, Depends(require_role("admin"))]
Engineer = Annotated[User, Depends(require_role("engineer"))]


def get_oncall(ctx: Ctx) -> OnCallService:
    return ctx.extras["oncall"]


OnCall = Annotated[OnCallService, Depends(get_oncall)]


# ------------------------------------------------------------------ users
@router.get("/users")
def list_users(_: Engineer, db: DB) -> list[dict]:
    users = db.execute(select(User).order_by(User.display_name)).scalars()
    return [
        {
            "id": u.id,
            "email": u.email,
            "display_name": u.display_name,
            "role": u.role,
            "totp_enabled": u.totp_enabled,
        }
        for u in users
    ]


class RoleIn(BaseModel):
    role: str = Field(pattern="^(admin|engineer|viewer)$")
    code: str | None = Field(default=None, max_length=32)


@router.patch("/users/{user_id}/role")
def set_role(user_id: int, body: RoleIn, request: Request, admin: Admin, ctx: Ctx, db: DB) -> dict:
    target = db.get(User, user_id)
    if target is None:
        raise api_error(404, "not_found", "User not found")
    if target.id == admin.id and body.role != "admin":
        raise api_error(409, "self_demotion", "You cannot remove your own admin role")
    enforce_step_up(
        ctx,
        db,
        admin,
        request,
        body.code,
        action=SafetyAction.ROSTER_EDIT,
        target=f"user:{user_id}",
    )
    old = target.role
    target.role = body.role
    db.commit()
    audit.record(
        db,
        actor=admin.email,
        action="user.role_changed",
        target=f"user:{user_id}",
        step_up=True,
        ip=client_ip(request),
        details={"from": old, "to": body.role},
    )
    return {"id": target.id, "role": target.role}


# ----------------------------------------------------------------- roster
class StepIn(BaseModel):
    user_id: int
    delay_s: int = Field(ge=0, le=3600)
    label: str = Field(default="", max_length=40)


class PolicyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    priorities: list[int] = Field(min_length=1, max_length=4)
    steps: list[StepIn] = Field(max_length=10)
    code: str | None = Field(default=None, max_length=32)

    @field_validator("priorities")
    @classmethod
    def _prio(cls, v: list[int]) -> list[int]:
        if any(p not in (1, 2, 3, 4) for p in v):
            raise ValueError("priorities must be 1-4")
        return sorted(set(v))


def policy_out(p: EscalationPolicy) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "priorities": p.priorities,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        "updated_by": p.updated_by,
        "steps": [
            {
                "position": s.position,
                "user_id": s.user_id,
                "delay_s": s.delay_s,
                "label": s.label,
                "display_name": s.user.display_name if s.user else None,
            }
            for s in p.steps
        ],
    }


@router.get("/roster")
def get_roster(_: CurrentUser, db: DB) -> list[dict]:
    rows = db.execute(select(EscalationPolicy).order_by(EscalationPolicy.id)).scalars()
    return [policy_out(p) for p in rows]


@router.put("/roster/{policy_id}")
def update_roster(
    policy_id: int, body: PolicyIn, request: Request, admin: Admin, ctx: Ctx, db: DB, oncall: OnCall
) -> dict:
    policy = db.get(EscalationPolicy, policy_id)
    if policy is None:
        raise api_error(404, "not_found", "Policy not found")
    for s in body.steps:
        u = db.get(User, s.user_id)
        if u is None or u.role == "viewer":
            raise api_error(422, "invalid_step_user", f"user {s.user_id} cannot be on call")
    enforce_step_up(
        ctx,
        db,
        admin,
        request,
        body.code,
        action=SafetyAction.ROSTER_EDIT,
        target=f"policy:{policy_id}",
    )
    before = policy_out(policy)
    policy.name = body.name.strip()
    policy.priorities = body.priorities
    policy.steps.clear()
    db.flush()
    for i, s in enumerate(body.steps):
        policy.steps.append(
            EscalationStepRow(
                position=i,
                user_id=s.user_id,
                delay_s=0 if i == 0 else s.delay_s,
                label=s.label.strip() or ("Primary" if i == 0 else f"Step {i + 1}"),
            )
        )
    from ..clock import utcnow

    policy.updated_at = utcnow()
    policy.updated_by = admin.email
    db.commit()
    db.refresh(policy)
    after = policy_out(policy)
    oncall.reload()
    audit.record(
        db,
        actor=admin.email,
        action="roster.updated",
        target=f"policy:{policy_id}",
        step_up=True,
        ip=client_ip(request),
        details={
            "before": {k: before[k] for k in ("name", "priorities")}
            | {"steps": [(s["user_id"], s["delay_s"]) for s in before["steps"]]},
            "after": {k: after[k] for k in ("name", "priorities")}
            | {"steps": [(s["user_id"], s["delay_s"]) for s in after["steps"]]},
        },
    )
    return after


@router.get("/escalations")
def escalations(_: CurrentUser, oncall: OnCall) -> list[dict]:
    return oncall.incidents()


# ------------------------------------------------------------------- push
@router.get("/push/config")
def push_config(ctx: Ctx, _: CurrentUser) -> dict:
    st = ctx.settings
    return {
        "vapid_public_key": st.vapid_public_key,
        "webpush_enabled": bool(st.vapid_private_key and st.vapid_public_key),
        "ntfy_enabled": bool(st.ntfy_base_url),
        "ntfy_base_url": st.ntfy_base_url,
        "webhook_enabled": bool(st.webhook_url and st.webhook_secret),
    }


class SubKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=64)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: SubKeys


class EndpointIn(BaseModel):
    endpoint: str = Field(max_length=2048)


@router.post("/push/subscriptions", status_code=201)
def subscribe(body: SubscriptionIn, request: Request, user: CurrentUser, ctx: Ctx, db: DB) -> dict:
    if not endpoint_allowed(body.endpoint, ctx.extras.get("extra_push_hosts", ())):
        raise api_error(422, "endpoint_not_allowed", "Push endpoint is not a known push service")
    sub = db.execute(
        select(PushSubscription).where(PushSubscription.endpoint == body.endpoint)
    ).scalar_one_or_none()
    if sub is None:
        sub = PushSubscription(endpoint=body.endpoint, user_id=user.id)
        db.add(sub)
    sub.user_id = user.id
    sub.p256dh = body.keys.p256dh
    sub.auth = body.keys.auth
    sub.user_agent = (request.headers.get("user-agent") or "")[:255]
    sub.failures = 0
    db.commit()
    audit.record(
        db,
        actor=user.email,
        action="push.subscribed",
        target=f"push:{sub.id}",
        ip=client_ip(request),
    )
    return {"id": sub.id}


@router.get("/push/subscriptions")
def my_subscriptions(user: CurrentUser, db: DB) -> list[dict]:
    rows = db.execute(select(PushSubscription).where(PushSubscription.user_id == user.id)).scalars()
    return [
        {
            "id": s.id,
            "endpoint_host": s.endpoint.split("/")[2],
            "user_agent": s.user_agent,
            "created_at": s.created_at.isoformat(),
            "last_success_at": s.last_success_at.isoformat() if s.last_success_at else None,
        }
        for s in rows
    ]


@router.delete("/push/subscriptions", status_code=204)
def unsubscribe(body: EndpointIn, request: Request, user: CurrentUser, db: DB) -> None:
    sub = db.execute(
        select(PushSubscription).where(
            PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id
        )
    ).scalar_one_or_none()
    if sub is not None:
        db.delete(sub)
        db.commit()
        audit.record(db, actor=user.email, action="push.unsubscribed", ip=client_ip(request))


@router.post("/push/test")
def push_test(request: Request, user: CurrentUser, oncall: OnCall, db: DB) -> dict:
    results = oncall.send_test(user.id)
    audit.record(
        db,
        actor=user.email,
        action="push.test_sent",
        ip=client_ip(request),
        details={"results": [f"{r.channel}:{r.status}" for r in results]},
    )
    return {
        "results": [{"channel": r.channel, "status": r.status, "detail": r.detail} for r in results]
    }


class NotificationOut(BaseModel):
    id: int
    at: datetime
    channel: str
    tag: str | None
    step_index: int | None
    status: str
    detail: str | None


@router.get("/notifications")
def my_notifications(user: CurrentUser, db: DB) -> list[NotificationOut]:
    rows = db.execute(
        select(NotificationLog)
        .where(NotificationLog.user_id == user.id)
        .order_by(NotificationLog.id.desc())
        .limit(50)
    ).scalars()
    return [NotificationOut.model_validate(r, from_attributes=True) for r in rows]
