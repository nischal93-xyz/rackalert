# RackAlert

[![CI](https://github.com/nischal93-xyz/rackalert/actions/workflows/ci.yml/badge.svg)](https://github.com/nischal93-xyz/rackalert/actions/workflows/ci.yml)

**Open-source, mobile-first alarm notification platform for data center and industrial HMIs.**
A real-time companion app to a (simulated) BMS / EPMS / SCADA system: ISA-18.2 alarm lifecycle,
on-call escalation, phone push via an installable PWA, and two-factor *double verification* for
safety-critical actions.

**At a glance:** FastAPI · Next.js · MQTT · PostgreSQL · Docker Compose. 180+ backend tests plus
Playwright E2E run in CI, and an injected fault reaches the HMI in about 130 ms or less.

> Everything in this repository uses **100 % synthetic facility data** (a fictional two-hall site
> called `SITE-A`). There are no real site names, IP addresses, vendor configs or screenshots of
> production systems.

| Alarm queue (phone) | Alarm detail + 2FA ack | HMI overview (desktop, dark) |
|---|---|---|
| ![queue](docs/screenshots/alarms-phone-light.png) | ![detail](docs/screenshots/alarm-detail-phone-dark.png) | ![hmi](docs/screenshots/hmi-desktop-dark.png) |

## What it does

- **Simulator → MQTT → alarm engine.** A synthetic plant (CRAC units, liquid-cooling CDU, UPS,
  PDUs, AHU, leak-detection ropes, Modbus/BACnet gateways) publishes telemetry to Eclipse
  Mosquitto (QoS 1). Faults can be injected live from the UI, REST, or CLI.
- **ISA-18.2 lifecycle.** `Normal → Active Unacked → Active Acked → Normal`, or
  `Active Unacked → Cleared Unacked → (ack) → Normal`, plus `Shelved` with a mandatory reason and
  expiry. Deadband hysteresis, on/off delays and chatter suppression keep nuisance alarms out.
- **Escalation rosters.** `Primary → 30 s → Backup → 60 s → Manager` until someone acknowledges.
- **Phone notifications.** Standard Web Push (VAPID) to the installed PWA on Android or iOS 16.4+,
  no app store. Optional `ntfy` topic and HMAC-signed webhook. In-app flashing banner.
- **Double verification.** Argon2id passwords + TOTP (RFC 6238). Acknowledging, shelving or
  silencing a **P1 Critical** alarm, and any roster change, requires a fresh 2FA code, and the
  action lands in a hash-chained, append-only audit trail.

## Architecture

```mermaid
flowchart LR
  subgraph Field["Field layer (simulated)"]
    SIM["Facility simulator<br/>CRAC · CDU · UPS · PDU · AHU<br/>leak ropes · Modbus/BACnet GW"]
    FAULT["Fault injection<br/>REST :8100 · CLI"]
  end
  FAULT --> SIM
  SIM -- "rackalert/telemetry/&lt;point&gt;<br/>JSON, QoS 1" --> MQ[("Eclipse Mosquitto<br/>auth + ACL")]

  subgraph API["FastAPI (Python 3.12)"]
    RT["Alarm runtime<br/>ISA-18.2 state machines<br/>deadband · delays · chatter"]
    ESC["Escalation engine<br/>roster steps + timers"]
    AUTH["Auth · TOTP · step-up<br/>sessions · rate limits"]
    HUB["SSE hub"]
    NOTIF["Notifier<br/>Web Push · ntfy · webhook"]
  end
  MQ -- subscribe --> RT
  RT -- "rackalert/alarms/&lt;tag&gt;" --> MQ
  RT --> ESC --> NOTIF
  RT --> HUB
  AUTH --- RT
  RT -. historian .-> DB[("PostgreSQL<br/>users · sessions · audit (hash-chained)<br/>alarm events · roster · push subs")]
  AUTH -.-> DB

  subgraph Client["Next.js PWA (shadcn/ui, Carbon tokens)"]
    UI["Alarm banner & queue<br/>detail sheet · HMI grid<br/>on-call · security"]
    SW["Service worker"]
  end
  HUB -- "SSE /api/stream" --> UI
  UI -- "REST /api/* (cookie + CSRF + step-up code)" --> AUTH
  NOTIF -- "VAPID push" --> PS["Browser push service<br/>FCM · APNs · Mozilla"] --> SW
  NOTIF -- HTTPS --> NTFY["ntfy / webhook"]
```

**Latency measured in this repo (Docker Compose stack):** fault injection → alarm event back on
MQTT p50 **11 ms** (`rackalert-sim latency`, 5 runs, max 55 ms); fault injection → HMI tile turns
red in the browser **70–130 ms** (Playwright, desktop and phone viewports). Target was < 2 s.

## Quick start

Requirements: Docker with Compose v2, Python 3 (only to generate secrets).

```bash
python3 scripts/bootstrap_dev.py     # writes .env with fresh secrets (never committed)
docker compose up --build            # db, mosquitto, api, simulator, web
open http://localhost:3000
```

1. **Create an account.** The first account becomes `admin`; you are prompted to enable 2FA.
2. **Scan the QR code** with any authenticator app and save the 10 recovery codes.
3. Open **Overview** → *Simulator fault injection* → choose *Water on leak-detection rope* →
   **Inject**. The tile turns red, the banner flashes, and the alarm appears in the queue.
4. Tap the alarm → **Acknowledge** → enter your 6-digit code. Check **Security → Audit trail**.
5. **On-call** → add yourself as Primary (2FA again) → **Enable phone push** → **Send test alert**.
   For a real phone you need HTTPS; see [docs/phone-push-setup.md](docs/phone-push-setup.md).

### See it on your phone (free HTTPS link, no accounts)

```bash
./scripts/phone-demo.sh                                   # macOS / Linux
powershell -ExecutionPolicy Bypass -File scripts\phone-demo.ps1   # Windows
```

This starts the stack plus a Cloudflare quick tunnel and prints an `https://….trycloudflare.com`
link. Open it on your phone, create an account, set up 2FA, then **On-call → Enable phone push →
Send test alert** (on iPhone, first *Add to Home Screen* and open it from there). The link changes
each time the tunnel restarts and is public while it runs, so stop it with
`docker compose --profile tunnel down` when you're done.

### Host it permanently for free (fixed HTTPS link for friends)

[docs/free-server.md](docs/free-server.md) walks through an Oracle Cloud Always Free VM:
paste [`deploy/cloud-init.sh`](deploy/cloud-init.sh) when creating the VM, open ports 80/443,
and about 15 minutes later RackAlert is live at `https://<public-ip>.sslip.io` with a real
Let's Encrypt certificate. Signup is gated by an invite code you choose.

### Fault injection from the CLI

```bash
docker compose exec simulator rackalert-sim catalog
docker compose exec simulator rackalert-sim inject ups_on_battery PLANT-UPS-A
docker compose exec simulator rackalert-sim list
docker compose exec simulator rackalert-sim clear all
docker compose exec api rackalert-sim --mqtt-host mosquitto latency --runs 5   # inject → alarm-event latency
```

### Quick dev without Docker (SQLite, embedded simulator)

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
python3 ../scripts/bootstrap_dev.py --out .env
cat >> .env <<'ENV'
RACKALERT_DATABASE_URL=sqlite:///./rackalert.db
RACKALERT_MQTT_ENABLED=false
RACKALERT_EMBEDDED_SIMULATOR=true
ENV
.venv/bin/uvicorn rackalert.app:create_app --factory --port 8000
# second terminal
cd frontend && npm ci && npm run dev        # http://localhost:3000, /api proxied to :8000
```

## Tests

| Suite | Command | Result at last run |
|---|---|---|
| Backend unit + integration (SQLite) | `cd backend && pytest` | 183 passed, 1 skipped |
| Same suite on PostgreSQL 17 | `RACKALERT_TEST_DATABASE_URL=postgresql+psycopg://… pytest` | 183 passed, 1 skipped |
| MQTT integration (real Mosquitto) | `RACKALERT_TEST_MQTT_HOST=localhost pytest -m mqtt` | passed |
| Frontend types + build | `cd frontend && npx tsc --noEmit && npm run build` | clean |
| Playwright E2E (desktop + phone) | `cd e2e && npx playwright test` | 4 passed |

CI runs all of the above on every push ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

## Simulated vs. real field integration

RackAlert is honest about what is simulated. **Only the field layer is fake**; everything from
the MQTT topic onward is the code you would run against a real plant.

| Layer | In this repo | In a real facility |
|---|---|---|
| Field devices | Python process model with fault scenarios | CRAC/CDU controllers, UPS, PDUs, leak panels |
| Field protocols | Not spoken; the simulator publishes JSON straight to MQTT | Modbus TCP/RTU, BACnet/IP, SNMP |
| Protocol gateway | — | An edge gateway or SCADA that polls devices and publishes to MQTT |
| Message bus | Mosquitto, QoS 1, auth + ACL | Same, ideally with TLS (port 8883) and per-device credentials |
| Alarm engine, escalation, push, 2FA, audit | Real | Real |

**Connecting a real source.** Anything that can publish this payload to
`rackalert/telemetry/<point>` works:

```json
{"point": "DH1-CRAC-01.SupplyTemp", "value": 23.4, "quality": "good", "ts": 1767225600.123}
```

- **Inductive Automation Ignition:** use the MQTT Transmission module (Sparkplug B) plus a small
  bridge that maps Sparkplug metrics to the payload above, or an Ignition Gateway Event Script
  that publishes JSON on tag change. Map Ignition's tag quality to `good`/`bad`.
- **Modbus TCP:** a poller such as Node-RED (`node-red-contrib-modbus`), Telegraf
  (`inputs.modbus` → `outputs.mqtt`) or a few lines of `pymodbus` publishing on change.
- **BACnet/IP:** BACnet → MQTT gateways, Node-RED BACnet nodes, or `BAC0` in Python.
- Point ids and alarm limits live in `backend/rackalert/catalog.py`. For a real site you would
  load them from your alarm philosophy / master alarm database (ISA-18.2 §6) instead.

What you **must** add before production: TLS on MQTT, per-gateway broker credentials, the alarm
rationalisation that sets real priorities and limits, persistence of alarm runtime state across
restarts (currently re-derived from live telemetry), and a horizontal-scaling story for the
in-process rate limiter and SSE hub. RackAlert is a notification companion, **not** a safety
instrumented system; it must never be the only path for a life-safety alarm.

## Documentation

- [docs/phone-push-setup.md](docs/phone-push-setup.md): getting real notifications on iPhone / Android (HTTPS, PWA install, ntfy)
- [docs/security-model.md](docs/security-model.md): threat model, auth, 2FA, step-up, audit trail
- [docs/design-system.md](docs/design-system.md): tokens, components, accessibility, visual audit
- [OVERNIGHT_NOTES.md](OVERNIGHT_NOTES.md): build log, architecture decisions, cut scope, test results

## Repository layout

```
backend/   FastAPI app, alarm domain, simulator, notifiers, tests (pytest)
frontend/  Next.js PWA (App Router, Tailwind v4, shadcn/ui-style components), service worker
e2e/       Playwright tests + visual-audit script
mosquitto/ broker config, ACL, credential entrypoint
scripts/   bootstrap_dev.py (secret generation)
docs/      guides and screenshots
```

## License & credits

MIT. Built by **Nischal** ([@nischal93-xyz](https://github.com/nischal93-xyz)).
