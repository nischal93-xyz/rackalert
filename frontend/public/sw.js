/* RackAlert service worker: Web Push alarm notifications + app shell caching.
 * Push payload (JSON) is produced by backend/rackalert/notify/base.py:Notification. */
const VERSION = "rackalert-v1";
const SHELL = ["/", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).catch(() => undefined));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
  );
  self.clients.claim();
});

// Network-first for navigations (never serve stale alarm state), no caching of /api.
self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET" || new URL(req.url).pathname.startsWith("/api/")) return;
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/")));
  }
});

const PRIORITY_LABEL = { 1: "Critical", 2: "High", 3: "Medium", 4: "Low" };

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: "RackAlert", body: event.data ? event.data.text() : "" };
  }
  const priority = Number(data.priority || 3);
  const title = data.title || `RackAlert ${PRIORITY_LABEL[priority] || ""} alarm`;
  const options = {
    body: data.body || "",
    tag: data.tag || "rackalert",            // collapse repeats of the same alarm
    renotify: true,                          // ...but still buzz on escalation
    requireInteraction: priority === 1,      // Critical stays on screen until handled
    icon: "/icons/icon-192.png",
    badge: "/icons/badge-72.png",
    vibrate: priority === 1 ? [300, 120, 300, 120, 600] : [200, 100, 200],
    timestamp: data.ts ? Math.round(data.ts * 1000) : Date.now(),
    data: { url: data.url || "/alarms", tag: data.tag, priority, kind: data.kind },
    actions: data.kind === "test" ? [] : [{ action: "open", title: "Open alarm" }],
  };
  event.waitUntil(
    (async () => {
      await self.registration.showNotification(title, options);
      // Tell open app windows so they can flash the in-app banner immediately.
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      wins.forEach((w) => w.postMessage({ type: "push", payload: data }));
    })()
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/alarms", self.location.origin);
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const w of wins) {
        if (new URL(w.url).origin === target.origin) {
          await w.focus();
          w.postMessage({ type: "navigate", url: target.pathname + target.search });
          return;
        }
      }
      await self.clients.openWindow(target.href);
    })()
  );
});

// Browsers may rotate subscriptions; ask the open app to re-register.
self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil(
    self.clients.matchAll({ type: "window" }).then((wins) =>
      wins.forEach((w) => w.postMessage({ type: "resubscribe" }))
    )
  );
});
