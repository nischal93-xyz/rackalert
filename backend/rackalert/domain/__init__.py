"""Pure alarm domain (no I/O)."""

from .alarm import Alarm, AlarmDefinition, AlarmEvent, ShelveInfo
from .engine import AlarmEngine
from .errors import (
    AlarmError,
    InvalidTransition,
    ShelveDurationInvalid,
    ShelveReasonRequired,
    UnknownAlarm,
)
from .policy import SafetyAction, StepUpPolicy
from .types import AlarmState, Condition, EventKind, Priority

__all__ = [
    "Alarm",
    "AlarmDefinition",
    "AlarmEngine",
    "AlarmError",
    "AlarmEvent",
    "AlarmState",
    "Condition",
    "EventKind",
    "InvalidTransition",
    "Priority",
    "SafetyAction",
    "ShelveDurationInvalid",
    "ShelveInfo",
    "ShelveReasonRequired",
    "StepUpPolicy",
    "UnknownAlarm",
]
