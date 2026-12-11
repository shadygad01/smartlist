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


def _snap(status="PRE-MARKET (opens 10:00)", scan="2026-12-08T08:55:05+02:00",
          as_of="2026-12-08"):
    return SimpleNamespace(
        market_status=status,
        last_scan_ts=scan,
        price_data_as_of=as_of,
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
    def _build(eligible, rows, held=(), prev=None, snap=None, date="2026-12-08"):
        monkeypatch.setattr(telegram, "_load_eligible", lambda: eligible)
        monkeypatch.setattr(telegram, "_load_universe_rows", lambda: rows)
        monkeypatch.setattr(telegram, "_load_holdings", lambda: set(held))
        monkeypatch.setattr(telegram, "_prev_brief_state", lambda: prev or {})
        return telegram.build_morning_brief(snap or _snap(), date)
    return _build


class TestSections:

    def test_three_sections_in_order(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52, age=22)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52, age=22)})
        i_entry = text.index("أسهم أعطت إشارة دخول")
        i_wait = text.index("أسهم انتظار")
        i_left = text.index("أسهم خرجت من منطقة الدخول")
        assert i_entry < i_wait < i_left

    def test_header_is_arabic_only(self, brief):
        text = brief([], {})
        assert "سمارت ليست — الثلاثاء 8 ديسمبر" in text
        assert "EGX Constitutional Command Center" not in text
        assert "🏛" not in text

    def test_market_status_in_arabic_without_icon(self, brief):
        text = brief([], {})
        assert "قبل الافتتاح — يفتح 10:00" in text
        assert "PRE-MARKET" not in text

    def test_market_open_is_arabic(self, brief):
        text = brief([], {}, snap=_snap(status="OPEN", scan="2026-12-08T11:30:00+02:00"))
        assert "السوق شغال" in text

    def test_footer_names_the_price_session(self, brief):
        # pre-market scan on the 8th: the prices are the 7th's close
        text = brief([], {})
        assert "البيانات: مسح 08:55، أسعار جلسة 7 ديسمبر" in text
        assert "Data As Of" not in text

    def test_footer_never_names_a_day_the_market_did_not_trade(self, brief):
        # Friday brief built on Thursday's session: the scan date (11 Dec) must
        # not be printed as a price session, and the scan carries its own date.
        snap = _snap(status="CLOSED (Weekend)", scan="2026-12-10T16:37:42+02:00",
                     as_of="2026-12-11")
        text = brief([], {}, snap=snap, date="2026-12-11")
        assert "أسعار جلسة 10 ديسمبر" in text
        assert "أسعار جلسة 11 ديسمبر" not in text
        assert "مسح 10 ديسمبر 16:37" in text

    def test_footer_uses_scan_date_when_market_is_open(self, brief):
        text = brief([], {}, snap=_snap(status="OPEN", scan="2026-12-08T11:30:00+02:00"))
        assert "أسعار جلسة 8 ديسمبر" in text

    def test_no_exchange_suffix_anywhere(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52),
                      "COMI.CA": _row("COMI.CA", 120.00, 124.65, r2=40.0)},
                     held={"COMI.CA"})
        assert ".CA" not in text
        assert "GBCO" in text and "COMI" in text

    def test_no_emoji_or_rule_line(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52)})
        for junk in ("🏛", "🟢", "🟡", "⚫", "⏳", "🔴", "━", "⏰"):
            assert junk not in text

    def test_entry_line_is_compact_and_ordered(self, brief):
        text = brief([_decision("GBCO.CA", 21.60, 25.52, age=22)],
                     {"GBCO.CA": _row("GBCO.CA", 21.60, 25.52, age=22)})
        line = next(l for l in text.splitlines() if l.startswith("• GBCO"))
        assert line == "• GBCO 21.60 — 15.4% تحت الدخول — 22 جلسة"

    def test_entry_line_marks_his_holding_before_the_percentage(self, brief):
        text = brief([_decision("ORWE.CA", 23.50, 24.00)],
                     {"ORWE.CA": _row("ORWE.CA", 23.50, 24.00)},
                     held={"ORWE.CA"})
        line = next(l for l in text.splitlines() if l.startswith("• ORWE"))
        assert "من أسهمك 2.1% تحت الدخول" in line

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
        assert "R2 59.8 من 60" in text


class TestWaitReasons:

    def test_r2_short(self):
        assert telegram._wait_reason_ar(_row("X", 10, 12, r2=59.8)) == "R2 59.8 من 60"

    def test_score_short(self):
        assert telegram._wait_reason_ar(_row("X", 9.5, 10, r2=93.8, sc=30.1)) == "سكور 30.1 من 35"

    def test_price_above_entry(self):
        assert telegram._wait_reason_ar(
            _row("X", 132.70, 90.16, r2=60.0, sc=59.3)) == "فوق الدخول 47.2%"

    def test_expired_reference(self):
        assert telegram._wait_reason_ar(_row("X", 11.20, 24.62, age=42, live=0)) == "مرجعه قديم (42 جلسة)"

    def test_no_zone(self):
        assert telegram._wait_reason_ar(_row("X", 750.0, 750.0, r2=0.0, sc=0.0)) == "بره المنطقة"


class TestLeftZone:

    def test_crossing_up_is_reported(self):
        rows = {"X": _row("X", 11.0, 10.0)}
        prev = {"X": {"entry": 10.0, "price": 9.5}}
        lines = telegram._left_zone_lines(rows, prev, set())
        assert len(lines) == 1 and lines[0].startswith("• X ") and "10.0%" in lines[0]

    def test_still_below_is_not_reported(self):
        rows = {"X": _row("X", 9.0, 10.0)}
        prev = {"X": {"entry": 10.0, "price": 9.5}}
        assert telegram._left_zone_lines(rows, prev, set()) == []

    def test_missing_baseline_is_not_reported(self):
        rows = {"X": _row("X", 11.0, 10.0)}
        assert telegram._left_zone_lines(rows, {}, set()) == []

    def test_no_baseline_is_unknown_not_none(self, brief):
        text = brief([], {"X.CA": _row("X.CA", 11.0, 10.0)}, prev={})
        assert "أول تشغيل" in text


class TestStateRoundTrip:

    def test_save_and_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(telegram, "_BRIEF_STATE", tmp_path / "brief_state.json")
        rows = {"X.CA": _row("X.CA", 11.0, 10.0)}
        telegram.save_brief_state(rows)
        assert telegram._prev_brief_state()["X"] == {"entry": 10.0, "price": 11.0}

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
        assert "HELD " in text

    def test_non_holdings_capped_with_tail(self, brief):
        text = brief([], self._rows(12))
        # 12 non-holdings, top 5 shown, 7 in the tail
        assert "و 7 كمان" in text
        assert "N0 " in text and "N4 " in text
        assert "N5 " not in text

    def test_under_cap_has_no_tail(self, brief):
        text = brief([], self._rows(3))
        assert "كمان" not in text

    def test_holdings_come_first(self, brief):
        rows = self._rows(6, held=("HELD.CA",))
        text = brief([], rows, held={"HELD.CA"})
        assert text.index("HELD ") < text.index("N0 ")


class TestEmptySections:

    def test_empty_waiting_line(self, brief):
        text = brief([], {})
        assert "كل الأسهم إما إشارة دخول أو مش في التغطية" in text

    def test_first_run_baseline_says_unknown(self, brief):
        text = brief([], {"X.CA": _row("X.CA", 11.0, 10.0)}, prev={})
        assert "أول تشغيل" in text
        assert "مش معروف" in text

    def test_known_baseline_says_none(self, brief):
        prev = {"X": {"entry": 10.0, "price": 9.0}}
        text = brief([], {"X.CA": _row("X.CA", 9.5, 10.0)}, prev=prev)
        assert "أول تشغيل" not in text
        assert "مفيش سهم كان تحت الدخول وطلع فوقه" in text


def test_the_footer_is_built_from_the_snapshot_that_built_the_message(monkeypatch):
    """No second read of the snapshot at render time.

    The footer once printed a scan time that no longer matched the scan that
    produced the message, because the two came from different reads of the same
    snapshot. The builder now takes the snapshot it is given and nothing else,
    and this fails if a render-time re-read is ever added back.
    """
    def _boom(*_a, **_k):
        raise AssertionError(
            "the renderer re-read the snapshot; the footer must use the one it was given"
        )

    monkeypatch.setattr(telegram, "build_presentation_snapshot", _boom)
    snap = _snap(status="CLOSED (Weekend)", scan="2026-12-11T07:38:35+02:00",
                 as_of="2026-12-11")
    text = telegram.build_morning_brief(snap, "2026-12-11")
    assert text.splitlines()[-1] == "البيانات: مسح 07:38، أسعار جلسة 10 ديسمبر"
