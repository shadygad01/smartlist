"""
The daily Telegram brief is three sections: entry, waiting, left the zone.

These tests pin the shape and the numbers, because the message is read on a
phone and a wrong line is expensive: a name in the entry list that is not a
live entry, a holding that is not marked, or a "nothing left the zone" that is
really a missing baseline.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import telegram  # noqa: E402


def _snap():
    return SimpleNamespace(
        market_status="PRE-MARKET (opens 10:00)",
        last_scan_ts="2026-12-08T08:55:05+02:00",
        price_data_as_of="2026-12-08",
        universe_snapshot=[],
        new_events_today=[],
        approaching_entries=[],
        timeline=[],
        total_events=0,
    )


def _row(ticker, cp, ep, r2=70.0, sc=70.0, age=5, live=1):
    return {
        "ticker": ticker, "current_price": cp, "constitutional_entry_price": ep,
        "candidate_r2": r2, "expected_reward_score": sc,
        "entry_age_sessions": age, "entry_reference_live": live,
        "waiting_for_reason": "",
    }


def _decision(ticker, cp, ep, r2=80.0, age=5):
    return {
        "ticker": ticker, "eligible": True, "current_price": cp,
        "constitutional_entry_price": ep, "constitutional_r2": r2,
        "constitutional_score": 70.0, "entry_age_sessions": age,
    }


@pytest.fixture()
def brief(monkeypatch):
    def _build(eligible, rows, held=(), prev=None):
        monkeypatch.setattr(telegram, "_load_eligible", lambda: list(eligible))
        monkeypatch.setattr(telegram, "_load_universe_rows", lambda: dict(rows))
        monkeypatch.setattr(telegram, "_load_holdings", lambda: set(held))
        monkeypatch.setattr(telegram, "_prev_brief_state", lambda: dict(prev or {}))
        return telegram.build_morning_brief(_snap(), "2026-12-08")
    return _build


class TestSections:

    def test_three_sections_in_order(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52, age=22)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52, age=22)})
        i_entry = text.index("أسهم أعطت إشارة دخول")
        i_wait = text.index("أسهم انتظار")
        i_left = text.index("أسهم خرجت من منطقة الدخول")
        assert i_entry < i_wait < i_left

    def test_header_and_data_as_of_kept(self, brief):
        text = brief([], {})
        assert "EGX Constitutional Command Center" in text
        assert "2026-12-08" in text
        assert "Data As Of: 2026-12-08" in text
        assert "Last Scan" in text

    def test_entry_line_carries_age_and_distance(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52, age=22)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52, age=22)})
        assert "GBCO.CA" in text
        assert "15.4% تحت 25.52" in text
        assert "22 جلسة" in text

    def test_holding_is_marked(self, brief):
        text = brief([_decision("ORWE.CA", 23.50, 24.00)],
                     {"ORWE.CA": _row("ORWE.CA", 23.50, 24.00)},
                     held={"ORWE.CA"})
        assert "من أسهمك" in text

    def test_non_holding_not_marked(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52)}, held={"ORWE.CA"})
        assert "من أسهمك" not in text

    def test_entry_count_in_heading(self, brief):
        text = brief([_decision("A.CA", 1.0, 2.0), _decision("B.CA", 1.0, 2.0)],
                     {"A.CA": _row("A.CA", 1.0, 2.0), "B.CA": _row("B.CA", 1.0, 2.0)})
        assert "أسهم أعطت إشارة دخول (2)" in text

    def test_empty_entry_says_so(self, brief):
        text = brief([], {"A.CA": _row("A.CA", 1.0, 2.0, r2=40.0)})
        assert "مفيش سهم أعطى إشارة دخول" in text

    def test_waiting_excludes_eligible(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52),
                      "COMI.CA": _row("COMI.CA", 120.00, 124.65, r2=59.8)})
        assert "أسهم انتظار (1)" in text
        assert "مستني R2 يوصل 60 (دلوقتي 59.8)" in text


class TestWaitReasons:

    def test_r2_short(self):
        assert "59.8" in telegram._wait_reason_ar(_row("X", 10, 12, r2=59.8))

    def test_score_short(self):
        assert "السكور" in telegram._wait_reason_ar(_row("X", 9.5, 10, r2=93.8, sc=30.1))

    def test_price_above_entry(self):
        assert "فوق الدخول" in telegram._wait_reason_ar(_row("X", 132.70, 90.16, r2=60.0, sc=59.3))

    def test_expired_reference(self):
        r = _row("X", 11.20, 24.62, age=42, live=0)
        assert "مرجعه قديم" in telegram._wait_reason_ar(r)

    def test_no_zone(self):
        assert "R2 = 0" in telegram._wait_reason_ar(_row("X", 750.0, 750.0, r2=0.0, sc=0.0))


class TestLeftZone:

    def test_crossing_up_is_reported(self):
        rows = {"X.CA": _row("X.CA", 11.0, 10.0)}
        prev = {"X.CA": {"entry": 10.0, "price": 9.5}}
        lines = telegram._left_zone_lines(rows, prev, set())
        assert len(lines) == 1 and "X.CA" in lines[0] and "10.0%" in lines[0]

    def test_still_below_is_not_reported(self):
        rows = {"X.CA": _row("X.CA", 9.0, 10.0)}
        prev = {"X.CA": {"entry": 10.0, "price": 9.5}}
        assert telegram._left_zone_lines(rows, prev, set()) == []

    def test_missing_baseline_is_not_reported(self):
        rows = {"X.CA": _row("X.CA", 11.0, 10.0)}
        assert telegram._left_zone_lines(rows, {}, set()) == []

    def test_no_baseline_is_unknown_not_none(self, brief):
        text = brief([], {"X.CA": _row("X.CA", 11.0, 10.0)}, prev={})
        assert "أول تشغيل" in text


class TestStateRoundTrip:

    def test_save_and_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(telegram, "_BRIEF_STATE", tmp_path / "brief_state.json")
        rows = {"X.CA": _row("X.CA", 11.0, 10.0)}
        telegram.save_brief_state(rows)
        assert telegram._prev_brief_state()["X.CA"] == {"entry": 10.0, "price": 11.0}

    def test_missing_state_is_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(telegram, "_BRIEF_STATE", tmp_path / "nope.json")
        assert telegram._prev_brief_state() == {}


class TestCaps:

    def _rows(self, n, held=()):
        out = {}
        for i in range(n):
            tk = f"N{i}.CA"
            out[tk] = _row(tk, 9.0, 10.0, r2=70.0 - i)
        for h in held:
            out[h] = _row(h, 9.0, 10.0, r2=1.0)
        return out

    def test_holdings_never_cut(self, brief):
        rows = self._rows(12, held=("HELD.CA",))
        text = brief([], rows, held={"HELD.CA"})
        assert "HELD.CA" in text

    def test_non_holdings_capped_with_tail(self, brief):
        rows = self._rows(12)
        text = brief([], rows)
        # 12 non-holdings, top 5 shown, 7 in the tail
        assert "و 7 كمان" in text
        assert text.count("N0.CA") + text.count("N4.CA") == 2
        assert "N5.CA" not in text

    def test_under_cap_has_no_tail(self, brief):
        text = brief([], self._rows(3))
        assert "كمان" not in text

    def test_holdings_come_first(self, brief):
        rows = self._rows(6, held=("HELD.CA",))
        text = brief([], rows, held={"HELD.CA"})
        assert text.index("HELD.CA") < text.index("N0.CA")


class TestEmptySections:

    def test_empty_waiting_line(self, brief):
        text = brief([], {})
        assert "كل الأسهم إما إشارة دخول أو مش في التغطية" in text

    def test_first_run_baseline_says_unknown(self, brief):
        text = brief([], {"X.CA": _row("X.CA", 11.0, 10.0)}, prev={})
        assert "أول تشغيل" in text
        assert "مش معروف" in text

    def test_known_baseline_says_none(self, brief):
        prev = {"X.CA": {"entry": 10.0, "price": 9.0}}
        text = brief([], {"X.CA": _row("X.CA", 9.5, 10.0)}, prev=prev)
        assert "أول تشغيل" not in text
        assert "مفيش سهم كان تحت الدخول وطلع فوقه" in text
