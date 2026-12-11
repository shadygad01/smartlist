"""
The page shows his book's own pass, from the same artifact the brief reads.

Two renderers, one artifact, one freshness rule. A pass that did not run, or that
ran on an older session, has to say so on the page too: the page and the message
disagreeing on a bad morning is worse than either being wrong alone.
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

import dashboard  # noqa: E402
import portfolio_signals as ps  # noqa: E402
import presentation.presentation_snapshot as psnap  # noqa: E402


def _row(ticker="IRON.CA"):
    return {
        "ticker": ticker, "current_price": 24.43, "constitutional_entry_price": 28.54,
        "distance_pct": -14.4, "candidate_r2": 89.56, "expected_reward_score": 67.06,
        "entry_age_sessions": 43, "last_bar": "2026-12-10", "unmonitored": False,
    }


@pytest.fixture()
def artifact(tmp_path, monkeypatch):
    def _write(rows, session):
        p = tmp_path / "portfolio_signals.json"
        p.write_text(json.dumps({"generated_at": "x", "session": session,
                                 "rows": rows, "unmonitored": []}))
        monkeypatch.setattr(ps, "SIGNALS_PATH", p)
        return p
    return _write


def _snap(rows, note=""):
    return SimpleNamespace(
        constitutional_leaders=[], analytics={}, market_status="CLOSED (Weekend)",
        generated_at="2026-12-11T07:38:00+02:00", new_events_today=[],
        re_accumulations=[], first_buys=[], timeline=[], universe_snapshot=[],
        approaching_entries=[], portfolio_signals=rows, portfolio_signals_note=note,
    )


class TestTheSnapshotReadsTheSameArtifact:

    def test_a_fresh_pass_becomes_rows(self, artifact, monkeypatch):
        artifact([_row()], "2026-12-10")
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        rows, note = psnap.load_portfolio_signals()
        assert [r["ticker"] for r in rows] == ["IRON.CA"]
        assert note == ""

    def test_a_stale_pass_becomes_a_note_naming_its_session(self, artifact, monkeypatch):
        artifact([_row()], "2026-12-09")
        monkeypatch.setattr("valuation.price_panel.expected_last_session",
                            lambda now=None: date(2026, 12, 10))
        rows, note = psnap.load_portfolio_signals()
        assert rows == []
        assert "2026-12-09" in note and "not the last completed session" in note

    def test_a_missing_artifact_becomes_a_note(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ps, "SIGNALS_PATH", tmp_path / "absent.json")
        rows, note = psnap.load_portfolio_signals()
        assert rows == []
        assert "did not run" in note


class TestThePageRendersIt:

    def test_the_block_appears_with_the_holding_marked(self):
        html, tickers = dashboard._s_buy_signals(_snap([_row()]))
        assert "YOUR BOOK" in html
        assert "IRON" in html and "HELD" in html
        assert "IRON.CA" in tickers

    def test_the_note_appears_when_the_pass_did_not_run(self):
        html, _ = dashboard._s_buy_signals(_snap([], "Portfolio pass did not run for this build"))
        assert "YOUR BOOK" in html
        assert "did not run" in html

    def test_no_rows_and_no_note_means_no_block(self):
        html, _ = dashboard._s_buy_signals(_snap([], ""))
        assert "YOUR BOOK" not in html
