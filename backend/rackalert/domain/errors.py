"""Domain errors raised by the alarm state machine."""

from __future__ import annotations

from .types import AlarmState


class AlarmError(Exception):
    """Base class for alarm domain errors."""


class InvalidTransition(AlarmError):
    def __init__(self, tag: str, state: AlarmState, action: str) -> None:
        super().__init__(f"cannot {action} alarm {tag} in state {state.label}")
        self.tag = tag
        self.state = state
        self.action = action


class ShelveReasonRequired(AlarmError):
    def __init__(self, tag: str) -> None:
        super().__init__(f"shelving {tag} requires a reason")
        self.tag = tag


class ShelveDurationInvalid(AlarmError):
    def __init__(self, tag: str, duration_s: float, max_s: float) -> None:
        super().__init__(f"duration {duration_s:g}s for {tag} must be in (0, {max_s:g}]")
        self.tag = tag


class UnknownAlarm(AlarmError):
    def __init__(self, tag: str) -> None:
        super().__init__(f"unknown alarm {tag}")
        self.tag = tag
