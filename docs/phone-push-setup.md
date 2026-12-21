# Getting real alarm notifications on your phone

RackAlert sends standard **Web Push** (RFC 8030 + VAPID, RFC 8292) to the browser or the installed
PWA. No app store, no vendor SDK. This guide covers the three ways to test on a real phone.

> Browsers only allow service workers and push on a **secure context**: `https://…` or
> `http://localhost`. A phone opening `http://192.168.x.x:3000` is *not* a secure context, so push
> (and the install prompt) will not appear. Use one of the HTTPS options below.

## 0. Prerequisites

```bash
python3 scripts/bootstrap_dev.py   # generates the VAPID key pair into .env
docker compose up --build
```

`RACKALERT_VAPID_PUBLIC_KEY` / `RACKALERT_VAPID_PRIVATE_KEY` must be set (the bootstrap script does
this). **On-call → Phone notifications** shows *Server Web Push: Configured* when they are.
Set `RACKALERT_PUBLIC_BASE_URL` to the URL your phone uses so tapping a notification opens the
right alarm.

## Option A: HTTPS tunnel (fastest, works on mobile data)

Built in: `./scripts/phone-demo.sh` (or `scripts\phone-demo.ps1` on Windows) runs the stack with
the `tunnel` compose profile, which starts a free Cloudflare *quick tunnel* (no account) and prints
the `https://….trycloudflare.com` link.

Any other HTTPS tunnel that forwards to `localhost:3000` works, for example Cloudflare Tunnel
(`cloudflared tunnel --url http://localhost:3000`) or Tailscale Funnel
(`tailscale funnel 3000`). Open the printed `https://…` URL on the phone.

Keep `RACKALERT_COOKIE_SECURE=true` (the default). Tunnels expose the app publicly, so use a strong
password and enable 2FA before sharing the URL, and stop the tunnel when you're done.

## Option B: LAN HTTPS with the bundled Caddy profile

```bash
docker compose --profile https up --build     # https://<your-computer-LAN-IP>:8443
```

Caddy issues a certificate from its own local CA. Phones will warn until you trust that CA:

```bash
docker compose cp https:/data/caddy/pki/authorities/local/root.crt ./rackalert-local-ca.crt
```

- **iPhone:** AirDrop/email the `.crt` → Settings → *Profile Downloaded* → Install → then
  Settings → General → About → Certificate Trust Settings → enable full trust.
- **Android:** Settings → Security → Encryption & credentials → Install a certificate → CA
  certificate.

Remove the CA from the phone when you're finished testing.

## Install the PWA and subscribe

| Platform | Steps |
|---|---|
| **Android (Chrome, Edge, Firefox)** | Open the HTTPS URL → sign in → *Install app* / *Add to Home screen* (optional on Android) → **On-call → Enable phone push** → allow notifications → **Send test alert**. |
| **iPhone / iPad (iOS/iPadOS 16.4+)** | Open the URL in **Safari** → Share → **Add to Home Screen** → open RackAlert *from the home-screen icon* (push only works in the installed web app) → sign in → **On-call → Enable phone push** → Allow → **Send test alert**. |
| **Desktop (Chrome, Edge, Firefox, Safari 16+)** | `http://localhost:3000` works directly → On-call → Enable phone push. |

What you should see:

- The test alert arrives within a few seconds, even with the app closed.
- **P1 Critical** alarms use `Urgency: high`, stay on screen (`requireInteraction` where the
  platform supports it) and vibrate longer. Repeat pages for the same alarm replace the previous
  notification (`tag`) but still alert (`renotify`), so escalations are not silent.
- Tapping a notification opens `/alarms?tag=<alarm>` with the detail sheet ready to acknowledge.
- **On-call → Recent deliveries** shows `webpush · sent` per attempt. `skipped: no subscriptions`
  means this user has no device registered. Expired subscriptions (HTTP 404/410) are pruned
  automatically.

### Troubleshooting

| Symptom | Fix |
|---|---|
| *Enable phone push* is greyed out | Not a secure context, or the browser lacks Push API. Use HTTPS. On iOS, open the home-screen app, not Safari. |
| Permission shows *Blocked* | Re-enable notifications for the site in browser / OS settings. |
| `webpush · failed HTTP 403` in the log | The VAPID key pair changed after subscribing. Disable and re-enable push on the device. |
| Notifications arrive late on Android | Battery optimisation. Exempt the browser/PWA, or use ntfy (below). |
| Nothing on iOS lock screen | Settings → Notifications → RackAlert → allow Lock Screen + Time Sensitive. |

## Option C: ntfy (no HTTPS needed on the RackAlert side)

[ntfy](https://ntfy.sh) is a separate push app (Android/iOS) that subscribes to a topic.

1. Set `RACKALERT_NTFY_BASE_URL=https://ntfy.sh` (or your self-hosted ntfy) in `.env` and restart
   the API.
2. In RackAlert: **On-call → ntfy topic** → enter a long, unguessable topic name → Save.
3. In the ntfy app, subscribe to the same topic.
4. **Send test alert** (per-user ntfy topics are included in alarm pages; the test button covers Web Push).

Optionally set `RACKALERT_NTFY_TOPIC` for a team-wide topic that receives every page.
Public ntfy.sh topics are readable by anyone who knows the name; self-host ntfy with access
control for anything beyond a demo.

## Signed webhook (Slack bridge, PagerDuty, Opsgenie…)

Set `RACKALERT_WEBHOOK_URL`; the bootstrap script already generated `RACKALERT_WEBHOOK_SECRET`.
Every page is POSTed as JSON with:

```
X-RackAlert-Timestamp: <unix seconds>
X-RackAlert-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>
```

Verify with `rackalert.notify.webhook.verify_signature()` (constant-time compare, rejects
timestamps older than 5 minutes).
