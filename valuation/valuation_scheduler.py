"""
valuation.valuation_scheduler — IVE V2 offline pipeline runner.

This is the ONLY authorised writer to valuation.db in production.

Pipeline per ticker:
  Phase 1 — Collect     : SourceManager fetches raw data (priority 2 yfinance; future: priority 1 IR)
  Phase 2 — Normalize   : NormalizationEngine maps raw schema → canonical schema
  Phase 3 — Validate    : ValidationEngine rejects invalid records
  Phase 4 — Store Raw   : financials, companies, analyst_consensus, data_sources, assumptions
  Phase 5 — Model       : Run 7 valuation models on validated data
  Phase 6 — Store Result: valuation_models, valuation_history

PRODUCTION RULES:
  • If validated financials are empty → no valuation record written → no IVE card shown.
  • Silence is correct. Fabricated data is never correct.
  • Economic assumptions are persisted to valuation_assumptions table (never hardcoded).
  • Every stored financial field is traceable through data_sources.

NEVER run during scanner execution.

Usage:
  python -m valuation.valuation_scheduler              # all 27 tickers
  python -m valuation.valuation_scheduler COMI.CA      # single ticker
  python -m valuation.valuation_scheduler --init-db    # initialize schema only
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config.scanner_config import get_constitutional_universe, SECTORS
from valuation import db as _db
from valuation.data_collector import collect_all, build_data_source_records
from valuation.official_interim import build_ttm_row, build_source_records
from valuation.currency import currencies_differ, convert_rows, fetch_fx_rate
from valuation.price_source import resolve_current_price
from valuation.share_reconciliation import reconcile_shares
from valuation.units import normalize_units
from valuation.valuation_engine import run_valuation
from valuation.peer_multiples import compute_peer_multiples
from valuation.peer_universe import peer_tickers, sector_override

_DB_PATH = Path(__file__).parent.parent / "valuation.db"

# EGX-calibrated economic defaults (stored in DB at init, never hardcoded in model code)
# NOTE: 'wacc' stores CAPM cost of equity (Ke = rfr + beta*erp), NOT true WACC.
# True WACC requires per-company D/E ratio and cost of debt which are not available.
# Using Ke as discount rate is the conservative (all-equity) assumption.
# At beta=1.0: Ke = 0.20 + 1.0×0.07 = 0.27.
_EGX_DEFAULTS = {
    # CBE overnight deposit rate: 20.00%, effective 1 Nov 2026 after the
    # 29 Oct 2026 MPC raised policy rates by 100 bps.
    # Source: https://www.cbe.org.eg/en/economic-research/statistics/overnight-deposit-and-lending-rate
    # It is the transparent local nominal risk-free proxy until an automated
    # sovereign yield-curve source is available.
    "risk_free_rate":      0.2000,
    "equity_risk_premium": 0.0700,   # EGX equity risk premium 7%
    "beta":                1.0,      # market-neutral default; overridden per-ticker from yfinance
    "tax_rate":            0.2250,   # Egypt corporate tax 22.5%
    "terminal_growth":     0.0400,   # 4% long-run nominal terminal growth
    "wacc":                0.2700,   # Ke default = rfr(20%) + beta(1.0)×erp(7%) = 27%
}

# Previous seeded defaults, migrated forward for rows that still carry them.
_PREVIOUS_DEFAULTS = {"risk_free_rate": 0.1900, "wacc": 0.2600}


def init_database() -> None:
    """Initialize valuation.db schema and seed EGX defaults. Safe to run repeatedly."""
    _db.init_db()
    _seed_assumptions()
    print(f"[Scheduler] valuation.db initialized at {_DB_PATH}")


def _seed_assumptions() -> None:
    """
    Seed valuation_assumptions with EGX defaults for all universe tickers.
    Uses INSERT OR IGNORE so existing per-ticker overrides are preserved.
    """
    tickers = get_constitutional_universe()
    conn    = sqlite3.connect(str(_DB_PATH))
    today   = date.today().isoformat()
    try:
        conn.executemany(
            """INSERT OR IGNORE INTO valuation_assumptions
               (ticker, risk_free_rate, equity_risk_premium, beta, tax_rate,
                terminal_growth, wacc, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            [
                (
                    t,
                    _EGX_DEFAULTS["risk_free_rate"],
                    _EGX_DEFAULTS["equity_risk_premium"],
                    _EGX_DEFAULTS["beta"],
                    _EGX_DEFAULTS["tax_rate"],
                    _EGX_DEFAULTS["terminal_growth"],
                    _EGX_DEFAULTS["wacc"],
                    today,
                )
                for t in tickers
            ],
        )
        # Move rows still carrying the previous seeded defaults onto the
        # current ones. Per-ticker overrides are left untouched.
        conn.execute(
            """UPDATE valuation_assumptions
               SET risk_free_rate=?, wacc=?, updated_at=?
               WHERE risk_free_rate=? AND wacc=?""",
            (
                _EGX_DEFAULTS["risk_free_rate"],
                _EGX_DEFAULTS["wacc"],
                today,
                _PREVIOUS_DEFAULTS["risk_free_rate"],
                _PREVIOUS_DEFAULTS["wacc"],
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _store_collected(ticker: str, data: dict) -> dict:
    """
    Persist collected and validated data to valuation.db.

    Three data-correctness passes run on the collected rows before anything is
    written, because the models are only as good as the units they read:
      1. unit normalisation   — one scale per statement per period
      2. currency conversion  — reporting currency → trading currency
      3. share reconciliation — one share count per company
    Rows that cannot be corrected (no FX rate for a cross-currency filer) are
    refused instead of stored mis-scaled.

    Writes:
      • companies        — company/market metadata
      • financials       — validated annual statements only
      • analyst_consensus — validated analyst targets
      • valuation_assumptions — live beta from source, EGX defaults for rest
      • data_sources     — provenance record for every stored financial field
      • currency_conversions, share_reconciliations — correction audit trail
    """
    info = data["info"]
    if not info.get("sector"):
        # A missing sector drops the name into GENERAL, where it is priced on
        # whole-market multiples. The override is a label from the same
        # taxonomy, used only where the provider supplies none.
        info["sector"] = sector_override(ticker) or SECTORS.get(ticker, "")

    fin_rows = data.get("financials", [])

    # Official interim first, so its TTM row is corrected by the same passes.
    official_ttm, filing = build_ttm_row(ticker, fin_rows)
    ttm_row = official_ttm or data.get("ttm")

    today = date.today().isoformat()
    now = datetime.now(timezone.utc).isoformat()
    records: dict = {"unit_fixes": [], "currency": {}, "shares": {}}

    # ── Data-correctness passes (all rows together) ─────────────────────────
    combined = list(fin_rows) + ([ttm_row] if ttm_row else [])
    if combined:
        market_shares = info.get("shares_outstanding")
        price, _, _ = data.get("_resolved_price") or (None, "", "")
        anchor = (
            price * market_shares
            if price and market_shares
            else info.get("market_cap")
        )

        # Currency first: the market-cap anchor and the statements must be in
        # the same currency before any unit comparison is meaningful.
        fin_ccy = info.get("financial_currency")
        trade_ccy = info.get("currency", "EGP")
        if currencies_differ(fin_ccy, trade_ccy):
            rate, fx_source, fx_as_of = fetch_fx_rate(fin_ccy, trade_ccy)
            if not rate:
                raise RuntimeError(
                    f"{fin_ccy}->{trade_ccy} FX rate unavailable — refusing to store "
                    "statements quoted in a different currency from the price"
                )
            combined = convert_rows(combined, rate)
            records["currency"] = {
                "financial_currency": fin_ccy,
                "trading_currency":   trade_ccy,
                "fx_rate":            rate,
                "fx_source":          fx_source,
                "fx_as_of":           fx_as_of,
            }
            print(
                f"[Scheduler] {ticker}: FX — statements in {fin_ccy} converted to "
                f"{trade_ccy} at {rate:.4f} ({fx_source}, {fx_as_of})"
            )
        else:
            records["currency"] = {
                "financial_currency": fin_ccy or trade_ccy,
                "trading_currency":   trade_ccy,
                "fx_rate":            1.0,
                "fx_source":          "identity",
                "fx_as_of":           today,
            }

        combined, unit_fixes = normalize_units(combined, anchor=anchor, ticker=ticker)
        records["unit_fixes"] = unit_fixes
        for fix in unit_fixes:
            print(
                f"[Scheduler] {ticker}: UNITS — {fix['scope']} {fix['period']} "
                f"scaled by {fix['scale']:g} ({fix['reason']})"
            )

        combined, share_record = reconcile_shares(combined, market_shares, ticker=ticker)
        records["shares"] = share_record
        if share_record.get("action") not in (None, "counts_agree"):
            print(
                f"[Scheduler] {ticker}: SHARES — statement "
                f"{share_record.get('statement_shares')} vs market "
                f"{share_record.get('market_shares')}; using "
                f"{share_record.get('canonical_shares')} "
                f"({share_record.get('action')})"
            )

        split = len(fin_rows)
        fin_rows = combined[:split]
        ttm_row = combined[split] if ttm_row else None

    conn = sqlite3.connect(str(_DB_PATH))
    try:
        # ── Company info ─────────────────────────────────────────────────────
        _db.save_company(conn, ticker, info)

        # ── Validated financials ─────────────────────────────────────────────
        if fin_rows:
            _db.save_financials(conn, ticker, fin_rows)
            print(f"[Scheduler] {ticker}: stored {len(fin_rows)} validated financial year(s)")

        if ttm_row is not None:
            _db.save_financials(conn, ticker, [ttm_row])
            print(f"[Scheduler] {ticker}: stored {ttm_row['quarter']} row")

        rejected = data.get("financials_rejected", [])
        if rejected:
            print(f"[Scheduler] {ticker}: skipped {len(rejected)} rejected year(s)")

        # ── Analyst consensus ────────────────────────────────────────────────
        for rec in data.get("consensus", []):
            _db.save_analyst_consensus(
                conn,
                ticker,
                rec["source"],
                rec["target_price"],
                rec.get("recommendation", ""),
                rec.get("date", today),
            )

        # Entry-price-derived seed targets are model outputs, not independent
        # analyst research, and must never be labelled as consensus.
        conn.execute(
            "DELETE FROM analyst_consensus WHERE ticker=? AND source='ive_estimate'",
            (ticker,),
        )

        # ── Economic assumptions (beta from live source) ─────────────────────
        live_beta  = data.get("beta")
        assumptions = dict(_EGX_DEFAULTS)
        assumptions["updated_at"] = now
        if live_beta is not None:
            assumptions["beta"] = live_beta
            # Note: stored as 'wacc' but formula is CAPM Ke = rfr + beta*erp.
            # This assumes all-equity financing (no leverage adjustment).
            # True WACC would require per-company D/E ratio and cost of debt,
            # which are not available from the current data sources.
            assumptions["wacc"] = round(
                assumptions["risk_free_rate"]
                + assumptions["beta"] * assumptions["equity_risk_premium"],
                4,
            )
        # The assumptions row is written once at the end of the run from the
        # rates the engine actually used (see record_assumptions_from_run);
        # writing the seed here is what made the table read as one flat rate.


        # ── data_sources provenance ──────────────────────────────────────────
        fin_meta    = data.get("source_meta", {}).get("financials")
        ds_records  = build_data_source_records(ticker, fin_rows, fin_meta)
        if ds_records:
            _db.save_many_data_sources(conn, ds_records)
            print(f"[Scheduler] {ticker}: recorded {len(ds_records)} data_sources entries")
        if official_ttm is not None:
            official_records = build_source_records(ticker, filing, now)
            _db.save_many_data_sources(conn, official_records)
            print(f"[Scheduler] {ticker}: recorded {len(official_records)} official filing fields")
        elif ttm_row is not None:
            ttm_records = build_data_source_records(ticker, [ttm_row], fin_meta)
            _db.save_many_data_sources(conn, ttm_records)
            print(f"[Scheduler] {ticker}: recorded {len(ttm_records)} TTM source fields")

        # ── Correction audit trail ───────────────────────────────────────────
        currency = records["currency"]
        if currency:
            _db.save_currency_conversion(
                conn,
                ticker,
                today,
                currency.get("financial_currency", ""),
                currency.get("trading_currency", ""),
                currency.get("fx_rate"),
                currency.get("fx_source", ""),
                currency.get("fx_as_of", ""),
            )
        if records["shares"]:
            _db.save_share_reconciliation(conn, ticker, today, records["shares"])

        conn.commit()
    finally:
        conn.close()

    return records


_PEER_MULTIPLES: dict | None = None


_PEER_PRICES: dict[str, float] = {}


def collect_peer_data() -> None:
    """Fetch financials and a price for every peer-only name.

    Peer names make the sector medians real. They are never valued and never
    published: this stores their statements and remembers their price so the
    multiples can be computed from members rather than from the whole market.
    """
    universe = set(get_constitutional_universe())
    for ticker in peer_tickers():
        if ticker in universe:
            continue
        try:
            data = collect_all(ticker)
            if not data.get("financials"):
                print(f"[Scheduler] peer {ticker}: no statements — skipped")
                continue
            price, price_source, price_date = resolve_current_price(
                ticker, data.get("current_price")
            )
            data["_resolved_price"] = (price, price_source, price_date)
            _store_collected(ticker, data)
            if price and price > 0:
                _PEER_PRICES[ticker] = float(price)
            print(f"[Scheduler] peer {ticker}: {len(data['financials'])} statement row(s), price {price}")
        except Exception as exc:
            print(f"[Scheduler] peer {ticker}: failed — {exc}")


def _build_peer_multiples() -> dict | None:
    """Sector medians for this run, from the last stored authoritative prices.

    Built once per run so every company in the same group is measured against
    the same multiples; the prices themselves are refreshed per ticker by the
    normal price resolution path.
    """
    conn = sqlite3.connect(str(_DB_PATH))
    # Without the row factory every row arrives as a tuple, dict(row) raises,
    # the except below swallows it, and this function returns None. The engine
    # then silently falls back to the medians it can rebuild from valuation
    # history alone — which never contains a peer-only name, so every group
    # looked like it had fewer than three peers and the market median was used.
    # That is why PHAR still showed "market (fewer than 3 peers)" after the
    # peer collection started working.
    conn.row_factory = sqlite3.Row
    try:
        prices = {}
        for row in conn.execute(
            """SELECT ticker, current_price FROM valuation_history
               WHERE date = (SELECT MAX(date) FROM valuation_history v2
                             WHERE v2.ticker = valuation_history.ticker)"""
        ).fetchall():
            row = dict(row)
            if row["current_price"]:
                prices[row["ticker"]] = row["current_price"]
        # Peer-only names have no valuation history; their price is remembered
        # from the collection step above.
        for ticker, price in _PEER_PRICES.items():
            prices.setdefault(ticker, price)
        return compute_peer_multiples(conn, prices, date.today().isoformat())
    except Exception as exc:
        print(f"[Scheduler] peer multiples unavailable: {exc}")
        return None
    finally:
        conn.close()


def run_ticker(ticker: str) -> tuple[bool, dict]:
    """
    Full pipeline for one ticker.
    Returns (success, stats) where stats carries per-ticker metrics for the quality report.
    """
    stats: dict = {
        "has_financials":   False,
        "has_dividend":     False,
        "has_analyst":      False,
        "validation_fails": 0,
        "sources":          set(),
        "model_successes":  {},
        "price_source":     "",
    }
    try:
        # Phase 1–3: Collect, normalize, validate
        data = collect_all(ticker)

        fin_valid    = data.get("financials", [])
        fin_rejected = data.get("financials_rejected", [])
        consensus    = data.get("consensus", [])

        stats["has_financials"]  = len(fin_valid) > 0
        stats["has_dividend"]    = any(r.get("dividend") is not None for r in fin_valid)
        stats["has_analyst"]     = len(consensus) > 0
        stats["validation_fails"] = len(fin_rejected)

        src_meta = data.get("source_meta", {})
        for sm in src_meta.values():
            if sm:
                stats["sources"].add(sm.source_name)

        # Phase 4: Store raw validated data. The price is resolved first: the
        # provider price for EGX symbols is often stale, and the market-cap
        # anchor used by unit normalisation needs the authoritative price.
        price, price_source, price_date = resolve_current_price(
            ticker, data.get("current_price")
        )
        data["_resolved_price"] = (price, price_source, price_date)
        stats["price_source"] = price_source
        _store_collected(ticker, data)

        # Phase 5–6: Run valuation models, store result
        result = run_valuation(
            ticker, price, price_source=price_source, price_date=price_date,
            peer_multiples=_PEER_MULTIPLES,
        )

        if result:
            fv = result.get("weighted_fair_value")
            print(
                f"[Scheduler] {ticker} DONE — "
                f"FairValue={'%.2f' % fv if fv else 'N/A'}"
            )
            # Collect per-model success flags
            for ms in result.get("_model_statuses", []):
                stats["model_successes"][ms["model"]] = ms["success"]
            return True, stats
        else:
            conn = sqlite3.connect(str(_DB_PATH))
            try:
                _db.delete_valuation_outputs(conn, ticker)
                conn.commit()
            finally:
                conn.close()
            print(
                f"[Scheduler] {ticker} — no publishable valuation "
                "(insufficient validated data, or withheld by the sanity gates)"
            )
            return False, stats

    except Exception as exc:
        print(f"[Scheduler] ERROR {ticker}: {exc}")
        return False, stats


def _build_quality_report(
    run_date:   str,
    run_time_s: float,
    tickers:    list[str],
    results:    list[tuple[bool, dict]],
) -> dict:
    """Aggregate per-ticker stats into a single quality report dict."""
    n = len(tickers)
    ok_count   = sum(1 for ok, _ in results if ok)
    with_data  = sum(1 for _, s in results if s.get("has_financials"))
    with_div   = sum(1 for _, s in results if s.get("has_dividend"))
    with_cons  = sum(1 for _, s in results if s.get("has_analyst"))
    val_fails  = sum(s.get("validation_fails", 0) for _, s in results)
    all_sources: set = set()
    for _, s in results:
        all_sources |= s.get("sources", set())

    model_names = ["dcf", "ddm", "residual_income", "earnings_power",
                   "ev_ebitda", "pe", "pb"]
    model_counts = {
        m: sum(1 for _, s in results if s.get("model_successes", {}).get(m))
        for m in model_names
    }

    db_size = _DB_PATH.stat().st_size if _DB_PATH.exists() else 0

    return {
        "run_date":            run_date,
        "run_time_s":          round(run_time_s, 2),
        "companies_processed": n,
        "companies_with_data": with_data,
        "companies_valued":    ok_count,
        "financial_coverage":  round(with_data / n, 4) if n else 0,
        "dividend_coverage":   round(with_div  / n, 4) if n else 0,
        "analyst_coverage":    round(with_cons  / n, 4) if n else 0,
        "dcf_success":         model_counts["dcf"],
        "ddm_success":         model_counts["ddm"],
        "ri_success":          model_counts["residual_income"],
        "epv_success":         model_counts["earnings_power"],
        "ev_ebitda_success":   model_counts["ev_ebitda"],
        "pe_success":          model_counts["pe"],
        "pb_success":          model_counts["pb"],
        "validation_failures": val_fails,
        "sources_used":        json.dumps(sorted(all_sources)),
        "db_size_bytes":       db_size,
    }


def _print_scheduler_summary(report: dict, summary: dict[str, str]) -> None:
    """Print the end-of-run scheduler summary to stdout."""
    n    = report["companies_processed"]
    ok   = report["companies_valued"]
    fail = n - ok
    failed_tickers = [t for t, s in summary.items() if s == "failed"]

    print("\n" + "═" * 60)
    print(f"  IVE V2 Scheduler Summary — {report['run_date']}")
    print("═" * 60)
    print(f"  Runtime         : {report['run_time_s']}s")
    print(f"  Tickers         : {n} processed  |  {ok} valued  |  {fail} failed")
    print(f"  Financial data  : {report['companies_with_data']}/{n} ({report['financial_coverage']*100:.1f}%)")
    print(f"  Dividend data   : {int(report['dividend_coverage']*n)}/{n} ({report['dividend_coverage']*100:.1f}%)")
    print(f"  Analyst targets : {int(report['analyst_coverage']*n)}/{n} ({report['analyst_coverage']*100:.1f}%)")
    print(f"  Validation rej  : {report['validation_failures']} years rejected")
    print(f"  Sources used    : {report['sources_used']}")
    print(f"  DB size         : {report['db_size_bytes'] / 1024:.1f} KB")
    print("  Model successes :")
    for col, label in [
        ("dcf_success", "DCF"), ("ddm_success", "DDM"), ("ri_success", "RI"),
        ("epv_success", "EPV"), ("ev_ebitda_success", "EV/EBITDA"),
        ("pe_success", "P/E"), ("pb_success", "P/B"),
    ]:
        print(f"    {label:<10}: {report[col]}/{n}")
    if failed_tickers:
        print(f"  Failed          : {failed_tickers}")
    print("═" * 60 + "\n")


def run_all(tickers: list[str] | None = None, delay_s: float = 2.0) -> dict:
    """
    Run the full IVE V2 pipeline for all (or specified) tickers.

    delay_s: seconds to wait between tickers (yfinance rate-limit courtesy).
    Returns summary dict: {ticker: 'ok' | 'failed'}.
    """
    if tickers is None:
        tickers = get_constitutional_universe()

    today = date.today().isoformat()
    print(f"\n[Scheduler] Starting IVE V2 run — {len(tickers)} ticker(s)")
    print(f"[Scheduler] Database: {_DB_PATH}")
    print(f"[Scheduler] Date:     {today}\n")

    init_database()
    # Prices first, for the names the scanner does not quote: without them the
    # resolver has nothing it can name and date, and it refuses rather than
    # valuing on a provider price months old.
    try:
        from valuation.quoted_prices import refresh_quoted_prices

        refresh_quoted_prices()
    except Exception as exc:
        print(f"[Scheduler] quoted prices unavailable: {exc}")
    # Peers next: their statements and prices are what make the medians real.
    collect_peer_data()
    global _PEER_MULTIPLES
    _PEER_MULTIPLES = _build_peer_multiples()
    summary: dict[str, str] = {}
    results: list[tuple[bool, dict]] = []
    t_start = time.perf_counter()

    for i, ticker in enumerate(tickers, start=1):
        print(f"\n[Scheduler] ── {i}/{len(tickers)}: {ticker} ──")
        ok, stats = run_ticker(ticker)
        summary[ticker] = "ok" if ok else "failed"
        results.append((ok, stats))
        if i < len(tickers):
            time.sleep(delay_s)

    run_time_s = time.perf_counter() - t_start
    report     = _build_quality_report(today, run_time_s, tickers, results)

    # Persist quality report
    conn = sqlite3.connect(str(_DB_PATH))
    try:
        _db.save_quality_report(conn, report)
        recorded = _db.record_assumptions_from_run(conn, today, tickers)
        conn.commit()
        print(f"[Scheduler] valuation_assumptions recorded for {recorded} ticker(s)")
    finally:
        conn.close()

    _print_scheduler_summary(report, summary)
    return summary


def _report_fatal(exc: BaseException) -> None:
    """Print an uncaught failure as the last lines of the log, on stdout.

    stdout is block-buffered when the workflow pipes it while stderr is not, so
    a traceback lands in the middle of the log and the tail reads like a clean
    run: run #37 died at the assumptions write and the visible end of the step
    was a normal ticker line. Printing the type, the message, the failing file
    and line, then the traceback, to stdout and flushing puts it where the next
    reader looks.
    """
    import traceback

    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = ""
    if tb is not None:
        where = (
            f" at {tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}"
            f" in {tb.tb_frame.f_code.co_name}"
        )
    print(f"[Scheduler] FATAL {type(exc).__name__}: {exc}{where}", flush=True)
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stdout)
    try:
        sys.stdout.flush()
    except Exception:
        pass


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    args = sys.argv[1:]
    try:
        if "--init-db" in args:
            init_database()
        elif args:
            tickers_arg = [a for a in args if not a.startswith("--")]
            run_all(tickers_arg)
        else:
            run_all()
    except SystemExit:
        raise
    except BaseException as _exc:      # noqa: BLE001 - the point is to log it
        _report_fatal(_exc)
        raise SystemExit(1)
