"""A price the code cannot verify is not a price.

PHAR was published at 40.00 against a 99.32 close because it had no row in the
price authority, and the resolver fell back to the provider field. The page then
showed a 27.7% upside that was really a 48% downside. These tests hold the
fail-closed rule in both places it has to exist: the resolver and the engine.
"""
from __future__ import annotations

import pytest

from valuation import price_source
from valuation.valuation_engine import run_valuation


def test_no_authority_row_means_no_price_even_with_a_provider_price(monkeypatch):
    monkeypatch.setattr(price_source, "_authority_price", lambda ticker: (None, "", ""))
    price, source, as_of = price_source.resolve_current_price("PHAR.CA", 40.0)
    assert price is None
    assert source == ""
    assert as_of == ""


def test_the_authority_price_wins_over_a_stale_provider_price(monkeypatch):
    monkeypatch.setattr(price_source, "_authority_price", lambda ticker: (99.32, "2026-12-09", "price_authority:universe_snapshot.db"))
    price, source, as_of = price_source.resolve_current_price("PHAR.CA", 40.0)
    assert price == pytest.approx(99.32)
    assert source == "price_authority:universe_snapshot.db"
    assert as_of == "2026-12-09"


def test_a_missing_price_withholds_the_valuation():
    """The engine refuses before it reads anything else."""
    assert run_valuation("PHAR.CA", None) is None
    assert run_valuation("PHAR.CA", 0.0) is None
