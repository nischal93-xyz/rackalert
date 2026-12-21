"""In-memory alarm engine: routes telemetry points to alarm state machines."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime

from .alarm import Alarm, AlarmDefinition, AlarmEvent
from .errors import UnknownAlarm
from .types import AlarmState


class AlarmEngine:
    def __init__(self, definitions: Iterable[AlarmDefinition] = ()) -> None:
        self._alarms: dict[str, Alarm] = {}
        self._by_point: dict[str, list[Alarm]] = defaultdict(list)
        for d in definitions:
            self.add(d)

    def add(self, definition: AlarmDefinition) -> Alarm:
        if definition.tag in self._alarms:
            raise ValueError(f"duplicate alarm tag {definition.tag}")
        alarm = Alarm(definition)
        self._alarms[definition.tag] = alarm
        self._by_point[definition.point].append(alarm)
        return alarm

    def get(self, tag: str) -> Alarm:
        try:
            return self._alarms[tag]
        except KeyError:
            raise UnknownAlarm(tag) from None

    def __iter__(self):
        return iter(self._alarms.values())

    def __len__(self) -> int:
        return len(self._alarms)

    def points(self) -> list[str]:
        return list(self._by_point)

    def ingest(
        self, point: str, value: float | None, now: datetime, quality: str = "good"
    ) -> list[AlarmEvent]:
        """Feed a telemetry sample to every alarm watching ``point``."""
        if quality != "good":
            return []
        events: list[AlarmEvent] = []
        for alarm in self._by_point.get(point, ()):
            events.extend(alarm.update(value, now))
        return events

    def tick(self, now: datetime) -> list[AlarmEvent]:
        events: list[AlarmEvent] = []
        for alarm in self._alarms.values():
            events.extend(alarm.tick(now))
        return events

    def standing(self) -> list[Alarm]:
        """Alarms that are not Normal, most urgent first, oldest first."""
        out = [a for a in self._alarms.values() if a.state is not AlarmState.NORMAL]
        out.sort(
            key=lambda a: (
                a.priority,
                a.active_since.timestamp() if a.active_since else float("inf"),
            )
        )
        return out
