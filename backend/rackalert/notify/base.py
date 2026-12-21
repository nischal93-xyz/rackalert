from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Notification:
    title: str
    body: str
    priority: int
    url: str
    tag: str | None = None
    kind: str = "alarm"  # alarm | test
    step_index: int | None = None
    escalated: bool = False
    ts: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("extra")
        d.update(self.extra)
        return d


@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    status: str  # sent | failed | skipped | expired
    detail: str = ""
