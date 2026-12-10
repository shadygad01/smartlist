"""A no-growth floor must not be averaged into growth models."""
from __future__ import annotations

from valuation.model_selection import blend
from valuation.valuation_engine import _trailing_revenue_growth

RESULTS = {"dcf": 78.71, "ev_ebitda": 66.84, "earnings_power": 32.46, "pe": 78.96}


def test_floor_model_leaves_the_blend_but_stays_in_the_range():
    blended = blend("MATERIALS", RESULTS, floor_only={"earnings_power"})
    assert "earnings_power" not in blended["used"]
    assert blended["floors"] == {"earnings_power": 32.46}
    assert abs(blended["value"] - 74.3056) < 0.01
    assert blended["low"] == 32.46
    assert blended["high"] == 78.96


def test_without_the_flag_the_floor_is_blended_as_before():
    blended = blend("MATERIALS", RESULTS)
    assert "earnings_power" in blended["used"]
    assert blended["value"] < 69.0
    assert blended["low"] == 32.46


def test_floor_only_never_leaves_one_model_alone():
    blended = blend("MATERIALS", {"earnings_power": 32.46, "dcf": 78.71},
                    floor_only={"earnings_power"})
    assert blended["single_model"] is True
    assert blended["value"] == 78.71


def test_growth_helper_reads_the_stored_years():
    financials = [
        {"revenue": 4_675_002_824.0},
        {"revenue": 6_042_831_338.0},
        {"revenue": 8_729_782_821.0},
        {"revenue": 12_447_320_081.0},
        {"revenue": 12_807_509_308.0},
    ]
    growth = _trailing_revenue_growth(financials)
    assert growth is not None and 0.25 < growth < 0.30
    assert _trailing_revenue_growth([{"revenue": 10.0}]) is None
    assert _trailing_revenue_growth([]) is None
