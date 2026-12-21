"""Signed outbound webhook.

Headers:
    X-RackAlert-Timestamp: unix seconds
    X-RackAlert-Signature: sha256=<hex HMAC-SHA256(secret, f"{timestamp}.{body}")>

Receivers should reject timestamps older than 5 minutes (replay) and compare the
signature in constant time; see :func:`verify_signature`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import httpx

from .base import DeliveryResult, Notification


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify_signature(
    secret: str,
    timestamp: str,
    body: bytes,
    signature: str,
    max_age_s: int = 300,
    now: float | None = None,
) -> bool:
    now = time.time() if now is None else now
    try:
        if abs(now - int(timestamp)) > max_age_s:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


class WebhookSender:
    def __init__(self, url: str, secret: str, client: httpx.Client | None = None) -> None:
        self.url = url
        self.secret = secret
        self.client = client or httpx.Client(timeout=10)

    def send(self, n: Notification) -> DeliveryResult:
        body = json.dumps({"type": f"rackalert.{n.kind}", **n.payload()}, sort_keys=True).encode()
        ts = str(int(time.time()))
        try:
            r = self.client.post(
                self.url,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-RackAlert-Timestamp": ts,
                    "X-RackAlert-Signature": sign(self.secret, ts, body),
                },
            )
        except httpx.HTTPError as e:
            return DeliveryResult("webhook", "failed", str(e)[:300])
        if r.status_code >= 400:
            return DeliveryResult("webhook", "failed", f"HTTP {r.status_code}")
        return DeliveryResult("webhook", "sent", f"HTTP {r.status_code}")
