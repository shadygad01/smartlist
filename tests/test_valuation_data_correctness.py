"""
tests/test_valuation_data_correctness.py

Regression tests for the data-correctness layer that sits between collection and
the fair-value models:

  1. currency   — statements in a reporting currency other than the trading one
                  are converted before any per-share model runs (ORAS: USD → EGP)
  2. shares     — the two share counts are reconciled into one (ORHD: 1.13bn
                  filed vs 3.65bn traded)
  3. units      — a statement or period quoted in thousands is rescaled, without
                  touching legitimate small ratios
  4. gates      — a fair value whose implied P/E, dividend yield or market cap
                  against revenue/equity is outside a sane band is withheld
  5. prices     — the authoritative price wins over a stale provider price

Run with: pytest tests/test_valuation_data_correctness.py -v
"""
from __future__ import annotations

import price_authority

from valuation.currency import (
    convert_rows,
    currencies_differ,
    fetch_fx_rate,
)
from valuation.price_source import resolve_current_price
from valuation.sanity_gates import evaluate_fair_value
from valuation.share_reconciliation import reconcile_shares
from valuation.units import normalize_units


def _row(**overrides) -> dict:
    base = {
        "year": 2025,
        "quarter": None,
        "revenue": 1000.0,
        "gross_profit": 400.0,
        "operating_income": 200.0,
        "ebit": 200.0,
        "ebitda": 240.0,
        "net_income": 120.0,
        "operating_cash_flow": 150.0,
        "free_cash_flow": 100.0,
        "cash": 300.0,
        "debt": 200.0,
        "equity": 800.0,
        "assets": 1500.0,
        "liabilities": 700.0,
        "book_value": 800.0,
        "eps": 1.2,
        "dividend": 0.4,
        "capex": -50.0,
        "shares": 100.0,
    }
    base.update(overrides)
    return base


# ── 1. Currency ───────────────────────────────────────────────────────────────

class TestCurrency:
    def test_detects_cross_currency_filer(self):
        assert currencies_differ("USD", "EGP") is True
        assert currencies_differ("EGP", "EGP") is False
        assert currencies_differ(None, "EGP") is False

    def test_identity_rate_when_currencies_match(self):
        rate, source, _ = fetch_fx_rate("EGP", "EGP")
        assert rate == 1.0
        assert source == "identity"

    def test_unknown_pair_returns_no_rate(self):
        # A pair with no live source and no fallback must not silently convert.
        rate, source, _ = fetch_fx_rate("XYZ", "EGP")
        assert rate is None
        assert source == ""

    def test_conversion_scales_monetary_and_per_share_not_shares(self):
        rows = [_row(), _row(year=2024, eps=1.0, dividend=0.3)]
        out = convert_rows(rows, 50.0)

        assert out[0]["revenue"] == 50000.0
        assert out[0]["equity"] == 40000.0
        assert out[0]["eps"] == 60.0
        assert out[0]["dividend"] == 20.0
        # A share count is currency independent.
        assert out[0]["shares"] == 100.0

    def test_oras_shaped_input_produces_a_sane_pound_value(self):
        # ORAS in miniature: statements in USD, price in EGP.
        usd_rows = [_row(revenue=5_049_800_000.0, equity=872_500_000.0,
                         net_income=194_800_000.0, eps=1.77, dividend=0.47,
                         cash=1_369_700_000.0, debt=314_900_000.0,
                         shares=110_243_935.0)]
        fx = 53.78
        egp = convert_rows(usd_rows, fx)

        price_egp = 738.0
        pe_multiple = 9.0
        fair_value = egp[0]["eps"] * pe_multiple
        # 1.77 USD is about 95 EGP, so a 9x multiple is about 856 EGP against a
        # 738 EGP price — a value of the same order as the price, not 1/50 of it.
        assert 700 < fair_value < 1000
        assert 0.8 < fair_value / price_egp < 1.5


# ── 2. Share counts ──────────────────────────────────────────────────────────

class TestShareReconciliation:
    def test_market_count_overrides_a_stale_filed_count(self):
        rows = [_row(shares=1_130_473_523.0, net_income=5_672_454_245.0, eps=5.02)]
        out, record = reconcile_shares(rows, 3_650_130_360.0, ticker="ORHD.CA")

        assert record["action"] == "market_count_overrides_statement"
        assert out[0]["shares"] == 3_650_130_360.0
        # EPS is recomputed on the reconciled count.
        assert abs(out[0]["eps"] - 5_672_454_245.0 / 3_650_130_360.0) < 1e-3
        # Per-share dividend is rescaled by the same ratio.
        assert abs(out[0]["dividend"] - 0.4 * (1_130_473_523.0 / 3_650_130_360.0)) < 1e-3

    def test_agreeing_counts_are_left_alone(self):
        rows = [_row(shares=3_000_000_000.0, net_income=9_000_000_000.0, eps=3.0)]
        out, record = reconcile_shares(rows, 3_010_000_000.0)

        assert record["action"] == "counts_agree"
        assert out[0]["eps"] == 3.0

    def test_missing_market_count_falls_back_to_statement(self):
        rows = [_row()]
        out, record = reconcile_shares(rows, None)

        assert record["action"] == "statement_count_only"
        assert out[0]["shares"] == 100.0

    def test_inconsistent_eps_is_replaced_by_net_income_per_share(self):
        # COMI-shaped: reported EPS well below net income per share.
        rows = [_row(shares=3_300_000_000.0, net_income=82_238_852_000.0, eps=18.25)]
        out, _ = reconcile_shares(rows, 3_300_000_000.0)

        assert abs(out[0]["eps"] - 82_238_852_000.0 / 3_300_000_000.0) < 1e-3


# ── 3. Statement units ──────────────────────────────────────────────────────

class TestUnits:
    def test_thousands_column_is_rescaled(self):
        rows = [
            _row(year=2023),
            _row(year=2024, revenue=1200.0, net_income=130.0, eps=1.3),
            # This period arrives in thousands: every monetary field is /1000.
            _row(year=2025, revenue=1.3, gross_profit=0.5, operating_income=0.25,
                 ebit=0.25, ebitda=0.3, net_income=0.12, operating_cash_flow=0.15,
                 free_cash_flow=0.1, cash=0.3, debt=0.2, equity=0.8,
                 assets=1.5, liabilities=0.7, book_value=0.8, capex=-0.05),
        ]
        out, corrections = normalize_units(rows, anchor=100_000.0, ticker="TEST.CA")

        assert corrections, "a 1000x period must be corrected"
        last = out[-1]
        assert 1000 < last["revenue"] < 1500
        assert 700 < last["equity"] < 900
        assert 100 < last["net_income"] < 150

    def test_whole_statement_in_thousands_is_rescaled_against_market_cap(self):
        rows = [
            _row(year=2024, equity=0.8, assets=1.5, cash=0.3, debt=0.2,
                 liabilities=0.7, book_value=0.8),
            _row(year=2025, equity=0.9, assets=1.6, cash=0.35, debt=0.25,
                 liabilities=0.7, book_value=0.9),
            _row(year=2023, equity=0.7, assets=1.4, cash=0.25, debt=0.15,
                 liabilities=0.7, book_value=0.7),
        ]
        # Market cap of 1.0bn against a balance sheet of 0.8 = thousands.
        out, corrections = normalize_units(rows, anchor=1_000_000.0, ticker="TEST.CA")

        assert any(c["scope"] == "statement:balance" for c in corrections)
        assert out[-1]["equity"] > 100_000

    def test_legitimate_small_ratios_are_not_touched(self):
        # EAST-shaped: cash flow is a tiny fraction of net income and revenue is
        # a small fraction of market cap. Neither is a unit error.
        rows = [
            _row(year=2024, operating_cash_flow=130_000_000.0,
                 net_income=9_700_000_000.0, revenue=37_000_000_000.0,
                 equity=16_700_000_000.0, assets=43_500_000_000.0,
                 shares=3_000_000_000.0, eps=3.23, dividend=3.01,
                 cash=181_000_000.0, debt=11_480_000_000.0,
                 liabilities=26_890_000_000.0, book_value=16_700_000_000.0),
            _row(year=2025, operating_cash_flow=140_000_000.0,
                 net_income=9_800_000_000.0, revenue=38_000_000_000.0,
                 equity=17_000_000_000.0, assets=44_000_000_000.0,
                 shares=3_000_000_000.0, eps=3.27, dividend=3.02,
                 cash=185_000_000.0, debt=11_500_000_000.0,
                 liabilities=27_000_000_000.0, book_value=17_000_000_000.0),
        ]
        _, corrections = normalize_units(rows, anchor=101_000_000_000.0, ticker="EAST.CA")

        assert corrections == []

    def test_piastre_eps_is_corrected(self):
        rows = [_row(net_income=120.0, shares=100.0, eps=120.0)]  # EPS in piastres
        out, corrections = normalize_units(rows, anchor=None)

        assert out[0]["eps"] == 1.2
        assert any(c["scope"] == "field:eps" for c in corrections)


# ── 4. Sanity gates ─────────────────────────────────────────────────────────

class TestSanityGates:
    def test_sane_value_passes(self):
        financials = [_row(net_income=1_000_000_000.0, eps=10.0, revenue=8_000_000_000.0,
                           equity=6_000_000_000.0, dividend=0.5, shares=100_000_000.0)]
        gate = evaluate_fair_value(
            "TEST.CA", fair_value=120.0, price=100.0, financials=financials,
            shares=100_000_000.0, sector="Industrials",
        )
        assert gate["ok"] is True
        assert gate["violations"] == []

    def test_implied_pe_outside_band_withholds(self):
        financials = [_row(eps=1.0, net_income=100_000_000.0, revenue=5_000_000_000.0,
                           equity=3_000_000_000.0, shares=100_000_000.0)]
        gate = evaluate_fair_value(
            "TEST.CA", fair_value=500.0, price=100.0, financials=financials,
            shares=100_000_000.0, sector="Industrials",
        )
        assert gate["ok"] is False
        assert any("P/E" in v for v in gate["violations"])

    def test_implied_dividend_yield_outside_band_withholds(self):
        # EAST-shaped: fair value implies a 26% yield.
        financials = [_row(eps=2.89, net_income=9_710_000_000.0, dividend=3.01,
                           revenue=37_000_000_000.0, equity=16_700_000_000.0,
                           shares=3_000_000_000.0)]
        gate = evaluate_fair_value(
            "EAST.CA", fair_value=11.41, price=33.77, financials=financials,
            shares=3_000_000_000.0, sector="Consumer Goods",
        )
        assert gate["ok"] is False
        assert any("dividend yield" in v for v in gate["violations"])

    def test_catastrophic_scale_error_withholds(self):
        # ORAS before the currency fix: fair value 18.37 against a 738 price.
        financials = [_row(eps=1.81, net_income=199_100_000.0, dividend=0.47,
                           revenue=5_451_100_000.0, equity=986_600_000.0,
                           shares=110_243_935.0)]
        gate = evaluate_fair_value(
            "ORAS.CA", fair_value=18.37, price=738.0, financials=financials,
            shares=110_243_935.0, sector="Engineering & Construction",
        )
        assert gate["ok"] is False
        assert any("live price" in v for v in gate["violations"])

    def test_missing_fair_value_withholds(self):
        gate = evaluate_fair_value("TEST.CA", None, 100.0, [_row()], shares=100.0)
        assert gate["ok"] is False


# ── 5. Price source ─────────────────────────────────────────────────────────

class TestPriceSource:
    def test_authoritative_price_wins_over_stale_provider_price(self, monkeypatch):
        monkeypatch.setattr(price_authority, "get_current_price", lambda t: 738.0)
        monkeypatch.setattr(price_authority, "get_price_date", lambda t: "2026-12-04")

        price, source, as_of = resolve_current_price("ORAS.CA", 71.05)

        assert price == 738.0
        assert source.startswith("price_authority")
        assert as_of == "2026-12-04"

    def test_no_authority_price_means_no_price(self, monkeypatch):
        """This test used to assert the opposite, and that assertion was the bug.

        ORAS quoted at 71.05 against a 738 close, PHAR at 40.00 against 99.32:
        both had no authority row, both fell back to the provider field, and
        both were published with an upside computed from a price months old.
        A provider price the code cannot verify is not a price.
        """
        monkeypatch.setattr(price_authority, "get_current_price", lambda t: None)

        price, source, _ = resolve_current_price("ORAS.CA", 71.05)

        assert price is None
        assert source == ""
