"""
valuation.quoted_prices — an authoritative price for names we value but do not trade.

The price authority (universe_snapshot.db) covers the 27 constitutional names,
because the scanner quotes them. Names we value without trading them — PHAR, and
every peer-only name behind a sector median — had no row there, so the resolver
fell through to the provider field, which for EGX symbols is months old. That is
how PHAR came to be valued at 40.00 against a 99.32 close.

This module gives those names a price with a source and a date, from the same
live quote path the portfolio display already uses (TradingView's EGX scanner,
yfinance only as a last resort), and stores it in its own database. Separate
database on purpose: valuation.db has exactly one writer, and this keeps the
same rule, because only the valuation workflow refreshes and persists this file.

The fail-closed rule in valuation.price_source still applies: no row here and no
authority row means no price, and no price means no valuation.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from valuation.peer_universe import peer_tickers

DB_PATH = Path(__file__).resolve().parent.parent / "quoted_prices.db"

# Names the valuation publishes or uses as peers, minus the constitutional
# universe (which the price authority already covers).
CONSTITUTIONAL_EXTRA = ("PHAR.CA",)


def quoted_tickers() -> tuple[str, ...]:
    """Every name we value or measure against that the scanner does not trade."""
    names = set(CONSTITUTIONAL_EXTRA) | set(peer_tickers())
    return tuple(sorted(names))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute(
        """CREATE TABLE IF NOT EXISTS quoted_prices (
               ticker     TEXT PRIMARY KEY,
               price      REAL NOT NULL,
               source     TEXT NOT NULL,
               quote_date TEXT NOT NULL,
               fetched_at TEXT NOT NULL
           )"""
    )
    return conn


def _tradingview_quotes(tickers: list[str]) -> dict[str, float]:
    """One batch call to the EGX scanner. Same source the portfolio display uses."""
    try:
        from portfolio_extra_prices import _tv_batch_quote

        return _tv_batch_quote(tickers)
    except Exception as exc:  # network, import, or schema change
        print(f"[QuotedPrices] TradingView quote failed: {exc}")
        return {}


def _yfinance_quote(ticker: str) -> float | None:
    try:
        import yfinance as yf

        hist = yf.Ticker(ticker).history(period="5d")
        if hist.empty:
            return None
        return float(hist["Close"].iloc[-1])
    except Exception as exc:
        print(f"[QuotedPrices] yfinance quote failed for {ticker}: {exc}")
        return None


def refresh_quoted_prices(tickers: tuple[str, ...] | None = None) -> dict[str, float]:
    """Fetch and store a dated quote for each name. Returns {ticker: price}.

    A name that returns no quote keeps whatever row it already had: a stale row
    with its date on it is still auditable, and the resolver reports that date,
    so nothing silently looks fresh.
    """
    names = list(tickers or quoted_tickers())
    today = date.today().isoformat()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    quotes = _tradingview_quotes(names)
    stored: dict[str, float] = {}
    conn = _connect()
    try:
        for ticker in names:
            price = quotes.get(ticker)
            source = "tradingview:EGX scanner"
            if not price:
                price = _yfinance_quote(ticker)
                source = "yfinance:5d close"
            if not price or price <= 0:
                print(f"[QuotedPrices] {ticker}: no quote — keeping the previous row")
                continue
            conn.execute(
                """INSERT INTO quoted_prices (ticker, price, source, quote_date, fetched_at)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(ticker) DO UPDATE SET
                       price=excluded.price, source=excluded.source,
                       quote_date=excluded.quote_date, fetched_at=excluded.fetched_at""",
                (ticker, float(price), source, today, now),
            )
            stored[ticker] = float(price)
            print(f"[QuotedPrices] {ticker}: {price:.2f} ({source}, {today})")
        conn.commit()
    finally:
        conn.close()
    return stored


def get_quoted_price(ticker: str) -> tuple[float | None, str, str]:
    """Return (price, source, quote_date) for a name, or (None, "", "")."""
    if not DB_PATH.exists():
        return None, "", ""
    conn = sqlite3.connect(str(DB_PATH))
    try:
        row = conn.execute(
            "SELECT price, source, quote_date FROM quoted_prices WHERE ticker=?", (ticker,)
        ).fetchone()
    except sqlite3.Error:
        return None, "", ""
    finally:
        conn.close()
    if not row or not row[0] or row[0] <= 0:
        return None, "", ""
    return float(row[0]), str(row[1]), str(row[2])
