"""Slice 4: escalation engine, notifiers (Web Push / ntfy / webhook), on-call API."""

from __future__ import annotations

import base64
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from rackalert import clock
from rackalert.domain import Alarm, AlarmState, Priority
from rackalert.domain.escalation import (
    EscalationEngine,
    EscalationPolicyDef,
    EscalationStep,
)
from rackalert.notify import Notification
from rackalert.notify.ntfy import NtfySender
from rackalert.notify.webhook import WebhookSender, sign, verify_signature
from rackalert.notify.webpush import WebPushSender, endpoint_allowed

from .conftest import enroll_2fa, freeze_at, login, next_code, signup
from .test_alarm_api import LEAK, LEAK_POINT, feed
from .test_domain_alarm import at, high_temp, leak

POLICY = EscalationPolicyDef(
    id=1,
    name="Critical",
    priorities=frozenset({Priority.P1}),
    steps=(
        EscalationStep(10, 0, "Primary"),
        EscalationStep(20, 30, "Backup"),
        EscalationStep(30, 60, "Manager"),
    ),
)


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


# ------------------------------------------------------------ escalation core
class TestEscalationEngine:
    def setup_method(self):
        self.eng = EscalationEngine(lambda: [POLICY])

    def activate(self, alarm: Alarm, t: float):
        return self.eng.on_events(alarm.update(1, at(t)), at(t))

    def test_primary_backup_manager_timeline(self):
        a = Alarm(leak())
        pages = self.activate(a, 0)
        assert [(p.user_id, p.label, p.escalated) for p in pages] == [(10, "Primary", False)]
        assert self.eng.tick(at(29.9)) == []
        pages = self.eng.tick(at(30))
        assert [(p.user_id, p.escalated) for p in pages] == [(20, True)]
        assert self.eng.tick(at(89.9)) == []
        assert [p.user_id for p in self.eng.tick(at(90))] == [30]
        assert self.eng.tick(at(1000)) == []  # exhausted
        assert self.eng.incidents[a.tag].exhausted

    def test_ack_stops_escalation(self):
        a = Alarm(leak())
        self.activate(a, 0)
        self.eng.on_events(a.acknowledge("alice", at(10)), at(10))
        assert self.eng.tick(at(100)) == []
        assert a.tag not in self.eng.incidents

    @pytest.mark.parametrize("how", ["clear", "shelve", "silence"])
    def test_other_exits_stop_escalation(self, how):
        a = Alarm(leak())
        self.activate(a, 0)
        if how == "clear":
            ev = a.update(0, at(5))
        elif how == "shelve":
            ev = a.shelve_for("bob", "rope replacement", 600, at(5))
        else:
            ev = a.silence("bob", 600, at(5))
        self.eng.on_events(ev, at(5))
        assert self.eng.tick(at(100)) == []

    def test_priority_not_covered(self):
        a = Alarm(high_temp())  # P2
        assert self.eng.on_events(a.update(30, at(0)), at(0)) == []
        assert self.eng.incidents == {}

    def test_non_annunciated_activation_not_paged(self):
        a = Alarm(leak(chatter_threshold=2))
        self.activate(a, 0)
        self.eng.on_events(a.acknowledge("x", at(1)), at(1))
        self.eng.on_events(a.update(0, at(2)), at(2))
        pages = self.activate(a, 3)  # chattering -> annunciate False
        assert pages == []

    def test_reactivation_starts_fresh_incident(self):
        a = Alarm(leak())
        self.activate(a, 0)
        self.eng.tick(at(30))
        self.eng.on_events(a.acknowledge("x", at(31)), at(31))
        self.eng.on_events(a.update(0, at(32)), at(32))
        pages = self.activate(a, 200)
        assert pages[0].step_index == 0 and not pages[0].escalated

    def test_shelve_expiry_reannunciation_pages(self):
        a = Alarm(leak())
        a.update(1, at(0))
        a.shelve_for("x", "maintenance", 60, at(1))
        pages = self.eng.on_events(a.tick(at(61)), at(61))
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert [p.user_id for p in pages] == [10]

    def test_empty_policy_pages_nobody(self):
        eng = EscalationEngine(lambda: [EscalationPolicyDef(2, "x", frozenset({Priority.P1}), ())])
        a = Alarm(leak())
        assert eng.on_events(a.update(1, at(0)), at(0)) == []


# --------------------------------------------------------------- notifiers
def make_subscription() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    import os

    return b64(pub), b64(os.urandom(16))


def vapid_private() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return b64(key.private_numbers().private_value.to_bytes(32, "big"))


class FakeSession:
    def __init__(self, status=201):
        self.status = status
        self.calls = []

    def post(self, url, data=None, headers=None, timeout=None, **kw):
        import requests

        self.calls.append({"url": url, "data": data, "headers": headers})
        resp = requests.Response()
        resp.status_code = self.status
        resp._content = b""
        return resp


NOTE = Notification(
    title="P1 CRITICAL: Leak", body="Data Hall 1", priority=1, url="https://x/a", tag=LEAK
)


class TestNotifiers:
    def test_endpoint_allowlist(self):
        assert endpoint_allowed("https://fcm.googleapis.com/fcm/send/abc")
        assert endpoint_allowed("https://updates.push.services.mozilla.com/wpush/v2/x")
        assert endpoint_allowed("https://web.push.apple.com/QK")
        assert endpoint_allowed("https://wns2-db5p.notify.windows.com/w/?token=1")
        assert not endpoint_allowed("http://fcm.googleapis.com/fcm/send/abc")
        assert not endpoint_allowed("https://169.254.169.254/latest/meta-data")
        assert not endpoint_allowed("https://evil.example.com/fcm.googleapis.com")
        assert not endpoint_allowed("https://fcm.googleapis.com.evil.example/x")
        assert not endpoint_allowed("https://user:pw@fcm.googleapis.com/x")
        assert endpoint_allowed("https://push.local.test/x", ("push.local.test",))

    def test_webpush_encrypts_and_signs(self):
        p256dh, auth = make_subscription()
        sess = FakeSession()
        sender = WebPushSender(vapid_private(), "mailto:oncall@example.com", session=sess)
        res = sender.send("https://fcm.googleapis.com/fcm/send/abc", p256dh, auth, NOTE)
        assert res.status == "sent", res
        call = sess.calls[0]
        h = {k.lower(): str(v) for k, v in call["headers"].items()}
        assert h["content-encoding"] == "aes128gcm"
        assert h["authorization"].startswith("vapid t=")
        assert h["urgency"] == "high"
        assert int(h["ttl"]) == 600
        assert b"Leak" not in call["data"]  # payload is encrypted

    def test_webpush_gone_subscription(self):
        p256dh, auth = make_subscription()
        sender = WebPushSender(vapid_private(), "mailto:a@example.com", session=FakeSession(410))
        res = sender.send("https://fcm.googleapis.com/fcm/send/abc", p256dh, auth, NOTE)
        assert res.status == "expired"

    def test_ntfy(self):
        seen = {}

        def handler(req: httpx.Request):
            seen["url"] = str(req.url)
            seen["headers"] = req.headers
            seen["body"] = req.content
            return httpx.Response(200)

        s = NtfySender(
            "https://ntfy.example.com/", httpx.Client(transport=httpx.MockTransport(handler))
        )
        assert s.send("rackalert-oncall", NOTE).status == "sent"
        assert seen["url"] == "https://ntfy.example.com/rackalert-oncall"
        assert seen["headers"]["priority"] == "5"
        assert seen["headers"]["click"] == "https://x/a"

    def test_webhook_signature(self):
        seen = {}

        def handler(req: httpx.Request):
            seen["req"] = req
            return httpx.Response(204)

        s = WebhookSender(
            "https://hooks.example.com/r",
            "s3cret",
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        assert s.send(NOTE).status == "sent"
        req = seen["req"]
        ts, sig = req.headers["x-rackalert-timestamp"], req.headers["x-rackalert-signature"]
        assert verify_signature("s3cret", ts, req.content, sig)
        assert not verify_signature("wrong", ts, req.content, sig)
        assert not verify_signature("s3cret", ts, req.content + b" ", sig)
        old = str(int(time.time()) - 3600)
        assert not verify_signature("s3cret", old, req.content, sign("s3cret", old, req.content))
        assert json.loads(req.content)["type"] == "rackalert.alarm"

    def test_webhook_failure(self):
        s = WebhookSender(
            "https://hooks.example.com/r",
            "k",
            httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
        )
        assert s.send(NOTE).status == "failed"


# ------------------------------------------------------------------- API
class RecordingSender:
    def __init__(self):
        self.sent = []

    def send(self, endpoint, p256dh, auth, n):
        from rackalert.notify import DeliveryResult

        self.sent.append((endpoint, n))
        return DeliveryResult("webpush", "sent", "HTTP 201")


@pytest.fixture
def admin(client, app):
    freeze_at(1_800_000_000)
    signup(client)
    login(client)
    secret, _ = enroll_2fa(client)
    rec = RecordingSender()
    app.state.ctx.extras["oncall"].dispatcher.webpush = rec
    return secret, rec


SUB = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/device-1",
    "keys": {"p256dh": "B" + "A" * 86, "auth": "A" * 22},
}


def wait_futures(app):
    for f in getattr(app.state.ctx.extras["oncall"], "last_futures", []):
        f.result(5)


class TestOnCallApi:
    def test_default_policy_exists(self, client, admin):
        roster = client.get("/api/roster").json()
        assert roster[0]["name"] == "Critical alarms" and roster[0]["priorities"] == [1]

    def test_roster_edit_requires_admin_and_step_up(self, client, app, admin):
        secret, _ = admin
        me = client.get("/api/auth/me").json()
        body = {
            "name": "Critical",
            "priorities": [1, 2],
            "steps": [{"user_id": me["id"], "delay_s": 0}],
        }
        assert client.put("/api/roster/1", json=body).status_code == 428
        r = client.put("/api/roster/1", json={**body, "code": next_code(secret)})
        assert r.status_code == 200, r.text
        assert r.json()["steps"][0]["label"] == "Primary"
        log = client.get("/api/audit", params={"action": "roster.updated"}).json()
        assert log[0]["step_up"] and log[0]["details"]["after"]["priorities"] == [1, 2]

    def test_roster_rejects_unknown_user_and_bad_priority(self, client, admin):
        secret, _ = admin
        r = client.put(
            "/api/roster/1",
            json={"name": "x", "priorities": [1], "steps": [{"user_id": 999, "delay_s": 0}]},
        )
        assert r.status_code == 422
        r = client.put("/api/roster/1", json={"name": "x", "priorities": [7], "steps": []})
        assert r.status_code == 422

    def test_engineer_cannot_edit_roster(self, client, app, admin):
        client.post("/api/auth/logout")
        signup(client, email="bob@example.com", name="Bob")
        login(client, email="bob@example.com")
        r = client.put("/api/roster/1", json={"name": "x", "priorities": [1], "steps": []})
        assert r.status_code == 403

    def test_push_subscription_lifecycle(self, client, admin):
        assert client.get("/api/push/config").json()["webpush_enabled"] is False
        bad = {**SUB, "endpoint": "https://attacker.example.com/hook"}
        assert client.post("/api/push/subscriptions", json=bad).status_code == 422
        assert client.post("/api/push/subscriptions", json=SUB).status_code == 201
        assert client.post("/api/push/subscriptions", json=SUB).status_code == 201  # upsert
        subs = client.get("/api/push/subscriptions").json()
        assert len(subs) == 1 and subs[0]["endpoint_host"] == "fcm.googleapis.com"
        r = client.request("DELETE", "/api/push/subscriptions", json={"endpoint": SUB["endpoint"]})
        assert r.status_code == 204
        assert client.get("/api/push/subscriptions").json() == []

    def test_send_test_push(self, client, admin):
        _, rec = admin
        r = client.post("/api/push/test").json()
        assert r["results"][0]["status"] == "skipped"  # no device yet
        client.post("/api/push/subscriptions", json=SUB)
        r = client.post("/api/push/test").json()
        assert r["results"] == [{"channel": "webpush", "status": "sent", "detail": "HTTP 201"}]
        assert rec.sent[0][1].kind == "test"
        log = client.get("/api/notifications").json()
        assert log[0]["status"] == "sent"

    def test_p1_alarm_pages_and_escalates_until_ack(self, client, app, admin):
        secret, rec = admin
        me = client.get("/api/auth/me").json()
        signup(client, email="bob@example.com", name="Bob")
        users = {u["email"]: u["id"] for u in client.get("/api/users").json()}
        r = client.put(
            "/api/roster/1",
            json={
                "name": "Critical",
                "priorities": [1],
                "code": next_code(secret),
                "steps": [
                    {"user_id": me["id"], "delay_s": 0, "label": "Primary"},
                    {"user_id": users["bob@example.com"], "delay_s": 30, "label": "Backup"},
                ],
            },
        )
        assert r.status_code == 200
        client.post("/api/push/subscriptions", json=SUB)
        oncall = app.state.ctx.extras["oncall"]

        feed(app, LEAK_POINT, 1)
        wait_futures(app)
        assert len(rec.sent) == 1
        n = rec.sent[0][1]
        assert n.tag == LEAK and n.priority == 1 and "CRITICAL" in n.title
        assert n.url.endswith(f"/alarms?tag={LEAK}")
        esc = client.get("/api/escalations").json()
        assert esc[0]["tag"] == LEAK and esc[0]["next_step"] == 1

        clock.advance(31)
        pages = oncall.tick()
        assert [p.label for p in pages] == ["Backup"]
        wait_futures(app)
        # Bob has no device: logged as skipped
        r = client.post(f"/api/alarms/{LEAK}/ack", json={"code": next_code(secret)})
        assert r.status_code == 200
        assert client.get("/api/escalations").json() == []
        clock.advance(600)
        assert oncall.tick() == []

    def test_expired_subscription_removed(self, client, app, admin):
        from rackalert.notify import DeliveryResult

        class Gone:
            def send(self, *a):
                return DeliveryResult("webpush", "expired", "HTTP 410")

        app.state.ctx.extras["oncall"].dispatcher.webpush = Gone()
        client.post("/api/push/subscriptions", json=SUB)
        client.post("/api/push/test")
        assert client.get("/api/push/subscriptions").json() == []

    def test_set_role(self, client, admin):
        secret, _ = admin
        signup(client, email="bob@example.com", name="Bob")
        bob = next(u for u in client.get("/api/users").json() if u["email"] == "bob@example.com")
        r = client.patch(
            f"/api/users/{bob['id']}/role", json={"role": "viewer", "code": next_code(secret)}
        )
        assert r.status_code == 200 and r.json()["role"] == "viewer"
        me = client.get("/api/auth/me").json()
        r = client.patch(f"/api/users/{me['id']}/role", json={"role": "viewer"})
        assert r.status_code == 409
