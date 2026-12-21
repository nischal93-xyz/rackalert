"""Synthetic facility catalog: telemetry points and the alarms defined on them.

Everything here is fictional. The site is a generic two-hall data center ("SITE-A")
with CRAC units, a liquid-cooling CDU manifold, UPS, PDUs, an AHU, leak-detection
rope zones and two field-bus gateways (Modbus TCP and BACnet/IP).

Point id convention:  ``<AREA>-<ASSET>.<Signal>``  e.g. ``DH1-CRAC-01.SupplyTemp``
Alarm tag convention: ``<point>.<HI|HIHI|LO|LOLO|ALM>``
"""

from __future__ import annotations

from dataclasses import dataclass

from .domain import AlarmDefinition, Condition, Priority


@dataclass(frozen=True, slots=True)
class PointSpec:
    id: str
    asset: str
    asset_type: str  # crac | cdu | ups | pdu | ahu | leak | gateway | rack
    area: str
    signal: str
    units: str
    nominal: float
    noise: float = 0.0
    discrete: bool = False
    location: str = ""
    lo: float | None = None  # display range
    hi: float | None = None


AREAS = {
    "DH1": "Data Hall 1",
    "DH2": "Data Hall 2",
    "PLANT": "Electrical & Mechanical Plant",
    "NET": "Controls Network",
}


def _points() -> list[PointSpec]:
    p: list[PointSpec] = []
    # --- CRAC units (2 per hall) ---------------------------------------------
    for hall, units in (("DH1", ("01", "02")), ("DH2", ("03", "04"))):
        for n in units:
            a = f"{hall}-CRAC-{n}"
            loc = f"{AREAS[hall]}, perimeter wall {n}"
            p += [
                PointSpec(
                    f"{a}.SupplyTemp",
                    a,
                    "crac",
                    hall,
                    "Supply air temp",
                    "°C",
                    18.5,
                    0.25,
                    location=loc,
                    lo=10,
                    hi=40,
                ),
                PointSpec(
                    f"{a}.ReturnTemp",
                    a,
                    "crac",
                    hall,
                    "Return air temp",
                    "°C",
                    29.0,
                    0.3,
                    location=loc,
                    lo=15,
                    hi=45,
                ),
                PointSpec(
                    f"{a}.FanFault",
                    a,
                    "crac",
                    hall,
                    "Fan fault",
                    "",
                    0,
                    discrete=True,
                    location=loc,
                ),
            ]
    # --- Rack row inlet temperatures -----------------------------------------
    for hall in ("DH1", "DH2"):
        for row in "ABCD":
            a = f"{hall}-ROW-{row}"
            p.append(
                PointSpec(
                    f"{a}.InletTemp",
                    a,
                    "rack",
                    hall,
                    "Rack inlet temp (max)",
                    "°C",
                    22.0,
                    0.3,
                    location=f"{AREAS[hall]}, row {row} cold aisle",
                    lo=15,
                    hi=35,
                )
            )
    # --- Liquid cooling CDU / manifold ---------------------------------------
    a = "DH1-CDU-01"
    loc = "Data Hall 1, liquid cooling manifold"
    p += [
        PointSpec(
            f"{a}.SupplyTemp",
            a,
            "cdu",
            "DH1",
            "Coolant supply temp",
            "°C",
            30.0,
            0.2,
            location=loc,
            lo=20,
            hi=50,
        ),
        PointSpec(
            f"{a}.FlowRate",
            a,
            "cdu",
            "DH1",
            "Secondary loop flow",
            "L/min",
            420.0,
            4.0,
            location=loc,
            lo=0,
            hi=600,
        ),
        PointSpec(
            f"{a}.DiffPressure",
            a,
            "cdu",
            "DH1",
            "Manifold diff. pressure",
            "kPa",
            110.0,
            1.5,
            location=loc,
            lo=0,
            hi=200,
        ),
    ]
    # --- UPS ----------------------------------------------------------------
    for u in ("A", "B"):
        a = f"PLANT-UPS-{u}"
        loc = f"UPS room, module {u}"
        p += [
            PointSpec(
                f"{a}.OnBattery",
                a,
                "ups",
                "PLANT",
                "On battery",
                "",
                0,
                discrete=True,
                location=loc,
            ),
            PointSpec(
                f"{a}.BatterySOC",
                a,
                "ups",
                "PLANT",
                "Battery state of charge",
                "%",
                100.0,
                0.0,
                location=loc,
                lo=0,
                hi=100,
            ),
            PointSpec(
                f"{a}.LoadPct",
                a,
                "ups",
                "PLANT",
                "Output load",
                "%",
                46.0,
                0.6,
                location=loc,
                lo=0,
                hi=100,
            ),
        ]
    # --- PDUs ---------------------------------------------------------------
    for hall in ("DH1", "DH2"):
        for n in ("A1", "B1"):
            a = f"{hall}-PDU-{n}"
            loc = f"{AREAS[hall]}, PDU {n}"
            p += [
                PointSpec(
                    f"{a}.BreakerTrip",
                    a,
                    "pdu",
                    hall,
                    "Main breaker tripped",
                    "",
                    0,
                    discrete=True,
                    location=loc,
                ),
                PointSpec(
                    f"{a}.LoadPct",
                    a,
                    "pdu",
                    hall,
                    "Load",
                    "%",
                    52.0,
                    0.8,
                    location=loc,
                    lo=0,
                    hi=100,
                ),
            ]
    # --- AHU ----------------------------------------------------------------
    a = "PLANT-AHU-01"
    loc = "Roof plant, AHU-01"
    p += [
        PointSpec(
            f"{a}.FanFault",
            a,
            "ahu",
            "PLANT",
            "Supply fan fault",
            "",
            0,
            discrete=True,
            location=loc,
        ),
        PointSpec(
            f"{a}.FilterDP",
            a,
            "ahu",
            "PLANT",
            "Filter diff. pressure",
            "Pa",
            140.0,
            2.0,
            location=loc,
            lo=0,
            hi=400,
        ),
    ]
    # --- Leak detection rope zones ------------------------------------------
    for hall, zones in (("DH1", "1234"), ("DH2", "12")):
        for z in zones:
            a = f"{hall}-LEAK-Z{z}"
            p.append(
                PointSpec(
                    f"{a}.Detected",
                    a,
                    "leak",
                    hall,
                    "Leak rope wet",
                    "",
                    0,
                    discrete=True,
                    location=f"{AREAS[hall]}, under-floor zone {z}",
                )
            )
    # --- Field-bus gateways --------------------------------------------------
    for a, proto in (("NET-GW-MODBUS-01", "Modbus TCP"), ("NET-GW-BACNET-01", "BACnet/IP")):
        p.append(
            PointSpec(
                f"{a}.CommLoss",
                a,
                "gateway",
                "NET",
                f"{proto} comm loss",
                "",
                0,
                discrete=True,
                location=f"Controls network, {proto} gateway",
            )
        )
    return p


POINTS: list[PointSpec] = _points()
POINTS_BY_ID: dict[str, PointSpec] = {p.id: p for p in POINTS}


def _alarm(
    point: PointSpec,
    suffix: str,
    description: str,
    priority: Priority,
    condition: Condition,
    setpoint: float = 1.0,
    deadband: float = 0.0,
    on_delay_s: float = 0.0,
    off_delay_s: float = 0.0,
) -> AlarmDefinition:
    return AlarmDefinition(
        tag=f"{point.id}.{suffix}",
        point=point.id,
        description=description,
        priority=priority,
        area=point.area,
        asset=point.asset,
        condition=condition,
        setpoint=setpoint,
        deadband=deadband,
        on_delay_s=on_delay_s,
        off_delay_s=off_delay_s,
        units=point.units,
    )


def _alarms() -> list[AlarmDefinition]:
    out: list[AlarmDefinition] = []
    H, L, D = Condition.HIGH, Condition.LOW, Condition.DISCRETE
    for p in POINTS:
        a = p.asset
        if p.asset_type == "crac":
            if p.signal.startswith("Supply"):
                out.append(
                    _alarm(
                        p,
                        "HI",
                        f"{a} supply air temperature high",
                        Priority.P2,
                        H,
                        27.0,
                        1.0,
                        on_delay_s=2,
                    )
                )
                out.append(
                    _alarm(
                        p, "HIHI", f"{a} supply air temperature critical", Priority.P1, H, 32.0, 1.0
                    )
                )
            elif p.signal == "Fan fault":
                out.append(_alarm(p, "ALM", f"{a} fan fault", Priority.P2, D))
        elif p.asset_type == "rack":
            out.append(
                _alarm(
                    p,
                    "HI",
                    f"{a} rack inlet above ASHRAE recommended",
                    Priority.P3,
                    H,
                    27.0,
                    0.5,
                    on_delay_s=2,
                )
            )
        elif p.asset_type == "cdu":
            if p.signal.startswith("Coolant"):
                out.append(
                    _alarm(
                        p, "HI", f"{a} coolant supply temperature high", Priority.P2, H, 38.0, 1.0
                    )
                )
            elif p.signal.startswith("Secondary"):
                out.append(
                    _alarm(p, "LOLO", f"{a} secondary loop flow loss", Priority.P1, L, 150.0, 20.0)
                )
            else:
                out.append(
                    _alarm(
                        p,
                        "LO",
                        f"{a} manifold differential pressure low",
                        Priority.P2,
                        L,
                        60.0,
                        5.0,
                    )
                )
        elif p.asset_type == "ups":
            if p.signal == "On battery":
                out.append(_alarm(p, "ALM", f"{a} on battery (utility failure)", Priority.P1, D))
            elif p.signal.startswith("Battery"):
                out.append(
                    _alarm(p, "LO", f"{a} battery state of charge low", Priority.P2, L, 40.0, 5.0)
                )
            else:
                out.append(_alarm(p, "HI", f"{a} output load high", Priority.P3, H, 90.0, 3.0))
        elif p.asset_type == "pdu":
            if p.discrete:
                out.append(_alarm(p, "ALM", f"{a} main breaker trip", Priority.P1, D))
            else:
                out.append(_alarm(p, "HI", f"{a} load high", Priority.P3, H, 80.0, 3.0))
        elif p.asset_type == "ahu":
            if p.discrete:
                out.append(_alarm(p, "ALM", f"{a} supply fan fault", Priority.P2, D))
            else:
                out.append(_alarm(p, "HI", f"{a} filter dirty", Priority.P4, H, 250.0, 10.0))
        elif p.asset_type == "leak":
            out.append(_alarm(p, "ALM", f"Leak detected – {p.location}", Priority.P1, D))
        elif p.asset_type == "gateway":
            out.append(_alarm(p, "ALM", f"{a} {p.signal}", Priority.P2, D, on_delay_s=0))
    return out


ALARMS: list[AlarmDefinition] = _alarms()
ALARMS_BY_TAG: dict[str, AlarmDefinition] = {a.tag: a for a in ALARMS}
