"""Slice 3: synthetic facility catalog, simulator model and fault-injection API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from rackalert.catalog import ALARMS, ALARMS_BY_TAG, POINTS, POINTS_BY_ID
from rackalert.domain import AlarmEngine, AlarmState, Priority
from rackalert.simulator import FAULT_TYPES, FacilityModel, UnknownFault
from rackalert.simulator.server import create_sim_app
from rackalert.simulator.service import SimulatorService
from rackalert.simulator.sinks import CallbackSink, encode_sample

from .test_domain_alarm import at


def run(model: FacilityModel, engine: AlarmEngine, steps: int, t0: float = 0.0):
    events = []
    for i in range(steps):
        t = t0 + i
        for s in model.step(1.0, now=t):
            events += engine.ingest(s.point, s.value, at(t), s.quality)
        events += engine.tick(at(t))
    return events, t0 + steps


# -------------------------------------------------------------------- catalog
class TestCatalog:
    def test_every_alarm_points_at_a_real_point(self):
        assert len(ALARMS) == len(ALARMS_BY_TAG)
        for a in ALARMS:
            assert a.point in POINTS_BY_ID

    def test_catalog_covers_required_equipment(self):
        types = {p.asset_type for p in POINTS}
        assert {"crac", "cdu", "ups", "pdu", "ahu", "leak", "gateway", "rack"} <= types
        assert all(
            a.priority is Priority.P1
            for a in ALARMS
            if ".LEAK-" in a.tag or a.tag.startswith(("DH1-LEAK", "DH2-LEAK"))
        )

    def test_only_synthetic_identifiers(self):
        # No IPs, hostnames or vendor names in the catalog.
        import re

        blob = " ".join(f"{p.id} {p.location} {p.signal}" for p in POINTS)
        assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", blob)

    def test_nominal_plant_raises_no_alarms(self):
        m, eng = FacilityModel(seed=1), AlarmEngine(ALARMS)
        events, _ = run(m, eng, 300)
        assert events == []
        assert eng.standing() == []


# ---------------------------------------------------------------------- model
EXPECTED = {
    ("leak", "DH1-LEAK-Z3"): ["DH1-LEAK-Z3.Detected.ALM"],
    ("crac_fan_fail", "DH1-CRAC-01"): [
        "DH1-CRAC-01.FanFault.ALM",
        "DH1-CRAC-01.SupplyTemp.HI",
        "DH1-CRAC-01.SupplyTemp.HIHI",
        "DH1-ROW-A.InletTemp.HI",
    ],
    ("high_supply_temp", "DH2-CRAC-03"): ["DH2-CRAC-03.SupplyTemp.HI"],
    ("ups_on_battery", "PLANT-UPS-A"): ["PLANT-UPS-A.OnBattery.ALM", "PLANT-UPS-A.BatterySOC.LO"],
    ("pdu_breaker_trip", "DH2-PDU-B1"): ["DH2-PDU-B1.BreakerTrip.ALM"],
    ("ahu_fan_fault", "PLANT-AHU-01"): ["PLANT-AHU-01.FanFault.ALM"],
    ("filter_clog", "PLANT-AHU-01"): ["PLANT-AHU-01.FilterDP.HI"],
    ("cdu_flow_loss", "DH1-CDU-01"): [
        "DH1-CDU-01.FlowRate.LOLO",
        "DH1-CDU-01.DiffPressure.LO",
        "DH1-CDU-01.SupplyTemp.HI",
    ],
    ("comm_loss", "NET-GW-MODBUS-01"): ["NET-GW-MODBUS-01.CommLoss.ALM"],
}


class TestModel:
    def test_every_fault_type_has_an_expectation(self):
        assert {k[0] for k in EXPECTED} == set(FAULT_TYPES)

    @pytest.mark.parametrize(("fault", "target"), list(EXPECTED))
    def test_fault_raises_expected_alarms_and_clears(self, fault, target):
        m, eng = FacilityModel(seed=3), AlarmEngine(ALARMS)
        run(m, eng, 5)
        f = m.inject(fault, target, now=5)
        _, t = run(m, eng, 200, t0=5)
        active = {a.tag for a in eng.standing()}
        assert set(EXPECTED[(fault, target)]) <= active, active
        assert all(a.state is AlarmState.ACTIVE_UNACKED for a in eng.standing())
        m.clear(f.id)
        run(m, eng, 300, t0=t)
        assert all(a.state is not AlarmState.ACTIVE_UNACKED for a in eng.standing())
        assert all(not a.condition_active for a in eng)

    def test_discrete_fault_is_immediate(self):
        m, eng = FacilityModel(), AlarmEngine(ALARMS)
        m.inject("leak", "DH2-LEAK-Z1")
        events = []
        for s in m.step(0.01):
            events += eng.ingest(s.point, s.value, at(0), s.quality)
        assert [e.tag for e in events] == ["DH2-LEAK-Z1.Detected.ALM"]
        assert events[0].priority is Priority.P1

    def test_comm_loss_marks_served_points_bad(self):
        m = FacilityModel()
        m.inject("comm_loss", "NET-GW-BACNET-01")
        q = {s.point: s.quality for s in m.step(1)}
        assert q["DH1-CRAC-01.SupplyTemp"] == "bad"
        assert q["PLANT-AHU-01.FanFault"] == "bad"
        assert q["PLANT-UPS-A.OnBattery"] == "good"
        assert q["NET-GW-BACNET-01.CommLoss"] == "good"

    def test_inject_validation_and_idempotency(self):
        m = FacilityModel()
        with pytest.raises(UnknownFault):
            m.inject("meteor", "DH1-LEAK-Z1")
        with pytest.raises(UnknownFault):
            m.inject("leak", "DH1-CRAC-01")
        a = m.inject("leak", "DH1-LEAK-Z1")
        b = m.inject("leak", "DH1-LEAK-Z1")
        assert a.id == b.id and len(m.faults) == 1
        with pytest.raises(UnknownFault):
            m.clear("F999")
        assert m.clear_all() == 1

    def test_catalog_lists_targets(self):
        cat = {c["type"]: c for c in FacilityModel.fault_catalog()}
        assert "DH1-LEAK-Z3" in cat["leak"]["targets"]
        assert cat["ups_on_battery"]["targets"] == ["PLANT-UPS-A", "PLANT-UPS-B"]

    def test_values_stay_in_display_range(self):
        m = FacilityModel()
        m.inject("cdu_flow_loss", "DH1-CDU-01")
        for _ in range(500):
            m.step(1)
        for p in POINTS:
            if p.lo is not None:
                assert p.lo <= m.values[p.id] <= p.hi

    def test_encode_sample(self):
        import json

        s = FacilityModel().step(1, now=123.0)[0]
        d = json.loads(encode_sample(s, 9))
        assert d["point"] == s.point and d["ts"] == 123.0 and d["seq"] == 9


# ------------------------------------------------------------- fault REST API
@pytest.fixture
def sim():
    received = []
    service = SimulatorService(FacilityModel(), CallbackSink(received.extend), interval_s=0.05)
    app = create_sim_app(service, token="test-token")  # noqa: S106
    with TestClient(app) as c:
        yield c, service, received


class TestSimApi:
    def test_catalog_points_health(self, sim):
        c, service, received = sim
        assert any(f["type"] == "leak" for f in c.get("/faults/catalog").json())
        assert len(c.get("/points").json()) == len(POINTS)
        assert c.get("/health").json()["status"] == "ok"

    def test_inject_requires_token(self, sim):
        c, *_ = sim
        r = c.post("/faults", json={"type": "leak", "target": "DH1-LEAK-Z3"})
        assert r.status_code == 401
        r = c.post(
            "/faults",
            json={"type": "leak", "target": "DH1-LEAK-Z3"},
            headers={"X-Simulator-Token": "wrong"},
        )
        assert r.status_code == 401

    def test_inject_list_clear(self, sim):
        c, service, received = sim
        h = {"X-Simulator-Token": "test-token"}
        r = c.post("/faults", json={"type": "leak", "target": "DH1-LEAK-Z3"}, headers=h)
        assert r.status_code == 201
        fid = r.json()["id"]
        assert [f["id"] for f in c.get("/faults").json()] == [fid]
        assert c.post("/faults", json={"type": "nope", "target": "x"}, headers=h).status_code == 422
        assert c.delete(f"/faults/{fid}", headers=h).status_code == 200
        assert c.delete(f"/faults/{fid}", headers=h).status_code == 404
        assert c.delete("/faults", headers=h).json() == {"cleared": 0}

    def test_loop_publishes(self, sim):
        import time

        c, service, received = sim
        deadline = time.time() + 3
        while len(received) < len(POINTS) and time.time() < deadline:
            time.sleep(0.02)
        assert len(received) >= len(POINTS)
