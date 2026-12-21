"""Slice 3: alarm API, operator actions with step-up, historian, live SSE, MQTT bridge."""

from __future__ import annotations

import json
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from rackalert.runtime import TelemetrySample, decode_sample

from .conftest import enroll_2fa, freeze_at, login, next_code, signup

LEAK = "DH1-LEAK-Z3.Detected.ALM"
LEAK_POINT = "DH1-LEAK-Z3.Detected"
CRAC_HI = "DH1-CRAC-01.SupplyTemp.HI"


def feed(app, point: str, value: float, quality: str = "good"):
    rt = app.state.ctx.extras["runtime"]
    return rt.ingest([TelemetrySample(point, value, quality, time.time())])


@pytest.fixture
def engineer(client):
    freeze_at(1_800_000_000)
    signup(client)
    login(client)
    secret, codes = enroll_2fa(client)
    return secret, codes


class TestAlarmQueue:
    def test_requires_auth(self, client):
        assert client.get("/api/alarms").status_code == 401

    def test_standing_alarms_and_filters(self, client, app, engineer):
        feed(app, LEAK_POINT, 1)
        feed(app, "DH1-CRAC-01.SupplyTemp", 33)  # HIHI immediately; HI has 2 s on-delay
        alarms = client.get("/api/alarms").json()
        assert [a["tag"] for a in alarms] == [LEAK, "DH1-CRAC-01.SupplyTemp.HIHI"] or {
            a["tag"] for a in alarms
        } == {LEAK, "DH1-CRAC-01.SupplyTemp.HIHI"}
        assert all(a["priority"] == 1 for a in alarms)
        assert client.get("/api/alarms", params={"area": "DH2"}).json() == []
        assert len(client.get("/api/alarms", params={"priority": [1]}).json()) == 2
        assert len(client.get("/api/alarms", params={"unacked_only": True}).json()) == 2
        all_ = client.get("/api/alarms", params={"include_normal": True}).json()
        assert len(all_) > 40

    def test_detail_has_trend_location_history(self, client, app, engineer):
        feed(app, LEAK_POINT, 0)
        feed(app, LEAK_POINT, 1)
        app.state.ctx.extras["runtime"].flush()
        d = client.get(f"/api/alarms/{LEAK}").json()
        assert d["location"].startswith("Data Hall 1")
        assert d["state"] == "active_unacked"
        assert len(d["trend"]) == 2
        assert d["history"][0]["kind"] == "activated"
        assert client.get("/api/alarms/NOPE").status_code == 404

    def test_points_endpoint(self, client, app, engineer):
        feed(app, "DH1-CRAC-01.SupplyTemp", 19.2)
        pts = {p["id"]: p for p in client.get("/api/points").json()}
        assert pts["DH1-CRAC-01.SupplyTemp"]["value"] == 19.2
        assert pts["DH1-CRAC-02.SupplyTemp"]["quality"] == "unknown"

    def test_bad_quality_holds_alarm_state(self, client, app, engineer):
        feed(app, "PLANT-UPS-A.OnBattery", 1)
        feed(app, "PLANT-UPS-A.OnBattery", 0, quality="bad")
        a = client.get("/api/alarms/PLANT-UPS-A.OnBattery.ALM").json()
        assert a["state"] == "active_unacked"


class TestActions:
    def test_p2_ack_without_step_up(self, client, app, engineer):
        feed(app, "DH1-CRAC-01.FanFault", 1)
        r = client.post("/api/alarms/DH1-CRAC-01.FanFault.ALM/ack", json={"comment": "on it"})
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "active_acked"
        log = client.get("/api/audit", params={"action": "alarm.acknowledge"}).json()
        assert log[0]["step_up"] is False and log[0]["details"]["comment"] == "on it"

    def test_p1_ack_requires_step_up(self, client, app, engineer):
        secret, _ = engineer
        feed(app, LEAK_POINT, 1)
        r = client.post(f"/api/alarms/{LEAK}/ack", json={})
        assert r.status_code == 428
        assert client.get(f"/api/alarms/{LEAK}").json()["state"] == "active_unacked"
        r = client.post(f"/api/alarms/{LEAK}/ack", json={"code": next_code(secret)})
        assert r.status_code == 200
        assert r.json()["state"] == "active_acked"
        assert r.json()["acked_by"] == "alice@example.com"
        log = client.get("/api/audit", params={"action": "alarm.acknowledge"}).json()
        assert log[0]["step_up"] is True
        assert log[0]["details"]["from_state"] == "active_unacked"
        assert log[0]["details"]["priority"] == 1
        assert client.get("/api/audit/verify").json()["ok"]

    def test_p1_wrong_code_rejected(self, client, app, engineer):
        feed(app, LEAK_POINT, 1)
        r = client.post(f"/api/alarms/{LEAK}/ack", json={"code": "000000"})
        assert r.status_code == 403
        assert client.get(f"/api/alarms/{LEAK}").json()["state"] == "active_unacked"

    def test_invalid_transition_does_not_consume_code(self, client, app, engineer):
        secret, _ = engineer
        code = next_code(secret)
        r = client.post(f"/api/alarms/{LEAK}/ack", json={"code": code})  # alarm is Normal
        assert r.status_code == 409
        feed(app, LEAK_POINT, 1)
        r = client.post(f"/api/alarms/{LEAK}/ack", json={"code": code})
        assert r.status_code == 200

    def test_shelve_p1_needs_reason_and_step_up(self, client, app, engineer):
        secret, _ = engineer
        feed(app, LEAK_POINT, 1)
        r = client.post(f"/api/alarms/{LEAK}/shelve", json={"reason": "", "duration_s": 600})
        assert r.status_code == 409  # reason required (domain rule) checked before 2FA
        r = client.post(
            f"/api/alarms/{LEAK}/shelve", json={"reason": "rope replacement", "duration_s": 600}
        )
        assert r.status_code == 428
        r = client.post(
            f"/api/alarms/{LEAK}/shelve",
            json={"reason": "rope replacement", "duration_s": 600, "code": next_code(secret)},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "shelved" and body["shelve"]["reason"] == "rope replacement"
        r = client.post(f"/api/alarms/{LEAK}/unshelve", json={"code": next_code(secret, 1)})
        assert r.status_code == 200 and r.json()["state"] == "active_unacked"

    def test_silence_p1_step_up(self, client, app, engineer):
        secret, _ = engineer
        feed(app, LEAK_POINT, 1)
        assert (
            client.post(f"/api/alarms/{LEAK}/silence", json={"duration_s": 300}).status_code == 428
        )
        r = client.post(
            f"/api/alarms/{LEAK}/silence", json={"duration_s": 300, "code": next_code(secret)}
        )
        assert r.status_code == 200 and r.json()["silenced_until"]

    def test_viewer_cannot_act(self, client, app, engineer):
        from sqlalchemy import update

        from rackalert.models import User

        with app.state.ctx.db.SessionLocal() as db:
            db.execute(update(User).values(role="viewer"))
            db.commit()
        feed(app, "DH1-CRAC-01.FanFault", 1)
        r = client.post("/api/alarms/DH1-CRAC-01.FanFault.ALM/ack", json={})
        assert r.status_code == 403

    def test_metrics(self, client, app, engineer):
        feed(app, LEAK_POINT, 0)
        m = client.get("/api/metrics").json()
        assert m["samples_ingested"] == 1 and m["ingest_latency"]["n"] == 1


def test_decode_sample():
    assert decode_sample(b'{"point":"DH1-LEAK-Z3.Detected","value":1,"ts":5}').value == 1.0
    assert decode_sample(b'{"point":"unknown","value":1}') is None
    assert decode_sample(b"not json") is None
    assert decode_sample(b'{"point":"DH1-LEAK-Z3.Detected","value":"x"}') is None


# ------------------------------------------------------------- live server
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    def __init__(self, app):
        self.port = free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started and time.time() < deadline:
            time.sleep(0.02)
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(5)


def http_login(base: str) -> httpx.Client:
    c = httpx.Client(base_url=base, timeout=10)
    pw = "correct-horse-battery-staple"
    c.post(
        "/api/auth/signup", json={"email": "ops@example.com", "password": pw, "display_name": "Ops"}
    )
    r = c.post("/api/auth/login", json={"email": "ops@example.com", "password": pw})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = c.cookies["ra_csrf"]
    return c


def read_sse_until(c: httpx.Client, predicate, timeout: float = 5.0):
    """Stream /api/stream until predicate(event) is true; return (event, seconds)."""
    t0 = time.time()
    with c.stream("GET", "/api/stream", timeout=timeout) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                if predicate(ev):
                    return ev, time.time() - t0
            if time.time() - t0 > timeout:
                break
    raise AssertionError("event not received")


@pytest.fixture
def live_settings(settings):
    settings.cookie_secure = False  # plain-http loopback test server
    settings.embedded_simulator = True
    settings.engine_tick_seconds = 0.1
    return settings


def test_sse_snapshot_and_live_fault_latency(live_settings):
    from rackalert.app import create_app

    app = create_app(live_settings)
    with LiveServer(app) as base:
        c = http_login(base)
        ev, _ = read_sse_until(c, lambda e: e["type"] == "snapshot")
        assert len(ev["alarms"]) > 40

        result = {}

        def wait_alarm():
            result["ev"] = read_sse_until(
                c,
                lambda e: (
                    e["type"] == "alarm"
                    and e["alarm"]["tag"] == LEAK
                    and e["event"]["kind"] == "activated"
                ),
            )

        t = threading.Thread(target=wait_alarm)
        t.start()
        time.sleep(0.5)
        t0 = time.time()
        r = c.post("/api/sim/faults", json={"type": "leak", "target": "DH1-LEAK-Z3"})
        assert r.status_code == 201, r.text
        t.join(6)
        ev, _ = result["ev"]
        latency = ev["emitted_ts"] - t0
        assert latency < 1.0, latency
        assert ev["event"]["annunciate"] is True
        assert c.get("/api/sim/faults").json()[0]["type"] == "leak"
        assert c.delete("/api/sim/faults").json() == {"cleared": 1}
        audit = c.get("/api/audit", params={"action": "sim."}).json()
        assert {a["action"] for a in audit} == {"sim.fault_injected", "sim.faults_cleared_all"}


# --------------------------------------------------- MQTT (real Mosquitto)
MQTT_HOST = os.environ.get("RACKALERT_TEST_MQTT_HOST")


@pytest.mark.mqtt
@pytest.mark.skipif(not MQTT_HOST, reason="set RACKALERT_TEST_MQTT_HOST to run")
def test_mqtt_end_to_end(settings):
    """simulator --MQTT QoS1--> broker --> API runtime --> SSE, plus alarm events back on MQTT."""
    import asyncio

    from rackalert.app import create_app
    from rackalert.simulator import FacilityModel
    from rackalert.simulator.service import SimulatorService
    from rackalert.simulator.sinks import MqttSink

    settings.cookie_secure = False
    settings.mqtt_enabled = True
    settings.mqtt_host = MQTT_HOST
    settings.mqtt_port = int(os.environ.get("RACKALERT_TEST_MQTT_PORT", "1883"))
    settings.mqtt_topic_prefix = f"test{os.getpid()}"
    app = create_app(settings)

    model = FacilityModel()
    service = SimulatorService(
        model,
        MqttSink(
            MQTT_HOST,
            settings.mqtt_port,
            prefix=settings.mqtt_topic_prefix,
            client_id=f"sim-test-{os.getpid()}",
        ),
        interval_s=0.5,
    )
    loop = asyncio.new_event_loop()
    th = threading.Thread(target=loop.run_until_complete, args=(service.run(),), daemon=True)
    th.start()
    try:
        with LiveServer(app) as base:
            c = http_login(base)
            deadline = time.time() + 10
            while time.time() < deadline:
                if c.get("/api/metrics").json()["samples_ingested"] > 50:
                    break
                time.sleep(0.2)
            m = c.get("/api/metrics").json()
            assert m["mqtt_connected"] and m["samples_ingested"] > 50
            result = {}

            def wait_alarm():
                result["ev"] = read_sse_until(
                    c, lambda e: e["type"] == "alarm" and e["alarm"]["tag"] == LEAK, timeout=8
                )

            t = threading.Thread(target=wait_alarm)
            t.start()
            time.sleep(0.5)
            t0 = time.time()
            loop.call_soon_threadsafe(service.inject, "leak", "DH1-LEAK-Z3")
            t.join(10)
            ev, _ = result["ev"]
            latency = ev["emitted_ts"] - t0
            print(
                f"MQTT inject->SSE latency {latency * 1000:.1f} ms; "
                f"ingest p50 {m['ingest_latency']['p50_ms']} ms"
            )
            assert latency < 1.0
    finally:
        loop.call_soon_threadsafe(service.stop)
        th.join(5)
