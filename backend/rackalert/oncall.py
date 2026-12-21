"""On-call service: loads escalation policies, runs the escalation engine against live
alarm events, and dispatches pages to Web Push / ntfy / webhook channels."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .clock import utcnow
from .config import Settings
from .db import Database
from .domain import AlarmEvent, Priority
from .domain.escalation import EscalationEngine, EscalationPolicyDef, EscalationStep, Page
from .models import EscalationPolicy, NotificationLog, PushSubscription, User
from .notify import DeliveryResult, Notification
from .notify.ntfy import NtfySender
from .notify.webhook import WebhookSender
from .notify.webpush import WebPushSender

log = logging.getLogger("rackalert.oncall")

DEFAULT_POLICY_NAME = "Critical alarms"


def ensure_default_policy(db: Session) -> None:
    if db.execute(select(EscalationPolicy.id)).first() is None:
        db.add(EscalationPolicy(name=DEFAULT_POLICY_NAME, priorities=[1]))
        db.commit()


def load_policies(db: Session) -> list[EscalationPolicyDef]:
    rows = db.execute(
        select(EscalationPolicy)
        .options(selectinload(EscalationPolicy.steps))
        .order_by(EscalationPolicy.id)
    ).scalars()
    return [
        EscalationPolicyDef(
            id=p.id,
            name=p.name,
            priorities=frozenset(Priority(x) for x in (p.priorities or [])),
            steps=tuple(EscalationStep(s.user_id, float(s.delay_s), s.label) for s in p.steps),
        )
        for p in rows
    ]


class Dispatcher:
    """Fans a page out to every channel configured for the user (+ global channels)."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        webpush: WebPushSender | None = None,
        ntfy: NtfySender | None = None,
        webhook: WebhookSender | None = None,
        extra_push_hosts: tuple[str, ...] = (),
    ) -> None:
        self.settings = settings
        self.db = db
        if webpush is None and settings.vapid_private_key:
            webpush = WebPushSender(
                settings.vapid_private_key.get_secret_value(), settings.vapid_subject
            )
        if ntfy is None and settings.ntfy_base_url:
            ntfy = NtfySender(settings.ntfy_base_url)
        if webhook is None and settings.webhook_url and settings.webhook_secret:
            webhook = WebhookSender(
                settings.webhook_url, settings.webhook_secret.get_secret_value()
            )
        self.webpush, self.ntfy, self.webhook = webpush, ntfy, webhook
        self.extra_push_hosts = extra_push_hosts

    def deliver(
        self, user_id: int | None, n: Notification, *, global_channels: bool = True
    ) -> list[DeliveryResult]:
        results: list[tuple[str, DeliveryResult, int | None]] = []
        with self.db.SessionLocal() as db:
            user = db.get(User, user_id) if user_id else None
            if user is not None:
                subs = (
                    db.execute(select(PushSubscription).where(PushSubscription.user_id == user.id))
                    .scalars()
                    .all()
                )
                if not subs:
                    results.append(
                        (
                            "webpush",
                            DeliveryResult("webpush", "skipped", "no subscriptions"),
                            user.id,
                        )
                    )
                for sub in subs:
                    if self.webpush is None:
                        res = DeliveryResult("webpush", "skipped", "VAPID keys not configured")
                    else:
                        res = self.webpush.send(sub.endpoint, sub.p256dh, sub.auth, n)
                    if res.status == "sent":
                        sub.last_success_at = utcnow()
                        sub.failures = 0
                    elif res.status == "expired":
                        db.delete(sub)
                    elif res.status == "failed":
                        sub.failures += 1
                    results.append(("webpush", res, user.id))
                if user.ntfy_topic and self.ntfy is not None:
                    results.append(("ntfy", self.ntfy.send(user.ntfy_topic, n), user.id))
            if global_channels:
                if self.ntfy is not None and self.settings.ntfy_topic:
                    results.append(("ntfy", self.ntfy.send(self.settings.ntfy_topic, n), None))
                if self.webhook is not None:
                    results.append(("webhook", self.webhook.send(n), None))
            for channel, res, uid in results:
                db.add(
                    NotificationLog(
                        user_id=uid,
                        channel=channel,
                        tag=n.tag,
                        step_index=n.step_index,
                        status=res.status,
                        detail=res.detail[:500],
                    )
                )
            db.commit()
        return [r for _, r, _ in results]


class OnCallService:
    def __init__(self, settings: Settings, db: Database, runtime, dispatcher: Dispatcher):
        self.settings = settings
        self.db = db
        self.runtime = runtime
        self.dispatcher = dispatcher
        self._lock = threading.RLock()
        self._policies: list[EscalationPolicyDef] = []
        self.engine = EscalationEngine(lambda: self._policies)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="notify")
        self.reload()
        runtime.listeners.append(self.on_events)
        runtime.tickers.append(self.tick)

    def reload(self) -> None:
        with self.db.SessionLocal() as db:
            ensure_default_policy(db)
            policies = load_policies(db)
        with self._lock:
            self._policies = policies

    # -------------------------------------------------------------- engine hooks
    def on_events(self, events: list[AlarmEvent]) -> None:
        with self._lock:
            before = set(self.engine.incidents)
            pages = self.engine.on_events(events, utcnow())
            changed = bool(pages) or before != set(self.engine.incidents)
        self._dispatch(pages)
        if changed:
            self._broadcast_state()

    def tick(self, now: datetime | None = None) -> list[Page]:
        with self._lock:
            pages = self.engine.tick(now or utcnow())
        self._dispatch(pages)
        if pages:
            self._broadcast_state()
        return pages

    def _dispatch(self, pages: list[Page]) -> list[Future]:
        futures = []
        for p in pages:
            n = self._notification_for(p)
            self.runtime.hub.publish(
                {
                    "type": "page",
                    "tag": p.tag,
                    "user_id": p.user_id,
                    "step_index": p.step_index,
                    "label": p.label,
                    "escalated": p.escalated,
                    "at": p.at.isoformat(),
                    "emitted_ts": time.time(),
                }
            )
            futures.append(self._pool.submit(self._safe_deliver, p.user_id, n))
        self.last_futures = futures
        return futures

    def _safe_deliver(self, user_id: int, n: Notification) -> list[DeliveryResult]:
        try:
            return self.dispatcher.deliver(user_id, n)
        except Exception:  # pragma: no cover
            log.exception("delivery failed")
            return []

    def _notification_for(self, p: Page) -> Notification:
        try:
            with self.runtime.lock:
                a = self.runtime.engine.get(p.tag)
                desc, area, value, units = (
                    a.definition.description,
                    a.definition.area,
                    a.last_value,
                    a.definition.units,
                )
        except Exception:
            desc, area, value, units = p.tag, "", None, ""
        label = Priority(p.priority).label.upper()
        prefix = f"ESCALATED ({p.label}) " if p.escalated else ""
        val = f" · {value:g} {units}".rstrip() if isinstance(value, float) and units else ""
        return Notification(
            title=f"{prefix}P{int(p.priority)} {label}: {desc}"[:120],
            body=f"{area}{val}. Unacknowledged – tap to respond.",
            priority=int(p.priority),
            url=self._link(f"/alarms?tag={p.tag}"),
            tag=p.tag,
            step_index=p.step_index,
            escalated=p.escalated,
            ts=time.time(),
        )

    def _link(self, path: str) -> str:
        base = self.settings.public_base_url.rstrip("/")
        return f"{base}{path}" if base else path

    def send_test(self, user_id: int) -> list[DeliveryResult]:
        n = Notification(
            title="RackAlert test alert",
            body="Phone push is working. This is a test – no action needed.",
            priority=2,
            url=self._link("/oncall"),
            tag="test",
            kind="test",
            ts=time.time(),
        )
        return self.dispatcher.deliver(user_id, n, global_channels=False)

    def incidents(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for inc in self.engine.incidents.values():
                out.append(
                    {
                        "tag": inc.tag,
                        "priority": int(inc.priority),
                        "policy": inc.policy.name,
                        "started_at": inc.started_at.isoformat(),
                        "next_due_at": inc.next_due_at.isoformat() if inc.next_due_at else None,
                        "next_step": inc.next_index if not inc.exhausted else None,
                        "pages": [
                            {
                                "step_index": pg.step_index,
                                "user_id": pg.user_id,
                                "label": pg.label,
                                "at": pg.at.isoformat(),
                            }
                            for pg in inc.pages
                        ],
                    }
                )
            return out

    def _broadcast_state(self) -> None:
        self.runtime.hub.publish(
            {"type": "escalations", "incidents": self.incidents(), "emitted_ts": time.time()}
        )

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
