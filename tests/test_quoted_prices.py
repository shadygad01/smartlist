"""Every price a fair value is compared against carries a source and a date.

PHAR was valued at 40.00 against a 99.32 close because it had no authoritative
price: the scanner quotes the 27 constitutional names, PHAR is not one of them,
and the resolver fell through to a provider field months old. These tests hold
the replacement: a dated quote from the live EGX scanner for the names we value
without trading, and a refusal when there is no such quote.
"""
from __future__ import annotations

import sqlite3

import pytest

from valuation import price_source, quoted_prices
from valuation.db import delete_valuation_outputs
from valuation.peer_universe import peer_tickers


def test_the_valued_names_outside_the_universe_are_covered():
    covered = set(quoted_prices.quoted_tickers())
    assert "PHAR.CA" in covered
    assert set(peer_tickers()) <= covered


def test_a_quote_is_stored_with_its_source_and_date(tmp_path, monkeypatch):
    monkeypatch.setattr(quoted_prices, "DB_PATH", tmp_path / "quoted_prices.db")
    monkeypatch.setattr(
        quoted_prices, "_tradingview_quotes", lambda tickers: {"PHAR.CA": 99.32}
    )

    stored = quoted_prices.refresh_quoted_prices(("PHAR.CA",))

    assert stored == {"PHAR.CA": pytest.approx(99.32)}
    price, source, quote_date = quoted_prices.get_quoted_price("PHAR.CA")
    assert price == pytest.approx(99.32)
    assert source == "tradingview:EGX scanner"
    assert len(quote_date) == 10


def test_a_name_with_no_quote_keeps_its_previous_row(tmp_path, monkeypatch):
    monkeypatch.setattr(quoted_prices, "DB_PATH", tmp_path / "quoted_prices.db")
    monkeypatch.setattr(
        quoted_prices, "_tradingview_quotes", lambda tickers: {"PHAR.CA": 99.32}
    )
    quoted_prices.refresh_quoted_prices(("PHAR.CA",))

    monkeypatch.setattr(quoted_prices, "_tradingview_quotes", lambda tickers: {})
    monkeypatch.setattr(quoted_prices, "_yfinance_quote", lambda ticker: None)
    quoted_prices.refresh_quoted_prices(("PHAR.CA",))

    price, source, quote_date = quoted_prices.get_quoted_price("PHAR.CA")
    assert price == pytest.approx(99.32)
    assert source == "tradingview:EGX scanner"


def test_the_resolver_uses_the_quoted_price_and_says_where_it_came_from(monkeypatch):
    monkeypatch.setattr(price_source, "_authority_price", lambda t: (99.32, "2026-12-09", "tradingview:EGX scanner"))

    price, source, as_of = price_source.resolve_current_price("PHAR.CA", 40.0)

    assert price == pytest.approx(99.32)
    assert source == "tradingview:EGX scanner"
    assert as_of == "2026-12-09"


def test_no_quote_anywhere_still_means_no_price(monkeypatch):
    monkeypatch.setattr(price_source, "_authority_price", lambda t: (None, "", ""))

    assert price_source.resolve_current_price("PHAR.CA", 40.0) == (None, "", "")


def test_a_withheld_name_leaves_no_gate_verdict_behind():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE valuation_models (ticker TEXT)")
    conn.execute("CREATE TABLE valuation_history (ticker TEXT)")
    conn.execute("CREATE TABLE valuation_gates (ticker TEXT)")
    for table in ("valuation_models", "valuation_history", "valuation_gates"):
        conn.execute(f"INSERT INTO {table} VALUES ('PHAR.CA')")

    delete_valuation_outputs(conn, "PHAR.CA")

    for table in ("valuation_models", "valuation_history", "valuation_gates"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_revenue_is_read_from_the_label_the_provider_actually_uses():
    """The provider says "Operating Revenue"; only looking for "Total Revenue"
    stored None for four of the five pharma names."""
    from valuation.normalization_engine import YFinanceNormalizer

    assert "Operating Revenue" in YFinanceNormalizer._INC["revenue"]
