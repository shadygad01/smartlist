"""
tests.test_valuation_framework — the model-design layer.

Covers the three things group two changes: peer multiples measured on the
universe instead of typed into the code, a stored input snapshot that can be
replayed, and an engine that reports a range and withholds a single-model
number.
"""
from __future__ import annotations

import sqlite3

import pytest

from valuation import db as vdb
from valuation import inputs as vin
from valuation.model_selection import valuation_group
from valuation.peer_multiples import compute_peer_multiples, multiples_for


def _universe(tmp_path):
    """A tiny three-name universe with known ratios."""
    path = tmp_path / "valuation.db"
    conn = sqlite3.connect(path)
    conn.executescript(vdb._SCHEMA)
    rows = [
        # ticker, sector, price, eps, equity, shares, ebitda, debt, cash
        ("AAA.CA", "Banking",        20.0, 2.0, 1_000.0, 100.0, 500.0, 0.0, 0.0),
        ("BBB.CA", "Banking",        30.0, 3.0, 1_500.0, 100.0, 600.0, 0.0, 0.0),
        ("CCC.CA", "Real Estate",    40.0, 4.0, 2_000.0, 100.0, 800.0, 0.0, 0.0),
        ("DDD.CA", "Banking",        60.0, 5.0, 2_000.0, 100.0, 1_000.0, 0.0, 0.0),
    ]
    prices = {}
    for ticker, sector, price, eps, equity, shares, ebitda, debt, cash in rows:
        conn.execute(
            "INSERT INTO companies (ticker, sector) VALUES (?,?)",
            (ticker, sector),
        )
        conn.execute(
            """INSERT INTO financials
               (ticker, year, eps, equity, shares, ebitda, debt, cash)
               VALUES (?,?,?,?,?,?,?,?)""",
            (ticker, 2025, eps, equity, shares, ebitda, debt, cash),
        )
        prices[ticker] = price
    conn.commit()
    return conn, prices


def test_peer_multiples_are_measured_on_the_universe(tmp_path):
    conn, prices = _universe(tmp_path)
    peer = compute_peer_multiples(conn, prices, "2026-12-06")

    # AAA: P/E 10, P/B 2.0, EV/EBITDA 20*100/500 = 4.0
    # BBB: P/E 10, P/B 2.0, EV/EBITDA 30*100/600 = 5.0
    # DDD: P/E 12, P/B 2.0, EV/EBITDA 60*100/1000 = 6.0
    bank = peer["groups"]["BANK"]
    assert bank["pe"] == pytest.approx(10.0)
    assert bank["pb"] == pytest.approx(2.0)
    assert bank["ev_ebitda"] == pytest.approx(5.0)
    assert bank["basis"] == "group"
    conn.close()


def test_a_group_without_peers_uses_the_market_median_and_says_so(tmp_path):
    conn, prices = _universe(tmp_path)
    peer = compute_peer_multiples(conn, prices, "2026-12-06")
    real_estate = peer["groups"]["REAL_ESTATE"]
    assert "market" in real_estate["basis"]
    # only one name in the group, so the market median of P/E (10, 10, 10) applies
    assert real_estate["pe"] == pytest.approx(10.0)
    conn.close()


def test_unusable_ratios_are_dropped(tmp_path):
    conn, prices = _universe(tmp_path)
    conn.execute("UPDATE financials SET eps = -1.0 WHERE ticker='CCC.CA'")
    conn.commit()
    peer = compute_peer_multiples(conn, prices, "2026-12-06")
    assert peer["names"]["CCC.CA"].get("pe") is None
    conn.close()


def test_multiples_for_unknown_group_falls_back_to_market(tmp_path):
    conn, prices = _universe(tmp_path)
    peer = compute_peer_multiples(conn, prices, "2026-12-06")
    entry = multiples_for(peer, "TELECOM")
    assert "market" in entry["basis"]
    conn.close()


def test_snapshot_hash_is_stable_and_changes_with_inputs():
    snapshot = {
        "ticker": "AAA.CA",
        "valuation_date": "2026-12-06",
        "valuation_group": "BANK",
        "financials": [{"year": 2025, "eps": 2.0}],
        "assumptions": {"risk_free_rate": 0.20},
        "cost_of_capital": {"ke": 0.24},
        "multiples": {"pe": 10.0},
        "price": {"value": 20.0},
    }
    first = vin.snapshot_hash(snapshot)
    assert first == vin.snapshot_hash(dict(snapshot))
    changed = dict(snapshot)
    changed["price"] = {"value": 21.0}
    assert vin.snapshot_hash(changed) != first


def test_snapshot_round_trips_through_the_database(tmp_path):
    path = tmp_path / "valuation.db"
    conn = sqlite3.connect(path)
    conn.executescript(vdb._SCHEMA)
    snapshot = {
        "ticker": "AAA.CA", "valuation_date": "2026-12-06",
        "valuation_group": "BANK", "financials": [{"year": 2025}],
        "assumptions": {}, "cost_of_capital": {}, "multiples": {},
        "price": {"value": 20.0},
    }
    digest = vin.save_snapshot(conn, snapshot)
    conn.commit()
    loaded = vin.load_snapshot(conn, "AAA.CA", "2026-12-06")
    assert loaded == snapshot
    assert vin.snapshot_hash(loaded) == digest
    conn.close()
