# RackAlert — Overnight Build Notes

Author: Nischal (`nischal93-xyz`)

_Executive summary is added in Slice 7._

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
