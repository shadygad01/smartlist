"""
valuation.db — Unified database interface for IVE V2.

Read path (called during presentation):
  get_valuation_card(ticker) — single SELECT, zero computation, never raises.
  This is the ONLY function called during scanner/dashboard/email execution.

Write path (called only by valuation_scheduler):
  save_*() functions — used exclusively by the offline scheduler pipeline.
  init_db() — idempotent schema initialization with migration support.

data_sources table: every stored financial field is traceable to its
origin source, collection time, and validation status.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

_DB = Path(__file__).parent.parent / "valuation.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    ticker             TEXT PRIMARY KEY,
    company_name       TEXT,
    sector             TEXT,
    industry           TEXT,
    currency           TEXT DEFAULT 'EGP',
    financial_currency TEXT,           -- currency the statements are filed in
    shares_outstanding REAL
);

CREATE TABLE IF NOT EXISTS financials (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT NOT NULL,
    year                INTEGER NOT NULL,
    quarter             TEXT,
    revenue             REAL,
    gross_profit        REAL,
    operating_income    REAL,
    ebit                REAL,
    ebitda              REAL,
    net_income          REAL,
    operating_cash_flow REAL,
    free_cash_flow      REAL,
    cash                REAL,
    debt                REAL,
    equity              REAL,
    assets              REAL,
    liabilities         REAL,
    book_value          REAL,
    eps                 REAL,
    dividend            REAL,
    roe                 REAL,
    roic                REAL,
    capex               REAL,
    shares              REAL,
    UNIQUE(ticker, year)
);

CREATE TABLE IF NOT EXISTS forecasts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL,
    forecast_year   INTEGER NOT NULL,
    revenue         REAL,
    eps             REAL,
    fcf             REAL,
    dividend        REAL,
    growth_rate     REAL,
    UNIQUE(ticker, forecast_year)
);

CREATE TABLE IF NOT EXISTS valuation_assumptions (
    ticker              TEXT PRIMARY KEY,
    risk_free_rate      REAL DEFAULT 0.1900,
    equity_risk_premium REAL DEFAULT 0.0700,
    beta                REAL DEFAULT 1.0,
    tax_rate            REAL DEFAULT 0.2250,
    terminal_growth     REAL DEFAULT 0.0400,
    wacc                REAL DEFAULT 0.2600,  -- Ke = rfr + beta*erp; conservative all-equity proxy
    updated_at          TEXT,
    -- The columns below make this table a record of what the engine used,
    -- not a place a number can be read back from. See record_assumptions_from_run.
    beta_source         TEXT,
    status              TEXT,
    status_detail       TEXT,
    recorded_date       TEXT
);

CREATE TABLE IF NOT EXISTS valuation_models (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT NOT NULL,
    valuation_date      TEXT NOT NULL,
    dcf                 REAL,
    ddm                 REAL,
    residual_income     REAL,
    earnings_power      REAL,
    ev_ebitda           REAL,
    pe                  REAL,
    pb                  REAL,
    weighted_fair_value REAL,
    bull_case           REAL,
    base_case           REAL,
    bear_case           REAL,
    valuation_group     TEXT,
    range_low           REAL,
    range_high          REAL,
    ke                  REAL,
    wacc                REAL,
    terminal_growth     REAL,
    beta                REAL,
    input_hash          TEXT,
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS valuation_inputs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL,
    valuation_date  TEXT NOT NULL,
    input_hash      TEXT NOT NULL,
    payload         TEXT NOT NULL,
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS analyst_consensus (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL,
    source          TEXT NOT NULL,
    target_price    REAL,
    recommendation  TEXT,
    date            TEXT,
    UNIQUE(ticker, source, date)
);

CREATE TABLE IF NOT EXISTS valuation_history (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT NOT NULL,
    date                TEXT NOT NULL,
    current_price       REAL,
    fair_value          REAL,
    discount_percentage REAL,
    price_source        TEXT,          -- where current_price came from
    price_date          TEXT,          -- the date that price belongs to
    UNIQUE(ticker, date)
);

CREATE TABLE IF NOT EXISTS currency_conversions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker             TEXT NOT NULL,
    valuation_date     TEXT NOT NULL,
    financial_currency TEXT,
    trading_currency   TEXT,
    fx_rate            REAL,
    fx_source          TEXT,
    fx_as_of           TEXT,
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS share_reconciliations (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker             TEXT NOT NULL,
    valuation_date     TEXT NOT NULL,
    statement_shares   REAL,
    market_shares      REAL,
    canonical_shares   REAL,
    ratio              REAL,
    action             TEXT,
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS valuation_gates (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker         TEXT NOT NULL,
    valuation_date TEXT NOT NULL,
    fair_value     REAL,
    price          REAL,
    passed         INTEGER NOT NULL,
    violations     TEXT,               -- JSON array
    metrics        TEXT,               -- JSON object
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS data_sources (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker           TEXT NOT NULL,
    statement        TEXT NOT NULL,    -- 'income','balance','cashflow','derived','market','analyst','economic'
    period           TEXT NOT NULL,    -- '2024', '2024-Q1', etc.
    field_name       TEXT NOT NULL,
    source_name      TEXT NOT NULL,    -- 'yfinance', 'alpha_vantage', 'polygon', etc.
    source_priority  INTEGER NOT NULL, -- 1=official,2=structured,3=market,4=analyst,5=economic
    collection_time  TEXT NOT NULL,    -- ISO 8601 UTC
    validation_status TEXT NOT NULL,   -- 'valid','warning','rejected'
    data_version     TEXT NOT NULL,    -- e.g. 'yfinance-2025-06-28-v1'
    UNIQUE(ticker, statement, period, field_name, source_name)
);

CREATE TABLE IF NOT EXISTS data_completeness (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker               TEXT NOT NULL,
    valuation_date       TEXT NOT NULL,
    required_fields      TEXT NOT NULL,  -- JSON array
    available_fields     TEXT NOT NULL,  -- JSON array
    missing_fields       TEXT NOT NULL,  -- JSON array
    completeness_percent REAL NOT NULL,
    UNIQUE(ticker, valuation_date)
);

CREATE TABLE IF NOT EXISTS valuation_model_status (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker           TEXT NOT NULL,
    valuation_date   TEXT NOT NULL,
    model            TEXT NOT NULL,
    executed         INTEGER NOT NULL DEFAULT 0,  -- 1=ran, 0=skipped
    success          INTEGER NOT NULL DEFAULT 0,  -- 1=produced value, 0=failed/skipped
    reason           TEXT,                         -- 'OK', skip reason, or error message
    execution_time_ms REAL,
    UNIQUE(ticker, valuation_date, model)
);

CREATE TABLE IF NOT EXISTS data_quality_report (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date              TEXT NOT NULL,
    run_time_s            REAL,
    companies_processed   INTEGER,
    companies_with_data   INTEGER,
    companies_valued      INTEGER,
    financial_coverage    REAL,   -- fraction with ≥1 valid financial year
    dividend_coverage     REAL,   -- fraction with dividend field populated
    analyst_coverage      REAL,   -- fraction with analyst consensus
    dcf_success           INTEGER,
    ddm_success           INTEGER,
    ri_success            INTEGER,
    epv_success           INTEGER,
    ev_ebitda_success     INTEGER,
    pe_success            INTEGER,
    pb_success            INTEGER,
    validation_failures   INTEGER,
    sources_used          TEXT,   -- JSON array of unique source names
    db_size_bytes         INTEGER
);
"""

_MIGRATION_SQL = [
    # Add quarter column to financials if absent (migration for pre-V2 databases)
    "ALTER TABLE financials ADD COLUMN quarter TEXT",
    # Currency and price provenance columns (added 2026-12-06)
    "ALTER TABLE companies ADD COLUMN financial_currency TEXT",
    "ALTER TABLE valuation_history ADD COLUMN price_source TEXT",
    "ALTER TABLE valuation_history ADD COLUMN price_date TEXT",
    # Model-design columns (added 2026-12-06, branch fix/valuation-model-design)
    "ALTER TABLE valuation_models ADD COLUMN valuation_group TEXT",
    "ALTER TABLE valuation_models ADD COLUMN range_low REAL",
    "ALTER TABLE valuation_models ADD COLUMN range_high REAL",
    "ALTER TABLE valuation_models ADD COLUMN ke REAL",
    "ALTER TABLE valuation_models ADD COLUMN wacc REAL",
    "ALTER TABLE valuation_models ADD COLUMN terminal_growth REAL",
    "ALTER TABLE valuation_assumptions ADD COLUMN beta_source TEXT",
    "ALTER TABLE valuation_assumptions ADD COLUMN status TEXT",
    "ALTER TABLE valuation_assumptions ADD COLUMN status_detail TEXT",
    "ALTER TABLE valuation_assumptions ADD COLUMN recorded_date TEXT",
    "ALTER TABLE valuation_models ADD COLUMN beta REAL",
    "ALTER TABLE valuation_models ADD COLUMN input_hash TEXT",
    # data_completeness, valuation_model_status, data_quality_report,
    # currency_conversions, share_reconciliations, valuation_gates created by _SCHEMA
]

# Required tables for a fully-initialized IVE database
_REQUIRED_TABLES = {
    "companies", "financials", "forecasts", "valuation_assumptions",
    "valuation_models", "analyst_consensus", "valuation_history",
    "data_sources", "data_completeness", "valuation_model_status",
    "data_quality_report", "currency_conversions", "share_reconciliations",
    "valuation_gates", "valuation_inputs",
}

_schema_initialized = False  # module-level flag; avoids repeated PRAGMA calls


def init_db() -> None:
    """Initialize valuation.db schema. Idempotent. Applies migrations for existing DBs."""
    global _schema_initialized
    conn = sqlite3.connect(str(_DB))
    try:
        conn.executescript(_SCHEMA)
        _apply_migrations(conn)
        conn.commit()
    finally:
        conn.close()
    _schema_initialized = True


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply schema migrations that cannot use CREATE IF NOT EXISTS."""
    for sql in _MIGRATION_SQL:
        if "ADD COLUMN" not in sql:
            continue
        # ALTER TABLE <table> ADD COLUMN <column> <type>
        parts = sql.split()
        try:
            table = parts[parts.index("TABLE") + 1]
            col = sql.split("ADD COLUMN")[1].strip().split()[0]
        except (ValueError, IndexError):
            continue
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if col not in existing:
            try:
                conn.execute(sql)
            except Exception:
                pass


def _ensure_schema() -> None:
    """Create DB and apply full schema if not already done this process lifetime.

    Called automatically by get_valuation_card() so the read path is always
    safe regardless of whether the scheduler has been run first.
    Never raises — worst case the DB stays absent and reads return None.
    """
    global _schema_initialized
    if _schema_initialized:
        return
    try:
        init_db()
    except Exception:
        pass


def verify_schema() -> dict:
    """Return schema status dict for startup health checks.

    Keys:
        db_exists       bool
        schema_version  str   ('current' | 'needs_migration' | 'absent')
        missing_tables  list[str]
        ok              bool
    """
    if not _DB.exists():
        return {"db_exists": False, "schema_version": "absent", "missing_tables": list(_REQUIRED_TABLES), "ok": False}
    # Bring an older database up to the current schema before reporting on it,
    # so a read path never runs against a database the writer has outgrown.
    _ensure_schema()
    try:
        conn = sqlite3.connect(str(_DB))
        try:
            present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        missing = sorted(_REQUIRED_TABLES - present)
        ok = len(missing) == 0
        return {
            "db_exists": True,
            "schema_version": "current" if ok else "needs_migration",
            "missing_tables": missing,
            "ok": ok,
        }
    except Exception as exc:
        return {"db_exists": True, "schema_version": "error", "missing_tables": [], "ok": False, "error": str(exc)}


def get_valuation_card(ticker: str) -> dict | None:
    """Return valuation card data for ticker, or None if unavailable.

    Single lightweight DB read. Never computes anything.
    Auto-initializes schema on first call so the DB file is never required
    from git — the scheduler populates data after schema creation.

    Returned dict keys:
        ticker, valuation_date, weighted_fair_value,
        bull_case, base_case, bear_case,
        analyst_consensus_price, last_stmt_year, last_stmt_quarter
    """
    _ensure_schema()
    try:
        conn = sqlite3.connect(str(_DB))
        try:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                """
                SELECT
                    vm.ticker,
                    vm.valuation_date,
                    vm.weighted_fair_value,
                    vm.bull_case,
                    vm.base_case,
                    vm.bear_case,
                    vm.valuation_group,
                    vm.range_low,
                    vm.range_high,
                    vm.dcf,
                    vm.ddm,
                    vm.residual_income,
                    vm.earnings_power,
                    vm.ev_ebitda,
                    vm.pe,
                    vm.pb,
                    vm.ke,
                    vm.wacc,
                    vm.terminal_growth,
                    vm.beta,
                    vm.input_hash,
                    (SELECT ROUND((ac.target_price - vm.weighted_fair_value)
                                  / vm.weighted_fair_value * 100, 1)
                     FROM analyst_consensus ac
                     WHERE ac.ticker = vm.ticker
                       AND ac.source != 'ive_estimate'
                     ORDER BY ac.date DESC LIMIT 1) AS analyst_gap_percent,
                    (SELECT ac.source
                     FROM analyst_consensus ac
                     WHERE ac.ticker = vm.ticker
                       AND ac.source != 'ive_estimate'
                     ORDER BY ac.date DESC LIMIT 1) AS analyst_source,
                    (SELECT ac.date
                     FROM analyst_consensus ac
                     WHERE ac.ticker = vm.ticker
                       AND ac.source != 'ive_estimate'
                     ORDER BY ac.date DESC LIMIT 1) AS analyst_date,
                    (SELECT ROUND(AVG(ac.target_price), 2)
                     FROM analyst_consensus ac
                     WHERE ac.ticker = vm.ticker
                       AND ac.source != 'ive_estimate') AS analyst_consensus_price,
                    (SELECT MAX(f.year)
                     FROM financials f
                     WHERE f.ticker = vm.ticker) AS last_stmt_year,
                    (SELECT f.quarter
                     FROM financials f
                     WHERE f.ticker = vm.ticker
                     ORDER BY f.year DESC
                     LIMIT 1) AS last_stmt_quarter
                FROM valuation_models vm
                WHERE vm.ticker = ?
                ORDER BY vm.valuation_date DESC
                LIMIT 1
                """,
                (ticker,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return dict(row)
    except Exception:
        return None


def save_company(conn: sqlite3.Connection, ticker: str, info: dict) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO companies
           (ticker, company_name, sector, industry, currency, financial_currency,
            shares_outstanding)
           VALUES (?,?,?,?,?,?,?)""",
        (
            ticker,
            info.get("company_name"),
            info.get("sector"),
            info.get("industry"),
            info.get("currency", "EGP"),
            info.get("financial_currency") or info.get("currency", "EGP"),
            info.get("shares_outstanding"),
        ),
    )


def save_financials(conn: sqlite3.Connection, ticker: str, rows: list[dict]) -> None:
    for r in rows:
        conn.execute(
            """INSERT OR REPLACE INTO financials
               (ticker, year, quarter, revenue, gross_profit, operating_income, ebit, ebitda,
                net_income, operating_cash_flow, free_cash_flow, cash, debt, equity,
                assets, liabilities, book_value, eps, dividend, roe, roic, capex, shares)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ticker,
                r.get("year"),
                r.get("quarter"),
                r.get("revenue"),
                r.get("gross_profit"),
                r.get("operating_income"),
                r.get("ebit"),
                r.get("ebitda"),
                r.get("net_income"),
                r.get("operating_cash_flow"),
                r.get("free_cash_flow"),
                r.get("cash"),
                r.get("debt"),
                r.get("equity"),
                r.get("assets"),
                r.get("liabilities"),
                r.get("book_value"),
                r.get("eps"),
                r.get("dividend"),
                r.get("roe"),
                r.get("roic"),
                r.get("capex"),
                r.get("shares"),
            ),
        )


def save_forecasts(conn: sqlite3.Connection, ticker: str, rows: list[dict]) -> None:
    for r in rows:
        conn.execute(
            """INSERT OR REPLACE INTO forecasts
               (ticker, forecast_year, revenue, eps, fcf, dividend, growth_rate)
               VALUES (?,?,?,?,?,?,?)""",
            (
                ticker,
                r.get("forecast_year"),
                r.get("revenue"),
                r.get("eps"),
                r.get("fcf"),
                r.get("dividend"),
                r.get("growth_rate"),
            ),
        )


def save_valuation_model(conn: sqlite3.Connection, ticker: str, date: str, result: dict) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO valuation_models
           (ticker, valuation_date, dcf, ddm, residual_income, earnings_power,
            ev_ebitda, pe, pb, weighted_fair_value, bull_case, base_case, bear_case,
            valuation_group, range_low, range_high, ke, wacc, terminal_growth,
            beta, input_hash)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ticker,
            date,
            result.get("dcf"),
            result.get("ddm"),
            result.get("residual_income"),
            result.get("earnings_power"),
            result.get("ev_ebitda"),
            result.get("pe"),
            result.get("pb"),
            result.get("weighted_fair_value"),
            result.get("bull_case"),
            result.get("base_case"),
            result.get("bear_case"),
            result.get("valuation_group"),
            result.get("range_low"),
            result.get("range_high"),
            result.get("ke"),
            result.get("wacc"),
            result.get("terminal_growth"),
            result.get("beta"),
            result.get("input_hash"),
        ),
    )


def save_analyst_consensus(
    conn: sqlite3.Connection, ticker: str, source: str, target: float, rec: str, date: str
) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO analyst_consensus
           (ticker, source, target_price, recommendation, date)
           VALUES (?,?,?,?,?)""",
        (ticker, source, target, rec, date),
    )


def delete_valuation_outputs(conn: sqlite3.Connection, ticker: str) -> None:
    """Remove publishable outputs when current data fails quality gates.

    valuation_gates is included: a verdict is a result too. PHAR published
    nothing after the fail-closed change, yet the gate row from the run that
    used a stale 40.00 price stayed behind saying "passed, fair value 51.0937"
    — a table that looks like results, holding a verdict on inputs we know were
    wrong. Inputs are kept: they are the evidence of what was collected.
    """
    for table in ("valuation_models", "valuation_history", "valuation_gates"):
        conn.execute(f"DELETE FROM {table} WHERE ticker=?", (ticker,))


def save_valuation_history(
    conn: sqlite3.Connection,
    ticker: str,
    date: str,
    current_price: float,
    fair_value: float,
    price_source: str = "",
    price_date: str = "",
) -> None:
    discount = round((fair_value - current_price) / current_price * 100, 2) if current_price else None
    conn.execute(
        """INSERT OR REPLACE INTO valuation_history
           (ticker, date, current_price, fair_value, discount_percentage,
            price_source, price_date)
           VALUES (?,?,?,?,?,?,?)""",
        (ticker, date, current_price, fair_value, discount, price_source, price_date),
    )


def save_currency_conversion(
    conn: sqlite3.Connection,
    ticker: str,
    date: str,
    financial_currency: str,
    trading_currency: str,
    fx_rate: float | None,
    fx_source: str,
    fx_as_of: str,
) -> None:
    """Record the reporting-currency → trading-currency conversion applied."""
    conn.execute(
        """INSERT OR REPLACE INTO currency_conversions
           (ticker, valuation_date, financial_currency, trading_currency,
            fx_rate, fx_source, fx_as_of)
           VALUES (?,?,?,?,?,?,?)""",
        (ticker, date, financial_currency, trading_currency, fx_rate, fx_source, fx_as_of),
    )


def save_share_reconciliation(
    conn: sqlite3.Connection,
    ticker: str,
    date: str,
    record: dict,
) -> None:
    """Record which share count was chosen and how far the two sources diverged."""
    conn.execute(
        """INSERT OR REPLACE INTO share_reconciliations
           (ticker, valuation_date, statement_shares, market_shares,
            canonical_shares, ratio, action)
           VALUES (?,?,?,?,?,?,?)""",
        (
            ticker,
            date,
            record.get("statement_shares"),
            record.get("market_shares"),
            record.get("canonical_shares"),
            record.get("ratio"),
            record.get("action"),
        ),
    )


def save_gate_result(
    conn: sqlite3.Connection,
    ticker: str,
    date: str,
    fair_value: float | None,
    price: float | None,
    passed: bool,
    violations: list[str],
    metrics: dict,
) -> None:
    """Record the sanity-gate verdict for one ticker and date."""
    conn.execute(
        """INSERT OR REPLACE INTO valuation_gates
           (ticker, valuation_date, fair_value, price, passed, violations, metrics)
           VALUES (?,?,?,?,?,?,?)""",
        (
            ticker,
            date,
            fair_value,
            price,
            1 if passed else 0,
            json.dumps(violations),
            json.dumps(metrics),
        ),
    )


def save_data_source(
    conn:              sqlite3.Connection,
    ticker:            str,
    statement:         str,
    period:            str,
    field_name:        str,
    source_name:       str,
    source_priority:   int,
    collection_time:   str,
    validation_status: str,
    data_version:      str,
) -> None:
    """Record provenance of a single collected data field."""
    conn.execute(
        """INSERT OR REPLACE INTO data_sources
           (ticker, statement, period, field_name, source_name,
            source_priority, collection_time, validation_status, data_version)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (ticker, statement, period, field_name, source_name,
         source_priority, collection_time, validation_status, data_version),
    )


def save_many_data_sources(conn: sqlite3.Connection, records: list[dict]) -> None:
    """Batch-insert data_sources records. Each dict must have all required keys."""
    conn.executemany(
        """INSERT OR REPLACE INTO data_sources
           (ticker, statement, period, field_name, source_name,
            source_priority, collection_time, validation_status, data_version)
           VALUES (:ticker,:statement,:period,:field_name,:source_name,
                   :source_priority,:collection_time,:validation_status,:data_version)""",
        records,
    )


def save_data_completeness(
    conn:          sqlite3.Connection,
    ticker:        str,
    valuation_date: str,
    result:        dict,
) -> None:
    """Upsert data completeness measurement for a ticker/date."""
    conn.execute(
        """INSERT OR REPLACE INTO data_completeness
           (ticker, valuation_date, required_fields, available_fields,
            missing_fields, completeness_percent)
           VALUES (?,?,?,?,?,?)""",
        (
            ticker,
            valuation_date,
            result.get("required_fields",      "[]"),
            result.get("available_fields",     "[]"),
            result.get("missing_fields",       "[]"),
            result.get("completeness_percent", 0.0),
        ),
    )


def save_model_status(
    conn:             sqlite3.Connection,
    ticker:           str,
    valuation_date:   str,
    model:            str,
    executed:         bool,
    success:          bool,
    reason:           str,
    execution_time_ms: float | None,
) -> None:
    """Record execution status for one valuation model."""
    conn.execute(
        """INSERT OR REPLACE INTO valuation_model_status
           (ticker, valuation_date, model, executed, success, reason, execution_time_ms)
           VALUES (?,?,?,?,?,?,?)""",
        (ticker, valuation_date, model, int(executed), int(success), reason, execution_time_ms),
    )


def save_quality_report(conn: sqlite3.Connection, report: dict) -> None:
    """Insert one data quality report row."""
    conn.execute(
        """INSERT INTO data_quality_report
           (run_date, run_time_s, companies_processed, companies_with_data,
            companies_valued, financial_coverage, dividend_coverage, analyst_coverage,
            dcf_success, ddm_success, ri_success, epv_success, ev_ebitda_success,
            pe_success, pb_success, validation_failures, sources_used, db_size_bytes)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            report.get("run_date"),
            report.get("run_time_s"),
            report.get("companies_processed"),
            report.get("companies_with_data"),
            report.get("companies_valued"),
            report.get("financial_coverage"),
            report.get("dividend_coverage"),
            report.get("analyst_coverage"),
            report.get("dcf_success"),
            report.get("ddm_success"),
            report.get("ri_success"),
            report.get("epv_success"),
            report.get("ev_ebitda_success"),
            report.get("pe_success"),
            report.get("pb_success"),
            report.get("validation_failures"),
            report.get("sources_used", "[]"),
            report.get("db_size_bytes"),
        ),
    )


def save_valuation_assumptions(
    conn:   sqlite3.Connection,
    ticker: str,
    assum:  dict,
) -> None:
    """Upsert valuation assumptions for a ticker (economic inputs layer)."""
    conn.execute(
        """INSERT OR REPLACE INTO valuation_assumptions
           (ticker, risk_free_rate, equity_risk_premium, beta, tax_rate,
            terminal_growth, wacc, updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            ticker,
            assum.get("risk_free_rate",      0.1250),
            assum.get("equity_risk_premium",  0.0700),
            assum.get("beta",                 1.0),
            assum.get("tax_rate",             0.2250),
            assum.get("terminal_growth",      0.0400),
            assum.get("wacc",                 0.1600),
            assum.get("updated_at",           ""),
        ),
    )


def _dict_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    """Rows as dicts whatever the caller's row_factory is.

    The scheduler opens the database with a plain sqlite3.connect(), so
    fetchall() hands back tuples and r["ticker"] raises TypeError; a test
    fixture that sets sqlite3.Row hides that. Reading through the cursor's own
    description keeps this correct either way without touching the caller's
    connection, which later code shares.
    """
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def record_assumptions_from_run(
    conn: sqlite3.Connection,
    valuation_date: str,
    universe: list[str],
) -> int:
    """Record the rates this run actually used, per name, in valuation_assumptions.

    The table used to be written once with the seeded defaults (beta 1.0,
    wacc 0.27) and never touched again, so it read as a measurement of the whole
    book at one flat rate while the engine was using per-name rates from the
    price panel. A record that says 1.0 when the engine used 0.694 is worse than
    no record, because it is what the next reader trusts.

    Nothing may read beta, wacc or ke back out of this table. The only reads are
    the risk-free rate and the equity risk premium, which are macro inputs, and
    `build_cost_of_capital` measures beta from the price panel and never looks at
    `assumptions["beta"]`. tests/test_assumptions_record.py pins that, so a
    future read path fails a test instead of quietly feeding a number back.

    A withheld name is recorded as withheld with its reason and no numbers: a
    name that could not be valued must not leave a plausible figure behind.
    """
    used = {
        r["ticker"]: r
        for r in _dict_rows(
            conn,
            "SELECT ticker, beta, ke, wacc, terminal_growth FROM valuation_models"
            " WHERE valuation_date=?",
            (valuation_date,),
        )
    }
    withheld = {
        r["ticker"]: (r["reason"] or "")
        for r in _dict_rows(
            conn,
            "SELECT ticker, reason FROM valuation_model_status"
            " WHERE model='withheld' AND valuation_date=?",
            (valuation_date,),
        )
    }
    existing = {
        r["ticker"]: r
        for r in _dict_rows(
            conn,
            "SELECT ticker, risk_free_rate, equity_risk_premium, tax_rate"
            " FROM valuation_assumptions",
        )
    }

    # The macro inputs are the one part of this table the engine does read, so a
    # record must never blank them: a NULL risk-free rate would fall through to
    # cost_of_capital's own default and move every Ke on the next run. Carry the
    # existing value, and fall back to the schema default, never to nothing.
    _DEFAULT_RFR, _DEFAULT_ERP, _DEFAULT_TAX = 0.1900, 0.0700, 0.2250

    if not used:
        # The engine dates its rows itself. If that date is not the one the run
        # passes here, every name would fall to not_run and the table would fill
        # with nothing while the run looked clean, so say so loudly.
        newest = conn.execute(
            "SELECT MAX(valuation_date) FROM valuation_models"
        ).fetchone()[0]
        print(
            f"[db] WARNING no valuation_models rows for {valuation_date}: the "
            f"assumptions record would be empty; newest date in the table is {newest}"
        )

    counts = {"valued": 0, "withheld": 0, "not_run": 0}
    recorded = 0
    for ticker in universe:
        row = existing.get(ticker, {})
        rfr = row.get("risk_free_rate")
        erp = row.get("equity_risk_premium")
        tax = row.get("tax_rate")
        rfr = _DEFAULT_RFR if rfr is None else rfr
        erp = _DEFAULT_ERP if erp is None else erp
        tax = _DEFAULT_TAX if tax is None else tax
        if ticker in used:
            m = used[ticker]
            conn.execute(
                """INSERT OR REPLACE INTO valuation_assumptions
                   (ticker, risk_free_rate, equity_risk_premium, beta, tax_rate,
                    terminal_growth, wacc, updated_at, beta_source, status,
                    status_detail, recorded_date)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ticker, rfr, erp, m.get("beta"), tax,
                    m.get("terminal_growth"), m.get("wacc"),
                    valuation_date,
                    "measured: weekly regression vs the equal-weighted EGX panel"
                    if m.get("beta") is not None else None,
                    "valued", None, valuation_date,
                ),
            )
            counts["valued"] += 1
            recorded += 1
        elif ticker in withheld:
            conn.execute(
                """INSERT OR REPLACE INTO valuation_assumptions
                   (ticker, risk_free_rate, equity_risk_premium, beta, tax_rate,
                    terminal_growth, wacc, updated_at, beta_source, status,
                    status_detail, recorded_date)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ticker, rfr, erp, None, tax, None, None,
                    valuation_date, None, "withheld", withheld[ticker], valuation_date,
                ),
            )
            counts["withheld"] += 1
            recorded += 1
        else:
            conn.execute(
                """INSERT OR REPLACE INTO valuation_assumptions
                   (ticker, risk_free_rate, equity_risk_premium, beta, tax_rate,
                    terminal_growth, wacc, updated_at, beta_source, status,
                    status_detail, recorded_date)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ticker, rfr, erp, None, tax, None, None,
                    valuation_date, None, "not_run", "no model row and no withheld row",
                    valuation_date,
                ),
            )
            counts["not_run"] += 1
            recorded += 1
    print(
        f"[db] assumptions recorded for {recorded}/{len(universe)} names at "
        f"{valuation_date}: {counts['valued']} valued, {counts['withheld']} "
        f"withheld, {counts['not_run']} not_run"
    )
    return recorded


def get_data_sources(conn: sqlite3.Connection, ticker: str) -> list[dict]:
    """Return all data_sources records for a ticker (provenance audit)."""
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM data_sources WHERE ticker=? ORDER BY period DESC, statement, field_name",
        (ticker,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_financials(conn: sqlite3.Connection, ticker: str) -> list[dict]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM financials WHERE ticker=? ORDER BY year ASC", (ticker,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_assumptions(conn: sqlite3.Connection, ticker: str) -> dict:
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM valuation_assumptions WHERE ticker=?", (ticker,)
    ).fetchone()
    if row:
        return dict(row)
    return {
        "risk_free_rate":      0.1900,
        "equity_risk_premium": 0.0700,
        "beta":                1.0,
        "tax_rate":            0.2250,
        "terminal_growth":     0.0400,
        "wacc":                0.2600,  # Ke = rfr + beta*erp at default beta=1.0
    }
