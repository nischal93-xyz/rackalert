"""Single source of wall-clock time so tests can freeze or advance it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

_offset = timedelta(0)
_frozen: datetime | None = None


def utcnow() -> datetime:
    if _frozen is not None:
        return _frozen
    return datetime.now(UTC) + _offset


def freeze(at: datetime | None) -> None:
    """Freeze time at ``at`` (None to unfreeze). Test helper."""
    global _frozen
    _frozen = at


def advance(seconds: float) -> None:
    """Move the (frozen or offset) clock forward. Test helper."""
    global _frozen, _offset
    if _frozen is not None:
        _frozen = _frozen + timedelta(seconds=seconds)
    else:
        _offset += timedelta(seconds=seconds)


def reset() -> None:
    global _frozen, _offset
    _frozen = None
    _offset = timedelta(0)
