"""
The brief shows his book's own pass when it is fresh, and says so when it is not.

The pass runs as a pipeline step and writes an artifact; the brief only reads it.
A pass that did not run, or that ran on an older session, must be said out loud,
because silence and "no signals today" look identical to the reader and only one
of them is true.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import portfolio_signals as ps  # noqa: E402
import telegram  # noqa: E402


def _snap(scan="2026-12-11T07:38:35+02:00"):
    return SimpleNamespace(
        market_status="CLOSED (Weekend)", last_scan_ts=scan,
        price_data_as_of="2026-12-11", universe_snapshot=[], new_events_today=[],
        approaching_entries=[], timeline=[], total_events=0,
    )


def _row(ticker, cp, ep, r2, score):
    return {
        "ticker": ticker, "current_price": cp, "constitutional_entry_price": ep,
        "candidate_r2": r2, "expected_reward_score": score,
        "entry_age_sessions": 12, "last_bar": "2026-12-10", "unmonitored": False,
    }


@pytest.fixture()
def artifact(tmp_path, monkeypatch):
    def _write(rows, session):
        p = tmp_path / "portfolio_signals.json"
        p.write_text(json.dumps({"generated_at": "x", "session": session,
                                 "rows": rows, "unmonitored": []}))
        monkeypatch.setattr(ps, "SIGNALS_PATH", p)
        monkeypatch.setattr(telegram, "_load_eligible", lambda: [])
        monkeypatch.setattr(telegram, "_load_universe_rows", lambda: {})
        return p
    return _write


class TestFreshPass:

    def test_a_passing_holding_appears_marked(self, artifact, monkeypatch):
        artifact([_row("IRON.CA", 24.43, 28.54, 89.56, 67.06)], "2026-12-10")
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        text = telegram.build_morning_brief(_snap(), "2026-12-11")
        assert "IRON 24.43" in text
        assert "من أسهمك" in text.split("IRON 24.43")[1].split("\n")[0]

    def test_a_name_that_fails_the_gate_stays_out_of_the_signals(self, artifact, monkeypatch):
        # Out of the signal list, not out of the message: a holding that was
        # judged and did not qualify now carries its own line with the number,
        # because silence reads as "we forgot you own it" (2026-12-13, CSAG).
        artifact([_row("CSAG.CA", 36.66, 34.23, 37.87, 0.0)], "2026-12-10")
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        text = telegram.build_morning_brief(_snap(), "2026-12-11")
        assert "مش داخل الإشارات" in text
        assert "R² 38 من 60" in text
        assert "الباص" not in text


class TestItSaysWhenItDidNotRun:

    def test_missing_artifact_is_stated(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ps, "SIGNALS_PATH", tmp_path / "absent.json")
        monkeypatch.setattr(telegram, "_load_eligible", lambda: [])
        monkeypatch.setattr(telegram, "_load_universe_rows", lambda: {})
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        text = telegram.build_morning_brief(_snap(), "2026-12-11")
        assert "الباص مشغّلش النهاردة" in text

    def test_a_stale_pass_names_its_session(self, artifact, monkeypatch):
        artifact([_row("IRON.CA", 24.43, 28.54, 89.56, 67.06)], "2026-12-09")
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        text = telegram.build_morning_brief(_snap(), "2026-12-11")
        assert "IRON" not in text
        assert "2026-12-09" in text
        assert "مش الجلسة الأخيرة" in text
