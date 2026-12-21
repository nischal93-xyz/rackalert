"""ntfy (https://ntfy.sh or self-hosted) publisher."""

from __future__ import annotations

import httpx

from .base import DeliveryResult, Notification

NTFY_PRIORITY = {1: "5", 2: "4", 3: "3", 4: "2"}
NTFY_TAGS = {1: "rotating_light", 2: "warning", 3: "large_orange_diamond", 4: "information_source"}


class NtfySender:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=10)

    def send(self, topic: str, n: Notification) -> DeliveryResult:
        # Header values must be latin-1; keep the title ASCII-safe.
        title = n.title.encode("ascii", "replace").decode()
        try:
            r = self.client.post(
                f"{self.base_url}/{topic}",
                content=n.body.encode(),
                headers={
                    "Title": title,
                    "Priority": NTFY_PRIORITY.get(n.priority, "3"),
                    "Tags": NTFY_TAGS.get(n.priority, ""),
                    # ntfy needs an absolute link; omit it when only a relative path is known
                    **({"Click": n.url} if n.url.startswith(("http://", "https://")) else {}),
                },
            )
        except httpx.HTTPError as e:
            return DeliveryResult("ntfy", "failed", str(e)[:300])
        if r.status_code >= 400:
            return DeliveryResult("ntfy", "failed", f"HTTP {r.status_code}")
        return DeliveryResult("ntfy", "sent", f"HTTP {r.status_code}")
