"""The run must build its own group medians, not quietly fall back.

`_build_peer_multiples` opened its own connection without a row factory, so
`dict(row)` raised on a tuple, the `except` swallowed it, and the function
returned None. The engine then rebuilt the medians from valuation history
alone, which never contains a peer-only name, so every group looked short of
three peers and PHAR kept the whole-market fallback even after the pharma
peers were collected and priced. The failure was invisible: a fallback is a
valid answer, and nothing said the medians had never been built.
"""
from __future__ import annotations

import sqlite3

from valuation import valuation_scheduler as scheduler
from valuation.peer_multiples import multiples_for


def _db_with_healthcare(tmp_path):
    db = tmp_path / "valuation.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE companies (ticker TEXT, sector TEXT)")
    conn.execute(
        "CREATE TABLE financials (ticker TEXT, year INTEGER, eps REAL, equity REAL,"
        " shares REAL, ebitda REAL, debt REAL, cash REAL)"
    )
    conn.execute("CREATE TABLE valuation_history (ticker TEXT, date TEXT, current_price REAL)")
    rows = [
        ("ISPH.CA", 10.0),
        ("PHAR.CA", 99.4),
        ("MIPH.CA", 762.6),
        ("MCRO.CA", 1.27),
        ("RMDA.CA", 5.11),
    ]
    for ticker, price in rows:
        conn.execute("INSERT INTO companies VALUES (?,?)", (ticker, "Healthcare"))
        conn.execute("INSERT INTO valuation_history VALUES (?,?,?)", (ticker, "2026-12-10", price))
        conn.execute(
            "INSERT INTO financials VALUES (?,2026,?,?,?,?,?,?)",
            (ticker, price / 20, 1e9, 1e8, 2e8, 1e8, 1e7),
        )
    conn.commit()
    conn.close()
    return db


def test_the_run_builds_group_medians_instead_of_falling_back(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "_DB_PATH", _db_with_healthcare(tmp_path))
    monkeypatch.setattr(scheduler, "_PEER_PRICES", {})

    multiples = scheduler._build_peer_multiples()

    assert multiples, "the builder returned None again: the medians were never built"
    healthcare = multiples_for(multiples, "HEALTHCARE")
    assert healthcare["basis"] == "group", healthcare
    assert healthcare["n"] >= 3
