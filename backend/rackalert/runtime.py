"""Live alarm runtime: telemetry ingestion (MQTT or embedded simulator), the alarm
engine, the SSE event hub, the historian, and listener hooks (escalation, push)."""

from __future__ import annotations

import asyncio
import json
import logging
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .catalog import ALARMS, POINTS_BY_ID
from .clock import utcnow
from .config import Settings
from .db import Database
from .domain import Alarm, AlarmEngine, AlarmEvent
from .models import AlarmEventRecord

log = logging.getLogger("rackalert.runtime")

TREND_LEN = 300  # ~5 min at 1 Hz


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    point: str
    value: float | None
    quality: str
    ts: float  # source timestamp, epoch seconds


class EventHub:
    """Fan-out of JSON events to SSE subscribers. ``publish`` is thread-safe."""

    def __init__(self, maxsize: int = 2000) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.maxsize = maxsize

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    @asynccontextmanager
    async def subscribe(self):
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(self.maxsize)
        self._subs.add(q)
        try:
            yield q
        finally:
            self._subs.discard(q)

    def _deliver(self, event: dict) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # slow client: tell it to resync
                while not q.empty():
                    q.get_nowait()
                q.put_nowait({"type": "resync"})

    def publish(self, event: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(event)
        else:
            loop.call_soon_threadsafe(self._deliver, event)


class LatencyStats:
    def __init__(self, n: int = 500) -> None:
        self._ms: deque[float] = deque(maxlen=n)

    def add(self, ms: float) -> None:
        self._ms.append(ms)

    def summary(self) -> dict[str, float | int | None]:
        data = sorted(self._ms)
        if not data:
            return {"n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
        return {
            "n": len(data),
            "p50_ms": round(statistics.median(data), 2),
            "p95_ms": round(data[min(len(data) - 1, int(len(data) * 0.95))], 2),
            "max_ms": round(data[-1], 2),
        }


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def alarm_snapshot(a: Alarm) -> dict[str, Any]:
    d = a.definition
    point = POINTS_BY_ID.get(d.point)
    return {
        "tag": d.tag,
        "point": d.point,
        "description": d.description,
        "priority": int(d.priority),
        "priority_label": d.priority.label,
        "area": d.area,
        "asset": d.asset,
        "location": point.location if point else "",
        "condition": str(d.condition),
        "setpoint": d.setpoint,
        "deadband": d.deadband,
        "units": d.units,
        "state": str(a.state),
        "state_label": a.state.label,
        "condition_active": a.condition_active,
        "value": a.last_value,
        "last_update_at": iso(a.last_update_at),
        "active_since": iso(a.active_since),
        "acked_by": a.acked_by,
        "acked_at": iso(a.acked_at),
        "shelve": (
            {
                "actor": a.shelve.actor,
                "reason": a.shelve.reason,
                "shelved_at": iso(a.shelve.shelved_at),
                "expires_at": iso(a.shelve.expires_at),
            }
            if a.shelve
            else None
        ),
        "silenced_until": iso(a.silenced_until),
        "chattering": a.chattering,
        "max_shelve_s": d.max_shelve_s,
    }


def event_dict(e: AlarmEvent) -> dict[str, Any]:
    return {
        "kind": str(e.kind),
        "tag": e.tag,
        "at": e.at.isoformat(),
        "from_state": str(e.from_state),
        "to_state": str(e.to_state),
        "priority": int(e.priority),
        "annunciate": e.annunciate,
        "actor": e.actor,
        "note": e.note,
        "value": e.value,
    }


Listener = Callable[[list[AlarmEvent]], None]


class AlarmRuntime:
    def __init__(self, settings: Settings, db: Database, engine: AlarmEngine | None = None):
        self.settings = settings
        self.db = db
        self.engine = engine or AlarmEngine(ALARMS)
        self.hub = EventHub()
        self.lock = threading.RLock()
        self.latest: dict[str, dict[str, Any]] = {}
        self.trends: dict[str, deque[tuple[float, float]]] = {}
        self.ingest_latency = LatencyStats()
        self.listeners: list[Listener] = []
        self.tickers: list[Callable[[], object]] = []
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="historian")
        self._tasks: list[asyncio.Task] = []
        self._mqtt_out: asyncio.Queue | None = None
        self.mqtt_connected = False
        self.simulator = None  # embedded SimulatorService, if any
        self.samples_ingested = 0

    # ------------------------------------------------------------ ingestion
    def ingest(self, samples: Iterable[TelemetrySample]) -> list[AlarmEvent]:
        received = time.time()
        now = utcnow()
        events: list[AlarmEvent] = []
        changed: list[dict[str, Any]] = []
        with self.lock:
            for s in samples:
                self.samples_ingested += 1
                self.ingest_latency.add(max(0.0, (received - s.ts) * 1000))
                rec = {"point": s.point, "value": s.value, "quality": s.quality, "ts": s.ts}
                self.latest[s.point] = rec
                changed.append(rec)
                if s.value is not None and s.quality == "good":
                    self.trends.setdefault(s.point, deque(maxlen=TREND_LEN)).append((s.ts, s.value))
                events.extend(self.engine.ingest(s.point, s.value, now, s.quality))
        if changed:
            self.hub.publish({"type": "telemetry", "points": changed, "emitted_ts": time.time()})
        self.handle(events)
        return events

    def tick(self) -> list[AlarmEvent]:
        with self.lock:
            events = self.engine.tick(utcnow())
        self.handle(events)
        return events

    # ------------------------------------------------------- event handling
    def handle(self, events: list[AlarmEvent]) -> None:
        if not events:
            return
        with self.lock:
            snaps = {e.tag: alarm_snapshot(self.engine.get(e.tag)) for e in events}
        for e in events:
            self.hub.publish(
                {
                    "type": "alarm",
                    "event": event_dict(e),
                    "alarm": snaps[e.tag],
                    "source_ts": (self.latest.get(snaps[e.tag]["point"]) or {}).get("ts"),
                    "emitted_ts": time.time(),
                }
            )
            if self._mqtt_out is not None:
                try:
                    self._mqtt_out.put_nowait(event_dict(e))
                except asyncio.QueueFull:  # pragma: no cover
                    pass
        self._writer.submit(self._persist, list(events))
        for fn in self.listeners:
            try:
                fn(events)
            except Exception:  # pragma: no cover - listener bugs must not stop ingestion
                log.exception("alarm listener failed")

    def _persist(self, events: list[AlarmEvent]) -> None:
        try:
            with self.db.SessionLocal() as s:
                for e in events:
                    s.add(
                        AlarmEventRecord(
                            tag=e.tag,
                            kind=str(e.kind),
                            at=e.at,
                            from_state=str(e.from_state),
                            to_state=str(e.to_state),
                            priority=int(e.priority),
                            annunciate=e.annunciate,
                            actor=e.actor,
                            note=e.note,
                            value=e.value,
                        )
                    )
                s.commit()
        except Exception:  # pragma: no cover
            log.exception("historian write failed")

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until queued historian writes are done (tests / shutdown)."""
        self._writer.submit(lambda: None).result(timeout)

    # ------------------------------------------------------- operator actions
    def act(self, tag: str, fn: Callable[[Alarm], list[AlarmEvent]]) -> list[AlarmEvent]:
        with self.lock:
            alarm = self.engine.get(tag)
            events = fn(alarm)
        self.handle(events)
        return events

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "alarms": [alarm_snapshot(a) for a in self.engine],
                "points": list(self.latest.values()),
            }

    def trend(self, point: str, seconds: float = 300) -> list[tuple[float, float]]:
        horizon = time.time() - seconds
        with self.lock:
            return [(t, v) for t, v in self.trends.get(point, ()) if t >= horizon]

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.hub.bind(loop)
        self._tasks.append(asyncio.create_task(self._ticker(), name="alarm-ticker"))
        if self.settings.mqtt_enabled:
            self._mqtt_out = asyncio.Queue(10000)
            self._tasks.append(asyncio.create_task(self._mqtt_loop(), name="mqtt"))
        elif self.settings.embedded_simulator:
            from .simulator import FacilityModel
            from .simulator.service import SimulatorService
            from .simulator.sinks import CallbackSink

            def deliver(samples):
                self.ingest(TelemetrySample(s.point, s.value, s.quality, s.ts) for s in samples)

            self.simulator = SimulatorService(FacilityModel(), CallbackSink(deliver))
            self._tasks.append(asyncio.create_task(self.simulator.run(), name="embedded-sim"))

    async def stop(self) -> None:
        if self.simulator is not None:
            self.simulator.stop()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: S110 - shutting down
                pass
        self._tasks.clear()
        await asyncio.to_thread(self.flush)

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(self.settings.engine_tick_seconds)
            try:
                self.tick()
                for fn in self.tickers:
                    fn()
            except Exception:  # pragma: no cover
                log.exception("tick failed")

    async def _mqtt_loop(self) -> None:
        import aiomqtt

        st = self.settings
        prefix = st.mqtt_topic_prefix
        while True:
            try:
                async with aiomqtt.Client(
                    st.mqtt_host,
                    st.mqtt_port,
                    username=st.mqtt_username,
                    password=st.mqtt_password.get_secret_value() if st.mqtt_password else None,
                    identifier="rackalert-api",
                    clean_session=False,
                ) as client:
                    await client.subscribe(f"{prefix}/telemetry/#", qos=1)
                    self.mqtt_connected = True
                    log.info("MQTT connected to %s:%s", st.mqtt_host, st.mqtt_port)
                    pub = asyncio.create_task(self._mqtt_publisher(client, prefix))
                    try:
                        async for msg in client.messages:
                            sample = decode_sample(msg.payload)
                            if sample is not None:
                                self.ingest([sample])
                    finally:
                        pub.cancel()
            except asyncio.CancelledError:
                self.mqtt_connected = False
                raise
            except Exception as e:
                self.mqtt_connected = False
                log.warning("MQTT error: %s; reconnecting in 2s", e)
                await asyncio.sleep(2)

    async def _mqtt_publisher(self, client, prefix: str) -> None:
        assert self._mqtt_out is not None
        while True:
            ev = await self._mqtt_out.get()
            await client.publish(f"{prefix}/alarms/{ev['tag']}", json.dumps(ev).encode(), qos=1)


def decode_sample(payload: bytes | bytearray | str) -> TelemetrySample | None:
    try:
        d = json.loads(payload)
        point = str(d["point"])
        if point not in POINTS_BY_ID:
            return None
        value = d.get("value")
        value = None if value is None else float(value)
        ts = float(d.get("ts") or time.time())
        quality = str(d.get("quality", "good"))
        return TelemetrySample(point, value, quality, ts)
    except (ValueError, KeyError, TypeError):
        return None


def to_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, UTC)
