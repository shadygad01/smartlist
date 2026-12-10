"""
valuation.model_selection — one sector taxonomy, and the models that fit it.

The engine used to run all seven models for every company and blend them with
fixed weights.  That averaging is what produced COMI's 234.62: residual income
said 69.70, DCF said 331, P/E said 315, and the blend split the difference
between methods that do not apply to a bank.  A DCF on a bank discounts cash
flows that are not free cash flow; an EV/EBITDA on a bank divides enterprise
value by a number that has no meaning when debt is the raw material.

This module owns two things and nothing else:

  valuation_group(sector)   the single taxonomy.  config.SECTORS is the source
                            of the sector label; this maps each label to one of
                            the ten valuation groups.  Nothing else in the
                            valuation package may keep its own sector table.

  models_for(group)         which models apply, with weights, and which one is
                            primary.  A model that does not fit the business is
                            not run at all, so it cannot drag the average.

The range replaces the old bull/base/bear, which were a fake scenario spread:
they were the model minimum and maximum clipped to +/-40% of the blend.  The
range here is the real spread of the models that apply, and the blend is stated
as a point inside it.
"""
from __future__ import annotations

# ── One taxonomy ──────────────────────────────────────────────────────────────

SECTOR_TO_GROUP: dict[str, str] = {
    "Banking":                  "BANK",
    "Financial Services":       "FINANCIAL",
    "Financial Technology":     "FINANCIAL",
    "Real Estate":              "REAL_ESTATE",
    "Engineering & Construction": "CONTRACTOR",
    "Construction Materials":   "MATERIALS",
    "Basic Resources":          "MATERIALS",
    "Chemicals & Fertilizers":  "MATERIALS",
    "Consumer Goods":           "CONSUMER",
    "Food & Beverages":         "CONSUMER",
    "Automotive":               "CONSUMER",
    "Industrial":               "INDUSTRIAL",
    "Manufacturing":            "INDUSTRIAL",
    "Healthcare":               "HEALTHCARE",
    "Telecommunications":       "TELECOM",
    "Technology":               "TECH",
}

DEFAULT_GROUP = "GENERAL"

# ── Which models fit which business ───────────────────────────────────────────
# Weights are within-group and must sum to 1.0.
#   dcf              free cash flow to the firm, for businesses whose capex is
#                    maintenance and growth rather than inventory
#   residual_income  book value plus the value of returns above the cost of
#                    equity: the right frame when book value is the operating
#                    asset, as at a bank
#   earnings_power   normalised EBIT capitalised: no growth assumption at all
#   ev_ebitda        enterprise value against operating earnings, peer multiple
#   pe               price against earnings, peer multiple
#   pb               price against book, peer multiple
# DDM is deliberately absent from every group: with a fixed payout assumption
# it double counts the dividend policy that residual income already carries,
# and with a 4% growth seed it was the least defensible of the seven.

GROUP_MODELS: dict[str, dict[str, float]] = {
    "BANK":        {"residual_income": 0.60, "pb": 0.40},
    "FINANCIAL":   {"pb": 0.50, "residual_income": 0.50},
    "REAL_ESTATE": {"ev_ebitda": 0.40, "pb": 0.35, "residual_income": 0.25},
    "CONTRACTOR":  {"dcf": 0.30, "ev_ebitda": 0.30, "earnings_power": 0.20, "pe": 0.20},
    "MATERIALS":   {"dcf": 0.35, "ev_ebitda": 0.30, "earnings_power": 0.20, "pe": 0.15},
    "CONSUMER":    {"dcf": 0.30, "pe": 0.25, "ev_ebitda": 0.25, "earnings_power": 0.20},
    "INDUSTRIAL":  {"dcf": 0.35, "ev_ebitda": 0.25, "earnings_power": 0.25, "pe": 0.15},
    "HEALTHCARE":  {"dcf": 0.35, "ev_ebitda": 0.35, "pe": 0.30},
    "TELECOM":     {"dcf": 0.40, "ev_ebitda": 0.35, "pe": 0.25},
    "TECH":        {"pe": 0.40, "ev_ebitda": 0.35, "dcf": 0.25},
    "GENERAL":     {"dcf": 0.30, "ev_ebitda": 0.25, "pe": 0.25, "earnings_power": 0.20},
}

# The model a reader should look at first for this group, and why.
GROUP_PRIMARY: dict[str, str] = {
    "BANK":        "residual_income",
    "FINANCIAL":   "pb",
    "REAL_ESTATE": "ev_ebitda",
    "CONTRACTOR":  "dcf",
    "MATERIALS":   "dcf",
    "CONSUMER":    "pe",
    "INDUSTRIAL":  "dcf",
    "HEALTHCARE":  "pe",
    "TELECOM":     "ev_ebitda",
    "TECH":        "pe",
    "GENERAL":     "dcf",
}

# A model whose value sits this far from the group median is a broken model for
# this run, not a different opinion.  Wider than the old 3x because the models
# now share one cost of capital, so a legitimate spread is narrower, not wider.
OUTLIER_FACTOR = 5.0


GROUP_LABEL: dict[str, str] = {
    "BANK":        "Bank — residual income and P/B",
    "FINANCIAL":   "Financial services — P/B and residual income",
    "REAL_ESTATE": "Real estate — EV/EBITDA, P/B, residual income",
    "CONTRACTOR":  "Contractor — DCF, EV/EBITDA, earnings power, P/E",
    "MATERIALS":   "Materials — DCF, EV/EBITDA, earnings power, P/E",
    "CONSUMER":    "Consumer — DCF, P/E, EV/EBITDA, earnings power",
    "INDUSTRIAL":  "Industrial — DCF, EV/EBITDA, earnings power, P/E",
    "HEALTHCARE":  "Healthcare — DCF, EV/EBITDA, P/E",
    "TELECOM":     "Telecom — DCF, EV/EBITDA, P/E",
    "TECH":        "Technology — P/E, EV/EBITDA, DCF",
    "GENERAL":     "General — DCF, EV/EBITDA, P/E, earnings power",
}


def group_label(group: str | None) -> str:
    return GROUP_LABEL.get(group or DEFAULT_GROUP, GROUP_LABEL[DEFAULT_GROUP])


def valuation_group(sector: str | None) -> str:
    """Map a config.SECTORS label to its valuation group."""
    if not sector:
        return DEFAULT_GROUP
    return SECTOR_TO_GROUP.get(sector.strip(), DEFAULT_GROUP)


def models_for(group: str) -> dict[str, float]:
    """The models that apply to a group, with their within-group weights."""
    return dict(GROUP_MODELS.get(group, GROUP_MODELS[DEFAULT_GROUP]))


def primary_model(group: str) -> str:
    return GROUP_PRIMARY.get(group, GROUP_PRIMARY[DEFAULT_GROUP])


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def blend(
    group: str,
    results: dict[str, float | None],
    floor_only: set[str] | None = None,
) -> dict:
    """Blend the models that apply to this group and report the spread.

    Returns {value, low, high, used, floors, excluded, single_model, spread_ratio}.
    value is None when fewer than two models produced a usable number: one
    model is a number, not a valuation, and the caller should withhold it.

    floor_only names models kept out of the weighted value but left in the
    range. A no-growth floor averaged into growth models is not a second
    opinion: it answers a different question, and averaging it in manufactures
    a spread that is not in the data.
    """
    weights = models_for(group)
    floor_only = floor_only or set()
    excluded: list[dict] = []
    floors: dict[str, float] = {}

    candidates: dict[str, float] = {}
    for model, weight in weights.items():
        value = results.get(model)
        if value is None or value <= 0:
            excluded.append({"model": model, "reason": "no value"})
            continue
        if model in floor_only:
            floors[model] = value
            excluded.append({
                "model": model,
                "reason": "floor only: a no-growth value is not blended with growth models",
            })
            continue
        candidates[model] = value

    if len(candidates) >= 3:
        med = _median(list(candidates.values()))
        lower, upper = med / OUTLIER_FACTOR, med * OUTLIER_FACTOR
        for model in list(candidates):
            if not (lower <= candidates[model] <= upper):
                excluded.append({
                    "model": model,
                    "reason": f"value {candidates[model]:.2f} outside "
                              f"{lower:.2f}..{upper:.2f} around the model median",
                })
                del candidates[model]

    if not candidates:
        return {"value": None, "low": None, "high": None,
                "used": [], "floors": {}, "excluded": excluded,
                "single_model": False, "spread_ratio": None}

    total_w = sum(weights[m] for m in candidates)
    value = sum(candidates[m] * weights[m] for m in candidates) / total_w

    low = min(list(candidates.values()) + list(floors.values()))
    high = max(candidates.values())

    return {
        "value": round(value, 4),
        "low": round(low, 4),
        "high": round(high, 4),
        "used": sorted(candidates),
        "floors": dict(floors),
        "excluded": excluded,
        "single_model": len(candidates) == 1,
        "spread_ratio": round(high / low, 3) if low > 0 else None,
    }
