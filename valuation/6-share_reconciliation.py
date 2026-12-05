"""
valuation.share_reconciliation — one share count per company.

Two counts reach the database and they disagree for companies that raised
capital or split: the balance-sheet "Ordinary Shares Number" of the last filed
statement, and the market data count used to compute market capitalisation.
Orascom Development Egypt is filed at 1.13bn shares and trades on 3.65bn after
its capital increase; dividing by the filed count made a fairly valued company
look 212% undervalued.

The market count wins when the two disagree by more than SHARE_TOLERANCE,
because it is the count the price is quoted against. Every per-share field is
rescaled onto the chosen count and EPS is recomputed from net income, so the
whole series sits on one share basis.

Never called during scanner execution.
"""
from __future__ import annotations

from valuation.financial_parser import latest

# Relative difference above which the two counts are treated as disagreeing.
SHARE_TOLERANCE = 0.10

# Relative gap above which a reported EPS is treated as inconsistent with the
# reconciled count and replaced by net income per share.
_EPS_TOLERANCE = 0.25

_PER_SHARE_FIELDS: tuple[str, ...] = ("eps", "dividend")


def reconcile_shares(
    rows: list[dict],
    market_shares: float | None,
    ticker: str | None = None,
) -> tuple[list[dict], dict]:
    """Return (rows on one share count, reconciliation record)."""
    if not rows:
        return [], {}

    statement_shares = latest(rows, "shares")
    market = market_shares if market_shares and market_shares > 0 else None

    if market and statement_shares and statement_shares > 0:
        ratio = market / statement_shares
        if abs(ratio - 1.0) > SHARE_TOLERANCE:
            canonical, action = market, "market_count_overrides_statement"
        else:
            canonical, action = statement_shares, "counts_agree"
    elif market:
        canonical, action = market, "market_count_only"
    else:
        canonical, action = statement_shares, "statement_count_only"

    record = {
        "ticker": ticker,
        "statement_shares": statement_shares,
        "market_shares": market,
        "canonical_shares": canonical,
        "ratio": round(market / statement_shares, 6) if market and statement_shares else None,
        "action": action,
    }

    if not canonical or canonical <= 0:
        return [dict(r) for r in rows], record

    out: list[dict] = []
    for row in rows:
        row = dict(row)
        row_shares = row.get("shares")
        ratio = (row_shares / canonical) if row_shares and row_shares > 0 else 1.0
        if abs(ratio - 1.0) > 1e-9:
            for field in _PER_SHARE_FIELDS:
                value = row.get(field)
                if value is not None:
                    row[field] = round(value * ratio, 4)
        row["shares"] = canonical

        net_income = row.get("net_income")
        if net_income is not None:
            implied = net_income / canonical
            eps = row.get("eps")
            if eps is None or abs(eps - implied) > _EPS_TOLERANCE * abs(implied) + 1e-9:
                row["eps"] = round(implied, 4)
        out.append(row)

    return out, record
