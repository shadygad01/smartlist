"""
His book gets its own signal pass, and a name that cannot be judged says why.

PHAR, CSAG and IRON are outside the 27-symbol universe, so the summary could
never show them. The pass runs the same chain on the same history source for
those names only, and never signals off a thin or stale tail.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import portfolio_signals as ps  # noqa: E402


def _history(end: date, bars: int = 150, start_price: float = 140.0):
    """A falling series that ends on `end`, long enough for a real zone."""
    days, d = [], end
    while len(days) < bars:
        if d.weekday() not in (4, 5):         # EGX trades Sunday to Thursday
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()

    rows = {}
    price = start_price
    for i, day in enumerate(days):
        price = max(60.0, price - 0.25)
        rows[day.isoformat()] = {
            "Open": price * 0.995, "High": price * 1.02, "Low": price * 0.98,
            "Close": price, "Volume": 10000 + i,
        }
    return rows


END = date(2026, 12, 10)


class TestCoverage:

    def test_every_holding_outside_the_universe_is_judged(self):
        held = ["PHAR.CA", "CSAG.CA", "IRON.CA", "EAST.CA"]
        universe = ["EAST.CA", "COMI.CA"]
        out = ps.build_portfolio_signals(
            holdings=held, universe=universe,
            fetcher=lambda t, s, e: _history(END), end=END,
        )
        judged = {r["ticker"] for r in out["rows"]} | {r["ticker"] for r in out["unmonitored"]}
        assert judged == {"PHAR.CA", "CSAG.CA", "IRON.CA"}

    def test_a_name_inside_the_universe_is_not_judged_here(self):
        out = ps.build_portfolio_signals(
            holdings=["EAST.CA"], universe=["EAST.CA"],
            fetcher=lambda t, s, e: _history(END), end=END,
        )
        assert out == {"rows": [], "unmonitored": []}


class TestRefusesToGuess:

    def test_no_history_is_named(self):
        out = ps.build_portfolio_signals(
            holdings=["PHAR.CA"], universe=[],
            fetcher=lambda t, s, e: {}, end=END,
        )
        assert out["rows"] == []
        assert out["unmonitored"][0]["reason"] == ps.UNMONITORED_NO_HISTORY

    def test_too_few_bars_is_named(self):
        short = _history(END, bars=40)
        out = ps.build_portfolio_signals(
            holdings=["PHAR.CA"], universe=[],
            fetcher=lambda t, s, e: short, end=END,
        )
        assert out["rows"] == []
        assert out["unmonitored"][0]["reason"] == ps.UNMONITORED_TOO_FEW
        assert "needs" in out["unmonitored"][0]["detail"]

    def test_a_stale_last_bar_is_named_rather_than_signalled(self):
        stale = _history(END - timedelta(days=30), bars=150)
        out = ps.build_portfolio_signals(
            holdings=["PHAR.CA"], universe=[],
            fetcher=lambda t, s, e: stale, end=END,
        )
        assert out["rows"] == []
        assert out["unmonitored"][0]["reason"] == ps.UNMONITORED_STALE
        assert "sessions old" in out["unmonitored"][0]["detail"]

    def test_a_fetch_failure_is_a_reason_not_a_crash(self):
        def _boom(t, s, e):
            raise RuntimeError("provider down")

        out = ps.build_portfolio_signals(
            holdings=["PHAR.CA"], universe=[], fetcher=_boom, end=END,
        )
        assert out["rows"] == []
        assert "provider down" in out["unmonitored"][0]["detail"]


class TestTheChainRuns:

    def test_enough_history_produces_a_full_score(self):
        out = ps.build_portfolio_signals(
            holdings=["PHAR.CA"], universe=[],
            fetcher=lambda t, s, e: _history(END), end=END,
        )
        assert len(out["rows"]) == 1
        row = out["rows"][0]
        for key in ("current_price", "constitutional_entry_price", "candidate_r2",
                    "expected_reward_score", "r1_state", "last_bar", "bars"):
            assert key in row, key
        assert 0 <= row["expected_reward_score"] <= 100
