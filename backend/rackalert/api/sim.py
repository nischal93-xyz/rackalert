"""Fault-injection endpoints exposed through the API (for the HMI demo controls).

In embedded mode they drive the in-process simulator; otherwise they proxy to the
standalone simulator service with its shared token.
"""

from __future__ import annotations

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import audit
from ..models import User
from ..simulator.model import FacilityModel, UnknownFault
from .alarms import Runtime
from .deps import DB, Ctx, CurrentUser, api_error, client_ip, require_role

router = APIRouter(prefix="/api/sim", tags=["simulator"])
Engineer = Annotated[User, Depends(require_role("engineer"))]


class InjectIn(BaseModel):
    type: str = Field(max_length=40)
    target: str = Field(max_length=64)
    note: str | None = Field(default=None, max_length=200)


def _remote(ctx) -> httpx.Client:
    st = ctx.settings
    headers = {}
    if st.simulator_token:
        headers["X-Simulator-Token"] = st.simulator_token.get_secret_value()
    return httpx.Client(base_url=st.simulator_url, headers=headers, timeout=5)


def _call(ctx, method: str, path: str, json: dict | None = None):
    try:
        with _remote(ctx) as c:
            r = c.request(method, path, json=json)
    except httpx.HTTPError as e:
        raise api_error(502, "simulator_unreachable", str(e)) from None
    if r.status_code >= 400:
        raise api_error(r.status_code, "simulator_error", r.text)
    return r.json()


@router.get("/catalog")
def catalog(_: CurrentUser) -> list[dict]:
    return FacilityModel.fault_catalog()


@router.get("/faults")
def faults(rt: Runtime, ctx: Ctx, _: CurrentUser) -> list[dict]:
    if rt.simulator is not None:
        return [vars(f) for f in rt.simulator.model.faults.values()]
    return _call(ctx, "GET", "/faults")


@router.post("/faults", status_code=201)
def inject(body: InjectIn, request: Request, rt: Runtime, ctx: Ctx, user: Engineer, db: DB) -> dict:
    if rt.simulator is not None:
        try:
            out = vars(rt.simulator.inject(body.type, body.target, body.note))
        except UnknownFault as e:
            raise api_error(422, "unknown_fault", str(e)) from None
    else:
        out = _call(ctx, "POST", "/faults", body.model_dump())
    audit.record(
        db,
        actor=user.email,
        action="sim.fault_injected",
        target=body.target,
        ip=client_ip(request),
        details={"type": body.type, "fault_id": out["id"]},
    )
    return out


@router.delete("/faults/{fault_id}")
def clear(fault_id: str, request: Request, rt: Runtime, ctx: Ctx, user: Engineer, db: DB) -> dict:
    if rt.simulator is not None:
        try:
            out = vars(rt.simulator.clear(fault_id))
        except UnknownFault as e:
            raise api_error(404, "not_found", str(e)) from None
    else:
        out = _call(ctx, "DELETE", f"/faults/{fault_id}")
    audit.record(
        db,
        actor=user.email,
        action="sim.fault_cleared",
        target=out.get("target"),
        ip=client_ip(request),
        details={"fault_id": fault_id},
    )
    return out


@router.delete("/faults")
def clear_all(request: Request, rt: Runtime, ctx: Ctx, user: Engineer, db: DB) -> dict:
    if rt.simulator is not None:
        out = {"cleared": rt.simulator.clear_all()}
    else:
        out = _call(ctx, "DELETE", "/faults")
    audit.record(
        db, actor=user.email, action="sim.faults_cleared_all", ip=client_ip(request), details=out
    )
    return out
