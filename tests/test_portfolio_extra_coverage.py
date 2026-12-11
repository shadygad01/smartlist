"""
Every name he holds outside the scanner universe must at least have a price.

His book has three names outside the 27-symbol universe: PHAR, CSAG and IRON.
portfolio_extra_prices exists to price those without pulling them into STOCKS,
the gate, the signal engine or the backtests. This test pins that the list keeps
up with the book, so a holding cannot quietly lose its price.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import portfolio_extra_prices as px  # noqa: E402
from config.scanner_config import get_constitutional_universe  # noqa: E402
from holdings import load_holdings  # noqa: E402


class TestEveryHoldingOutsideTheUniverseIsPriced:

    def test_no_holding_is_left_without_a_price_source(self):
        universe = set(get_constitutional_universe())
        outside = {t for t in load_holdings() if t not in universe}
        priced = set(px.PORTFOLIO_EXTRA_TICKERS)
        missing = sorted(outside - priced)
        assert not missing, f"holdings outside the universe with no price source: {missing}"

    def test_iron_is_the_egyptian_iron_and_steel_company(self):
        # Verified against EGX:IRON, ISIN EGS3D061C015, not Ezz Steel (ESRS).
        assert "IRON.CA" in px.PORTFOLIO_EXTRA_TICKERS
        assert "Iron" in px.NAMES["IRON.CA"]

    def test_a_missing_quote_is_skipped_rather_than_guessed(self, monkeypatch):
        monkeypatch.setattr(px, "_tv_batch_quote", lambda tickers: {})
        monkeypatch.setattr(px, "_yfinance_quote", lambda ticker: None)
        assert px.fetch_portfolio_extra_prices() == []
