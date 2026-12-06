"""
tests.test_cost_of_capital — the one set of rates every model shares.

These tests pin the two properties that were missing before: a beta that comes
from the company's own price history rather than a seed of 1.0, and a terminal
growth rate that is consistent with the inflation the cash flows are in.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from valuation.cost_of_capital import (
    DEFAULT_ERP,
    DEFAULT_RISK_FREE,
    INFLATION_TARGET,
    MIN_SPREAD_OVER_GROWTH,
    build_cost_of_capital,
    estimate_beta,
    group_beta_median,
    load_price_panel,
    terminal_growth,
)


def _weekly_series(weekly_returns: list[float], start: date = date(2024, 1, 1)):
    """Build [(week, close)] from a list of weekly returns."""
    out = []
    level = 100.0
    d = start
    out.append((d.isoformat(), level))
    for r in weekly_returns:
        level *= (1 + r)
        d += timedelta(days=7)
        out.append((d.isoformat(), level))
    return out


def _panel_from(returns_by_symbol: dict[str, list[float]]):
    return {f"{sym}.CA": _weekly_series(rs) for sym, rs in returns_by_symbol.items()}


def test_beta_of_a_stock_that_is_the_market_is_one():
    rng = [0.01 * math.sin(i / 3.0) for i in range(120)]
    panel = _panel_from({"AAA": rng, "BBB": rng, "CCC": rng})
    est = estimate_beta("AAA", panel)
    assert est is not None
    assert abs(est["beta"] - 1.0) < 1e-6


def test_beta_recovers_a_known_double():
    base = [0.01 * math.sin(i / 4.0) for i in range(120)]
    panel = _panel_from({
        "AAA": [2 * r for r in base],
        "BBB": base,
        "CCC": base,
    })
    est = estimate_beta("AAA", panel)
    assert est is not None
    # market = (2x + x + x)/3 = 4x/3, so beta = 2*(4/3)/(16/9) = 1.5
    assert abs(est["beta"] - 1.5) < 1e-6


def test_short_history_returns_none():
    panel = _panel_from({"AAA": [0.01] * 10, "BBB": [0.01] * 10})
    assert estimate_beta("AAA", panel) is None


def test_flat_stock_has_no_beta():
    flat = [0.0] * 120
    moving = [0.01 * math.sin(i / 5.0) for i in range(120)]
    panel = _panel_from({"AAA": flat, "BBB": moving, "CCC": moving})
    assert estimate_beta("AAA", panel) is None


def test_group_median_uses_estimable_members():
    base = [0.01 * math.sin(i / 4.0) for i in range(120)]
    panel = _panel_from({
        "AAA": base,
        "BBB": [2 * r for r in base],
        "CCC": base,
    })
    median = group_beta_median(["AAA", "BBB", "CCC", "ZZZ"], panel)
    assert median is not None
    assert 0.5 < median < 1.6


def test_terminal_growth_is_inflation_plus_real_growth():
    g, basis = terminal_growth(0.25)
    assert abs(g - (INFLATION_TARGET + 0.02)) < 1e-9
    assert "inflation target" in basis


def test_terminal_growth_never_approaches_the_discount_rate():
    for ke in (0.08, 0.10, 0.12, 0.30):
        g, _ = terminal_growth(ke)
        assert g <= ke - MIN_SPREAD_OVER_GROWTH + 1e-9
        assert g >= 0


def test_cost_of_capital_uses_the_stored_risk_free_rate():
    coc = build_cost_of_capital("COMI", {"risk_free_rate": 0.20}, "BANK")
    assert coc.risk_free == 0.20
    assert abs(coc.ke - (0.20 + coc.beta * DEFAULT_ERP)) < 1e-9
    assert coc.wacc == coc.ke          # banks discount at cost of equity
    assert "cost of equity" in " ".join(coc.notes)


def test_beta_falls_back_to_one_without_history():
    coc = build_cost_of_capital("ORHD", {"risk_free_rate": 0.20}, "REAL_ESTATE")
    assert coc.beta == 1.0
    assert "no usable price history" in coc.beta_source


def test_beta_is_kept_inside_a_defensible_range():
    base = [0.01 * math.sin(i / 4.0) for i in range(120)]
    panel = _panel_from({"AAA": [8 * r for r in base], "BBB": base, "CCC": base})
    coc = build_cost_of_capital(
        "AAA", {"risk_free_rate": 0.20}, "INDUSTRIAL", panel=panel,
    )
    assert coc.beta <= 1.80
    assert any("capped" in n for n in coc.notes)


def test_repository_price_panel_yields_real_betas():
    panel = load_price_panel("egypt_stocks_5yr_data_updated.csv")
    assert len(panel) >= 20
    est = estimate_beta("COMI", panel)
    assert est is not None
    assert 0.2 <= est["beta"] <= 1.8
    assert est["n"] >= 60
