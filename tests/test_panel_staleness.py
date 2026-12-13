"""A missing session costs a red run, never the numbers, and is always stated.

Run #37 (2026-12-13) valued all 27 names on a panel that ended 2026-12-09 with
the 2026-12-10 session already closed, and nothing said so: the old gate excused
a one-session gap whenever the market was reported closed, and "closed" includes
the pre-open morning the refresh runs at. The policy pinned here is the one the
page and the brief now follow: name the gap, keep valuing, fail after persist.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import valuation.price_panel as pp  # noqa: E402


class TestWhatCountsAsMissing:
    def test_friday_and_saturday_are_not_missing_sessions(self):
        # Thu 2026-12-10 panel, Sunday 2026-12-13 expectation: only Sunday is a session.
        assert pp.missing_sessions(date(2026, 12, 10), date(2026, 12, 13)) == ["2026-12-13"]

    def test_one_missing_trading_session_is_a_gap(self):
        assert pp.missing_sessions(date(2026, 12, 9), date(2026, 12, 10)) == ["2026-12-10"]

    def test_a_panel_that_reaches_the_session_has_no_gap(self):
        assert pp.missing_sessions(date(2026, 12, 10), date(2026, 12, 10)) == []

    def test_a_holiday_the_pipeline_knows_about_is_not_a_gap(self):
        assert pp.missing_sessions(date(2026, 12, 9), date(2026, 12, 10), ["2026-12-10"]) == []

    def test_a_closed_market_no_longer_excuses_a_missing_session(self):
        # The old rule: gap_is_tolerable(..., closed=True) was True. It is the bug.
        assert not pp.gap_is_tolerable("2026-12-09", date(2026, 12, 10), closed=True)

    def test_the_weekend_never_appears_in_the_gap(self):
        # Wed 09 -> Sun 13: Thursday and Sunday are sessions, Friday and Saturday are not.
        assert pp.missing_sessions(date(2026, 12, 9), date(2026, 12, 13)) == [
            "2026-12-10", "2026-12-13",
        ]


class TestTheVerdict:
    def test_status_names_the_gap_the_session_and_the_source(self):
        s = pp.build_status("2026-12-09", date(2026, 12, 10),
                            source="existing", reason="yfinance returned nothing")
        assert s["behind"] is True
        assert s["panel_last_session"] == "2026-12-09"
        assert s["expected_session"] == "2026-12-10"
        assert s["missing_sessions"] == ["2026-12-10"]
        assert s["source"] == "existing"
        assert "yfinance" in s["reason"]

    def test_status_is_current_when_the_panel_reaches_the_session(self):
        s = pp.build_status("2026-12-10", date(2026, 12, 10))
        assert s["behind"] is False
        assert s["missing_sessions"] == []

    def test_no_panel_at_all_is_behind(self):
        s = pp.build_status(None, date(2026, 12, 10), source="existing", reason="fetch failed")
        assert s["behind"] is True and s["missing_sessions"] == ["2026-12-10"]


class TestMain:
    def test_a_behind_panel_still_values_and_leaves_the_red_to_the_gate(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pp, "STATUS_PATH", tmp_path / "status.json")
        monkeypatch.setattr(pp, "holiday_dates", lambda *a, **k: [])
        monkeypatch.setattr(pp, "expected_last_session", lambda *a, **k: date(2026, 12, 10))
        monkeypatch.setattr(
            pp, "refresh_panel",
            lambda *a, **k: {"last_date": date(2026, 12, 9), "excluded": {}, "symbols": 27},
        )
        assert pp.main([]) == 0
        s = json.loads((tmp_path / "status.json").read_text())
        assert s["behind"] is True
        assert s["missing_sessions"] == ["2026-12-10"]

    def test_a_current_panel_is_reported_current(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pp, "STATUS_PATH", tmp_path / "status.json")
        monkeypatch.setattr(pp, "holiday_dates", lambda *a, **k: [])
        monkeypatch.setattr(pp, "expected_last_session", lambda *a, **k: date(2026, 12, 10))
        monkeypatch.setattr(
            pp, "refresh_panel",
            lambda *a, **k: {"last_date": date(2026, 12, 10), "excluded": {}, "symbols": 27},
        )
        assert pp.main([]) == 0
        assert json.loads((tmp_path / "status.json").read_text())["behind"] is False

    def test_exit_1_only_when_there_is_no_panel_to_value_on(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pp, "STATUS_PATH", tmp_path / "status.json")
        monkeypatch.setattr(pp, "PANEL_PATH", tmp_path / "missing.csv")
        monkeypatch.setattr(pp, "holiday_dates", lambda *a, **k: [])
        monkeypatch.setattr(pp, "expected_last_session", lambda *a, **k: date(2026, 12, 10))

        def boom(*a, **k):
            raise pp.PanelFetchError("yfinance returned an empty frame")

        monkeypatch.setattr(pp, "refresh_panel", boom)
        assert pp.main([]) == 1
        s = json.loads((tmp_path / "status.json").read_text())
        assert s["panel_last_session"] is None and s["behind"] is True


class TestTheGapIsStatedWherePeopleRead:
    def test_the_brief_line_names_the_session_and_the_count(self, tmp_path):
        import telegram

        p = tmp_path / "status.json"
        p.write_text(json.dumps({
            "behind": True,
            "panel_last_session": "2026-12-09",
            "missing_sessions": ["2026-12-10"],
        }))
        line = telegram._valuation_panel_line(p)
        assert "2026-12-09" in line
        assert "1" in line

    def test_no_line_when_the_panel_is_current(self, tmp_path):
        import telegram

        p = tmp_path / "status.json"
        p.write_text(json.dumps({"behind": False, "panel_last_session": "2026-12-10"}))
        assert telegram._valuation_panel_line(p) == ""
