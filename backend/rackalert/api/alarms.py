"""Alarm queue, detail, and operator actions (with step-up for P1)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import audit
from ..catalog import POINTS
from ..clock import utcnow
from ..domain import Alarm, AlarmError, AlarmEvent, SafetyAction, UnknownAlarm
from ..models import AlarmEventRecord, User
from ..runtime import AlarmRuntime, alarm_snapshot
from .deps import DB, Ctx, CurrentUser, api_error, client_ip, enforce_step_up, require_role

router = APIRouter(prefix="/api", tags=["alarms"])


def get_runtime(ctx: Ctx) -> AlarmRuntime:
    return ctx.extras["runtime"]


Runtime = Annotated[AlarmRuntime, Depends(get_runtime)]
Engineer = Annotated[User, Depends(require_role("engineer"))]


@router.get("/alarms")
def list_alarms(
    rt: Runtime,
    _: CurrentUser,
    priority: Annotated[list[int] | None, Query()] = None,
    state: Annotated[list[str] | None, Query()] = None,
    area: Annotated[list[str] | None, Query()] = None,
    unacked_only: bool = False,
    include_normal: bool = False,
) -> list[dict]:
    with rt.lock:
        alarms = list(rt.engine) if include_normal else rt.engine.standing()
        out = [alarm_snapshot(a) for a in alarms]
    if priority:
        out = [a for a in out if a["priority"] in priority]
    if state:
        out = [a for a in out if a["state"] in state]
    if area:
        out = [a for a in out if a["area"] in area]
    if unacked_only:
        out = [a for a in out if a["state"] in ("active_unacked", "cleared_unacked")]
    return out


@router.get("/alarms/{tag}")
def alarm_detail(tag: str, rt: Runtime, _: CurrentUser, db: DB) -> dict:
    try:
        with rt.lock:
            snap = alarm_snapshot(rt.engine.get(tag))
    except UnknownAlarm:
        raise api_error(404, "not_found", f"Unknown alarm {tag}") from None
    rows = db.execute(
        select(AlarmEventRecord)
        .where(AlarmEventRecord.tag == tag)
        .order_by(AlarmEventRecord.id.desc())
        .limit(50)
    ).scalars()
    snap["history"] = [
        {
            "kind": r.kind,
            "at": r.at.isoformat(),
            "from_state": r.from_state,
            "to_state": r.to_state,
            "actor": r.actor,
            "note": r.note,
            "value": r.value,
        }
        for r in rows
    ]
    snap["trend"] = [[t, v] for t, v in rt.trend(snap["point"])]
    return snap


class AckIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)
    code: str | None = Field(default=None, max_length=32)


class ShelveIn(BaseModel):
    reason: str = Field(max_length=500)
    duration_s: float = Field(gt=0)
    code: str | None = Field(default=None, max_length=32)


class SilenceIn(BaseModel):
    duration_s: float = Field(gt=0)
    code: str | None = Field(default=None, max_length=32)


class CodeOnlyIn(BaseModel):
    code: str | None = Field(default=None, max_length=32)


def _perform(
    *,
    rt: AlarmRuntime,
    ctx,
    db,
    user: User,
    request: Request,
    tag: str,
    action: SafetyAction,
    code: str | None,
    op: Callable[[Alarm], list[AlarmEvent]],
    details: dict,
) -> dict:
    # 1. Dry-run on a copy so invalid requests never consume a 2FA code.
    try:
        with rt.lock:
            alarm = rt.engine.get(tag)
            priority = alarm.priority
            op(copy.deepcopy(alarm))
    except UnknownAlarm:
        raise api_error(404, "not_found", f"Unknown alarm {tag}") from None
    except AlarmError as e:
        raise api_error(409, "invalid_transition", str(e)) from None
    # 2. Step-up (P1 by policy).
    stepped = enforce_step_up(
        ctx, db, user, request, code, action=action, target=f"alarm:{tag}", priority=priority
    )
    # 3. Real action.
    try:
        events = rt.act(tag, op)
    except AlarmError as e:  # raced with another operator
        raise api_error(409, "invalid_transition", str(e)) from None
    ev = events[0]
    audit.record(
        db,
        actor=user.email,
        action=f"alarm.{action}",
        target=f"alarm:{tag}",
        step_up=stepped,
        ip=client_ip(request),
        details={
            **details,
            "priority": int(priority),
            "from_state": str(ev.from_state),
            "to_state": str(ev.to_state),
        },
    )
    with rt.lock:
        return alarm_snapshot(rt.engine.get(tag))


@router.post("/alarms/{tag}/ack")
def acknowledge(
    tag: str, body: AckIn, request: Request, rt: Runtime, user: Engineer, ctx: Ctx, db: DB
) -> dict:
    return _perform(
        rt=rt,
        ctx=ctx,
        db=db,
        user=user,
        request=request,
        tag=tag,
        action=SafetyAction.ACKNOWLEDGE,
        code=body.code,
        op=lambda a: a.acknowledge(user.email, utcnow(), body.comment),
        details={"comment": body.comment},
    )


@router.post("/alarms/{tag}/shelve")
def shelve(
    tag: str, body: ShelveIn, request: Request, rt: Runtime, user: Engineer, ctx: Ctx, db: DB
) -> dict:
    return _perform(
        rt=rt,
        ctx=ctx,
        db=db,
        user=user,
        request=request,
        tag=tag,
        action=SafetyAction.SHELVE,
        code=body.code,
        op=lambda a: a.shelve_for(user.email, body.reason, body.duration_s, utcnow()),
        details={"reason": body.reason.strip(), "duration_s": body.duration_s},
    )


@router.post("/alarms/{tag}/unshelve")
def unshelve(
    tag: str, body: CodeOnlyIn, request: Request, rt: Runtime, user: Engineer, ctx: Ctx, db: DB
) -> dict:
    return _perform(
        rt=rt,
        ctx=ctx,
        db=db,
        user=user,
        request=request,
        tag=tag,
        action=SafetyAction.UNSHELVE,
        code=body.code,
        op=lambda a: a.unshelve(user.email, utcnow()),
        details={},
    )


@router.post("/alarms/{tag}/silence")
def silence(
    tag: str, body: SilenceIn, request: Request, rt: Runtime, user: Engineer, ctx: Ctx, db: DB
) -> dict:
    return _perform(
        rt=rt,
        ctx=ctx,
        db=db,
        user=user,
        request=request,
        tag=tag,
        action=SafetyAction.SILENCE,
        code=body.code,
        op=lambda a: a.silence(user.email, body.duration_s, utcnow()),
        details={"duration_s": body.duration_s},
    )


@router.get("/points")
def points(rt: Runtime, _: CurrentUser) -> list[dict]:
    with rt.lock:
        latest = dict(rt.latest)
    return [
        {
            "id": p.id,
            "asset": p.asset,
            "asset_type": p.asset_type,
            "area": p.area,
            "signal": p.signal,
            "units": p.units,
            "location": p.location,
            "discrete": p.discrete,
            "lo": p.lo,
            "hi": p.hi,
            "value": (latest.get(p.id) or {}).get("value"),
            "quality": (latest.get(p.id) or {}).get("quality", "unknown"),
            "ts": (latest.get(p.id) or {}).get("ts"),
        }
        for p in POINTS
    ]


@router.get("/metrics")
def metrics(rt: Runtime, _: CurrentUser) -> dict:
    return {
        "ingest_latency": rt.ingest_latency.summary(),
        "samples_ingested": rt.samples_ingested,
        "mqtt_connected": rt.mqtt_connected,
        "embedded_simulator": rt.simulator is not None,
        "sse_subscribers": rt.hub.subscriber_count,
    }
