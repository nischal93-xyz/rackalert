"""Web Push (RFC 8030 / RFC 8291 aes128gcm / RFC 8292 VAPID) via pywebpush."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from .base import DeliveryResult, Notification

# Push services used by Chrome/Android, Firefox, Safari/iOS (16.4+ installed PWA), Edge.
DEFAULT_PUSH_HOSTS = (
    "fcm.googleapis.com",
    ".push.services.mozilla.com",
    "web.push.apple.com",
    ".notify.windows.com",
)


def endpoint_allowed(endpoint: str, extra_hosts: tuple[str, ...] = ()) -> bool:
    """Only send to well-known push services over HTTPS (prevents SSRF via a crafted
    subscription endpoint)."""
    try:
        u = urlsplit(endpoint)
    except ValueError:
        return False
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        return False
    host = u.hostname.lower()
    for allowed in DEFAULT_PUSH_HOSTS + tuple(extra_hosts):
        if allowed.startswith(".") and (host.endswith(allowed) or host == allowed[1:]):
            return True
        if host == allowed:
            return True
    return False


class WebPushSender:
    def __init__(self, private_key: str, subject: str, session=None) -> None:
        self.private_key = private_key
        self.subject = subject
        self.session = session

    def send(self, endpoint: str, p256dh: str, auth: str, n: Notification) -> DeliveryResult:
        from pywebpush import WebPushException, webpush

        urgency = "high" if n.priority <= 2 else "normal"
        try:
            resp = webpush(
                subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data=json.dumps(n.payload()),
                vapid_private_key=self.private_key,
                vapid_claims={"sub": self.subject},
                ttl=600 if n.priority == 1 else 3600,
                headers={"Urgency": urgency},
                requests_session=self.session,
                timeout=10,
            )
            code = getattr(resp, "status_code", 201)
            return DeliveryResult("webpush", "sent", f"HTTP {code}")
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):
                return DeliveryResult("webpush", "expired", f"HTTP {code}")
            return DeliveryResult("webpush", "failed", f"HTTP {code}: {e}"[:300])
        except Exception as e:  # network errors etc.
            return DeliveryResult("webpush", "failed", str(e)[:300])
