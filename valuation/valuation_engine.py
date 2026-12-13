"""
valuation.valuation_engine — Orchestrates all valuation models for one ticker.

Workflow:
  1. Load financials + assumptions from valuation.db
  2. Measure data completeness (completeness_engine)
  3. Check per-model eligibility before running each model
  4. Generate forecasts
  5. Run eligible models; time each; record status
  6. Compute weighted fair value + bull/base/bear scenarios
  7. Save results to valuation.db (models, completeness, model_status, history)

NEVER called during scanner execution.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import date
from pathlib import Path

from valuation.financial_parser import latest, parse_financials
from valuation.forecast_engine import build_forecasts
from valuation.dcf_model import run_dcf
from valuation.ddm_model import run_ddm
from valuation.residual_income import run_residual_income
from valuation.epv_model import run_epv
from valuation.multiples_model import run_ev_ebitda, run_pe, run_pb
from valuation.completeness_engine import measure_completeness, check_model_eligibility
from valuation.sanity_gates import evaluate_fair_value
from valuation.cost_of_capital import build_cost_of_capital, load_price_panel, panel_last_date
from valuation.model_selection import blend, models_for, valuation_group
from valuation.peer_multiples import compute_peer_multiples, multiples_for
from valuation.inputs import build_snapshot, save_snapshot
from valuation import db as _db
from valuation.suppression import is_suppressed, suppression_reason

_DB = Path(__file__).parent.parent / "valuation.db"
_PRICE_PANEL_PATH = Path(__file__).parent.parent / "egypt_stocks_5yr_data_updated.csv"
_PANEL: dict | None = None


def _default_price_panel() -> dict:
    """Price history used for beta estimation, loaded once per process."""
    global _PANEL
    if _PANEL is None:
        _PANEL = load_price_panel(_PRICE_PANEL_PATH)
    return _PANEL


def _group_members(conn: sqlite3.Connection, group: str) -> list[str]:
    """Every ticker in the same valuation group, for the beta fallback."""
    out = []
    for row in conn.execute("SELECT ticker, sector FROM companies").fetchall():
        row = dict(row)
        if valuation_group(row.get("sector")) == group:
            out.append(row["ticker"])
    return out


def _peer_multiples_from_db(conn: sqlite3.Connection, group: str, price: float | None) -> dict:
    """Peer medians from the universe, using the latest price on record per name."""
    prices: dict[str, float] = {}
    for row in conn.execute(
        """SELECT ticker, current_price FROM valuation_history
           WHERE date = (SELECT MAX(date) FROM valuation_history v2
                         WHERE v2.ticker = valuation_history.ticker)"""
    ).fetchall():
        row = dict(row)
        if row["current_price"]:
            prices[row["ticker"]] = row["current_price"]
    peer = compute_peer_multiples(conn, prices, date.today().isoformat())
    return multiples_for(peer, group)

# Model weights (rebalanced automatically on missing models)
_WEIGHTS = {
    "dcf":             0.30,
    "ddm":             0.10,
    "residual_income": 0.15,
    "earnings_power":  0.15,
    "ev_ebitda":       0.10,
    "pe":              0.10,
    "pb":              0.10,
}


EPV_FLOOR_GROWTH = 0.20


def _trailing_revenue_growth(financials: list[dict]) -> float | None:
    """Compound annual revenue growth over the stored years, or None."""
    rows = [r for r in financials or [] if r.get("revenue") and r["revenue"] > 0]
    if len(rows) < 2:
        return None
    first, last = rows[0], rows[-1]
    years = len(rows) - 1
    if years < 1 or first["revenue"] <= 0:
        return None
    try:
        return (last["revenue"] / first["revenue"]) ** (1.0 / years) - 1.0
    except (ValueError, ZeroDivisionError):
        return None


def _weighted_fair_value(results: dict) -> float | None:
    """Compute a robust weighted value from at least three valid models.

    A single explosive DCF or residual-income result must not dominate the
    aggregate.  Values outside 1/3×–3× the model median are treated as model
    failures for this run and excluded before weights are rebalanced.
    """
    candidates = {
        model: value
        for model, value in results.items()
        if model in _WEIGHTS and value is not None and value > 0
    }
    if len(candidates) < 3:
        return None

    ordered = sorted(candidates.values())
    mid = len(ordered) // 2
    median = (
        ordered[mid]
        if len(ordered) % 2
        else (ordered[mid - 1] + ordered[mid]) / 2
    )
    lower, upper = median / 3.0, median * 3.0
    candidates = {
        model: value
        for model, value in candidates.items()
        if lower <= value <= upper
    }
    if len(candidates) < 3:
        return None

    total_w = 0.0
    total_v = 0.0
    for model, weight in _WEIGHTS.items():
        v = candidates.get(model)
        if v is not None:
            total_v += v * weight
            total_w += weight
    return round(total_v / total_w, 4)


def _scenarios(fair_value: float, results: dict) -> tuple[float, float, float]:
    """Compute bear/base/bull cases from model spread."""
    valid = sorted([v for v in results.values() if v is not None and v > 0])
    if not valid:
        return round(fair_value * 0.70, 4), fair_value, round(fair_value * 1.30, 4)

    bear = max(valid[0],  fair_value * 0.60)
    bull = min(valid[-1], fair_value * 1.60)
    return round(bear, 4), fair_value, round(bull, 4)


def _dcf_reason(args) -> str:
    """The specific input that stopped the DCF, not just "returned None"."""
    forecasts = args[1] if len(args) > 1 else []
    fcfs = [f.get("fcf") for f in (forecasts or [])]
    if not fcfs:
        return "DCF: no forecast free cash flow could be built"
    if any(v is None for v in fcfs):
        return "DCF: free cash flow missing from the statement"
    if all(v < 0 for v in fcfs):
        return f"DCF: free cash flow negative in every forecast year ({fcfs[-1]:,.0f})"
    if fcfs[-1] < 0:
        return "DCF: terminal-year free cash flow negative"
    return "DCF: equity value negative after the net-debt bridge"


def _run_model(name: str, fn, *args) -> tuple[float | None, bool, str, float]:
    """
    Execute one valuation model function, returning (value, success, reason, ms).
    Catches all exceptions so one bad model never aborts the pipeline.
    """
    t0 = time.perf_counter()
    try:
        value = fn(*args)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        if value is not None and value > 0:
            return value, True, "OK", ms
        if name == "dcf":
            # "returned None" tells a reader nothing about which input was
            # missing. Name it, so the record says why the DCF is blank.
            return None, False, _dcf_reason(args), ms
        return None, False, "model returned None or non-positive", ms
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return None, False, str(exc)[:200], ms


def run_valuation(
    ticker: str,
    current_price: float | None = None,
    price_source: str = "",
    price_date: str = "",
    peer_multiples: dict | None = None,
    price_panel: dict | None = None,
) -> dict | None:
    """Run full valuation for one ticker. Returns result dict or None on failure.

    A fair value that fails the economic sanity gates is not published: the
    verdict and its metrics are recorded in valuation_gates and the function
    returns None, which removes any previous output for the ticker.

    This function is the only public API of the engine.
    Never called during scanner execution.
    """
    if is_suppressed(ticker):
        # Not a gate failure: the model has no defensible inputs for this name.
        # Say so in the run log, in the record, and publish nothing.
        print(f"[ValuationEngine] {ticker}: SUPPRESSED — {suppression_reason(ticker)}")
        _record_withheld_standalone(
            ticker, date.today().isoformat(), "suppressed", suppression_reason(ticker)
        )
        return None

    if not current_price or current_price <= 0:
        # No authoritative price means no denominator for upside and no market
        # anchor for the multiples. Withhold rather than publish against a
        # price from an unverified source: PHAR was published at 40.00 against
        # a 99.32 close, and the page called it a 27.7% upside.
        print(f"[ValuationEngine] {ticker}: WITHHELD — no authoritative price")
        _record_withheld_standalone(
            ticker, date.today().isoformat(), "no_authoritative_price",
            f"price={current_price!r} source={price_source or 'none'}",
        )
        return None

    print(f"[ValuationEngine] Running models for {ticker}")
    conn = sqlite3.connect(str(_DB))
    conn.row_factory = sqlite3.Row

    try:
        try:
            raw_financials = _db.get_financials(conn, ticker)
            assumptions    = _db.get_assumptions(conn, ticker)
            company_row    = conn.execute(
                "SELECT sector FROM companies WHERE ticker=?", (ticker,)
            ).fetchone()
            sector = dict(company_row)["sector"] if company_row else None
        except Exception as e:
            print(f"[ValuationEngine] DB read failed for {ticker}: {e}")
            return None

        financials = parse_financials(raw_financials)
        if not financials:
            _record_withheld(conn, ticker, date.today().isoformat(), "no_financials")
            print(f"[ValuationEngine] No financial data for {ticker}")
            return None

        latest_year = max(r["year"] for r in financials)
        if latest_year < date.today().year - 1:
            _record_withheld(
                conn, ticker, date.today().isoformat(),
                "stale_statements", f"latest_year={latest_year}",
            )
            print(
                f"[ValuationEngine] {ticker}: latest statement year {latest_year} is stale — "
                "refusing to publish a fair value"
            )
            return None

        # Minimum data quality gate: at least one core financial statement field must
        # be non-NULL. EPS alone is insufficient — it could be synthetic.
        _CORE_FIELDS = ("revenue", "net_income", "operating_cash_flow", "equity")
        has_real_data = any(
            r.get(f) is not None
            for r in financials
            for f in _CORE_FIELDS
        )
        if not has_real_data:
            _record_withheld(conn, ticker, date.today().isoformat(), "no_core_data")
            print(
                f"[ValuationEngine] {ticker}: financials contain no core income/balance data — "
                f"refusing to write valuation"
            )
            return None

        today = date.today().isoformat()

        # ── Data Completeness ────────────────────────────────────────────────────
        completeness = measure_completeness(financials)
        print(
            f"[ValuationEngine] {ticker}: completeness={completeness['completeness_percent']}% "
            f"available={len(completeness['_available_set'])}/{len(completeness['_available_set']) + len(completeness['_missing_set'])}"
        )

        # ── One cost of capital, one taxonomy, one set of peer multiples ─────────
        # Every model for this company now discounts at the same rates and reads
        # the same multiples, and only the models that fit the business run at
        # all.  See valuation.cost_of_capital and valuation.model_selection.
        group = valuation_group(sector)
        panel = price_panel if price_panel is not None else _default_price_panel()
        coc = build_cost_of_capital(
            ticker,
            assumptions,
            group,
            financials=financials,
            panel=panel,
            group_members=_group_members(conn, group),
        )
        rates = coc.as_dict()
        assumptions = dict(assumptions)
        assumptions.update({
            "risk_free_rate":      rates["risk_free_rate"],
            "equity_risk_premium": rates["equity_risk_premium"],
            "beta":                rates["beta"],
            "ke":                  rates["ke"],
            "wacc":                rates["wacc"],
            "terminal_growth":     rates["terminal_growth"],
        })
        print(
            f"[ValuationEngine] {ticker}: group={group} ke={coc.ke:.2%} "
            f"g={coc.terminal_growth:.2%} beta={coc.beta:.2f}"
        )

        multiples = multiples_for(peer_multiples, group)
        if not multiples:
            multiples = _peer_multiples_from_db(conn, group, current_price)

        # ── Per-model eligibility + execution ────────────────────────────────────
        forecasts = build_forecasts(financials, assumptions["terminal_growth"])

        _ALL_MODEL_FNS = {
            "dcf":             (run_dcf,          financials, forecasts, assumptions, current_price),
            "ddm":             (run_ddm,          financials, forecasts, assumptions),
            "residual_income": (run_residual_income, financials, forecasts, assumptions),
            "earnings_power":  (run_epv,          financials, assumptions),
            "ev_ebitda":       (run_ev_ebitda,    financials, assumptions, group, multiples),
            "pe":              (run_pe,           financials, assumptions, group, multiples),
            "pb":              (run_pb,           financials, assumptions, group, multiples),
        }
        _MODEL_FNS = {
            name: _ALL_MODEL_FNS[name]
            for name in models_for(group)
            if name in _ALL_MODEL_FNS
        }

        results: dict[str, float | None] = {}
        model_statuses: list[dict] = []

        for name, (fn, *args) in _MODEL_FNS.items():
            eligible, eligibility_reason = check_model_eligibility(name, financials)

            if not eligible:
                results[name] = None
                model_statuses.append({
                    "model":             name,
                    "executed":          False,
                    "success":           False,
                    "reason":            f"skipped: {eligibility_reason}",
                    "execution_time_ms": None,
                })
                print(f"[ValuationEngine] {ticker}/{name}: SKIP — {eligibility_reason}")
                continue

            value, success, reason, ms = _run_model(name, fn, *args)
            results[name] = value
            model_statuses.append({
                "model":             name,
                "executed":          True,
                "success":           success,
                "reason":            reason,
                "execution_time_ms": ms,
            })
            status_str = f"OK={value:.2f}" if success and value else "FAIL"
            print(f"[ValuationEngine] {ticker}/{name}: {status_str} ({ms}ms)")

        # ── Fair value and the range the models actually produced ────────────────
        # A no-growth floor averaged into growth models manufactures a spread
        # that is not in the data (ARCC: earnings power 32.46 against a DCF of
        # 78.71 on revenue that grew 2.7x in four years). Keep it as the floor.
        floor_only = set()
        growth = _trailing_revenue_growth(financials)
        if growth is not None and growth > EPV_FLOOR_GROWTH:
            floor_only.add("earnings_power")
        blended = blend(group, results, floor_only=floor_only)
        fair_value = blended["value"]
        if fair_value is None or blended["single_model"]:
            # One model is a number, not a valuation: withhold rather than
            # publish a single method's opinion as a fair value. The reason
            # carries the numbers, so a reader can see the two answers that
            # did not agree instead of taking the word "withheld" on trust.
            used = {k: results[k] for k in blended["used"] if results.get(k) is not None}
            floors = dict(blended.get("floors") or {})
            parts = [f"{k}={v:.2f}" for k, v in sorted(used.items())]
            if floors:
                parts.append("floor=" + ",".join(f"{v:.2f}" for v in floors.values()))
            _record_withheld(
                conn, ticker, today,
                "no_usable_model" if fair_value is None else "only_one_model",
                " ".join(parts),
            )
            _flush_metadata(conn, ticker, today, completeness, model_statuses)
            conn.commit()
            reason = "no usable model" if fair_value is None else "only one model applies"
            print(f"[ValuationEngine] {ticker}: withheld — {reason}")
            return None

        low, high = blended["low"], blended["high"]
        results["weighted_fair_value"] = fair_value
        results["range_low"]  = low
        results["range_high"] = high
        results["valuation_group"] = group
        results["ke"] = round(coc.ke, 6)
        results["wacc"] = round(coc.wacc, 6)
        results["terminal_growth"] = round(coc.terminal_growth, 6)
        results["beta"] = round(coc.beta, 4)
        # Deprecated aliases kept for the existing card and dashboard readers:
        # high/low of the real spread, not a scenario.
        results["bull_case"] = high
        results["base_case"] = fair_value
        results["bear_case"] = low

        # ── Economic sanity gates ────────────────────────────────────────────────
        # A number can be arithmetically valid and economically impossible. If
        # it fails, withhold it: silence is correct, a mis-scaled value is not.
        gate = evaluate_fair_value(
            ticker,
            fair_value,
            current_price,
            financials,
            shares=latest(financials, "shares"),
            sector=sector,
        )
        _db.save_gate_result(
            conn, ticker, today, fair_value, current_price,
            gate["ok"], gate["violations"], gate["metrics"],
        )
        if not gate["ok"]:
            reason = "; ".join(gate["violations"])[:500]
            _db.save_model_status(conn, ticker, today, "sanity_gate", 1, 0, reason, 0.0)
            _flush_metadata(conn, ticker, today, completeness, model_statuses)
            conn.commit()
            print(
                f"[ValuationEngine] {ticker}: fair value {fair_value:.2f} WITHHELD — {reason}"
            )
            return None

        # ── Input versioning ─────────────────────────────────────────────────────
        snapshot = build_snapshot(
            ticker, today, financials, assumptions, rates, group,
            current_price, price_source, price_date, multiples,
        )
        results["input_hash"] = save_snapshot(conn, snapshot)

        # ── Persist ──────────────────────────────────────────────────────────────
        try:
            _db.save_valuation_model(conn, ticker, today, results)
            if current_price:
                _db.save_valuation_history(
                    conn, ticker, today, current_price, fair_value,
                    price_source=price_source, price_date=price_date,
                )
            _flush_metadata(conn, ticker, today, completeness, model_statuses)
            conn.commit()
            print(
                f"[ValuationEngine] {ticker}: fair={fair_value:.2f} "
                f"range={low:.2f}..{high:.2f} models={blended['used']}"
            )
        except Exception as e:
            print(f"[ValuationEngine] Save failed for {ticker}: {e}")

        results["_model_statuses"] = model_statuses
        results["_completeness"]   = completeness
        return results
    finally:
        conn.close()


def _record_withheld(
    conn:    sqlite3.Connection,
    ticker:  str,
    today:   str,
    code:    str,
    detail:  str = "",
) -> None:
    """Persist why a name publishes no value, so a page can say it out loud.

    The reason used to go to the run log and nowhere else, which is why a
    withheld name and a name the engine never reached looked identical to
    every reader downstream. Stored as "<code>|<detail>" in the existing
    model_status table, under the model name "withheld".
    """
    try:
        _db.save_model_status(
            conn, ticker, today, "withheld", 0, 0, f"{code}|{detail}"[:500], 0.0
        )
    except Exception as exc:  # never let bookkeeping break a run
        print(f"[ValuationEngine] {ticker}: could not record withhold reason: {exc}")


def _record_withheld_standalone(ticker: str, today: str, code: str, detail: str = "") -> None:
    """Record a withhold reason for the paths that return before a connection exists.

    The suppression guard and the no-price guard both returned None without
    writing a status row, so a name the engine deliberately declined looked
    exactly like a name it never reached. Run #38 (2026-12-14) recorded HELI
    and ORAS as not_run while the log shows ORAS printing SUPPRESSED with a
    written reason and HELI printing WITHHELD. The recorder can only report
    what is in the table, so the row has to exist.
    """
    try:
        conn = sqlite3.connect(str(_DB))
        try:
            _record_withheld(conn, ticker, today, code, detail)
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # never let bookkeeping break a run
        print(f"[ValuationEngine] {ticker}: could not record withhold reason: {exc}")


def _flush_metadata(
    conn:            sqlite3.Connection,
    ticker:          str,
    today:           str,
    completeness:    dict,
    model_statuses:  list[dict],
) -> None:
    """Persist completeness measurement and model status rows."""
    _db.save_data_completeness(conn, ticker, today, completeness)
    for ms in model_statuses:
        _db.save_model_status(
            conn, ticker, today,
            ms["model"],
            ms["executed"],
            ms["success"],
            ms["reason"],
            ms["execution_time_ms"],
        )
