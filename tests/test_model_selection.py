"""
tests.test_model_selection — one taxonomy, models that fit the business, and a
range that is the real spread rather than a clipped scenario.
"""
from __future__ import annotations

import pytest

from config.scanner_config import SECTORS
from valuation.model_selection import (
    DEFAULT_GROUP,
    GROUP_MODELS,
    blend,
    models_for,
    primary_model,
    valuation_group,
)


def test_every_ticker_in_the_universe_maps_to_a_group():
    for ticker, sector in SECTORS.items():
        group = valuation_group(sector)
        assert group in GROUP_MODELS, f"{ticker} ({sector}) has no valuation group"


def test_unknown_sector_falls_back_to_general():
    assert valuation_group("Shipbuilding") == DEFAULT_GROUP
    assert valuation_group(None) == DEFAULT_GROUP


def test_weights_sum_to_one_for_every_group():
    for group, weights in GROUP_MODELS.items():
        assert abs(sum(weights.values()) - 1.0) < 1e-9, group


def test_primary_model_is_always_in_the_group():
    for group in GROUP_MODELS:
        assert primary_model(group) in GROUP_MODELS[group]


def test_a_bank_is_not_valued_on_a_dcf():
    weights = models_for(valuation_group("Banking"))
    assert "dcf" not in weights
    assert "ev_ebitda" not in weights
    assert "residual_income" in weights


def test_a_real_estate_developer_is_not_valued_on_a_dcf():
    weights = models_for(valuation_group("Real Estate"))
    assert "dcf" not in weights
    assert "ev_ebitda" in weights


def test_no_group_still_uses_a_dividend_discount_model():
    for weights in GROUP_MODELS.values():
        assert "ddm" not in weights


def test_blend_reports_the_spread_of_the_models_that_apply():
    out = blend("BANK", {"residual_income": 70.0, "pb": 90.0, "dcf": 331.0})
    # the dcf does not apply to a bank, so it cannot move the answer
    assert out["used"] == ["pb", "residual_income"]
    assert out["low"] == 70.0 and out["high"] == 90.0
    assert out["value"] == pytest.approx(0.6 * 70.0 + 0.4 * 90.0, rel=1e-6)


def test_a_single_model_is_not_a_valuation():
    out = blend("BANK", {"residual_income": 70.0})
    assert out["single_model"] is True
    assert out["value"] is not None      # caller decides to withhold
    assert out["low"] == out["high"] == 70.0


def test_an_absurd_model_is_excluded_and_named():
    out = blend("CONTRACTOR", {
        "dcf": 10.0, "ev_ebitda": 12.0, "earnings_power": 11.0, "pe": 900.0,
    })
    assert "pe" not in out["used"]
    assert any(e["model"] == "pe" for e in out["excluded"])
    assert out["spread_ratio"] < 2


def test_blend_with_nothing_usable_returns_none():
    out = blend("TELECOM", {"dcf": None, "pe": -3.0})
    assert out["value"] is None
    assert out["low"] is None and out["high"] is None
