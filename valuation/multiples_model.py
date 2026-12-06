"""
valuation.multiples_model — Relative valuation via market multiples.

Models: EV/EBITDA, Relative P/E, Relative P/B.

The multiple applied to a company is its sector's median, measured on the 27
names the scanner holds (valuation.peer_multiples), on the same taxonomy as the
model selection (valuation.model_selection).  The hand-typed reference tables
that used to live here are kept only as the last-resort fallback for a caller
that supplies nothing, and every result says which of the two it used.

Never called during scanner execution.
"""
from __future__ import annotations

from valuation.financial_parser import latest, average_growth, compute_growth_rates

# Last-resort reference multiples.  Not derived from peer data: used only when a
# caller cannot supply peer medians, and reported as "reference" in the result.
_REFERENCE_PE: dict[str, float] = {
    "Financial Services": 10.0, "Banks": 9.0, "Real Estate": 12.0,
    "Consumer Goods": 15.0, "Healthcare": 18.0, "Industrials": 11.0,
    "Technology": 20.0, "Telecommunications": 10.0, "Energy": 8.0,
    "Materials": 9.0, "default": 11.0,
}
_REFERENCE_EV_EBITDA: dict[str, float] = {
    "Financial Services": 8.0, "Banks": 7.0, "Real Estate": 9.0,
    "Consumer Goods": 10.0, "Healthcare": 12.0, "Industrials": 8.0,
    "Technology": 14.0, "Telecommunications": 7.0, "Energy": 6.0,
    "Materials": 7.0, "default": 8.5,
}
_REFERENCE_PB: dict[str, float] = {
    "Financial Services": 1.2, "Banks": 1.0, "Real Estate": 1.5,
    "Consumer Goods": 2.0, "Healthcare": 2.5, "Industrials": 1.3,
    "Technology": 3.0, "Telecommunications": 1.5, "Energy": 1.0,
    "Materials": 1.2, "default": 1.3,
}

# Last multiple actually applied, per ticker, for the run report.  The engine
# reads this so the card can say where the number came from.
LAST_MULTIPLE: dict[str, dict] = {}


def _reference(mapping: dict, key: str) -> float:
    return mapping.get(key, mapping["default"])


def _resolve(multiples: dict | None, key: str, reference: dict, group: str) -> tuple[float, str]:
    """Peer median when available, else the reference table."""
    if multiples:
        value = multiples.get(key)
        if value:
            basis = multiples.get("basis") or "peer median"
            return float(value), f"peer {basis}"
    return _reference(reference, group), "reference table (no peer median)"


def run_ev_ebitda(
    financials:  list[dict],
    assumptions: dict,
    group:       str | None = None,
    multiples:   dict | None = None,
) -> float | None:
    """Return EV/EBITDA implied per-share value."""
    ebitda  = latest(financials, "ebitda")
    shares  = latest(financials, "shares")
    cash    = latest(financials, "cash") or 0.0
    debt    = latest(financials, "debt") or 0.0

    if not ebitda or not shares or shares <= 0 or ebitda <= 0:
        return None

    multiple, basis = _resolve(multiples, "ev_ebitda", _REFERENCE_EV_EBITDA, group or "")
    ev_implied  = ebitda * multiple
    equity_val  = ev_implied + cash - debt
    if equity_val <= 0:
        return None
    LAST_MULTIPLE.setdefault("ev_ebitda", {})["multiple"] = multiple
    LAST_MULTIPLE["ev_ebitda"]["basis"] = basis
    return round(equity_val / shares, 4)


def run_pe(
    financials:  list[dict],
    assumptions: dict,
    group:       str | None = None,
    multiples:   dict | None = None,
) -> float | None:
    """Return P/E multiple implied per-share value."""
    eps    = latest(financials, "eps")
    shares = latest(financials, "shares")
    if not eps or eps <= 0 or not shares:
        return None

    multiple, basis = _resolve(multiples, "pe", _REFERENCE_PE, group or "")

    # PEG adjustment: a company growing earnings faster than the multiple
    # implies is worth a little more than the peer median.  Capped at +15%.
    growth_rates = compute_growth_rates(financials)
    g_eps = average_growth(growth_rates["eps"])
    if g_eps is not None and g_eps > 0.10:
        peg = multiple / (g_eps * 100)
        if peg < 1.0:
            multiple = min(multiple * 1.15, multiple + 2.0)
            basis += " + PEG premium"

    LAST_MULTIPLE.setdefault("pe", {})["multiple"] = round(multiple, 4)
    LAST_MULTIPLE["pe"]["basis"] = basis
    return round(eps * multiple, 4)


def run_pb(
    financials:  list[dict],
    assumptions: dict,
    group:       str | None = None,
    multiples:   dict | None = None,
) -> float | None:
    """Return P/B multiple implied per-share value."""
    equity = latest(financials, "equity")
    shares = latest(financials, "shares")
    if not equity or not shares or shares <= 0:
        return None

    bvps     = equity / shares
    multiple, basis = _resolve(multiples, "pb", _REFERENCE_PB, group or "")

    # ROE-adjusted P/B: a bank earning well above its cost of equity is worth
    # more than book, and the peer median already prices the average one.
    roe = latest(financials, "roe")
    if roe and roe > 0.15:
        multiple = min(multiple * 1.10, multiple + 0.3)
        basis += " + ROE premium"

    LAST_MULTIPLE.setdefault("pb", {})["multiple"] = round(multiple, 4)
    LAST_MULTIPLE["pb"]["basis"] = basis
    return round(bvps * multiple, 4)
