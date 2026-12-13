"""
valuation.price_panel — rebuild the price history the betas are estimated on.

The panel in the repository ended on 2026-06-04 and every run reported success
anyway, so all 27 betas were estimated on six-month-old data and ten names had
no beta at all.

Why it stopped: yfinance raises `NonExistentTimeError` on every Cairo DST
change (2023-04-28, 2025-04-25, 2026-04-24) because those midnights do not
exist in Africa/Cairo. A request spanning one of those dates returns nothing,
the caller kept the old file, and nothing said so. So the fetch here is split
into chunks that never cross an offset change, the boundaries are computed for
the range being fetched rather than hardcoded, and a chunk that comes back
empty raises with the dates it died on. A silent fallback to the old file is
the failure this module exists to prevent.

The window is two years, which is what the beta estimator asks for
(HISTORY_WINDOW_DAYS in cost_of_capital).
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_BASE = Path(__file__).resolve().parent.parent

CAIRO = ZoneInfo("Africa/Cairo")
PANEL_PATH = Path(__file__).resolve().parent.parent / "egypt_stocks_5yr_data_updated.csv"
# What the panel step found, read by the snapshot, the brief and the workflow
# gate. It is an artifact on purpose: the run stays green enough to value and
# a later step fails it, so a missing session costs a red run, not the numbers.
STATUS_PATH = Path(__file__).resolve().parent.parent / "valuation_panel_status.json"

PANEL_YEARS = 2
OHLCV = ("Close", "High", "Low", "Open", "Volume")

# A series whose last close is this far from the authoritative price is not a
# price series for that company. ORAS comes back at 71.05 against a 735 close:
# a stale or unadjusted series, flat for months. Regressing it would produce a
# beta near zero and quietly weaken the DCF for that name.
MAX_TAIL_GAP = 0.20


class PanelFetchError(RuntimeError):
    """A chunk returned nothing. Never swallowed: the caller must see the date."""


def dst_boundaries(start: date, end: date) -> list[date]:
    """Days between start and end on which Cairo's UTC offset changes.

    Computed, not hardcoded: the next boundary moves, and a fetch that assumes
    April will fail again the year the rule changes.
    """
    boundaries: list[date] = []
    day = start
    previous = datetime(day.year, day.month, day.day, tzinfo=CAIRO).utcoffset()
    while day <= end:
        current = datetime(day.year, day.month, day.day, tzinfo=CAIRO).utcoffset()
        if current != previous:
            boundaries.append(day)
        previous = current
        day += timedelta(days=1)
    return boundaries


def fetch_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """Ranges to fetch, none of which crosses an offset change."""
    chunks: list[tuple[date, date]] = []
    cursor = start
    for boundary in dst_boundaries(start, end):
        last = boundary - timedelta(days=1)
        if cursor <= last:
            chunks.append((cursor, last))
        # The boundary day opens the next chunk rather than vanishing between
        # them: a chunk may not cross the switch, but it may start on it, and a
        # hole in the tiling would be silent missing data.
        cursor = boundary
    if cursor <= end:
        chunks.append((cursor, end))
    return chunks


def _yfinance_rows(ticker: str, start: date, end: date) -> dict[str, dict[str, float]]:
    """One chunk of daily OHLCV, keyed by ISO date."""
    try:
        import yfinance as yf
    except Exception as exc:  # pragma: no cover - import guard
        raise PanelFetchError(f"{ticker}: yfinance unavailable ({exc})") from exc

    try:
        frame = yf.Ticker(ticker).history(
            start=start.isoformat(), end=(end + timedelta(days=1)).isoformat()
        )
    except Exception as exc:
        raise PanelFetchError(
            f"{ticker}: fetch {start}..{end} raised {type(exc).__name__}: {exc}"
        ) from exc

    if frame is None or frame.empty:
        raise PanelFetchError(
            f"{ticker}: no rows for {start}..{end} — the fetch died inside this chunk"
        )

    rows: dict[str, dict[str, float]] = {}
    for stamp, row in frame.iterrows():
        day = str(stamp)[:10]
        values = {}
        for column in OHLCV:
            if column in frame.columns:
                value = row[column]
                if value == value:  # NaN guard
                    values[column] = float(value)
        if values.get("Close", 0) > 0:
            rows[day] = values
    if not rows:
        raise PanelFetchError(f"{ticker}: rows for {start}..{end} had no usable close")
    return rows


def fetch_symbol(ticker: str, start: date, end: date, fetcher=None) -> dict[str, dict[str, float]]:
    """Every chunk stitched into one series. An empty chunk raises."""
    fetcher = fetcher or _yfinance_rows
    series: dict[str, dict[str, float]] = {}
    boundaries = set(dst_boundaries(start, end))
    for chunk_start, chunk_end in fetch_chunks(start, end):
        try:
            series.update(fetcher(ticker, chunk_start, chunk_end))
        except PanelFetchError:
            # The provider carries no bar for Cairo's DST switch day itself
            # (2025-10-31 returns nothing). That one day is a known gap, said
            # out loud; any other empty chunk is a failure.
            if chunk_start == chunk_end and chunk_start in boundaries:
                print(f"[PricePanel] {ticker}: no provider bar for DST day {chunk_start}")
                continue
            raise
    if not series:
        raise PanelFetchError(f"{ticker}: no rows at all for {start}..{end}")
    return series


def build_panel(tickers, years: int = PANEL_YEARS, fetcher=None) -> dict[str, dict[str, dict[str, float]]]:
    """{ticker: {date: {Close, High, Low, Open, Volume}}} for the whole window."""
    end = date.today()
    start = end - timedelta(days=365 * years)
    panel: dict[str, dict[str, dict[str, float]]] = {}
    failures: list[str] = []
    for ticker in tickers:
        try:
            panel[ticker] = fetch_symbol(ticker, start, end, fetcher=fetcher)
            print(f"[PricePanel] {ticker}: {len(panel[ticker])} rows")
        except PanelFetchError as exc:
            failures.append(str(exc))
            print(f"[PricePanel] FAILED {exc}")
    if failures:
        raise PanelFetchError(
            "panel incomplete, keeping nothing rather than writing a partial file: "
            + "; ".join(failures)
        )
    return panel


def write_panel(panel: dict[str, dict[str, dict[str, float]]], path: Path = PANEL_PATH) -> Path:
    """Write the wide OHLCV export the valuation reads (two header rows)."""
    tickers = list(panel)
    dates = sorted({day for series in panel.values() for day in series})
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Date"] + [c for _ in tickers for c in OHLCV])
        writer.writerow([""] + [t for t in tickers for _ in OHLCV])
        for day in dates:
            row: list[str] = [day]
            for ticker in tickers:
                values = panel[ticker].get(day, {})
                row.extend("" if c not in values else f"{values[c]:.6f}" for c in OHLCV)
            writer.writerow(row)
    return path


def _authoritative_price(ticker: str):
    try:
        from price_authority import get_current_price

        return get_current_price(ticker)
    except Exception:
        return None


def screen_stale_tails(panel: dict, reference=None) -> tuple[dict, dict]:
    """Drop series whose last close contradicts the authoritative price.

    reference: {ticker: price}; defaults to the price authority. A name with no
    reference price is kept — the screening is a contradiction test, not a
    completeness test.
    """
    reference = reference or {}
    kept: dict = {}
    dropped: dict[str, str] = {}
    checked = 0
    for ticker, series in panel.items():
        days = sorted(series)
        if not days:
            dropped[ticker] = "no rows"
            continue
        last_close = series[days[-1]].get("Close")
        expected = reference.get(ticker) or _authoritative_price(ticker)
        if expected and last_close:
            checked += 1
            gap = last_close / expected - 1.0
            if abs(gap) > MAX_TAIL_GAP:
                reason = (
                    f"last close {last_close:.2f} on {days[-1]} against an authoritative "
                    f"{expected:.2f} ({gap * 100:+.0f}%): stale or unadjusted series"
                )
                dropped[ticker] = reason
                print(f"[PricePanel] EXCLUDED {ticker}: {reason}")
                continue
        kept[ticker] = series
    if not checked:
        print("[PricePanel] WARNING no authoritative prices available; stale-tail screening did not run")
    else:
        print(f"[PricePanel] tail screening: {checked} of {len(panel)} series checked against an authoritative price")
    return kept, dropped


def load_panel(path: Path = PANEL_PATH):
    """Read the wide panel back the way the cost of capital does."""
    from valuation.cost_of_capital import load_price_panel

    return load_price_panel(str(path))


def refresh_panel(tickers, years: int = PANEL_YEARS, path: Path = PANEL_PATH,
                  fetcher=None, reference=None) -> dict:
    """Fetch, screen, then write. Nothing is written unless every ticker fetched."""
    panel = build_panel(tickers, years=years, fetcher=fetcher)
    panel, dropped = screen_stale_tails(panel, reference=reference)
    dates = sorted({day for series in panel.values() for day in series})
    write_panel(panel, path)
    summary = {
        "symbols": len(panel),
        "excluded": dropped,
        "first_date": dates[0] if dates else None,
        "last_date": dates[-1] if dates else None,
        "rows": len(dates),
        "chunks": len(fetch_chunks(date.today() - timedelta(days=365 * years), date.today())),
    }
    print(f"[PricePanel] wrote {path}: {summary}")
    return summary


if __name__ == "__main__":
    from config.scanner_config import STOCKS

    names = [s if "." in s else f"{s}.CA" for s in STOCKS]
    refresh_panel(names)
    sys.exit(0)


def expected_last_session(now: datetime | None = None) -> date:
    """The most recent EGX session whose close has already passed.

    A panel that stops before this date is missing a session it should have.
    Before the 14:30 close on a trading day today's session has not happened
    yet, so the expectation is the previous one; Friday and Saturday never have
    a session. Keeping a short panel silently is the failure this module exists
    to prevent, so the caller compares against this date and fails.
    """
    from time_authority import most_recent_trading_day, prev_trading_day

    n = now or datetime.now(CAIRO)
    today = n.date()
    if today.weekday() in (4, 5):          # EGX trades Sunday to Thursday
        return most_recent_trading_day(today)
    if (n.hour, n.minute) < (14, 30):      # today's session has not closed yet
        return prev_trading_day(today)
    return today


def panel_covers(path: Path, expected: date) -> tuple[bool, str]:
    """Does the panel on disk reach the expected session? A reason either way."""
    from valuation.cost_of_capital import panel_last_date

    last = panel_last_date(str(path))[0] if path.exists() else None
    if not last:
        return False, "no panel on disk"
    return str(last) >= expected.isoformat(), f"panel ends {last}, expected {expected}"


def market_closed_today(path: Path | None = None) -> bool:
    """Does today's snapshot say the exchange is not trading?

    The scanner's calendar is Sunday to Thursday and knows nothing about public
    holidays (time_authority says so outright). The snapshot's market_status is
    the only holiday signal the pipeline carries, so a one-session gap on a day
    it reports closed is a holiday, not a missing session.
    """
    p = Path(path) if path is not None else _BASE / "presentation_snapshot.json"
    try:
        status = str(json.loads(p.read_text()).get("market_status") or "").upper()
    except Exception:
        return False
    if not status:
        return False
    return "CLOSED" in status or "HOLIDAY" in status or status.startswith("PRE")


def missing_sessions(last: date, expected: date, holidays=()) -> list[str]:
    """Every trading session the panel should carry and does not.

    The exchange calendar decides what is missing: Friday and Saturday never
    have a session, so they are not gaps, and one missing trading day is one
    session too many. `holidays` carries dates the pipeline has positive
    evidence are closed (the snapshot's market_status says HOLIDAY); the
    calendar itself knows nothing about public holidays and says so.
    """
    from time_authority import is_trading_day

    skip = {str(h)[:10] for h in holidays or ()}
    out: list[str] = []
    cur = last + timedelta(days=1)
    while cur <= expected:
        iso = cur.isoformat()
        if is_trading_day(cur) and iso not in skip:
            out.append(iso)
        cur += timedelta(days=1)
    return out


def gap_is_tolerable(last_date: str | None, expected: date, closed: bool = False,
                     holidays=()) -> bool:
    """True only when no trading session is missing before the expectation.

    The old rule excused a one-session gap whenever the market was reported
    closed, and "closed" includes the pre-open morning this step runs at, so a
    genuinely missing Thursday passed as a holiday and the run stayed green.
    A Friday or a Saturday is not missing because the calendar has no session
    then; a trading day is missing whatever the clock says.
    """
    if not last_date:
        return False
    try:
        last = date.fromisoformat(str(last_date)[:10])
    except Exception:
        return False
    return not missing_sessions(last, expected, holidays)


def holiday_dates(path: Path | None = None) -> list[str]:
    """Dates the pipeline has positive evidence the exchange was shut.

    time_authority is calendar-only by design, so the only holiday signal in the
    pipeline is the snapshot's market_status. A HOLIDAY there names its own
    market_date; nothing else is treated as a holiday.
    """
    p = Path(path) if path is not None else _BASE / "presentation_snapshot.json"
    try:
        snap = json.loads(p.read_text())
    except Exception:
        return []
    status = str(snap.get("market_status") or "").upper()
    day = str(snap.get("market_date") or snap.get("price_data_as_of") or "")[:10]
    if "HOLIDAY" in status and day:
        return [day]
    return []


def build_status(last_iso, expected: date, source: str = "fresh", reason: str = "",
                 holidays=()) -> dict:
    """The panel step's verdict, in the shape the snapshot, brief and gate read."""
    last = str(last_iso)[:10] if last_iso else None
    missing: list[str] = []
    if last:
        try:
            missing = missing_sessions(date.fromisoformat(last), expected, holidays)
        except Exception:
            missing = [expected.isoformat()]
    else:
        missing = [expected.isoformat()]
    return {
        "panel_last_session": last,
        "expected_session": expected.isoformat(),
        "missing_sessions": missing,
        "behind": bool(missing),
        "source": source,
        "reason": reason or "",
        "checked_at": datetime.now(CAIRO).isoformat(),
    }


def write_status(status: dict, path: Path | None = None) -> Path:
    target = Path(path) if path is not None else STATUS_PATH
    target.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n")
    return target


def load_status(path: Path | None = None) -> dict:
    """The last panel verdict, or {} when the step has not run."""
    target = Path(path) if path is not None else STATUS_PATH
    try:
        return json.loads(target.read_text())
    except Exception:
        return {}


def main(argv=None) -> int:
    """Refresh the panel, then state whether it reaches the last closed session.

    A panel that is behind does not stop the run: the engine values on the
    panel it has, the gap is written into valuation_panel_status.json for the
    snapshot and the brief, and the workflow's gate step fails the run after
    the data is persisted. Dying here would leave him with no numbers at all,
    and staying green while a session is missing is what let a Thursday vanish.
    Exit 1 is kept for the one case where there is nothing to value at all.
    """
    from config.scanner_config import STOCKS

    tickers = [t if "." in t else f"{t}.CA" for t in STOCKS]
    expected = expected_last_session()
    holidays = holiday_dates()
    source, refresh_error, last_iso = "fresh", "", None
    try:
        summary = refresh_panel(tickers)
        last_iso = summary["last_date"]
        if summary["excluded"]:
            for ticker, reason in summary["excluded"].items():
                print(f"[PricePanel] beta falls back to the group median for {ticker}: {reason}")
    except PanelFetchError as exc:
        from valuation.cost_of_capital import panel_last_date

        source, refresh_error = "existing", str(exc)
        last_iso = panel_last_date(str(PANEL_PATH))[0] if PANEL_PATH.exists() else None

    status = build_status(last_iso, expected, source=source, reason=refresh_error,
                          holidays=holidays)
    write_status(status)

    if refresh_error:
        print(
            f"[PricePanel] refresh failed, keeping the existing panel ending "
            f"{status['panel_last_session']}: {refresh_error}"
        )
    if not status["panel_last_session"]:
        print(f"[PricePanel] FATAL no usable panel and the refresh failed: {refresh_error}")
        return 1
    if status["behind"]:
        print(
            f"[PricePanel] BEHIND the panel ends {status['panel_last_session']} and "
            f"{len(status['missing_sessions'])} session(s) are missing "
            f"({', '.join(status['missing_sessions'])}) against the expected "
            f"{status['expected_session']}. Valuing on the panel it has; the run "
            f"fails after persist and the gap is written into the snapshot and the brief."
        )
        return 0
    print(
        f"[PricePanel] CURRENT the panel ends {status['panel_last_session']}, "
        f"the expected session {status['expected_session']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    import traceback

    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException as _exc:      # noqa: BLE001 - the point is to log it
        # Same reason as the scheduler: the workflow pipes stdout, so a
        # traceback on stderr lands mid-log and the tail looks clean.
        print(f"[PricePanel] FATAL {type(_exc).__name__}: {_exc}", flush=True)
        traceback.print_exc(file=sys.stdout)
        sys.stdout.flush()
        raise SystemExit(1)
