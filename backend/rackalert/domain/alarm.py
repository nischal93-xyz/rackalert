"""ISA-18.2 alarm state machine.

The module is pure: no I/O, no clocks. Every operation takes ``now`` explicitly so
behaviour is deterministic and easy to test. Operations mutate the :class:`Alarm`
instance and return the list of :class:`AlarmEvent` objects they produced; callers
(the alarm engine, the API) persist and broadcast those events.

Transition table (``cond`` = debounced process condition)::

    NORMAL          --cond active-->   ACTIVE_UNACKED
    ACTIVE_UNACKED  --ack-->           ACTIVE_ACKED
    ACTIVE_UNACKED  --cond clear-->    CLEARED_UNACKED
    ACTIVE_ACKED    --cond clear-->    NORMAL
    CLEARED_UNACKED --ack-->           NORMAL
    CLEARED_UNACKED --cond active-->   ACTIVE_UNACKED
    any but SHELVED --shelve-->        SHELVED  (reason + bounded duration required)
    SHELVED         --unshelve/expiry--> ACTIVE_UNACKED if cond active else NORMAL

Anti-nuisance features:

* **Deadband (hysteresis)** – a HIGH alarm activates at ``value >= setpoint`` but only
  clears once ``value < setpoint - deadband`` (mirrored for LOW alarms).
* **On/off delay (debounce)** – the raw condition must persist for ``on_delay_s`` /
  ``off_delay_s`` before the debounced condition changes.
* **Chatter / flapping detection** – when an alarm activates ``chatter_threshold``
  times inside ``chatter_window_s`` it is flagged as chattering; further activations
  still move the state machine but are *not annunciated* (no push / banner) until a
  full window passes with no new activation.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .errors import InvalidTransition, ShelveDurationInvalid, ShelveReasonRequired
from .types import AlarmState, Condition, EventKind, Priority

MIN_SHELVE_REASON_LEN = 3
DEFAULT_MAX_SHELVE_S = 8 * 3600


@dataclass(frozen=True, slots=True)
class AlarmDefinition:
    """Static configuration of one alarm point."""

    tag: str
    point: str
    description: str
    priority: Priority
    area: str
    asset: str
    condition: Condition
    setpoint: float = 1.0
    deadband: float = 0.0
    on_delay_s: float = 0.0
    off_delay_s: float = 0.0
    chatter_threshold: int = 5
    chatter_window_s: float = 60.0
    max_shelve_s: float = DEFAULT_MAX_SHELVE_S
    units: str = ""

    def __post_init__(self) -> None:
        if not self.tag.strip():
            raise ValueError("tag must not be empty")
        if not self.point.strip():
            raise ValueError("point must not be empty")
        if self.deadband < 0:
            raise ValueError("deadband must be >= 0")
        if self.on_delay_s < 0 or self.off_delay_s < 0:
            raise ValueError("delays must be >= 0")
        if self.chatter_threshold < 2:
            raise ValueError("chatter_threshold must be >= 2")
        if self.chatter_window_s <= 0:
            raise ValueError("chatter_window_s must be > 0")
        if self.max_shelve_s <= 0:
            raise ValueError("max_shelve_s must be > 0")
        if not isinstance(self.priority, Priority):
            object.__setattr__(self, "priority", Priority.parse(self.priority))

    def evaluate(self, value: float, currently_active: bool) -> bool:
        """Raw condition for ``value`` honouring deadband hysteresis."""
        if self.condition is Condition.DISCRETE:
            return value >= 0.5
        if self.condition is Condition.HIGH:
            if currently_active:
                return value >= self.setpoint - self.deadband
            return value >= self.setpoint
        # LOW
        if currently_active:
            return value <= self.setpoint + self.deadband
        return value <= self.setpoint


@dataclass(frozen=True, slots=True)
class AlarmEvent:
    kind: EventKind
    tag: str
    at: datetime
    from_state: AlarmState
    to_state: AlarmState
    priority: Priority
    annunciate: bool = False
    actor: str | None = None
    note: str | None = None
    value: float | None = None


@dataclass(slots=True)
class ShelveInfo:
    actor: str
    reason: str
    shelved_at: datetime
    expires_at: datetime


@dataclass(slots=True)
class Alarm:
    """Runtime state of one alarm point."""

    definition: AlarmDefinition
    state: AlarmState = AlarmState.NORMAL
    condition_active: bool = False
    last_value: float | None = None
    last_update_at: datetime | None = None
    active_since: datetime | None = None
    acked_by: str | None = None
    acked_at: datetime | None = None
    shelve: ShelveInfo | None = None
    silenced_until: datetime | None = None
    chattering: bool = False
    _pending_target: bool | None = None
    _pending_since: datetime | None = None
    _activations: deque[datetime] = field(default_factory=deque)

    # ------------------------------------------------------------------ helpers
    @property
    def tag(self) -> str:
        return self.definition.tag

    @property
    def priority(self) -> Priority:
        return self.definition.priority

    def is_silenced(self, now: datetime) -> bool:
        return self.silenced_until is not None and now < self.silenced_until

    def _event(
        self,
        kind: EventKind,
        now: datetime,
        from_state: AlarmState,
        *,
        annunciate: bool = False,
        actor: str | None = None,
        note: str | None = None,
    ) -> AlarmEvent:
        return AlarmEvent(
            kind=kind,
            tag=self.tag,
            at=now,
            from_state=from_state,
            to_state=self.state,
            priority=self.priority,
            annunciate=annunciate,
            actor=actor,
            note=note,
            value=self.last_value,
        )

    # ------------------------------------------------------- process condition
    def update(self, value: float | None, now: datetime) -> list[AlarmEvent]:
        """Feed a new process value. ``None``/NaN (bad quality) is ignored."""
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return []
        self.last_value = float(value)
        self.last_update_at = now
        raw = self.definition.evaluate(self.last_value, self.condition_active)
        if raw == self.condition_active:
            self._pending_target = None
            self._pending_since = None
            return self._decay_chatter(now)
        delay = self.definition.on_delay_s if raw else self.definition.off_delay_s
        if delay <= 0:
            self._pending_target = None
            self._pending_since = None
            return self._apply_condition(raw, now)
        if self._pending_target is not raw:
            self._pending_target = raw
            self._pending_since = now
        return self._check_pending(now)

    def _check_pending(self, now: datetime) -> list[AlarmEvent]:
        if self._pending_target is None or self._pending_since is None:
            return []
        target = self._pending_target
        delay = self.definition.on_delay_s if target else self.definition.off_delay_s
        if (now - self._pending_since).total_seconds() >= delay:
            self._pending_target = None
            self._pending_since = None
            return self._apply_condition(target, now)
        return []

    def _apply_condition(self, active: bool, now: datetime) -> list[AlarmEvent]:
        events: list[AlarmEvent] = []
        self.condition_active = active
        if active:
            events.extend(self._record_activation(now))
        if self.state is AlarmState.SHELVED:
            # Condition is tracked while shelved, but nothing is annunciated.
            return events
        prev = self.state
        if active and prev in (AlarmState.NORMAL, AlarmState.CLEARED_UNACKED):
            self.state = AlarmState.ACTIVE_UNACKED
            self.active_since = now
            self.acked_by = None
            self.acked_at = None
            annunciate = not self.chattering and not self.is_silenced(now)
            events.append(self._event(EventKind.ACTIVATED, now, prev, annunciate=annunciate))
        elif not active and prev is AlarmState.ACTIVE_UNACKED:
            self.state = AlarmState.CLEARED_UNACKED
            events.append(self._event(EventKind.CLEARED, now, prev))
        elif not active and prev is AlarmState.ACTIVE_ACKED:
            self.state = AlarmState.NORMAL
            self.active_since = None
            self.silenced_until = None
            events.append(self._event(EventKind.CLEARED, now, prev))
        return events

    def _record_activation(self, now: datetime) -> list[AlarmEvent]:
        self._activations.append(now)
        self._prune_activations(now)
        if not self.chattering and len(self._activations) >= self.definition.chatter_threshold:
            self.chattering = True
            return [
                self._event(
                    EventKind.CHATTER_DETECTED,
                    now,
                    self.state,
                    note=f"{len(self._activations)} activations in "
                    f"{self.definition.chatter_window_s:g}s",
                )
            ]
        return []

    def _prune_activations(self, now: datetime) -> None:
        horizon = now - timedelta(seconds=self.definition.chatter_window_s)
        while self._activations and self._activations[0] <= horizon:
            self._activations.popleft()

    def _decay_chatter(self, now: datetime) -> list[AlarmEvent]:
        self._prune_activations(now)
        if self.chattering and not self._activations:
            self.chattering = False
            return [self._event(EventKind.CHATTER_CLEARED, now, self.state)]
        return []

    @property
    def recent_activation_count(self) -> int:
        return len(self._activations)

    # ---------------------------------------------------------------- clock
    def tick(self, now: datetime) -> list[AlarmEvent]:
        """Advance timers: debounce delays, shelve expiry, chatter decay."""
        events = self._check_pending(now)
        if (
            self.state is AlarmState.SHELVED
            and self.shelve is not None
            and now >= self.shelve.expires_at
        ):
            events.extend(self._leave_shelve(now, EventKind.SHELVE_EXPIRED, "system"))
        if self.silenced_until is not None and now >= self.silenced_until:
            self.silenced_until = None
        events.extend(self._decay_chatter(now))
        return events

    # ------------------------------------------------------- operator actions
    def acknowledge(
        self, actor: str, now: datetime, comment: str | None = None
    ) -> list[AlarmEvent]:
        prev = self.state
        if prev is AlarmState.ACTIVE_UNACKED:
            self.state = AlarmState.ACTIVE_ACKED
        elif prev is AlarmState.CLEARED_UNACKED:
            self.state = AlarmState.NORMAL
            self.active_since = None
            self.silenced_until = None
        else:
            raise InvalidTransition(self.tag, prev, "acknowledge")
        self.acked_by = actor
        self.acked_at = now
        return [self._event(EventKind.ACKNOWLEDGED, now, prev, actor=actor, note=comment)]

    def shelve_for(
        self, actor: str, reason: str, duration_s: float, now: datetime
    ) -> list[AlarmEvent]:
        reason = (reason or "").strip()
        if len(reason) < MIN_SHELVE_REASON_LEN:
            raise ShelveReasonRequired(self.tag)
        if not (0 < duration_s <= self.definition.max_shelve_s):
            raise ShelveDurationInvalid(self.tag, duration_s, self.definition.max_shelve_s)
        prev = self.state
        if prev is AlarmState.SHELVED:
            raise InvalidTransition(self.tag, prev, "shelve")
        self.state = AlarmState.SHELVED
        self.shelve = ShelveInfo(
            actor=actor,
            reason=reason,
            shelved_at=now,
            expires_at=now + timedelta(seconds=duration_s),
        )
        return [self._event(EventKind.SHELVED, now, prev, actor=actor, note=reason)]

    def unshelve(self, actor: str, now: datetime) -> list[AlarmEvent]:
        if self.state is not AlarmState.SHELVED:
            raise InvalidTransition(self.tag, self.state, "unshelve")
        return self._leave_shelve(now, EventKind.UNSHELVED, actor)

    def _leave_shelve(self, now: datetime, kind: EventKind, actor: str) -> list[AlarmEvent]:
        prev = self.state
        self.shelve = None
        self.acked_by = None
        self.acked_at = None
        if self.condition_active:
            # ISA-18.2: an alarm still active when returned to service must be re-annunciated.
            self.state = AlarmState.ACTIVE_UNACKED
            self.active_since = now
            annunciate = not self.chattering and not self.is_silenced(now)
        else:
            self.state = AlarmState.NORMAL
            self.active_since = None
            annunciate = False
        return [self._event(kind, now, prev, actor=actor, annunciate=annunciate)]

    def silence(self, actor: str, duration_s: float, now: datetime) -> list[AlarmEvent]:
        """Mute annunciation (push / audible) without acknowledging."""
        if self.state in (AlarmState.NORMAL, AlarmState.SHELVED):
            raise InvalidTransition(self.tag, self.state, "silence")
        if not (0 < duration_s <= self.definition.max_shelve_s):
            raise ShelveDurationInvalid(self.tag, duration_s, self.definition.max_shelve_s)
        self.silenced_until = now + timedelta(seconds=duration_s)
        return [
            self._event(EventKind.SILENCED, now, self.state, actor=actor, note=f"{duration_s:g}s")
        ]
