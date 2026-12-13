"""
valuation_assumptions must be a record of what the engine used, never an input.

On 2026-12-11 the table held beta 1.0 and Ke 0.27 for all 32 names while the
engine was using per-name betas from 0.694 to 1.620. That record was read as the
mechanism and cost two wrong statements to the user, so it is pinned here: the
table records the run, and a number in it cannot change a valuation.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import valuation.db as _db  # noqa: E402
from valuation.cost_of_capital import build_cost_of_capital  # noqa: E402


@pytest.fixture()
def vdb(tmp_path, monkeypatch):
    monkeypatch.setattr(_db, "_DB", tmp_path / "valuation.db")
    monkeypatch.setattr(_db, "_schema_initialized", False, raising=False)
    _db.init_db()
    conn = sqlite3.connect(str(tmp_path / "valuation.db"))
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


def _model(conn, ticker, date, beta, ke, wacc, g=0.04):
    conn.execute(
        "INSERT OR REPLACE INTO valuation_models"
        " (ticker, valuation_date, beta, ke, wacc, terminal_growth, weighted_fair_value)"
        " VALUES (?,?,?,?,?,?,?)",
        (ticker, date, beta, ke, wacc, g, 100.0),
    )


def _withheld(conn, ticker, date, reason):
    conn.execute(
        "INSERT OR REPLACE INTO valuation_model_status"
        " (ticker, model, valuation_date, reason) VALUES (?,?,?,?)",
        (ticker, "withheld", date, reason),
    )


class TestTheRecord:

    def test_a_valued_name_records_the_rates_the_engine_used(self, vdb):
        _model(vdb, "ABUK.CA", "2026-12-10", 0.694, 0.2486, 0.2486)
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["ABUK.CA"])
        row = dict(vdb.execute("SELECT * FROM valuation_assumptions WHERE ticker='ABUK.CA'").fetchone())
        assert row["beta"] == pytest.approx(0.694)
        assert row["wacc"] == pytest.approx(0.2486)
        assert row["status"] == "valued"
        assert row["recorded_date"] == "2026-12-10"
        assert "regression" in (row["beta_source"] or "")

    def test_a_withheld_name_records_the_reason_and_no_numbers(self, vdb):
        _withheld(vdb, "EAST.CA", "2026-12-10", "only_one_model|pe=46.37 floor=8.64")
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["EAST.CA"])
        row = dict(vdb.execute("SELECT * FROM valuation_assumptions WHERE ticker='EAST.CA'").fetchone())
        assert row["status"] == "withheld"
        assert "only_one_model" in row["status_detail"]
        assert row["beta"] is None and row["wacc"] is None

    def test_it_works_on_the_plain_connection_the_scheduler_opens(self, tmp_path, monkeypatch):
        """Run #37 died here: r["ticker"] on a tuple row.

        The fixture above sets row_factory = sqlite3.Row, which is not how the
        scheduler opens the database, so the dict-style read passed the suite
        and raised TypeError in production on 2026-12-13. This test uses a
        plain connection on purpose and must keep passing.
        """
        monkeypatch.setattr(_db, "_DB", tmp_path / "valuation.db")
        monkeypatch.setattr(_db, "_schema_initialized", False, raising=False)
        _db.init_db()
        conn = sqlite3.connect(str(tmp_path / "valuation.db"))   # no row_factory
        try:
            _model(conn, "ABUK.CA", "2026-12-13", 0.694, 0.2486, 0.2486)
            _withheld(conn, "EAST.CA", "2026-12-13", "withheld|only_one_model|one model applies")
            conn.commit()
            recorded = _db.record_assumptions_from_run(conn, "2026-12-13", ["ABUK.CA", "EAST.CA"])
            conn.commit()
            assert recorded == 2
            rows = {
                r[0]: r for r in conn.execute(
                    "SELECT ticker, beta, status, status_detail FROM valuation_assumptions"
                ).fetchall()
            }
            assert rows["ABUK.CA"][2] == "valued"
            assert rows["ABUK.CA"][1] == 0.694
            assert rows["EAST.CA"][2] == "withheld"
            assert "only_one_model" in rows["EAST.CA"][3]
        finally:
            conn.close()

    def test_a_name_that_did_not_run_is_recorded_as_such(self, vdb):
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["IRON.CA"])
        row = dict(vdb.execute("SELECT * FROM valuation_assumptions WHERE ticker='IRON.CA'").fetchone())
        assert row["status"] == "not_run"
        assert row["beta"] is None


class TestItCannotFeedBack:
    """A stored beta must never move a valuation. These are the guard tests."""

    def test_cost_of_capital_ignores_the_stored_beta(self):
        panel = {"AAA.CA": [("2026-01-0%d" % i, 1.0 + i / 100) for i in range(1, 9)],
                 "BBB.CA": [("2026-01-0%d" % i, 2.0 + i / 100) for i in range(1, 9)]}
        base = {"risk_free_rate": 0.19, "equity_risk_premium": 0.07, "terminal_growth": 0.04}
        low = build_cost_of_capital("AAA.CA", {**base, "beta": 0.10}, "banks", panel=panel)
        high = build_cost_of_capital("AAA.CA", {**base, "beta": 9.00}, "banks", panel=panel)
        assert low.ke == pytest.approx(high.ke)
        assert low.beta == pytest.approx(high.beta)

    def test_recording_a_run_does_not_change_the_next_one(self, vdb):
        panel = {"AAA.CA": [("2026-01-0%d" % i, 1.0 + i / 100) for i in range(1, 9)],
                 "BBB.CA": [("2026-01-0%d" % i, 2.0 + i / 100) for i in range(1, 9)]}
        base = {"risk_free_rate": 0.19, "equity_risk_premium": 0.07, "terminal_growth": 0.04}
        before = build_cost_of_capital("AAA.CA", dict(base), "banks", panel=panel)

        # A run records a nonsense beta; the table now says 9.0 for this name.
        _model(vdb, "AAA.CA", "2026-12-10", 9.0, 0.82, 0.82)
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["AAA.CA"])

        stored = _db.get_assumptions(vdb, "AAA.CA")
        assert stored["beta"] == pytest.approx(9.0)
        after = build_cost_of_capital("AAA.CA", dict(stored), "banks", panel=panel)
        assert after.ke == pytest.approx(before.ke)
        assert after.beta == pytest.approx(before.beta)


class TestTheDateCannotSilentlyMiss:
    """The engine dates its own rows; a mismatch must be loud, not a clean empty run."""

    def test_a_date_with_no_model_rows_warns(self, vdb, capsys):
        _model(vdb, "ABUK.CA", "2026-12-09", 0.694, 0.2486, 0.2486)
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["ABUK.CA"])
        out = capsys.readouterr().out
        assert "WARNING no valuation_models rows for 2026-12-10" in out
        assert "newest date in the table is 2026-12-09" in out
        row = dict(vdb.execute("SELECT * FROM valuation_assumptions WHERE ticker='ABUK.CA'").fetchone())
        assert row["status"] == "not_run"

    def test_the_split_is_reported(self, vdb, capsys):
        _model(vdb, "ABUK.CA", "2026-12-10", 0.694, 0.2486, 0.2486)
        _withheld(vdb, "EAST.CA", "2026-12-10", "only_one_model")
        _db.record_assumptions_from_run(vdb, "2026-12-10", ["ABUK.CA", "EAST.CA", "IRON.CA"])
        out = capsys.readouterr().out
        assert "assumptions recorded for 3/3 names at 2026-12-10" in out
        assert "1 valued, 1 withheld, 1 not_run" in out
