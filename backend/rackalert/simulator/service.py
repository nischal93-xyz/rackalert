"""Simulator run loop: step the model, publish, react instantly to fault injection."""

from __future__ import annotations

import asyncio
import logging
import time

from .model import ActiveFault, FacilityModel

log = logging.getLogger("rackalert.simulator")


class SimulatorService:
    def __init__(self, model: FacilityModel, sink, interval_s: float = 1.0) -> None:
        self.model = model
        self.sink = sink
        self.interval_s = interval_s
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()
        self._last = time.monotonic()
        self.connected = False
        self.published = 0

    # Fault API (thread-safe on the model; wakes the loop for immediate publish)
    def inject(self, fault_type: str, target: str, note: str | None = None) -> ActiveFault:
        f = self.model.inject(fault_type, target, note)
        self._wake.set()
        return f

    def clear(self, fault_id: str) -> ActiveFault:
        f = self.model.clear(fault_id)
        self._wake.set()
        return f

    def clear_all(self) -> int:
        n = self.model.clear_all()
        self._wake.set()
        return n

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                async with self.sink as sink:
                    self.connected = True
                    log.info("simulator publishing")
                    await self._loop(sink)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # broker down etc. -> retry
                self.connected = False
                log.warning("simulator sink error: %s; retrying in 2s", e)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=2)
                except TimeoutError:
                    pass
        self.connected = False

    async def _loop(self, sink) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            dt = max(0.0, min(5.0, now - self._last))
            self._last = now
            samples = self.model.step(dt)
            await sink.publish(samples, self.model.seq)
            await sink.publish_faults(list(self.model.faults.values()))
            self.published += len(samples)
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.interval_s)
            except TimeoutError:
                pass
