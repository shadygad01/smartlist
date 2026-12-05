"""
valuation.price_source — resolve the price a fair value is compared against.

The valuation pipeline used to take its price from the provider info dict. For
EGX symbols that field is frequently weeks or months stale (Arcc quoted at 10.50
against 67.09, Orascom Construction at 71.05 against 738), so every stored
discount, every history row and every "undervalued" label was computed against
a price that no longer existed.

PriceAuthority (universe_snapshot.db) is the system's single source of truth for
current prices, refreshed by the daily scan. It wins whenever it has a value;
the provider price is only a fallback, and any large disagreement is logged.

Never called during scanner execution.
"""
from __future__ import annotations

from datetime import date

# Disagreement above which the provider price is reported as stale.
DIVERGENCE_WARN = 0.25


def _authority_price(ticker: str) -> tuple[float | None, str]:
    try:
        from price_authority import get_current_price, get_price_date

        price = get_current_price(ticker)
        if price and price > 0:
            return float(price), get_price_date(ticker)
    except Exception as exc:  # price_authority or DB unavailable
        print(f"[PriceSource] price_authority unavailable for {ticker}: {exc}")
    return None, ""


def resolve_current_price(
    ticker: str,
    provider_price: float | None = None,
) -> tuple[float | None, str, str]:
    """Return (price, source, as_of) for `ticker`."""
    authority, authority_date = _authority_price(ticker)

    if authority:
        if provider_price and provider_price > 0:
            gap = abs(provider_price / authority - 1.0)
            if gap > DIVERGENCE_WARN:
                print(
                    f"[PriceSource] {ticker}: provider price {provider_price:.2f} is "
                    f"{gap * 100:.0f}% away from the authoritative {authority:.2f} — "
                    "using the authoritative price"
                )
        return authority, "price_authority:universe_snapshot.db", authority_date

    if provider_price and provider_price > 0:
        return float(provider_price), "yfinance:info (authority unavailable)", date.today().isoformat()

    return None, "", ""
