"""Unit tests for the ISA-18.2 alarm state machine (Slice 1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from rackalert.domain import (
    Alarm,
    AlarmDefinition,
    AlarmEngine,
    AlarmState,
    Condition,
    EventKind,
    InvalidTransition,
    Priority,
    SafetyAction,
    ShelveDurationInvalid,
    ShelveReasonRequired,
    StepUpPolicy,
    UnknownAlarm,
)

T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def high_temp(**kw) -> AlarmDefinition:
    base = dict(
        tag="DH1-CRAC-01.SupplyTemp.HI",
        point="DH1-CRAC-01.SupplyTemp",
        description="CRAC-01 supply air temperature high",
        priority=Priority.P2,
        area="Data Hall 1",
        asset="CRAC-01",
        condition=Condition.HIGH,
        setpoint=27.0,
        deadband=1.0,
        units="degC",
    )
    base.update(kw)
    return AlarmDefinition(**base)


def leak(**kw) -> AlarmDefinition:
    base = dict(
        tag="DH1-LEAK-Z3.Detected",
        point="DH1-LEAK-Z3.Detected",
        description="Leak detection rope zone 3 wet",
        priority=Priority.P1,
        area="Data Hall 1",
        asset="LEAK-Z3",
        condition=Condition.DISCRETE,
    )
    base.update(kw)
    return AlarmDefinition(**base)


def kinds(events) -> list[EventKind]:
    return [e.kind for e in events]


# ---------------------------------------------------------------- definitions
class TestDefinition:
    def test_priority_labels_and_parse(self):
        assert Priority.P1.label == "Critical"
        assert Priority.P4.label == "Low"
        assert Priority.parse("p2") is Priority.P2
        assert Priority.parse("critical") is Priority.P1
        assert Priority.parse(3) is Priority.P3
        with pytest.raises(ValueError):
            Priority.parse("urgent")

    def test_priority_ordering(self):
        assert sorted([Priority.P4, Priority.P1, Priority.P3]) == [
            Priority.P1,
            Priority.P3,
            Priority.P4,
        ]

    def test_definition_coerces_int_priority(self):
        d = high_temp(priority=1)
        assert d.priority is Priority.P1

    @pytest.mark.parametrize(
        "kw",
        [
            {"tag": " "},
            {"point": ""},
            {"deadband": -1},
            {"on_delay_s": -1},
            {"off_delay_s": -0.1},
            {"chatter_threshold": 1},
            {"chatter_window_s": 0},
            {"max_shelve_s": 0},
        ],
    )
    def test_invalid_definitions_rejected(self, kw):
        with pytest.raises(ValueError):
            high_temp(**kw)

    def test_state_labels(self):
        assert AlarmState.ACTIVE_UNACKED.label == "Active Unacked"
        assert AlarmState.CLEARED_UNACKED.needs_ack
        assert not AlarmState.ACTIVE_ACKED.needs_ack


# ---------------------------------------------------- core ISA-18.2 lifecycle
class TestLifecycle:
    def test_starts_normal(self):
        a = Alarm(high_temp())
        assert a.state is AlarmState.NORMAL
        assert not a.condition_active

    def test_normal_to_active_unacked_annunciates(self):
        a = Alarm(high_temp())
        ev = a.update(28.0, at(0))
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert kinds(ev) == [EventKind.ACTIVATED]
        assert ev[0].annunciate
        assert ev[0].from_state is AlarmState.NORMAL
        assert ev[0].to_state is AlarmState.ACTIVE_UNACKED
        assert ev[0].value == 28.0
        assert a.active_since == at(0)

    def test_ack_then_clear_returns_normal(self):
        a = Alarm(high_temp())
        a.update(28.0, at(0))
        ev = a.acknowledge("alice", at(5), comment="checking CRAC")
        assert a.state is AlarmState.ACTIVE_ACKED
        assert ev[0].kind is EventKind.ACKNOWLEDGED
        assert ev[0].actor == "alice"
        assert ev[0].note == "checking CRAC"
        assert a.acked_by == "alice" and a.acked_at == at(5)
        ev = a.update(25.0, at(10))
        assert a.state is AlarmState.NORMAL
        assert kinds(ev) == [EventKind.CLEARED]
        assert a.active_since is None

    def test_clear_before_ack_goes_cleared_unacked_then_ack_normal(self):
        a = Alarm(high_temp())
        a.update(28.0, at(0))
        ev = a.update(20.0, at(1))
        assert a.state is AlarmState.CLEARED_UNACKED
        assert kinds(ev) == [EventKind.CLEARED]
        assert not ev[0].annunciate
        a.acknowledge("bob", at(2))
        assert a.state is AlarmState.NORMAL

    def test_cleared_unacked_reactivates_to_active_unacked(self):
        a = Alarm(high_temp())
        a.update(28.0, at(0))
        a.update(20.0, at(1))
        ev = a.update(29.0, at(2))
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert ev[-1].kind is EventKind.ACTIVATED
        assert ev[-1].from_state is AlarmState.CLEARED_UNACKED

    def test_repeated_active_values_produce_no_events(self):
        a = Alarm(high_temp())
        a.update(28.0, at(0))
        assert a.update(29.0, at(1)) == []
        assert a.update(30.0, at(2)) == []
        assert a.state is AlarmState.ACTIVE_UNACKED

    def test_repeated_normal_values_produce_no_events(self):
        a = Alarm(high_temp())
        assert a.update(20.0, at(0)) == []
        assert a.update(21.0, at(1)) == []

    def test_reactivation_resets_previous_ack(self):
        a = Alarm(high_temp())
        a.update(28.0, at(0))
        a.acknowledge("alice", at(1))
        a.update(20.0, at(2))
        a.update(28.0, at(3))
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert a.acked_by is None

    @pytest.mark.parametrize("state_setup", ["normal", "acked", "shelved"])
    def test_ack_invalid_states(self, state_setup):
        a = Alarm(high_temp())
        if state_setup == "acked":
            a.update(28.0, at(0))
            a.acknowledge("x", at(1))
        elif state_setup == "shelved":
            a.shelve_for("x", "maintenance", 60, at(0))
        with pytest.raises(InvalidTransition) as ei:
            a.acknowledge("x", at(2))
        assert ei.value.action == "acknowledge"

    def test_bad_quality_values_ignored(self):
        a = Alarm(high_temp())
        assert a.update(None, at(0)) == []
        assert a.update(float("nan"), at(1)) == []
        assert a.last_value is None
        assert a.state is AlarmState.NORMAL


# --------------------------------------------------------------- conditions
class TestConditions:
    def test_high_activates_exactly_at_setpoint(self):
        a = Alarm(high_temp(deadband=0))
        a.update(26.99, at(0))
        assert a.state is AlarmState.NORMAL
        a.update(27.0, at(1))
        assert a.state is AlarmState.ACTIVE_UNACKED

    def test_high_deadband_hysteresis(self):
        a = Alarm(high_temp(setpoint=27.0, deadband=1.0))
        a.update(27.5, at(0))
        assert a.condition_active
        a.update(26.5, at(1))  # within deadband -> still active
        assert a.state is AlarmState.ACTIVE_UNACKED
        a.update(26.0, at(2))  # exactly setpoint-deadband -> still active
        assert a.state is AlarmState.ACTIVE_UNACKED
        a.update(25.99, at(3))
        assert a.state is AlarmState.CLEARED_UNACKED

    def test_high_zero_deadband_clears_below_setpoint(self):
        a = Alarm(high_temp(deadband=0))
        a.update(27.0, at(0))
        a.update(26.99, at(1))
        assert a.state is AlarmState.CLEARED_UNACKED

    def test_low_condition_with_deadband(self):
        d = high_temp(
            tag="UPS-A.BatterySOC.LO",
            point="UPS-A.BatterySOC",
            condition=Condition.LOW,
            setpoint=40.0,
            deadband=5.0,
        )
        a = Alarm(d)
        a.update(41.0, at(0))
        assert a.state is AlarmState.NORMAL
        a.update(40.0, at(1))
        assert a.state is AlarmState.ACTIVE_UNACKED
        a.update(44.0, at(2))  # within deadband
        assert a.condition_active
        a.update(45.01, at(3))
        assert not a.condition_active

    def test_discrete_condition(self):
        a = Alarm(leak())
        a.update(0, at(0))
        assert a.state is AlarmState.NORMAL
        a.update(1, at(1))
        assert a.state is AlarmState.ACTIVE_UNACKED
        a.update(0.0, at(2))
        assert a.state is AlarmState.CLEARED_UNACKED

    def test_deadband_suppresses_noise_around_setpoint(self):
        """Values oscillating ±0.4 around the setpoint must not toggle the alarm."""
        a = Alarm(high_temp(setpoint=27.0, deadband=1.0))
        total = []
        for i, v in enumerate([27.1, 26.7, 27.3, 26.6, 27.2, 26.8]):
            total += a.update(v, at(i))
        assert kinds(total) == [EventKind.ACTIVATED]


# -------------------------------------------------------- on / off delays
class TestDelays:
    def test_on_delay_requires_persistence(self):
        a = Alarm(high_temp(on_delay_s=10))
        assert a.update(30.0, at(0)) == []
        assert a.update(30.0, at(5)) == []
        assert a.state is AlarmState.NORMAL
        ev = a.update(30.0, at(10))
        assert kinds(ev) == [EventKind.ACTIVATED]

    def test_on_delay_fires_from_tick(self):
        a = Alarm(high_temp(on_delay_s=10))
        a.update(30.0, at(0))
        assert a.tick(at(9.9)) == []
        ev = a.tick(at(10))
        assert kinds(ev) == [EventKind.ACTIVATED]

    def test_on_delay_cancelled_by_return_to_normal(self):
        a = Alarm(high_temp(on_delay_s=10))
        a.update(30.0, at(0))
        a.update(20.0, at(5))
        assert a.tick(at(20)) == []
        assert a.state is AlarmState.NORMAL

    def test_on_delay_restarts_after_cancel(self):
        a = Alarm(high_temp(on_delay_s=10))
        a.update(30.0, at(0))
        a.update(20.0, at(5))
        a.update(30.0, at(6))
        assert a.tick(at(15)) == []
        assert kinds(a.tick(at(16))) == [EventKind.ACTIVATED]

    def test_off_delay(self):
        a = Alarm(high_temp(off_delay_s=30))
        a.update(30.0, at(0))
        assert a.update(20.0, at(1)) == []
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert kinds(a.tick(at(31))) == [EventKind.CLEARED]
        assert a.state is AlarmState.CLEARED_UNACKED

    def test_off_delay_cancelled_by_reactivation(self):
        a = Alarm(high_temp(off_delay_s=30))
        a.update(30.0, at(0))
        a.update(20.0, at(1))
        a.update(30.0, at(2))
        assert a.tick(at(60)) == []
        assert a.state is AlarmState.ACTIVE_UNACKED


# ------------------------------------------------------- chatter / flapping
class TestChatter:
    def flap(self, a: Alarm, n: int, start: float = 0, step: float = 1):
        events = []
        t = start
        for _ in range(n):
            events += a.update(1, at(t))
            events += a.update(0, at(t + step / 2))
            t += step
        return events, t

    def test_chatter_detected_and_annunciation_suppressed(self):
        a = Alarm(leak(chatter_threshold=3, chatter_window_s=60))
        events, _ = self.flap(a, 5)
        activations = [e for e in events if e.kind is EventKind.ACTIVATED]
        assert len(activations) == 5
        assert [e.annunciate for e in activations] == [True, True, False, False, False]
        assert kinds(events).count(EventKind.CHATTER_DETECTED) == 1
        assert a.chattering

    def test_chatter_clears_after_quiet_window(self):
        a = Alarm(leak(chatter_threshold=3, chatter_window_s=60))
        _, t = self.flap(a, 3)
        assert a.chattering
        assert a.tick(at(t + 30)) == []
        ev = a.tick(at(t + 61))
        assert kinds(ev) == [EventKind.CHATTER_CLEARED]
        assert not a.chattering
        a.acknowledge("x", at(t + 62))  # CLEARED_UNACKED -> NORMAL
        ev = a.update(1, at(t + 63))
        assert ev[-1].kind is EventKind.ACTIVATED and ev[-1].annunciate

    def test_slow_activations_do_not_count_as_chatter(self):
        a = Alarm(leak(chatter_threshold=3, chatter_window_s=10))
        events, _ = self.flap(a, 6, step=20)
        assert EventKind.CHATTER_DETECTED not in kinds(events)
        assert all(e.annunciate for e in events if e.kind is EventKind.ACTIVATED)
        assert a.recent_activation_count == 1


# ---------------------------------------------------------------- shelving
class TestShelving:
    def test_shelve_requires_reason(self):
        a = Alarm(high_temp())
        for reason in ("", "  ", "ok"):
            with pytest.raises(ShelveReasonRequired):
                a.shelve_for("alice", reason, 60, at(0))
        assert a.state is AlarmState.NORMAL

    @pytest.mark.parametrize("duration", [0, -5, 8 * 3600 + 1])
    def test_shelve_duration_bounds(self, duration):
        a = Alarm(high_temp())
        with pytest.raises(ShelveDurationInvalid):
            a.shelve_for("alice", "sensor replacement", duration, at(0))

    def test_shelve_custom_max(self):
        a = Alarm(high_temp(max_shelve_s=600))
        with pytest.raises(ShelveDurationInvalid):
            a.shelve_for("alice", "sensor replacement", 601, at(0))
        a.shelve_for("alice", "sensor replacement", 600, at(0))
        assert a.state is AlarmState.SHELVED

    @pytest.mark.parametrize(
        "setup",
        ["normal", "active_unacked", "active_acked", "cleared_unacked"],
    )
    def test_shelve_from_any_unshelved_state(self, setup):
        a = Alarm(high_temp())
        if setup != "normal":
            a.update(30, at(0))
        if setup == "active_acked":
            a.acknowledge("x", at(1))
        if setup == "cleared_unacked":
            a.update(10, at(1))
        prev = a.state
        ev = a.shelve_for("alice", "  CRAC filter change  ", 3600, at(2))
        assert a.state is AlarmState.SHELVED
        assert ev[0].kind is EventKind.SHELVED
        assert ev[0].from_state is prev
        assert ev[0].note == "CRAC filter change"
        assert a.shelve.expires_at == at(3602)
        assert a.shelve.actor == "alice"

    def test_cannot_double_shelve(self):
        a = Alarm(high_temp())
        a.shelve_for("alice", "maintenance", 60, at(0))
        with pytest.raises(InvalidTransition):
            a.shelve_for("alice", "maintenance", 60, at(1))

    def test_shelved_alarm_does_not_annunciate(self):
        a = Alarm(high_temp())
        a.shelve_for("alice", "maintenance", 600, at(0))
        ev = a.update(30, at(1))
        assert all(e.kind is not EventKind.ACTIVATED for e in ev)
        assert a.state is AlarmState.SHELVED
        assert a.condition_active

    def test_expiry_with_condition_active_reannunciates(self):
        a = Alarm(high_temp())
        a.shelve_for("alice", "maintenance", 60, at(0))
        a.update(30, at(1))
        assert a.tick(at(59)) == []
        ev = a.tick(at(60))
        assert kinds(ev) == [EventKind.SHELVE_EXPIRED]
        assert ev[0].annunciate
        assert ev[0].actor == "system"
        assert a.state is AlarmState.ACTIVE_UNACKED
        assert a.shelve is None

    def test_expiry_with_condition_clear_returns_normal(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        a.shelve_for("alice", "maintenance", 60, at(1))
        a.update(10, at(2))
        ev = a.tick(at(61))
        assert ev[0].to_state is AlarmState.NORMAL
        assert not ev[0].annunciate

    def test_manual_unshelve(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        a.shelve_for("alice", "maintenance", 600, at(1))
        ev = a.unshelve("bob", at(2))
        assert ev[0].kind is EventKind.UNSHELVED
        assert ev[0].actor == "bob"
        assert a.state is AlarmState.ACTIVE_UNACKED

    def test_unshelve_when_not_shelved(self):
        with pytest.raises(InvalidTransition):
            Alarm(high_temp()).unshelve("bob", at(0))


# ----------------------------------------------------------------- silence
class TestSilence:
    def test_silence_mutes_reactivation_annunciation(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        ev = a.silence("alice", 120, at(1))
        assert ev[0].kind is EventKind.SILENCED
        assert a.state is AlarmState.ACTIVE_UNACKED  # silence is not ack
        a.update(10, at(2))  # -> CLEARED_UNACKED
        ev = a.update(30, at(3))
        assert ev[-1].kind is EventKind.ACTIVATED and not ev[-1].annunciate

    def test_silence_expires(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        a.silence("alice", 10, at(1))
        assert a.is_silenced(at(5))
        a.tick(at(11))
        assert not a.is_silenced(at(11))
        assert a.silenced_until is None

    def test_silence_rejected_on_normal(self):
        with pytest.raises(InvalidTransition):
            Alarm(high_temp()).silence("alice", 10, at(0))

    def test_silence_duration_bounds(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        with pytest.raises(ShelveDurationInvalid):
            a.silence("alice", 0, at(1))

    def test_return_to_normal_clears_silence(self):
        a = Alarm(high_temp())
        a.update(30, at(0))
        a.silence("alice", 600, at(1))
        a.acknowledge("alice", at(2))
        a.update(10, at(3))
        assert a.silenced_until is None


# ------------------------------------------------------------------ policy
class TestStepUpPolicy:
    def test_default_policy_p1_only(self):
        p = StepUpPolicy()
        for action in (SafetyAction.ACKNOWLEDGE, SafetyAction.SHELVE, SafetyAction.SILENCE):
            assert p.requires_step_up(action, Priority.P1)
            assert not p.requires_step_up(action, Priority.P2)
            assert not p.requires_step_up(action, Priority.P4)

    def test_roster_edit_always_requires_step_up(self):
        assert StepUpPolicy(priorities=()).requires_step_up(SafetyAction.ROSTER_EDIT)

    def test_configurable_priorities(self):
        p = StepUpPolicy({Priority.P1, Priority.P2})
        assert p.requires_step_up(SafetyAction.ACKNOWLEDGE, Priority.P2)

    def test_alarm_action_needs_priority(self):
        with pytest.raises(ValueError):
            StepUpPolicy().requires_step_up(SafetyAction.ACKNOWLEDGE)


# ------------------------------------------------------------------ engine
class TestEngine:
    def test_routes_point_to_multiple_alarms(self):
        hi = high_temp(tag="X.HI", setpoint=27)
        hihi = high_temp(tag="X.HIHI", setpoint=32, priority=Priority.P1)
        eng = AlarmEngine([hi, hihi])
        ev = eng.ingest(hi.point, 28, at(0))
        assert [e.tag for e in ev] == ["X.HI"]
        ev = eng.ingest(hi.point, 33, at(1))
        assert [e.tag for e in ev] == ["X.HIHI"]
        assert len(eng) == 2
        assert eng.points() == [hi.point]

    def test_unknown_point_ignored_and_bad_quality(self):
        eng = AlarmEngine([leak()])
        assert eng.ingest("nope", 1, at(0)) == []
        assert eng.ingest(leak().point, 1, at(0), quality="bad") == []
        assert eng.get(leak().tag).state is AlarmState.NORMAL

    def test_duplicate_and_unknown_tags(self):
        eng = AlarmEngine([leak()])
        with pytest.raises(ValueError):
            eng.add(leak())
        with pytest.raises(UnknownAlarm):
            eng.get("missing")

    def test_standing_sorted_by_priority_then_age(self):
        eng = AlarmEngine(
            [
                high_temp(tag="A", point="pa", priority=Priority.P3),
                high_temp(tag="B", point="pb", priority=Priority.P1),
                high_temp(tag="C", point="pc", priority=Priority.P1),
                high_temp(tag="D", point="pd", priority=Priority.P2),
            ]
        )
        eng.ingest("pa", 30, at(0))
        eng.ingest("pc", 30, at(1))
        eng.ingest("pb", 30, at(2))
        eng.get("D").shelve_for("x", "maintenance", 60, at(3))
        assert [a.tag for a in eng.standing()] == ["C", "B", "D", "A"]

    def test_engine_tick_drives_all_alarms(self):
        eng = AlarmEngine([high_temp(on_delay_s=5)])
        eng.ingest(high_temp().point, 30, at(0))
        ev = eng.tick(at(5))
        assert kinds(ev) == [EventKind.ACTIVATED]
        assert list(eng)[0].state is AlarmState.ACTIVE_UNACKED
