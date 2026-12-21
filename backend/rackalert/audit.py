"""Append-only, tamper-evident audit trail.

Each row stores ``prev_hash`` and ``entry_hash = sha256(prev_hash || canonical(row))``.
Changing or removing any historic row breaks the chain, which ``verify_chain``
detects. On top of that, UPDATE / DELETE / TRUNCATE are refused by database
triggers (SQLite and PostgreSQL) and by ORM ``before_update``/``before_delete`` hooks.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .clock import utcnow
from .models import AuditLog

GENESIS = "0" * 64
_lock = threading.Lock()


class AuditImmutableError(RuntimeError):
    pass


def _canonical(row: AuditLog) -> str:
    payload = {
        "at": row.at.isoformat(),
        "actor": row.actor,
        "action": row.action,
        "target": row.target,
        "outcome": row.outcome,
        "step_up": bool(row.step_up),
        "ip": row.ip,
        "details": row.details or {},
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(prev_hash: str, row: AuditLog) -> str:
    return hashlib.sha256((prev_hash + _canonical(row)).encode()).hexdigest()


def record(
    db: Session,
    *,
    actor: str,
    action: str,
    target: str | None = None,
    outcome: str = "success",
    step_up: bool = False,
    ip: str | None = None,
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> AuditLog:
    """Append an audit entry. Serialised so the hash chain stays linear."""
    with _lock:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(18218)"))
        last = db.execute(
            select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)
        ).scalar_one_or_none()
        row = AuditLog(
            at=utcnow(),
            actor=actor,
            action=action,
            target=target,
            outcome=outcome,
            step_up=step_up,
            ip=ip,
            details=details or {},
            prev_hash=last or GENESIS,
        )
        row.entry_hash = compute_hash(row.prev_hash, row)
        db.add(row)
        if commit:
            db.commit()
        else:
            db.flush()
        return row


@dataclass
class ChainReport:
    ok: bool
    entries: int
    first_bad_id: int | None = None
    reason: str | None = None


def verify_chain(db: Session) -> ChainReport:
    prev = GENESIS
    n = 0
    for row in db.execute(select(AuditLog).order_by(AuditLog.id)).scalars():
        n += 1
        if row.prev_hash != prev:
            return ChainReport(False, n, row.id, "prev_hash mismatch (row removed or reordered)")
        if compute_hash(prev, row) != row.entry_hash:
            return ChainReport(False, n, row.id, "entry_hash mismatch (row modified)")
        prev = row.entry_hash
    return ChainReport(True, n)


# ------------------------------------------------------------------ guards
@event.listens_for(AuditLog, "before_update")
def _no_update(*_: Any) -> None:
    raise AuditImmutableError("audit_log is append-only")


@event.listens_for(AuditLog, "before_delete")
def _no_delete(*_: Any) -> None:
    raise AuditImmutableError("audit_log is append-only")


_SQLITE_DDL = [
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
]

_PG_DDL = [
    """CREATE OR REPLACE FUNCTION rackalert_audit_append_only() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS audit_log_no_mutation ON audit_log",
    """CREATE TRIGGER audit_log_no_mutation BEFORE UPDATE OR DELETE ON audit_log
       FOR EACH ROW EXECUTE FUNCTION rackalert_audit_append_only()""",
    "DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log",
    """CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
       FOR EACH STATEMENT EXECUTE FUNCTION rackalert_audit_append_only()""",
]


def install_append_only_guards(engine: Engine) -> None:
    ddl = {"sqlite": _SQLITE_DDL, "postgresql": _PG_DDL}.get(engine.dialect.name, [])
    with engine.begin() as conn:
        for stmt in ddl:
            conn.execute(text(stmt))
