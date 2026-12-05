"""
valuation.currency — reporting-currency to trading-currency conversion.

Financial statements arrive in the company's reporting (financial) currency
while prices and every per-share output are quoted in the listing (trading)
currency. Orascom Construction reports in US dollars and trades in Egyptian
pounds: without conversion every model output is in dollars and is then
compared with a pound price, which turned a company trading below fair value
into one shown 97% overvalued.

The conversion is applied to the statement rows before they are validated and
stored, so the whole database speaks one currency per ticker. The rate, its
source and the date it was observed are recorded in currency_conversions.

Never called during scanner execution.
"""
from __future__ import annotations

from datetime import date

# Statement fields quoted in the reporting currency.
MONETARY_FIELDS: tuple[str, ...] = (
    "revenue", "gross_profit", "operating_income", "ebit", "ebitda",
    "net_income", "operating_cash_flow", "free_cash_flow", "cash", "debt",
    "equity", "assets", "liabilities", "book_value", "capex",
)

# Per-share fields: same currency as the statements, one unit per share.
PER_SHARE_FIELDS: tuple[str, ...] = ("eps", "dividend")

# Share counts are currency independent and must never be converted.
NON_MONETARY_FIELDS: tuple[str, ...] = ("shares",)

# Fallback rates, used only when the live source is unreachable. Each entry
# carries the date the rate was observed so staleness stays visible.
_FX_FALLBACK: dict[tuple[str, str], tuple[float, str, str]] = {
    ("USD", "EGP"): (
        53.78,
        "2026-12-04",
        "fallback: yfinance USDEGP=X close on 2026-12-04",
    ),
}

_RATE_CACHE: dict[tuple[str, str], tuple[float | None, str, str]] = {}


def fetch_fx_rate(from_ccy: str, to_ccy: str) -> tuple[float | None, str, str]:
    """Return (rate, source, as_of) for converting from_ccy into to_ccy.

    Returns (1.0, 'identity', today) when the currencies match, and
    (None, '', '') when no rate can be established — callers must then
    withhold the valuation rather than publish a mis-scaled number.
    """
    frm = (from_ccy or "").upper()
    to = (to_ccy or "").upper()
    if not frm or not to:
        return None, "", ""
    if frm == to:
        return 1.0, "identity", date.today().isoformat()

    key = (frm, to)
    if key in _RATE_CACHE:
        return _RATE_CACHE[key]

    rate: float | None = None
    source = ""
    as_of = ""
    try:
        import yfinance as yf

        pair = f"{frm}{to}=X"
        hist = yf.Ticker(pair).history(period="5d")
        if hist is not None and not hist.empty and "Close" in hist:
            closes = hist["Close"].dropna()
            if not closes.empty:
                value = float(closes.iloc[-1])
                if value > 0:
                    rate = round(value, 6)
                    source = f"yfinance:{pair}"
                    as_of = str(closes.index[-1].date())
    except Exception as exc:  # network, provider or parsing failure
        print(f"[Currency] live FX fetch failed for {frm}->{to}: {exc}")

    if rate is None:
        fallback = _FX_FALLBACK.get(key)
        if fallback:
            rate, as_of, source = fallback

    _RATE_CACHE[key] = (rate, source, as_of)
    return rate, source, as_of


def convert_rows(rows: list[dict], rate: float) -> list[dict]:
    """Return rows with monetary and per-share fields multiplied by `rate`."""
    if not rows or rate == 1.0:
        return [dict(r) for r in rows]

    out: list[dict] = []
    for row in rows:
        converted = dict(row)
        for field in MONETARY_FIELDS + PER_SHARE_FIELDS:
            value = converted.get(field)
            if value is not None:
                converted[field] = round(value * rate, 4)
        out.append(converted)
    return out


def currencies_differ(financial_currency: str | None, trading_currency: str | None) -> bool:
    """True when statements and prices are quoted in different currencies."""
    frm = (financial_currency or "").upper()
    to = (trading_currency or "").upper()
    return bool(frm and to and frm != to)
