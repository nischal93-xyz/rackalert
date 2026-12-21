"""Read-only access to the audit trail."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from ..audit import verify_chain
from ..models import AuditLog
from .deps import DB, require_role

router = APIRouter(prefix="/api/audit", tags=["audit"])


class AuditOut(BaseModel):
    id: int
    at: datetime
    actor: str
    action: str
    target: str | None
    outcome: str
    step_up: bool
    ip: str | None
    details: dict
    entry_hash: str


@router.get("", dependencies=[Depends(require_role("engineer"))])
def list_audit(
    db: DB,
    limit: int = Query(100, ge=1, le=500),
    before_id: int | None = None,
    action: str | None = None,
    actor: str | None = None,
    target: str | None = None,
) -> list[AuditOut]:
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if before_id:
        q = q.where(AuditLog.id < before_id)
    if action:
        q = q.where(AuditLog.action.startswith(action))
    if actor:
        q = q.where(AuditLog.actor == actor.lower())
    if target:
        q = q.where(AuditLog.target == target)
    return [AuditOut.model_validate(r, from_attributes=True) for r in db.execute(q).scalars()]


@router.get("/verify", dependencies=[Depends(require_role("engineer"))])
def verify(db: DB) -> dict:
    r = verify_chain(db)
    return {"ok": r.ok, "entries": r.entries, "first_bad_id": r.first_bad_id, "reason": r.reason}
