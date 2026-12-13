"""
Signal pass for the names he holds that the scanner does not trade.

His book has three names outside the 27-symbol constitutional universe: PHAR,
CSAG and IRON. The summary iterates the universe, so those names could never
appear in it, and the reason was invisible to him. He asked to be told which of
his holdings to add to and at what level whenever a signal appears, so his book
needs its own pass.

This module runs the same chain the candidate pool runs, on the same history
source, for those names only. It does not touch STOCKS, the constitutional
gate, candidate_pool, or the backtests: a name here can appear in his summary
and can never enter the trading universe.

A name that cannot be judged honestly is reported as unmonitored with the
reason, never signalled off a thin or stale tail: a zone drawn on three weeks
of prices is worse than saying nothing, and silence without a reason is what
let the coverage gap go unnoticed for months.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from candidate_pool_builder import (
    _compute_macd,
    _detect_bos,
    _detect_choch,
    compute_final_score,
    r1_discount_context,
    r2_discount_quality,
    r3_discount_residency,
    r4_base_formation,
    r5_low_protection,
    r6_recovery,
    r7_macd_phase,
    r8_volume_behaviour,
    swings,
)

MIN_BARS = 60          # the pool needs 30; a 120-bar zone on 30 bars is a guess
ZONE_WINDOW = 120
STALE_SESSIONS = 3     # a last bar older than this is not a live reading

UNMONITORED_NO_HISTORY = "no_price_history"
UNMONITORED_TOO_FEW = "too_few_bars"
UNMONITORED_STALE = "stale_last_bar"


def _trading_sessions_between(start: date, end: date) -> int:
    """EGX sessions from start to end, exclusive of start, inclusive of end."""
    from time_authority import is_trading_day

    n, cur = 0, start + timedelta(days=1)
    while cur <= end:
        if is_trading_day(cur):
            n += 1
        cur += timedelta(days=1)
    return n


def _unmonitored(ticker: str, reason: str, detail: str) -> dict:
    # The marker is what keeps an unmonitored name out of the signal rows: a
    # reason is not a signal, and mixing them is how a silent skip becomes a
    # confident line.
    return {"ticker": ticker, "reason": reason, "detail": detail, "unmonitored": True}


def judge_one(ticker: str, rows: dict, end: date | None = None) -> dict:
    """Judge one name from its own history. Returns a signal row or an unmonitored row."""
    if not rows:
        return _unmonitored(ticker, UNMONITORED_NO_HISTORY,
                            "the price source returned no history for this name")

    df = pd.DataFrame([{"Date": d, **v} for d, v in rows.items()])
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    for col in ("Open", "High", "Low", "Close", "Volume"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["Close"])
    if df.empty:
        return _unmonitored(ticker, UNMONITORED_NO_HISTORY,
                            "the price source returned rows with no usable close")

    hist = df.tail(ZONE_WINDOW)
    if len(hist) < MIN_BARS:
        return _unmonitored(
            ticker, UNMONITORED_TOO_FEW,
            f"{len(hist)} bars, needs {MIN_BARS} for a {ZONE_WINDOW}-bar zone",
        )

    last_bar = hist["Date"].iloc[-1].date()
    today = end or date.today()
    if last_bar < today:
        gap = _trading_sessions_between(last_bar, today)
        if gap > STALE_SESSIONS:
            return _unmonitored(
                ticker, UNMONITORED_STALE,
                f"last bar {last_bar}, {gap} sessions old",
            )

    highs = hist["High"].tolist() if "High" in hist else hist["Close"].tolist()
    lows = hist["Low"].tolist() if "Low" in hist else hist["Close"].tolist()
    closes = hist["Close"].tolist()
    volumes = hist["Volume"].fillna(0).tolist() if "Volume" in hist else []

    hi, lo, eq, _buy_hi, _sell_lo = swings(hist)
    close = float(closes[-1])
    if not eq or eq <= 0:
        return _unmonitored(ticker, UNMONITORED_TOO_FEW,
                            "the zone geometry could not resolve an entry price")

    r1_score, r1_state = r1_discount_context(close, eq, lo, hi)
    r2_score, _r2s, _r2d, _depth = r2_discount_quality(close, eq, lo, hi)
    r3_days, r3_score = r3_discount_residency(closes, eq)
    r4_score, *_ = r4_base_formation(highs, lows, closes, volumes)
    r5_score, *_ = r5_low_protection(lows, closes)

    h_arr, l_arr, c_arr = (np.array(x, dtype=float) for x in (highs, lows, closes))
    choch = _detect_choch(h_arr, l_arr, c_arr) if len(closes) >= 10 else False
    bos = _detect_bos(h_arr, l_arr, c_arr) if len(closes) >= 7 else False
    r6_score, *_ = r6_recovery(highs, lows, closes,
                               choch_present=choch, bos_present=bos)

    if len(closes) >= 26:
        ctx = _compute_macd(closes, with_context=True)
        r7_score = r7_macd_phase(
            ctx["macd_val"], ctx["macd_hist"], price=close,
            macd_slope=ctx["macd_slope"], hist_slope=ctx["hist_slope"],
            macd_range=ctx["macd_range"],
        )
    else:
        r7_score = 50.0

    r8_score, *_ = r8_volume_behaviour(volumes) if volumes else (50.0, False, False)
    final = compute_final_score(r1_score, r2_score, r3_score, r4_score,
                                r5_score, r6_score, r7_score, r8_score, r1_state)

    return {
        "ticker": ticker,
        "current_price": round(close, 4),
        "constitutional_entry_price": round(float(eq), 4),
        "candidate_r2": round(float(r2_score), 4),
        "expected_reward_score": round(float(final), 4),
        "entry_age_sessions": int(r3_days or 0),
        "distance_pct": round((close - float(eq)) / float(eq) * 100, 2),
        "r1_state": r1_state,
        "last_bar": str(last_bar),
        "bars": len(hist),
        "unmonitored": False,
    }


def build_portfolio_signals(holdings=None, universe=None, fetcher=None,
                            end: date | None = None, days: int = 400) -> dict:
    """Judge every held name outside the constitutional universe.

    Returns {"rows": [...], "unmonitored": [...]}, both possibly empty.
    """
    from config.scanner_config import get_constitutional_universe
    from holdings import load_holdings
    from valuation.price_panel import fetch_symbol

    held = list(holdings) if holdings is not None else list(load_holdings())
    inside = set(universe) if universe is not None else set(get_constitutional_universe())
    outside = [t for t in held if t not in inside]

    fetch = fetcher or fetch_symbol
    today = end or date.today()
    start = today - timedelta(days=days)

    rows, unmonitored = [], []
    for ticker in outside:
        try:
            history = fetch(ticker, start, today)
        except Exception as exc:                      # a fetch failure is a reason
            unmonitored.append(_unmonitored(
                ticker, UNMONITORED_NO_HISTORY, f"fetch failed: {exc}"))
            continue
        judged = judge_one(ticker, history, end=today)
        (unmonitored if judged.get("unmonitored") else rows).append(judged)

    return {"rows": rows, "unmonitored": unmonitored}

# ── The artifact the brief reads ─────────────────────────────────────────────
# The pass runs as a pipeline step and writes this file; the brief only reads
# it. A network fetch inside the message build is how a brief gets slow and then
# missing, so that boundary is deliberate.

SIGNALS_PATH = Path(__file__).resolve().parent / "portfolio_signals.json"

FRESH_OK = "ok"
FRESH_MISSING = "missing"
FRESH_STALE = "stale"


def write_signals(result: dict, session: str, path: Path | None = None,
                  generated_at: str | None = None) -> Path:
    """Persist the pass for the brief. `session` is the session the prices are from."""
    import json

    from time_authority import now_iso

    target = Path(path) if path is not None else SIGNALS_PATH
    doc = {
        "generated_at": generated_at or now_iso(),
        "session": session,
        "rows": result.get("rows", []),
        "unmonitored": result.get("unmonitored", []),
    }
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2))
    return target


def load_signals(path: Path | None = None) -> dict | None:
    """The last pass, or None when it never ran."""
    import json

    target = Path(path) if path is not None else SIGNALS_PATH
    try:
        return json.loads(target.read_text())
    except Exception:
        return None


def freshness(doc: dict | None, expected_session: str | None) -> str:
    """Is the pass usable for the session the brief is reporting?"""
    if not doc:
        return FRESH_MISSING
    session = str(doc.get("session") or "")
    if not session or not expected_session:
        return FRESH_MISSING
    return FRESH_OK if session >= expected_session else FRESH_STALE


def held_not_signalled(doc: dict | None, expected_session: str | None,
                       held=None) -> list[dict]:
    """Held names the pass looked at and did not put in the signal list.

    A holding that was judged and did not clear the chain is not the same thing
    as a holding nobody looked at, and both differ from a name that was never
    fetched. Leaving the first two out of the message and the page makes them
    look like the third: on 2026-12-13 CSAG was held, judged (R2 35.06 against
    60) and simply absent from both blocks, while the run log said "outside it:
    CSAG, IRON, PHAR" next to marks for the other two.

    `held` narrows the answer to the names actually held; without it the
    document's own rows are taken as held, which is true of the artifact the
    pipeline writes but not of a document handed in by a test.
    """
    if not doc:
        return []
    from constitutional_gate import CONST_R2_MIN, CONST_SCORE_MIN

    def _bare(t) -> str:
        return str(t or "").replace(".CA", "")

    wanted = {_bare(t) for t in held} if held is not None else None

    def _kept(ticker) -> bool:
        # held arrives as bare symbols from holdings.py while the artifact rows
        # carry .CA; comparing either form to the other silently drops the row
        # this function exists to keep.
        return wanted is None or _bare(ticker) in wanted

    out: list[dict] = []
    for row in doc.get("rows", []):
        if not _kept(row.get("ticker")):
            continue
        ep = float(row.get("constitutional_entry_price") or 0)
        cp = float(row.get("current_price") or 0)
        r2 = float(row.get("candidate_r2") or 0)
        sc = float(row.get("expected_reward_score") or 0)
        if ep > 0 and cp > 0 and r2 >= CONST_R2_MIN and sc >= CONST_SCORE_MIN and cp <= ep:
            continue
        out.append({
            "ticker": row.get("ticker"),
            "current_price": row.get("current_price"),
            "candidate_r2": row.get("candidate_r2"),
            "expected_reward_score": row.get("expected_reward_score"),
            "reason": "below_gate",
            "unmonitored": False,
        })
    for row in doc.get("unmonitored", []):
        if not _kept(row.get("ticker")):
            continue
        out.append({
            "ticker": row.get("ticker"),
            "current_price": None,
            "reason": row.get("reason") or "unmonitored",
            "detail": row.get("detail") or "",
            "unmonitored": True,
        })
    return out


def entries_for_brief(doc: dict | None, expected_session: str | None) -> list[dict]:
    """Rows that pass the same gate the universe names pass, or [] when unusable."""
    if freshness(doc, expected_session) != FRESH_OK:
        return []
    from constitutional_gate import CONST_R2_MIN, CONST_SCORE_MIN

    out = []
    for row in doc.get("rows", []):
        ep = float(row.get("constitutional_entry_price") or 0)
        cp = float(row.get("current_price") or 0)
        r2 = float(row.get("candidate_r2") or 0)
        sc = float(row.get("expected_reward_score") or 0)
        if ep <= 0 or cp <= 0:
            continue
        if r2 < CONST_R2_MIN or sc < CONST_SCORE_MIN or cp > ep:
            continue
        out.append(row)
    return out
