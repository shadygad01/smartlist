"""not_run must mean the engine never looked, and nothing else.

Run #38 (2026-12-14) recorded 21 valued, 4 withheld and 2 not_run. The two
not_run names, HELI.CA and ORAS.CA, were both processed: ORAS printed
SUPPRESSED with a written reason, HELI printed WITHHELD for want of a price.
Neither had a row in valuation_model_status, because both paths returned
before a connection was opened, so the recorder could only say "never ran".

Both directions are pinned here: a name the engine processed and declined is
recorded as withheld with its reason, and a name genuinely outside the engine
is still recorded as not_run.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import valuation.db as _db  # noqa: E402
import valuation.valuation_engine as eng  # noqa: E402


@pytest.fixture()
def vdb(tmp_path, monkeypatch):
    path = tmp_path / "valuation.db"
    monkeypatch.setattr(_db, "_DB", path)
    monkeypatch.setattr(_db, "_schema_initialized", False, raising=False)
    monkeypatch.setattr(eng, "_DB", path)
    _db.init_db()
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


def _status_rows(conn, ticker):
    return [dict(r) for r in conn.execute(
        "SELECT model, reason FROM valuation_model_status WHERE ticker=?", (ticker,)
    )]


class TestTheEngineRecordsWhyItDeclined:
    def test_a_suppressed_name_records_its_reason(self, vdb):
        assert eng.run_valuation("ORAS.CA", current_price=100.0) is None
        rows = _status_rows(vdb, "ORAS.CA")
        assert rows, "a suppressed name must leave a status row, not silence"
        assert rows[0]["model"] == "withheld"
        assert rows[0]["reason"].startswith("suppressed|")
        assert "peer" in rows[0]["reason"]

    def test_a_name_without_a_price_records_its_reason(self, vdb):
        assert eng.run_valuation("HELI.CA", current_price=None) is None
        rows = _status_rows(vdb, "HELI.CA")
        assert rows, "a name withheld for want of a price must leave a status row"
        assert rows[0]["model"] == "withheld"
        assert rows[0]["reason"].startswith("no_authoritative_price|")


class TestTheRecorderReportsWhatHappened:
    def test_a_processed_name_the_engine_declined_is_withheld_not_not_run(self, vdb):
        eng.run_valuation("ORAS.CA", current_price=100.0)
        eng.run_valuation("HELI.CA", current_price=None)
        today = date.today().isoformat()
        _db.record_assumptions_from_run(vdb, today, ["ORAS.CA", "HELI.CA"])
        vdb.commit()
        rows = {r["ticker"]: dict(r) for r in vdb.execute(
            "SELECT ticker, status, status_detail FROM valuation_assumptions"
        )}
        assert rows["ORAS.CA"]["status"] == "withheld"
        assert "suppressed" in (rows["ORAS.CA"]["status_detail"] or "")
        assert rows["HELI.CA"]["status"] == "withheld"
        assert "no_authoritative_price" in (rows["HELI.CA"]["status_detail"] or "")

    def test_a_name_genuinely_outside_the_engine_is_still_not_run(self, vdb):
        today = date.today().isoformat()
        _db.record_assumptions_from_run(vdb, today, ["NOPE.CA"])
        vdb.commit()
        row = dict(vdb.execute(
            "SELECT status FROM valuation_assumptions WHERE ticker='NOPE.CA'"
        ).fetchone())
        assert row["status"] == "not_run"
