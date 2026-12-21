"""On-call escalation engine (pure, clock-injected).

A *policy* is an ordered list of steps. When an alarm whose priority the policy covers
is annunciated (enters Active Unacked), step 0 is paged immediately. If the alarm is
still Active Unacked after ``steps[1].delay_s`` seconds, step 1 is paged, and so on:

    Primary --30 s--> Backup --60 s--> Manager

Escalation for an alarm stops as soon as it leaves Active Unacked (acknowledged,
cleared, shelved) or is silenced. Re-annunciation starts a fresh incident.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .alarm import AlarmEvent
from .types import AlarmState, EventKind, Priority


@dataclass(frozen=True, slots=True)
class EscalationStep:
    user_id: int
    delay_s: float  # wait after the previous step before paging this one (step 0: ignored)
    label: str = ""


@dataclass(frozen=True, slots=True)
class EscalationPolicyDef:
    id: int
    name: str
    priorities: frozenset[Priority]
    steps: tuple[EscalationStep, ...]

    def covers(self, priority: Priority) -> bool:
        return priority in self.priorities


@dataclass(frozen=True, slots=True)
class Page:
    tag: str
    priority: Priority
    step_index: int
    user_id: int
    label: str
    at: datetime
    escalated: bool  # False for the first page of an incident
    policy_id: int


@dataclass(slots=True)
class Incident:
    tag: str
    priority: Priority
    policy: EscalationPolicyDef
    started_at: datetime
    next_index: int = 0
    next_due_at: datetime | None = None
    pages: list[Page] = field(default_factory=list)

    @property
    def exhausted(self) -> bool:
        return self.next_index >= len(self.policy.steps)


STARTS = {EventKind.ACTIVATED, EventKind.UNSHELVED, EventKind.SHELVE_EXPIRED}


class EscalationEngine:
    def __init__(self, policies: Callable[[], Iterable[EscalationPolicyDef]]) -> None:
        self._policies = policies
        self.incidents: dict[str, Incident] = {}

    def _policy_for(self, priority: Priority) -> EscalationPolicyDef | None:
        for p in self._policies():
            if p.covers(priority) and p.steps:
                return p
        return None

    def on_events(self, events: Iterable[AlarmEvent], now: datetime) -> list[Page]:
        pages: list[Page] = []
        for e in events:
            if e.kind in STARTS and e.to_state is AlarmState.ACTIVE_UNACKED and e.annunciate:
                policy = self._policy_for(e.priority)
                if policy is None:
                    continue
                inc = Incident(e.tag, e.priority, policy, now)
                self.incidents[e.tag] = inc
                pages += self._page_next(inc, now)
            elif e.tag in self.incidents and (
                e.to_state is not AlarmState.ACTIVE_UNACKED or e.kind is EventKind.SILENCED
            ):
                del self.incidents[e.tag]
        return pages

    def _page_next(self, inc: Incident, now: datetime) -> list[Page]:
        step = inc.policy.steps[inc.next_index]
        page = Page(
            tag=inc.tag,
            priority=inc.priority,
            step_index=inc.next_index,
            user_id=step.user_id,
            label=step.label or f"Step {inc.next_index + 1}",
            at=now,
            escalated=inc.next_index > 0,
            policy_id=inc.policy.id,
        )
        inc.pages.append(page)
        inc.next_index += 1
        if inc.exhausted:
            inc.next_due_at = None
        else:
            nxt = inc.policy.steps[inc.next_index]
            inc.next_due_at = now + timedelta(seconds=nxt.delay_s)
        return [page]

    def tick(self, now: datetime) -> list[Page]:
        pages: list[Page] = []
        for inc in list(self.incidents.values()):
            while inc.next_due_at is not None and now >= inc.next_due_at:
                pages += self._page_next(inc, now)
        return pages

    def cancel(self, tag: str) -> None:
        self.incidents.pop(tag, None)
