"""
valuation.price_source — resolve the price a fair value is compared against.

The valuation pipeline used to take its price from the provider info dict. For
EGX symbols that field is frequently weeks or months stale (Arcc quoted at 10.50
against 67.09, Orascom Construction at 71.05 against 738), so every stored
discount, every history row and every "undervalued" label was computed against
a price that no longer existed.

PriceAuthority (universe_snapshot.db) is the system's single source of truth for
current prices, refreshed by the daily scan. It is the only accepted source:
the provider price is no longer a fallback, because a name with no authority
row (PHAR, and every peer-only name) was being valued on a price months old.

Never called during scanner execution.
"""
from __future__ import annotations

from datetime import date

# Disagreement above which the provider price is reported as stale.
DIVERGENCE_WARN = 0.25


def _authority_price(ticker: str) -> tuple[float | None, str, str]:
    """Return (price, quote_date, source) from a source we can name and date.

    Two sources qualify. universe_snapshot.db covers the 27 constitutional
    names, quoted by the scanner. quoted_prices.db covers the names we value
    without trading them (PHAR and the peer-only names), quoted from the live
    EGX scanner. Anything else has no price.
    """
    try:
        from price_authority import get_current_price, get_price_date

        price = get_current_price(ticker)
        if price and price > 0:
            return float(price), get_price_date(ticker), "price_authority:universe_snapshot.db"
    except Exception as exc:  # price_authority or DB unavailable
        print(f"[PriceSource] price_authority unavailable for {ticker}: {exc}")

    try:
        from valuation.quoted_prices import get_quoted_price

        price, source, quote_date = get_quoted_price(ticker)
        if price and price > 0:
            return float(price), quote_date, source
    except Exception as exc:
        print(f"[PriceSource] quoted price store unavailable for {ticker}: {exc}")

    return None, "", ""


def resolve_current_price(
    ticker: str,
    provider_price: float | None = None,
) -> tuple[float | None, str, str]:
    """Return (price, source, as_of) for `ticker`."""
    authority, authority_date, authority_source = _authority_price(ticker)

    if authority:
        if provider_price and provider_price > 0:
            gap = abs(provider_price / authority - 1.0)
            if gap > DIVERGENCE_WARN:
                print(
                    f"[PriceSource] {ticker}: provider price {provider_price:.2f} is "
                    f"{gap * 100:.0f}% away from the authoritative {authority:.2f} — "
                    "using the authoritative price"
                )
        return authority, authority_source, authority_date

    # Fail closed. A provider price is not a price: for EGX symbols that field
    # has been weeks or months stale (PHAR 40.00 against a 99.32 close, MIPH
    # 190.22 against 767.96), and a value computed against it is worse than no
    # value at all, because it carries an upside percentage on a page the user
    # reads. No authority row means no price, and no price means no valuation.
    if provider_price and provider_price > 0:
        print(
            f"[PriceSource] {ticker}: no authoritative price — refusing the "
            f"provider price {float(provider_price):.2f} (unverified source and date)"
        )
    else:
        print(f"[PriceSource] {ticker}: no authoritative price — no valuation")
    return None, "", ""
