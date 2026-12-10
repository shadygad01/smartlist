"""
An engine-level proof that a withheld fair value never reaches the database.

The unit tests in test_valuation_data_correctness.py prove the gate function
says no. They do not prove the engine listens: on 2026-12-06 EAST was withheld
with "implied dividend yield at fair value 26.4% outside 0-25%" and only the
valuation_gates row and a failed model status were written. Nothing in CI
checked that, because no CI job runs the valuation tests at all.

These checks drive valuation_engine.run_valuation end to end against a
throwaway database, with the models and the cost of capital stubbed so the
outcome depends only on the gate wiring:

  1. a fair value the gates reject returns None, records the failure, and
     writes nothing to valuation_history or valuation_models;
  2. the same run with a sane fair value does publish, so the test can tell a
     withheld value from a pipeline that simply never writes anything.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

import valuation.db as vdb
import valuation.valuation_engine as engine

TICKER = "TEST.CA"


def _seed(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO companies (ticker, company_name, sector, industry, currency,"
        " shares_outstanding, financial_currency) VALUES (?,?,?,?,?,?,?)",
        (TICKER, "Test Co", "Industrials", "Industrial", "EGP", 100_000_000.0, "EGP"),
    )
    conn.execute(
        "INSERT INTO financials (ticker, year, quarter, revenue, net_income, equity,"
        " eps, dividend, shares) VALUES (?,?,?,?,?,?,?,?,?)",
        (TICKER, date.today().year, "FY", 8_000_000_000.0, 1_000_000_000.0,
         6_000_000_000.0, 10.0, 0.5, 100_000_000.0),
    )
    conn.execute(
        "INSERT INTO valuation_assumptions (ticker, risk_free_rate, equity_risk_premium,"
        " beta, tax_rate, terminal_growth, wacc, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (TICKER, 0.20, 0.07, 1.0, 0.225, 0.09, 0.27, date.today().isoformat()),
    )
    conn.commit()
    conn.close()


def _stub_engine(monkeypatch, fair_value):
    monkeypatch.setattr(engine, "check_model_eligibility", lambda name, fin: (True, "ok"))
    monkeypatch.setattr(engine, "models_for", lambda group: {"dcf": 0.6, "pe": 0.4})
    monkeypatch.setattr(engine, "run_dcf", lambda *a, **k: fair_value)
    monkeypatch.setattr(engine, "run_pe", lambda *a, **k: fair_value)
    monkeypatch.setattr(engine, "build_forecasts", lambda fin, g: [])
    monkeypatch.setattr(
        engine, "build_cost_of_capital",
        lambda *a, **k: SimpleNamespace(
            ke=0.27, wacc=0.27, terminal_growth=0.09, beta=1.0,
            as_dict=lambda: {
                "risk_free_rate": 0.20, "equity_risk_premium": 0.07,
                "beta": 1.0, "ke": 0.27, "wacc": 0.27, "terminal_growth": 0.09,
            },
        ),
    )
    monkeypatch.setattr(engine, "_group_members", lambda conn, group: [])


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "valuation.db"
    monkeypatch.setattr(vdb, "_DB", path)
    monkeypatch.setattr(engine, "_DB", path)
    vdb.init_db()
    _seed(path)
    return path


def _rows(path, sql, args=()):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def test_a_gate_failure_publishes_nothing(db, monkeypatch):
    # 5,000 against an EPS of 10 is an implied P/E of 500, far outside 1.5-40.
    _stub_engine(monkeypatch, 5_000.0)

    result = engine.run_valuation(TICKER, current_price=100.0, price_source="test",
                                  price_date=date.today().isoformat(), peer_multiples={},
                                  price_panel={})

    assert result is None
    gates = _rows(db, "SELECT passed, violations FROM valuation_gates WHERE ticker=?", (TICKER,))
    assert gates, "the gate verdict must still be recorded for audit"
    assert gates[-1]["passed"] == 0
    assert "P/E" in (gates[-1]["violations"] or "")
    assert _rows(db, "SELECT * FROM valuation_history WHERE ticker=?", (TICKER,)) == []
    assert _rows(db, "SELECT * FROM valuation_models WHERE ticker=?", (TICKER,)) == []


def test_a_sane_value_does_publish(db, monkeypatch):
    # 120 against an EPS of 10 is an implied P/E of 12, inside the band.
    _stub_engine(monkeypatch, 120.0)

    result = engine.run_valuation(TICKER, current_price=100.0, price_source="test",
                                  price_date=date.today().isoformat(), peer_multiples={},
                                  price_panel={})

    assert result is not None
    history = _rows(db, "SELECT fair_value FROM valuation_history WHERE ticker=?", (TICKER,))
    assert len(history) == 1 and history[0]["fair_value"] == pytest.approx(120.0)


# ── Suppression: a name the model cannot value at all ────────────────────────

def test_a_suppressed_name_writes_nothing(db, monkeypatch):
    """Suppression must stop the run before any model or row is produced."""
    # If suppression leaked, this sane stub would publish a value.
    _stub_engine(monkeypatch, 120.0)
    monkeypatch.setattr(engine, "is_suppressed", lambda t: t.upper() == TICKER)

    result = engine.run_valuation(TICKER, current_price=100.0, price_source="test",
                                  price_date=date.today().isoformat(), peer_multiples={},
                                  price_panel={})

    assert result is None
    assert _rows(db, "SELECT * FROM valuation_history WHERE ticker=?", (TICKER,)) == []
    assert _rows(db, "SELECT * FROM valuation_models WHERE ticker=?", (TICKER,)) == []


def test_orasc_is_suppressed_and_says_why():
    """ORAS publishes no value until contractors have a real peer set."""
    from valuation.suppression import card_allowed, is_suppressed, suppression_reason

    assert is_suppressed("ORAS.CA")
    assert card_allowed("ORAS.CA") is False
    reason = suppression_reason("ORAS.CA")
    assert "peer" in reason.lower()
    assert "2026-12-10" in reason, "a suppression carries the date it was added"


def test_every_suppression_is_auditable():
    """A suppression with no reason is a hole nobody can review."""
    from valuation.suppression import SUPPRESSED

    for ticker, entry in SUPPRESSED.items():
        assert ticker.endswith(".CA"), ticker
        assert len(entry.detail) > 40, f"{ticker} needs a real reason"
        assert len(entry.short_ar) > 10, f"{ticker} needs a short line for the card"
        assert entry.detail != entry.short_ar, f"{ticker} needs both texts"


def test_an_ordinary_name_is_not_suppressed():
    from valuation.suppression import card_allowed

    assert card_allowed("COMI.CA") is True


def test_a_suppressed_name_keeps_its_place_with_no_number():
    """The card stays on the page: no fair value, a short line, the detail."""
    from valuation.suppression import withheld_card

    card = withheld_card("ORAS.CA")
    assert card["ticker"] == "ORAS.CA"
    assert card["withheld"] is True
    assert "weighted_fair_value" not in card, "a withheld card carries no number"
    assert "peer" in card["withheld_reason"].lower()
    # The face of the card is one short line in the page's language; the full
    # reasoning stays available for the tooltip and the record.
    assert card["withheld_reason_ar"], "the card face needs a short line"
    assert len(card["withheld_reason_ar"]) < 90, "the card face must read at a glance"
    assert card["withheld_reason"] != card["withheld_reason_ar"]


# ── The price panel behind every beta ────────────────────────────────────────

def _panel_ending(days_ago: int, flat: bool = False) -> dict:
    from datetime import date, timedelta
    end = date.today() - timedelta(days=days_ago)
    series = []
    for i in range(90):
        d = end - timedelta(days=7 * (89 - i))
        series.append((d.isoformat(), 100.0 if flat else 100.0 + i))
    return {"TEST.CA": series, "MKT.CA": series}


def test_a_stale_price_panel_is_stated_in_the_cost_of_capital():
    """Betas estimated on old data must say so, not pass silently."""
    from valuation.cost_of_capital import build_cost_of_capital, MAX_PANEL_AGE_DAYS

    coc = build_cost_of_capital(
        "TEST.CA", {}, "GENERAL", panel=_panel_ending(MAX_PANEL_AGE_DAYS + 60)
    )
    assert any("price panel ends" in n and "stale" in n for n in coc.notes), coc.notes


def test_a_fresh_panel_adds_no_staleness_note():
    from valuation.cost_of_capital import build_cost_of_capital

    coc = build_cost_of_capital("TEST.CA", {}, "GENERAL", panel=_panel_ending(1))
    assert not any("stale" in n for n in coc.notes), coc.notes


def test_a_missing_beta_says_the_panel_is_old_rather_than_blaming_the_company():
    from valuation.cost_of_capital import build_cost_of_capital, MAX_PANEL_AGE_DAYS

    coc = build_cost_of_capital(
        "TEST.CA", {}, "GENERAL",
        panel=_panel_ending(MAX_PANEL_AGE_DAYS + 60, flat=True),
    )
    assert coc.beta == 1.0, "a flat series cannot yield a beta"
    assert "price panel ends" in coc.beta_source, coc.beta_source
