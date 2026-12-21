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
