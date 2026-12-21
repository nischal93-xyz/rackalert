"""Core enumerations for the RackAlert alarm domain.

State names follow the ISA-18.2 alarm state transition diagram:

* ``NORMAL``           – process condition normal, nothing to acknowledge
* ``ACTIVE_UNACKED``   – condition active, operator has not acknowledged (UNACK)
* ``ACTIVE_ACKED``     – condition active, acknowledged (ACKED)
* ``CLEARED_UNACKED``  – condition returned to normal but never acknowledged (RTNUN)
* ``SHELVED``          – temporarily removed from service by an operator, with a
                         mandatory reason and an expiry time
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


class Priority(IntEnum):
    """Alarm priority tiers. Lower number means more urgent."""

    P1 = 1  # Critical
    P2 = 2  # High
    P3 = 3  # Medium
    P4 = 4  # Low

    @property
    def label(self) -> str:
        return _PRIORITY_LABELS[self]

    @classmethod
    def parse(cls, value: int | str) -> Priority:
        if isinstance(value, Priority):
            return value
        if isinstance(value, int):
            return cls(value)
        text = value.strip().upper()
        if text.startswith("P") and text[1:].isdigit():
            return cls(int(text[1:]))
        for prio, label in _PRIORITY_LABELS.items():
            if label.upper() == text:
                return prio
        raise ValueError(f"unknown priority {value!r}")


_PRIORITY_LABELS = {
    Priority.P1: "Critical",
    Priority.P2: "High",
    Priority.P3: "Medium",
    Priority.P4: "Low",
}


class AlarmState(StrEnum):
    NORMAL = "normal"
    ACTIVE_UNACKED = "active_unacked"
    ACTIVE_ACKED = "active_acked"
    CLEARED_UNACKED = "cleared_unacked"
    SHELVED = "shelved"

    @property
    def label(self) -> str:
        return {
            AlarmState.NORMAL: "Normal",
            AlarmState.ACTIVE_UNACKED: "Active Unacked",
            AlarmState.ACTIVE_ACKED: "Active Acked",
            AlarmState.CLEARED_UNACKED: "Cleared Unacked",
            AlarmState.SHELVED: "Shelved",
        }[self]

    @property
    def needs_ack(self) -> bool:
        return self in (AlarmState.ACTIVE_UNACKED, AlarmState.CLEARED_UNACKED)


class Condition(StrEnum):
    """How a telemetry value is compared with the alarm setpoint."""

    HIGH = "high"  # alarm when value >= setpoint
    LOW = "low"  # alarm when value <= setpoint
    DISCRETE = "discrete"  # alarm when value is truthy (>= 0.5)


class EventKind(StrEnum):
    ACTIVATED = "activated"
    CLEARED = "cleared"
    ACKNOWLEDGED = "acknowledged"
    SHELVED = "shelved"
    UNSHELVED = "unshelved"
    SHELVE_EXPIRED = "shelve_expired"
    SILENCED = "silenced"
    CHATTER_DETECTED = "chatter_detected"
    CHATTER_CLEARED = "chatter_cleared"
