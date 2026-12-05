"""
valuation.sanity_gates — economic plausibility checks on a finished fair value.

The seven models can produce a number that is arithmetically valid and
economically impossible: a fair value that implies a 26% dividend yield, a
P/E of 0.4, or a market capitalisation six times the company's revenue. Nothing
downstream caught those, so they reached the dashboard and the email as
"undervalued" and "overvalued" labels.

A fair value that fails a gate is withheld rather than published: silence is
correct, a mis-scaled number is not. The violations and the metrics behind them
are stored in valuation_gates so the reason is auditable.

Bands are wide on purpose. They exist to catch scale, currency and share-count
errors, not to overrule a model that is merely pessimistic.

Never called during scanner execution.
"""
from __future__ import annotations

from valuation.financial_parser import latest

# (low, high) bounds, inclusive. A value outside its band withholds the result.
BANDS: dict[str, tuple[float, float]] = {
    # Fair value per share divided by latest EPS.
    "implied_pe":          (1.5, 40.0),
    # Banks carry lower earnings multiples than the market.
    "implied_pe_bank":     (1.5, 25.0),
    # Latest dividend per share divided by fair value per share. Above 25% the
    # value implies a required return no equity market sustains, which is a
    # discount-rate assumption showing through, not a price view.
    "implied_div_yield":   (0.0, 0.25),
    # Market capitalisation implied by the fair value, against revenue.
    "price_to_sales":      (0.03, 30.0),
    # Market capitalisation implied by the fair value, against book equity.
    "price_to_book":       (0.15, 15.0),
    # Fair value against the live price. Catches catastrophic scale errors.
    "fair_value_to_price": (0.10, 10.0),
}


def _within(value: float, band: tuple[float, float]) -> bool:
    return band[0] <= value <= band[1]


def _is_bank(sector: str | None) -> bool:
    return "bank" in (sector or "").lower()


def evaluate_fair_value(
    ticker: str,
    fair_value: float | None,
    price: float | None,
    financials: list[dict],
    shares: float | None = None,
    sector: str | None = None,
) -> dict:
    """Return {'ok', 'violations', 'metrics'} for one finished fair value."""
    metrics: dict[str, float | None] = {}
    violations: list[str] = []

    if fair_value is None or fair_value <= 0:
        return {
            "ok": False,
            "violations": ["fair value is missing or non-positive"],
            "metrics": metrics,
        }

    eps = latest(financials, "eps")
    dividend = latest(financials, "dividend")
    revenue = latest(financials, "revenue")
    equity = latest(financials, "equity")

    # ── Implied P/E ─────────────────────────────────────────────────────────
    if eps and eps > 0:
        implied_pe = round(fair_value / eps, 4)
        metrics["implied_pe"] = implied_pe
        band = BANDS["implied_pe_bank"] if _is_bank(sector) else BANDS["implied_pe"]
        if not _within(implied_pe, band):
            violations.append(
                f"implied P/E at fair value {implied_pe:.1f} outside {band[0]}-{band[1]}"
            )

    # ── Implied dividend yield ──────────────────────────────────────────────
    if dividend and dividend > 0:
        implied_yield = round(dividend / fair_value, 6)
        metrics["implied_div_yield"] = implied_yield
        band = BANDS["implied_div_yield"]
        if not _within(implied_yield, band):
            violations.append(
                f"implied dividend yield at fair value {implied_yield * 100:.1f}% "
                f"outside {band[0] * 100:.0f}-{band[1] * 100:.0f}%"
            )

    # ── Market cap at fair value against revenue and book equity ────────────
    if shares and shares > 0:
        implied_cap = fair_value * shares
        metrics["implied_market_cap"] = round(implied_cap, 2)

        if revenue and revenue > 0:
            ps = round(implied_cap / revenue, 4)
            metrics["price_to_sales"] = ps
            band = BANDS["price_to_sales"]
            if not _within(ps, band):
                violations.append(
                    f"market cap at fair value is {ps:.2f}x revenue, outside {band[0]}-{band[1]}x"
                )

        if equity and equity > 0:
            pb = round(implied_cap / equity, 4)
            metrics["price_to_book"] = pb
            band = BANDS["price_to_book"]
            if not _within(pb, band):
                violations.append(
                    f"market cap at fair value is {pb:.2f}x book equity, outside "
                    f"{band[0]}-{band[1]}x"
                )

    # ── Fair value against the live price ───────────────────────────────────
    if price and price > 0:
        ratio = round(fair_value / price, 4)
        metrics["fair_value_to_price"] = ratio
        band = BANDS["fair_value_to_price"]
        if not _within(ratio, band):
            violations.append(
                f"fair value is {ratio:.3f}x the live price, outside {band[0]}-{band[1]}x"
            )
    else:
        metrics["fair_value_to_price"] = None

    return {"ok": not violations, "violations": violations, "metrics": metrics}
