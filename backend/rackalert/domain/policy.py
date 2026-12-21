"""Which operator actions need step-up (fresh second factor) verification."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from .types import Priority


class SafetyAction(StrEnum):
    ACKNOWLEDGE = "acknowledge"
    SHELVE = "shelve"
    UNSHELVE = "unshelve"
    SILENCE = "silence"
    ROSTER_EDIT = "roster_edit"


ALARM_ACTIONS = {
    SafetyAction.ACKNOWLEDGE,
    SafetyAction.SHELVE,
    SafetyAction.UNSHELVE,
    SafetyAction.SILENCE,
}


class StepUpPolicy:
    """Step-up is required for alarm actions on the configured priorities
    (default: P1 Critical only) and always for roster / escalation edits."""

    def __init__(self, priorities: Iterable[Priority] = (Priority.P1,)) -> None:
        self.priorities = frozenset(priorities)

    def requires_step_up(self, action: SafetyAction, priority: Priority | None = None) -> bool:
        if action is SafetyAction.ROSTER_EDIT:
            return True
        if action in ALARM_ACTIONS:
            if priority is None:
                raise ValueError("priority required for alarm actions")
            return priority in self.priorities
        return False  # pragma: no cover - exhaustive enum
