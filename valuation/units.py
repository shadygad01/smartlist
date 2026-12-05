"""
valuation.units — detect and normalise statement unit scales.

Data providers occasionally return a company's statements in thousands (or
millions) of the reporting currency instead of units, and the scale can differ
between periods for the same company. A statement that is 1000x too small
divides every per-share value by 1000 and turns a P/B of 3 into a P/B of 3000,
so the scale has to be resolved before any model runs.

The detectors compare each statement with something that must be in the same
unit, never with a bare threshold:

  balance  vs market capitalisation  (equity and assets are the same order as
                                     the company's market value)
  income   vs reported EPS × shares  (net income must equal EPS × shares)
  cashflow vs net income             (operating cash flow is the same order)

A correction is only applied when the disagreement is at least
_MIN_CORRECTION (300x). Real unit errors are powers of ten-thousand; smaller
ratios are legitimate differences between companies (a bank's assets against
its capital, a capital-light company's cash flow against its revenue).

A per-period pass then compares each period with the company's own median, so
one badly-scaled column cannot poison a series.

Per-share fields (eps, dividend) are never rescaled with their statement: they
carry their own unit errors (piastres instead of pounds, cents instead of
dollars) and are checked separately.

Never called during scanner execution.
"""
from __future__ import annotations

from math import log10
from statistics import median

_BALANCE: tuple[str, ...] = ("cash", "debt", "equity", "assets", "liabilities", "book_value")
_INCOME: tuple[str, ...] = ("revenue", "gross_profit", "operating_income", "ebit", "ebitda", "net_income")
_CASHFLOW: tuple[str, ...] = ("operating_cash_flow", "free_cash_flow", "capex")
_GROUPS: dict[str, tuple[str, ...]] = {
    "balance": _BALANCE,
    "income": _INCOME,
    "cashflow": _CASHFLOW,
}

# Candidate statement scales. Providers are wrong by powers of ten-thousand in
# practice (thousands, millions), never by 10x, so only these are considered.
_SCALES: tuple[float, ...] = (1e-6, 1e-3, 1.0, 1e3, 1e6)

# Only correct a disagreement of this factor or worse.
_MIN_CORRECTION = 300.0

# A reported EPS this far from net income per share is a unit error.
_EPS_UNIT_MIN = 50.0

# Per-share fields are wrong by a power of ten (piastres for pounds, cents for
# dollars), never by a power of ten-thousand.
_EPS_SCALES: tuple[float, ...] = (1e-3, 1e-2, 1e-1, 1.0, 1e1, 1e2, 1e3)


def _magnitude(row: dict, fields: tuple[str, ...]) -> float | None:
    """Largest absolute value in one group: a statement's own scale."""
    values = [abs(row[f]) for f in fields if row.get(f) is not None and row.get(f) != 0]
    if not values:
        return None
    return max(values)


def _scale_row(row: dict, fields: tuple[str, ...], scale: float) -> None:
    for f in fields:
        if row.get(f) is not None:
            row[f] = round(row[f] * scale, 4)


def _nearest_scale(ratio: float, scales: tuple[float, ...] = _SCALES) -> float:
    """Return the candidate scale that best cancels `ratio` (a magnitude ratio)."""
    if ratio == 0:
        return 1.0
    return min(scales, key=lambda s: abs(log10(abs(ratio) * s)))


def _record(ticker: str | None, scope: str, period: str, scale: float, reason: str) -> dict:
    return {
        "ticker": ticker,
        "scope": scope,
        "period": period,
        "scale": scale,
        "reason": reason,
    }


def normalize_units(
    rows: list[dict],
    anchor: float | None = None,
    ticker: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return (normalised rows, list of applied corrections).

    anchor: market capitalisation in the *same currency* as the statements.
    Callers must convert currency before calling this, otherwise a cross-currency
    filer looks like a unit error.
    """
    if not rows:
        return [], []

    out = [dict(r) for r in rows]
    corrections: list[dict] = []

    # ── 1. Balance sheet against market capitalisation ──────────────────────
    if anchor and anchor > 0:
        magnitudes = [m for m in (_magnitude(r, _BALANCE) for r in out) if m]
        if magnitudes:
            ratio = median(magnitudes) / anchor
            if ratio > 0 and abs(log10(ratio)) >= log10(_MIN_CORRECTION):
                scale = _nearest_scale(ratio)
                if scale != 1.0:
                    for row in out:
                        _scale_row(row, _BALANCE, scale)
                    corrections.append(_record(
                        ticker, "statement:balance", "all", scale,
                        f"balance sheet magnitude was {ratio:.4g}x market cap",
                    ))

    # ── 2. Income statement against EPS × shares, per period ────────────────
    for row in out:
        eps = row.get("eps")
        shares = row.get("shares")
        net_income = row.get("net_income")
        if not eps or not shares or shares <= 0 or net_income is None:
            continue
        implied = eps * shares
        if implied == 0:
            continue
        ratio = net_income / implied
        if abs(log10(abs(ratio))) < log10(_MIN_CORRECTION):
            continue
        scale = _nearest_scale(ratio)
        if scale == 1.0:
            continue
        _scale_row(row, _INCOME, scale)
        corrections.append(_record(
            ticker, "statement:income",
            str(row.get("quarter") or row.get("year")), scale,
            f"net income was {ratio:.4g}x EPS x shares",
        ))

    # ── 3. Cash flow against net income, per period ─────────────────────────
    for row in out:
        ocf = row.get("operating_cash_flow")
        net_income = row.get("net_income")
        if ocf is None or net_income is None or net_income <= 0:
            continue
        ratio = ocf / net_income
        if abs(log10(abs(ratio))) < log10(_MIN_CORRECTION):
            continue
        scale = _nearest_scale(ratio)
        if scale == 1.0:
            continue
        _scale_row(row, _CASHFLOW, scale)
        corrections.append(_record(
            ticker, "statement:cashflow",
            str(row.get("quarter") or row.get("year")), scale,
            f"operating cash flow was {ratio:.4g}x net income",
        ))

    # ── 4. Per-period drift against the company's own history ───────────────
    # Each field is compared with its own median across periods. A period is
    # rescaled only when at least two fields in the same statement agree that it
    # is off by the correction factor, so one odd field cannot move a period.
    for group, fields in _GROUPS.items():
        medians: dict[str, float] = {}
        for f in fields:
            values = [abs(r[f]) for r in out if r.get(f) is not None and r.get(f) != 0]
            if values:
                medians[f] = median(values)
        if len(medians) < 2:
            continue
        for row in out:
            votes: list[float] = []
            for f, reference in medians.items():
                value = row.get(f)
                if not value:
                    continue
                ratio = abs(value) / reference
                if ratio >= _MIN_CORRECTION or ratio <= 1.0 / _MIN_CORRECTION:
                    votes.append(ratio)
            if len(votes) < 2:
                continue
            ratio = median(votes)
            scale = _nearest_scale(ratio)
            if scale == 1.0:
                continue
            _scale_row(row, fields, scale)
            corrections.append(_record(
                ticker, f"period:{group}",
                str(row.get("quarter") or row.get("year")), scale,
                f"{len(votes)} fields were {ratio:.4g}x their own history",
            ))

    # ── 5. Per-share EPS against net income per share ───────────────────────
    for row in out:
        eps = row.get("eps")
        net_income = row.get("net_income")
        shares = row.get("shares")
        if not eps or not net_income or not shares or shares <= 0:
            continue
        implied = net_income / shares
        if implied == 0:
            continue
        ratio = eps / implied
        if abs(ratio) < _EPS_UNIT_MIN:
            continue
        scale = _nearest_scale(ratio, _EPS_SCALES)
        if scale == 1.0:
            continue
        row["eps"] = round(eps * scale, 4)
        corrections.append(_record(
            ticker, "field:eps",
            str(row.get("quarter") or row.get("year")), scale,
            f"reported EPS was {ratio:.4g}x net income per share",
        ))

    return out, corrections
