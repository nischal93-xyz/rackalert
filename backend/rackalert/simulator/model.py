"""Synthetic facility process model with runtime fault injection.

Each analog point relaxes toward a target (its nominal value, or a fault override) with
first-order dynamics plus Gaussian noise; discrete points switch immediately. Faults are
named scenarios that override a set of points while active.
"""

from __future__ import annotations

import itertools
import random
import threading
import time
from dataclasses import dataclass, field

from ..catalog import POINTS, POINTS_BY_ID, PointSpec


@dataclass(frozen=True)
class Effect:
    point_suffix: str  # e.g. "SupplyTemp" (relative to the fault target asset)
    target: float
    tau_s: float = 2.0


@dataclass(frozen=True)
class FaultType:
    name: str
    description: str
    asset_type: str
    effects: tuple[Effect, ...]
    # extra effects on other assets in the same area: (asset_type, Effect)
    area_effects: tuple[tuple[str, Effect], ...] = ()
    bad_quality_assets: tuple[str, ...] = ()  # asset types that lose comms


FAULT_TYPES: dict[str, FaultType] = {
    f.name: f
    for f in (
        FaultType("leak", "Water on leak-detection rope", "leak", (Effect("Detected", 1, 0),)),
        FaultType(
            "crac_fan_fail",
            "CRAC fan failure – supply air and rack inlets heat up",
            "crac",
            (
                Effect("FanFault", 1, 0),
                Effect("SupplyTemp", 35.0, 6.0),
                Effect("ReturnTemp", 38.0, 6.0),
            ),
            area_effects=(("rack", Effect("InletTemp", 29.5, 8.0)),),
        ),
        FaultType(
            "high_supply_temp",
            "CRAC chilled-water valve stuck – supply air above HI",
            "crac",
            (Effect("SupplyTemp", 29.5, 3.0),),
        ),
        FaultType(
            "ups_on_battery",
            "Utility failure – UPS on battery, SOC draining",
            "ups",
            (Effect("OnBattery", 1, 0), Effect("BatterySOC", 5.0, 90.0)),
        ),
        FaultType(
            "pdu_breaker_trip",
            "PDU main breaker trip",
            "pdu",
            (Effect("BreakerTrip", 1, 0), Effect("LoadPct", 0.0, 0.5)),
        ),
        FaultType("ahu_fan_fault", "AHU supply fan fault", "ahu", (Effect("FanFault", 1, 0),)),
        FaultType("filter_clog", "AHU filter loading", "ahu", (Effect("FilterDP", 300.0, 4.0),)),
        FaultType(
            "cdu_flow_loss",
            "Liquid cooling pump trip – secondary flow loss",
            "cdu",
            (
                Effect("FlowRate", 60.0, 1.5),
                Effect("DiffPressure", 30.0, 1.5),
                Effect("SupplyTemp", 44.0, 8.0),
            ),
        ),
        FaultType(
            "comm_loss",
            "Field-bus gateway offline – served points go bad quality",
            "gateway",
            (Effect("CommLoss", 1, 0),),
        ),
    )
}

# Which asset types each gateway serves (drives bad-quality on comm loss).
GATEWAY_SERVES = {
    "NET-GW-MODBUS-01": ("ups", "pdu"),
    "NET-GW-BACNET-01": ("crac", "ahu"),
}


@dataclass
class ActiveFault:
    id: str
    type: str
    target: str  # asset id
    started_at: float
    note: str | None = None


@dataclass(frozen=True)
class Sample:
    point: str
    value: float
    quality: str
    ts: float  # epoch seconds


class UnknownFault(ValueError):
    pass


@dataclass
class FacilityModel:
    seed: int | None = 7
    values: dict[str, float] = field(default_factory=dict)
    faults: dict[str, ActiveFault] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)  # noqa: S311 - simulation noise, not crypto
        self._ids = itertools.count(1)
        self._lock = threading.RLock()
        self.seq = 0
        for p in POINTS:
            self.values[p.id] = p.nominal

    # ---------------------------------------------------------------- catalog
    @staticmethod
    def assets_of_type(asset_type: str) -> list[str]:
        return sorted({p.asset for p in POINTS if p.asset_type == asset_type})

    @staticmethod
    def fault_catalog() -> list[dict]:
        return [
            {
                "type": f.name,
                "description": f.description,
                "targets": FacilityModel.assets_of_type(f.asset_type),
            }
            for f in FAULT_TYPES.values()
        ]

    # ------------------------------------------------------------- injection
    def inject(
        self, fault_type: str, target: str, note: str | None = None, now: float | None = None
    ) -> ActiveFault:
        ft = FAULT_TYPES.get(fault_type)
        if ft is None:
            raise UnknownFault(f"unknown fault type {fault_type!r}")
        if target not in self.assets_of_type(ft.asset_type):
            raise UnknownFault(f"{target!r} is not a valid target for {fault_type}")
        with self._lock:
            for f in self.faults.values():
                if f.type == fault_type and f.target == target:
                    return f  # idempotent
            fault = ActiveFault(
                f"F{next(self._ids)}",
                fault_type,
                target,
                now if now is not None else time.time(),
                note,
            )
            self.faults[fault.id] = fault
            return fault

    def clear(self, fault_id: str) -> ActiveFault:
        with self._lock:
            try:
                return self.faults.pop(fault_id)
            except KeyError:
                raise UnknownFault(f"no active fault {fault_id}") from None

    def clear_all(self) -> int:
        with self._lock:
            n = len(self.faults)
            self.faults.clear()
            return n

    # ------------------------------------------------------------- dynamics
    def _overrides(self) -> tuple[dict[str, Effect], set[str]]:
        over: dict[str, Effect] = {}
        bad_assets: set[str] = set()
        for f in self.faults.values():
            ft = FAULT_TYPES[f.type]
            for e in ft.effects:
                over[f"{f.target}.{e.point_suffix}"] = e
            if ft.area_effects:
                area = next(p.area for p in POINTS if p.asset == f.target)
                for asset_type, e in ft.area_effects:
                    for p in POINTS:
                        if (
                            p.area == area
                            and p.asset_type == asset_type
                            and p.id.endswith("." + e.point_suffix)
                        ):
                            over[p.id] = e
            if f.type == "comm_loss":
                for asset_type in GATEWAY_SERVES.get(f.target, ()):
                    bad_assets.update(self.assets_of_type(asset_type))
        return over, bad_assets

    def step(self, dt: float, now: float | None = None) -> list[Sample]:
        now = time.time() if now is None else now
        with self._lock:
            self.seq += 1
            over, bad_assets = self._overrides()
            out: list[Sample] = []
            for p in POINTS:
                eff = over.get(p.id)
                v = self._advance(p, eff, dt)
                self.values[p.id] = v
                quality = "bad" if p.asset in bad_assets else "good"
                out.append(Sample(p.id, round(v, 3), quality, now))
            return out

    def _advance(self, p: PointSpec, eff: Effect | None, dt: float) -> float:
        cur = self.values[p.id]
        if p.discrete:
            return float(eff.target) if eff else 0.0
        target = eff.target if eff else p.nominal
        tau = eff.tau_s if eff else 3.0
        if tau <= 0:
            nxt = target
        else:
            nxt = cur + (target - cur) * min(1.0, dt / tau)
        if p.noise:
            nxt += self._rng.gauss(0, p.noise) * min(1.0, dt)
        if p.lo is not None:
            nxt = max(p.lo, nxt)
        if p.hi is not None:
            nxt = min(p.hi, nxt)
        return nxt

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "seq": self.seq,
                "values": dict(self.values),
                "faults": [vars(f) for f in self.faults.values()],
            }


def point_spec(point_id: str) -> PointSpec:
    return POINTS_BY_ID[point_id]
