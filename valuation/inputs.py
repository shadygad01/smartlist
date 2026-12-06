"""
valuation.inputs — the exact inputs behind a published fair value.

A fair value that cannot be reproduced is an opinion with a decimal point.  The
engine stores, for every run, a snapshot of everything the models consumed:
the financial rows actually used, the assumptions, the cost of capital, the
multiples, the price and its source, the share count and the FX rate.  The
snapshot is hashed, and the hash is stored next to the outputs, so two runs that
disagree can be told apart as "different inputs" or "same inputs, changed model".

`reproduce()` re-runs the models from a stored snapshot and compares the result
with what was published.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

_FIELDS = (
    "revenue", "gross_profit", "operating_income", "ebit", "ebitda",
    "net_income", "operating_cash_flow", "free_cash_flow",
    "cash", "debt", "equity", "assets", "book_value",
    "eps", "dividend", "shares", "roe", "roic", "capex",
)


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(_canonical(snapshot).encode("utf-8")).hexdigest()


def build_snapshot(
    ticker: str,
    valuation_date: str,
    financials: list[dict],
    assumptions: dict,
    cost_of_capital: dict,
    group: str,
    price: float | None,
    price_source: str,
    price_date: str,
    multiples: dict,
) -> dict:
    """Everything the models read, in a form that can be replayed."""
    rows = []
    for row in financials:
        rows.append({
            "year": row.get("year"),
            "quarter": row.get("quarter"),
            **{f: row.get(f) for f in _FIELDS},
        })
    return {
        "ticker": ticker,
        "valuation_date": valuation_date,
        "valuation_group": group,
        "financials": rows,
        "assumptions": {
            k: assumptions.get(k)
            for k in ("risk_free_rate", "equity_risk_premium", "beta",
                      "terminal_growth", "wacc", "tax_rate")
        },
        "cost_of_capital": cost_of_capital,
        "multiples": {k: multiples.get(k) for k in ("pe", "pb", "ev_ebitda", "basis")},
        "price": {"value": price, "source": price_source, "date": price_date},
    }


def save_snapshot(conn: sqlite3.Connection, snapshot: dict) -> str:
    digest = snapshot_hash(snapshot)
    conn.execute(
        """INSERT OR REPLACE INTO valuation_inputs
           (ticker, valuation_date, input_hash, payload)
           VALUES (?,?,?,?)""",
        (
            snapshot["ticker"],
            snapshot["valuation_date"],
            digest,
            _canonical(snapshot),
        ),
    )
    return digest


def load_snapshot(conn: sqlite3.Connection, ticker: str, valuation_date: str) -> dict | None:
    row = conn.execute(
        """SELECT payload FROM valuation_inputs
           WHERE ticker=? AND valuation_date=?""",
        (ticker, valuation_date),
    ).fetchone()
    if not row:
        return None
    return json.loads(row[0])


def reproduce(conn: sqlite3.Connection, ticker: str, valuation_date: str) -> dict | None:
    """Re-run the models from the stored inputs and compare with what was published.

    Returns {stored, reproduced, match, models} or None when no snapshot exists.
    """
    # Imported here: the model modules import the parser, which must not import
    # this module back at import time.
    from valuation.dcf_model import run_dcf
    from valuation.ddm_model import run_ddm
    from valuation.epv_model import run_epv
    from valuation.forecast_engine import build_forecasts
    from valuation.multiples_model import run_ev_ebitda, run_pe, run_pb
    from valuation.model_selection import blend
    from valuation.residual_income import run_residual_income

    snapshot = load_snapshot(conn, ticker, valuation_date)
    if not snapshot:
        return None

    financials = snapshot["financials"]
    assumptions = dict(snapshot["assumptions"])
    coc = snapshot.get("cost_of_capital") or {}
    for key in ("ke", "wacc", "terminal_growth", "beta", "risk_free_rate"):
        if coc.get(key) is not None:
            assumptions[key] = coc[key]

    forecasts = build_forecasts(financials, assumptions.get("terminal_growth", 0.04))
    multiples = snapshot.get("multiples") or {}
    group = snapshot.get("valuation_group") or "GENERAL"

    results = {
        "dcf":             run_dcf(financials, forecasts, assumptions, snapshot["price"].get("value")),
        "ddm":             run_ddm(financials, forecasts, assumptions),
        "residual_income": run_residual_income(financials, forecasts, assumptions),
        "earnings_power":  run_epv(financials, assumptions),
        "ev_ebitda":       run_ev_ebitda(financials, assumptions, group, multiples),
        "pe":              run_pe(financials, assumptions, group, multiples),
        "pb":              run_pb(financials, assumptions, group, multiples),
    }

    blended = blend(group, results)
    stored_row = conn.execute(
        """SELECT weighted_fair_value FROM valuation_models
           WHERE ticker=? AND valuation_date=?""",
        (ticker, valuation_date),
    ).fetchone()
    stored = stored_row[0] if stored_row else None

    return {
        "stored": stored,
        "reproduced": blended["value"],
        "match": (
            stored is not None
            and blended["value"] is not None
            and abs(stored - blended["value"]) <= 0.01
        ),
        "models": {k: (round(v, 4) if isinstance(v, (int, float)) else v)
                   for k, v in results.items()},
    }
