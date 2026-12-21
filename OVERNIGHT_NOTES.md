# RackAlert — Overnight Build Notes

Author: Nischal (`nischal93-xyz`)

## Executive summary

**All seven slices are done and green.** RackAlert is a working, installable PWA that turns
synthetic data center telemetry into ISA-18.2 alarms, pages an on-call roster by Web Push, and
requires a fresh TOTP code before anyone can acknowledge, shelve or silence a Critical alarm or
change the roster.

| What | Result |
|---|---|
| `docker compose up --build` | Postgres 17, Mosquitto 2, API, simulator, Next.js PWA: all 5 healthy |
| Backend tests (pytest) | **184 passed** with a real broker; 183 + 1 skipped without; same on PostgreSQL 17 |
| Playwright E2E (desktop 1280×800 + phone 390×844) | **4/4 passed**, repeatable on a shared stack |
| Fault inject → HMI tile red in browser | **62–128 ms** (target < 2 s) |
| Fault inject → alarm event on MQTT (compose) | **p50 11 ms**, max 55 ms (`rackalert-sim latency`, 5 runs) |
| Frontend | `tsc` clean, `next build` clean, visual audit: 20 screenshots, light + dark |
| CI | `.github/workflows/ci.yml`: lint, pytest (SQLite + Postgres + Mosquitto), typecheck/build, compose + Playwright |

**Key architecture choices:** a pure, clock-injected alarm domain (easy to prove correct); one
FastAPI process that owns the alarm runtime, SSE hub and escalation engine; MQTT QoS 1 with
authenticated, ACL-restricted clients; opaque server-side sessions; step-up via a single 428 →
dialog → retry pattern; hash-chained, trigger-protected audit log; shadcn/ui components on IBM
Carbon tokens with ISA-101 colour discipline.

**Cut scope / honest gaps:**
- Delivery to a *real* phone could not be exercised from the sandbox (push services are not
  reachable from it). Encryption/VAPID headers are tested against pywebpush; follow
  `docs/phone-push-setup.md` to verify on a device.
- Alarm runtime state is in memory: after an API restart conditions are re-derived from live
  telemetry and unacked alarms re-annunciate. History and audit persist.
- Single API replica: in-process rate limiter and SSE hub (Redis needed to scale out).
- No Alembic migrations (`create_all` at start-up). No MQTT TLS in the dev compose file.
- shadcn components hand-written in shadcn's structure (CLI registry unreachable from sandbox).
- No GitHub repository was created and nothing was pushed; the repo exists locally with one
  commit per slice.

## Slice log

### Slice 1 — Alarm domain & ISA-18.2 state machine
- `backend/rackalert/domain/` is pure Python (no I/O, no clock). Every operation takes `now`
  explicitly, so the whole lifecycle is deterministic and unit-testable.
- States: `normal`, `active_unacked`, `active_acked`, `cleared_unacked`, `shelved`.
- Anti-nuisance: deadband hysteresis (HIGH/LOW), on/off delay debounce, chatter detection
  (N activations in a sliding window → annunciation suppressed until a quiet window passes).
- Shelving needs a reason (≥3 chars) and a bounded duration (`max_shelve_s`, default 8 h);
  on expiry/unshelve an alarm whose condition is still active returns to `active_unacked`
  and is re-annunciated (ISA-18.2 return-to-service behaviour).
- "Silence" mutes annunciation (push/banner) for a bounded time without acknowledging.
- `StepUpPolicy`: ack/shelve/unshelve/silence on P1 Critical and every roster edit need step-up 2FA.
- Choice: dataclasses (not Pydantic) for the hot domain path; Pydantic is used at the API edge.
- Tests: `tests/test_domain_alarm.py` — 68 passed.

### Slice 2 — Auth, 2FA & step-up security
- Argon2id via `argon2-cffi` (RFC 9106 profile t=3, m=64 MiB, p=4; tests use tiny params).
  Unknown users are verified against a dummy hash to equalise timing; hashes are upgraded on
  login when parameters change.
- Sessions: opaque 256-bit token in an `HttpOnly; Secure; SameSite=Lax` cookie, only its
  SHA-256 stored. 8 h idle + 24 h absolute expiry, per-session revoke, list of active sessions.
  `SameSite=Lax` (not Strict) so a tap on a push notification opens the app signed-in; CSRF is
  covered by a double-submit token (`ra_csrf` cookie, `SameSite=Strict`, echoed in `X-CSRF-Token`).
- TOTP (RFC 6238, SHA-1/6 digits/30 s, ±1 step drift). Secrets are Fernet-encrypted at rest.
  **Replay protection:** the last accepted time-step is stored per user and any code for a
  step ≤ that is rejected (`code_replayed`) — enrollment, login and step-up share the counter.
  5 failed codes → 5 min 2FA lockout. Enabling 2FA revokes every other (password-only) session.
- 10 single-use recovery codes (50-bit, SHA-256 digests; shown once).
- Step-up: `enforce_step_up()` returns 428 `step_up_required` → client prompts for a code → the
  same request is retried with `code`. Accounts without 2FA get 403 `2fa_enrollment_required`
  for Critical actions, which forces on-call staff to enrol.
- Rate limits: 5 logins/min per (IP, email), 30/min per IP, in-process sliding window.
  Cut scope: single API replica, so no Redis; documented in security model.
- Audit trail: hash-chained rows (`prev_hash`, `entry_hash`), `/api/audit/verify` walks the
  chain. UPDATE/DELETE blocked by ORM hooks and DB triggers (SQLite + PostgreSQL incl. TRUNCATE).
- Schema is created with `metadata.create_all` at startup. Cut scope: Alembic migrations.
- `scripts/bootstrap_dev.py` writes `.env` from `.env.example` with fresh Fernet, VAPID, webhook,
  Postgres and MQTT secrets.
- Tests: 119 passed (68 domain + 51 auth/2FA/step-up/audit).

### Slice 3 — MQTT broker + data center simulator
- `rackalert/catalog.py`: fictional "SITE-A" — 2 data halls, 4 CRAC, 8 rack-row inlet sensors,
  liquid-cooling CDU manifold, 2 UPS, 4 PDU, AHU, 6 leak-rope zones, Modbus TCP + BACnet/IP
  gateways. 47 points, 47 alarm definitions, 17 of them P1 (leak / UPS on battery / PDU trip / CDU flow loss /
  CRAC HIHI are P1). A test asserts the nominal plant raises **zero** alarms over 300 s (no
  nuisance alarms) and that no IP-address-like strings exist in the catalog.
- Simulator: first-order + Gaussian-noise process model, 9 fault scenarios (leak, CRAC fan fail
  incl. hall-wide rack inlet rise, high supply temp, UPS on battery with SOC drain, PDU trip,
  AHU fan, filter clog, CDU flow loss, gateway comm loss → served points go `bad` quality and the
  engine holds last state). Injection wakes the loop for an immediate publish.
- Transport: `rackalert/telemetry/<point>` JSON, QoS 1. Broker requires username/password
  (password file generated from env at container start) and an ACL: the simulator can only
  write telemetry; the API reads telemetry and publishes `rackalert/alarms/<tag>` events.
  Verified manually: anonymous rejected, a forged `alarms/` publish from the sim user is dropped.
- Fault injection: simulator REST (`/faults`, token-protected), CLI `rackalert-sim
  inject|clear|list|catalog|latency`, and `/api/sim/*` (engineer role, audited) which either
  drives an embedded simulator or proxies to the standalone one.
- Embedded mode (`RACKALERT_EMBEDDED_SIMULATOR=true`, MQTT off) runs the simulator inside the API
  for a zero-dependency SQLite dev loop.
- Alarm API: queue with priority/state/area/unacked filters, detail with 5-min trend + historian,
  ack / shelve / unshelve / silence. Requests are dry-run on a copy of the alarm first so an
  invalid action never burns a 2FA code. SSE `/api/stream` (snapshot + live alarm/telemetry).
- Measured: inject → SSE alarm event **≈49 ms** through real Mosquitto (eclipse-mosquitto:2);
  embedded-mode test asserts < 1 s.
- Cut scope: alarm runtime state is in memory; on API restart the engine re-derives conditions
  from live telemetry (unacked alarms re-annunciate). History/audit are persisted.
- Tests: 159 passed (incl. MQTT integration against a real broker, skipped when none is set).

### Slice 4 — Escalation engine & real-time phone push
- `domain/escalation.py`: pure engine. A policy = priorities + ordered steps
  (`Primary → +30 s → Backup → +60 s → Manager`). Annunciated entry into Active Unacked
  (activation, unshelve, shelve expiry) opens an incident and pages step 0; `tick()` pages the
  next step when due. Any exit from Active Unacked (ack, clear, shelve) or a silence ends it.
  Chattering (non-annunciated) activations never page.
- Roster editing (`PUT /api/roster/{id}`) is admin-only, needs step-up 2FA, and writes a
  before/after diff to the audit trail. Role changes are step-up protected too.
- Channels: Web Push (pywebpush, aes128gcm + VAPID, `Urgency: high` for P1/P2, TTL 10 min for
  P1), per-user ntfy topic + optional global ntfy topic, HMAC-SHA256 signed webhook
  (`X-RackAlert-Timestamp` / `X-RackAlert-Signature`, 5-min replay window, verifier included).
  Every attempt is written to `notification_log`; 404/410 subscriptions are pruned.
- SSRF guard: push subscription endpoints must be HTTPS on a known push service
  (FCM, Mozilla, Apple, WNS); arbitrary URLs are refused.
- Service worker `frontend/public/sw.js`: shows notifications (Critical uses
  `requireInteraction` and a longer vibration), collapses by alarm tag with `renotify` on
  escalation, focuses/opens the alarm on tap, relays pushes to open windows for the in-app
  flash banner, handles `pushsubscriptionchange`. Manifest + generated icons (192/512/maskable,
  badge, apple-touch) make it installable on Android and iOS 16.4+ home screens.
- SSE now also carries `page` and `escalations` events.
- Delivery runs on a 4-thread pool so slow push services never block alarm ingestion.
- Not verifiable in this sandbox: delivery to a real phone (outbound push hosts are blocked
  here). The crypto/headers path is exercised against pywebpush with a fake HTTP session; see
  `docs/phone-push-setup.md` (Slice 7) for the manual phone test.
- Tests: 184 passed.

### Slice 5 — Mobile-first HMI & alarm console
- Next.js 16 (App Router) + React 19 + TypeScript + Tailwind v4. `/api/*` is rewritten to FastAPI
  so the session cookie stays first-party and SSE needs no CORS (`compress: false` so the stream
  is never gzip-buffered).
- **Design system (per the project design brief):** shadcn/ui component contract on Radix primitives,
  styled with IBM Carbon tokens (Gray 10 / Gray 100 themes, 2 px radius, 1 px borders, line tabs,
  IBM Plex Sans/Mono self-hosted via `@fontsource`) and ISA-101 restraint: grey when normal, hue
  only for alarm priority/status. Priority is double-coded (P-number + shape ◆▲■●), unacked alarms
  blink at 1 Hz (off under `prefers-reduced-motion`), all numbers `tabular-nums`.
  Light/dark via `next-themes` with `disableTransitionOnChange`.
- Cut scope: the shadcn CLI could not reach ui.shadcn.com from the build sandbox, so the 15 shadcn
  components used were written by hand following the shadcn source structure (cva + Radix + `cn`).
- Screens: Alarm queue (filters: priority, state, area, unacked-only; dense table ≥ md, stacked
  cards on phones), one-tap Alarm Detail sheet (bottom drawer on phones, right panel on desktop:
  live sparkline with setpoint, location, history, Ack / Shelve with mandatory reason / Silence,
  2FA prompt for P1), HMI overview grid (halls, rack rows, CRAC, PDU, leak zones, CDU, UPS, AHU,
  gateways; bad-quality values dashed with "?"), On-call (enable push, test alert, ntfy topic,
  escalation policy editor with step-up save, live escalations, delivery log), Security (QR
  enrollment, recovery codes shown once with copy/download, sessions, filtered audit trail with
  chain-verification badge). Persistent Active Alarms banner with flash + `role=alert`.
- Step-up UX: any request answering 428 `step_up_required` opens one shared dialog, then retries
  with the code; wrong / replayed codes keep the dialog open with a specific message.
- Verified: `tsc` clean, `next build` clean, first visual pass at 1280×800 and 390×844 in light and
  dark (`e2e/visual-audit.mjs`); fixed card overflow on phones, HMI value wrapping, session labels.

### Slice 6 — E2E verification & Docker packaging
- `docker compose up --build` boots **PostgreSQL 17, Mosquitto 2, API, simulator, Next.js PWA**;
  all five report healthy (healthchecks on every service; API waits for DB + broker health).
  Optional `--profile https` adds a Caddy front door with an internal CA for LAN phone testing.
- Images: non-root users, `python:3.12-slim` (API and simulator share one image), Next.js
  standalone on `node:22-alpine`. Optional `extra_ca` BuildKit secret for TLS-inspecting proxies
  (needed in this sandbox; nothing environment-specific is baked into the images).
- Playwright (`e2e/tests/critical-flow.spec.ts`), desktop 1280×800 and phone 390×844 projects:
  sign up → enable 2FA via QR/secret → inject P1 leak → HMI tile turns P1 → open detail from the
  tile → Ack → step-up dialog rejects a wrong code, accepts a fresh TOTP → audit trail shows
  `alarm.acknowledge` with the 2FA mark and an intact hash chain → clear → alarm back to Normal.
  Second test: sign-out then sign-in requires the TOTP code.
- Trick worth knowing: tests use the TOTP code for the **next** 30 s step (inside the ±1 drift
  window) so several confirmations can run back-to-back without sleeping and without tripping
  replay protection.
- **Results against the compose stack: 4/4 passed; inject → HMI P1 tile 70 ms (desktop),
  128 ms (phone)** — requirement was < 2 s.
- Backend suite also run against PostgreSQL 17 (`RACKALERT_TEST_DATABASE_URL`): 183 passed,
  1 skipped (MQTT test without broker), so the PG audit triggers are exercised too.
- Fixed during this slice: sign-out now does a full navigation so a stale `?next=` redirect
  can't bounce the user back into the app.

### Slice 7 — Docs, architecture & CI
- `README.md`: overview, Mermaid architecture diagram, quick start, CLI, test matrix, and an
  honest *Simulated vs. Real Field Integration* section (what is fake, payload contract, how to
  bridge Ignition / Modbus TCP / BACnet/IP, what to add before production, safety disclaimer).
- `docs/phone-push-setup.md`: secure-context requirement, HTTPS tunnel and Caddy LAN options,
  per-platform install + subscribe steps (iOS 16.4+ home-screen requirement), troubleshooting,
  ntfy, signed webhook verification.
- `docs/security-model.md`: assets/threats table, Argon2id, sessions, CSRF, rate limits, TOTP
  replay protection, recovery codes, step-up matrix, RBAC, audit trail, push SSRF guard, MQTT ACL,
  secrets handling.
- `docs/design-system.md`: Carbon/ISA-101 token tables, palette validation results, typography,
  motion, component inventory, accessibility checklist, visual-audit findings and fixes.
- `.github/workflows/ci.yml`, `LICENSE` (MIT), `Makefile`.
- Final fixes: latency CLI ignores non-JSON broker healthcheck messages; E2E picks a leak zone that
  is currently Normal so reruns on a shared stack stay green; audit script leaves the plant healthy.
- Final run: pytest 184 passed (real broker) / 183 + 1 skipped; Playwright 4/4 (62–128 ms);
  compose latency p50 11 ms.

## Post-slice: permanent free hosting
- Chosen host: Oracle Cloud Always Free VM (never sleeps, so escalation timers and the simulator keep running). Render free was rejected: it spins down after 15 min idle and its free Postgres expires after 30 days.
- `deploy/cloud-init.sh` is a one-paste VM bootstrap: Docker, clone, fresh secrets, `--profile public` (Caddy + Let's Encrypt on `<ip>.sslip.io`). Guide: `docs/free-server.md`.
- Added an invite code for signup (`RACKALERT_SIGNUP_CODE`, compared in constant time; the public `/api/auth/options` tells the UI when to show the field).
- Added `RACKALERT_TRUSTED_PROXY_HOPS`. Measured: Next.js rewrites pass X-Forwarded-For through without appending, so Caddy -> Next -> API = 1 hop. Spoofed left-hand entries are ignored.
- Tests: pytest 186 passed + 1 skipped (no broker). Verified the public profile locally: invite missing/wrong -> 403, correct -> 201, and the audit log records the real client IP. The Oracle VM itself was not tested from the sandbox.
