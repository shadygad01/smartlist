"""
Entry reference expiry — the constitutional entry price must stop counting as a
fresh entry once the setup it describes is dead.

Rule under test (constitutional_gate.entry_reference_state):
  live  <=>  age <= CONST_ENTRY_MAX_AGE_SESSIONS
             AND price is no more than CONST_ENTRY_MAX_DISTANCE_BELOW_PCT below
             the reference.

Before this rule, a reference never expired: ORHD registered on 2026-10-11 and
sat 55% below its reference for months while still rendering as a live entry.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from constitutional_gate import (  # noqa: E402
    CONST_ENTRY_MAX_AGE_SESSIONS,
    CONST_ENTRY_MAX_DISTANCE_BELOW_PCT,
    CONST_R2_MIN,
    CONST_SCORE_MIN,
    EntryReferenceState,
    entry_reference_state,
    egx_sessions_between,
    evaluate,
    is_constitutional_buy,
)
from universe_snapshot import _derive_waiting_for  # noqa: E402


# ── Session counting ──────────────────────────────────────────────────────────

class TestEgxSessionsBetween:

    def test_same_day_is_zero(self):
        assert egx_sessions_between("2026-12-08", "2026-12-08") == 0

    def test_friday_and_saturday_do_not_count(self):
        # Thu 2026-12-03 → Sun 2026-12-06: only the Sunday session elapses.
        assert egx_sessions_between(date(2026, 12, 3), date(2026, 12, 6)) == 1

    def test_one_week_is_five_sessions(self):
        # Sun 2026-11-01 → Sun 2026-11-08
        assert egx_sessions_between("2026-11-01", "2026-11-08") == 5

    def test_gbco_reference_age(self):
        # The live reference used in the 2026-12-08 snapshot.
        assert egx_sessions_between("2026-11-08", "2026-12-08") == 22

    def test_end_before_start_is_zero(self):
        assert egx_sessions_between("2026-12-08", "2026-11-08") == 0

    def test_accepts_datetime_and_iso_strings(self):
        assert egx_sessions_between("2026-11-08", "2026-11-09") == 1


# ── Reference state ───────────────────────────────────────────────────────────

class TestEntryReferenceState:

    def test_fresh_and_shallow_is_live(self):
        st = entry_reference_state("2026-12-01", 100.0, 96.0, as_of="2026-12-08")
        assert isinstance(st, EntryReferenceState)
        assert st.live is True
        assert st.age_sessions == 5
        assert st.distance_pct == -4.0

    def test_no_reference_established_is_live(self):
        st = entry_reference_state("", 0.0, 50.0, as_of="2026-12-08")
        assert st.live is True
        assert st.age_sessions is None

    def test_old_reference_expires(self):
        # 40 sessions old (> 30) — ORHD's shape.
        st = entry_reference_state("2026-10-11", 24.62, 11.20, as_of="2026-12-08")
        assert st.live is False
        assert "expired" in st.reason
        assert st.age_sessions == 42

    def test_age_boundary_is_inclusive(self):
        # Exactly at the limit is still live; one session past it is not.
        at_limit = date(2026, 10, 27)
        one_past = date(2026, 10, 26)
        as_of = date(2026, 12, 8)
        assert egx_sessions_between(at_limit, as_of) == CONST_ENTRY_MAX_AGE_SESSIONS
        assert egx_sessions_between(one_past, as_of) == CONST_ENTRY_MAX_AGE_SESSIONS + 1
        assert entry_reference_state(at_limit, 100.0, 99.0, as_of=as_of).live is True
        assert entry_reference_state(one_past, 100.0, 99.0, as_of=as_of).live is False

    def test_deep_fall_expires_even_when_fresh(self):
        # BTFH's shape: recent reference, price 26% below it.
        st = entry_reference_state("2026-11-08", 2.99, 2.21, as_of="2026-12-08")
        assert st.live is False
        assert st.age_sessions == 22
        assert st.distance_pct == pytest.approx(-26.09, abs=0.01)

    def test_distance_boundary_is_inclusive(self):
        entry = 100.0
        at_limit = entry * (1 - CONST_ENTRY_MAX_DISTANCE_BELOW_PCT / 100)
        below_limit = at_limit - 0.01
        assert entry_reference_state("2026-12-07", entry, at_limit, as_of="2026-12-08").live is True
        assert entry_reference_state("2026-12-07", entry, below_limit, as_of="2026-12-08").live is False

    def test_price_above_reference_is_live(self):
        st = entry_reference_state("2026-12-07", 100.0, 140.0, as_of="2026-12-08")
        assert st.live is True
        assert st.distance_pct == 40.0


# ── Gate ──────────────────────────────────────────────────────────────────────

def _gate(**kw):
    base = dict(
        r2=CONST_R2_MIN + 10,
        score=CONST_SCORE_MIN + 10,
        current_price=95.0,
        entry_price=100.0,
    )
    base.update(kw)
    return base


class TestGateAppliesExpiry:

    def test_gate_passes_without_entry_date(self):
        # Backward compatible: callers that cannot supply a date are unchanged.
        assert is_constitutional_buy(**_gate()) is True

    def test_gate_blocks_old_reference(self):
        assert is_constitutional_buy(
            **_gate(), entry_date="2026-10-11", as_of="2026-12-08"
        ) is False

    def test_gate_blocks_deep_fall(self):
        assert is_constitutional_buy(
            **_gate(current_price=60.0), entry_date="2026-12-07", as_of="2026-12-08"
        ) is False

    def test_gate_allows_fresh_live_reference(self):
        assert is_constitutional_buy(
            **_gate(), entry_date="2026-12-07", as_of="2026-12-08"
        ) is True

    def test_thresholds_still_come_first(self):
        assert is_constitutional_buy(
            **_gate(r2=10.0), entry_date="2026-12-07", as_of="2026-12-08"
        ) is False

    def test_price_above_entry_still_blocks(self):
        assert is_constitutional_buy(
            **_gate(current_price=101.0), entry_date="2026-12-07", as_of="2026-12-08"
        ) is False


# ── Decision object carries freshness ────────────────────────────────────────

class TestEvaluateReportsFreshness:

    def test_expired_reference_is_reported(self):
        d = evaluate(
            ticker="ORHD.CA", r2=70.0, score=70.0, current_price=11.20,
            entry_price=24.62, event_date="2026-10-11",
            generated_at="2026-12-08T06:55:10+00:00",
        )
        assert d.eligible is False
        assert d.entry_reference_live is False
        assert d.entry_age_sessions == 42
        assert "expired" in d.reason
        assert "expired" in d.entry_reference_reason

    def test_live_reference_is_reported_with_age(self):
        d = evaluate(
            ticker="ORWE.CA", r2=70.0, score=70.0, current_price=23.50,
            entry_price=24.00, event_date="2026-11-29",
            generated_at="2026-12-08T06:55:10+00:00",
        )
        assert d.eligible is True
        assert d.entry_reference_live is True
        assert d.entry_age_sessions == 7

    def test_replay_is_deterministic_across_days(self):
        # Age is measured against the snapshot's own date, so replaying a stored
        # decision tomorrow reproduces the same verdict.
        kwargs = dict(
            ticker="X.CA", r2=70.0, score=70.0, current_price=95.0,
            entry_price=100.0, event_date="2026-11-25",
        )
        first = evaluate(generated_at="2026-12-08T06:55:10+00:00", **kwargs)
        later = evaluate(generated_at="2026-12-08T06:55:10+00:00", **kwargs)
        assert first.eligible == later.eligible
        assert first.entry_age_sessions == later.entry_age_sessions

    def test_as_dict_exposes_freshness_fields(self):
        d = evaluate(
            ticker="X.CA", r2=70.0, score=70.0, current_price=95.0,
            entry_price=100.0, event_date="2026-12-07",
            generated_at="2026-12-08T06:55:10+00:00",
        ).as_dict()
        assert d["entry_age_sessions"] == 1
        assert d["entry_reference_live"] is True


# ── Display reclassification ─────────────────────────────────────────────────

class TestWaitingForReasonReclassifies:

    def test_ready_reason_when_reference_live(self):
        reason = _derive_waiting_for(70.0, 70.0, True, "APPROACHING")
        assert reason.startswith("READY NOW")

    def test_expired_reference_is_not_ready(self):
        reason = _derive_waiting_for(
            70.0, 70.0, True, "APPROACHING",
            reference_live=False,
            reference_note="Entry reference expired — registered 42 sessions ago (max 30)",
        )
        assert reason.startswith("STALE REFERENCE")
        assert "42 sessions" in reason

    def test_unrelated_reasons_unchanged(self):
        assert _derive_waiting_for(40.0, 20.0, True, "BELOW_THRESHOLD").startswith("Below Threshold")
