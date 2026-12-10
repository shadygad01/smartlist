"""The price panel must survive Cairo's DST rules and refuse bad series."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from valuation.price_panel import (
    PanelFetchError,
    dst_boundaries,
    fetch_chunks,
    fetch_symbol,
    load_panel,
    refresh_panel,
    screen_stale_tails,
    write_panel,
)

SYMBOLS = ["COMI.CA", "EAST.CA"]


def _fake_series(start: date, end: date, base: float = 100.0) -> dict:
    out, day, n = {}, start, 0
    while day <= end:
        if day.weekday() < 5:
            price = base + (n % 7) * 0.1
            out[day] = {"Open": price, "High": price * 1.01, "Low": price * 0.99,
                        "Close": price, "Volume": 1000 + n}
            n += 1
        day += timedelta(days=1)
    return out


def _fetcher_ok(ticker, start, end):
    return _fake_series(start, end, base=100.0 if ticker.endswith("COMI.CA") else 50.0)


# --- DST chunking ---------------------------------------------------------

def test_boundaries_are_computed_not_hardcoded():
    # Cairo switches on the last Thursday/Friday of April and October. Computed
    # for the range, a 2024-2026 window has boundaries the 2023 list did not.
    got = dst_boundaries(date(2024, 12, 10), date(2026, 12, 10))
    assert got == sorted(got)
    assert len(got) == 4
    assert date(2025, 4, 26) in got
    assert date(2026, 10, 30) in got


def test_chunks_never_cross_a_boundary():
    start, end = date(2024, 12, 10), date(2026, 12, 10)
    chunks = fetch_chunks(start, end)
    assert chunks[0][0] == start and chunks[-1][1] == end
    for i, (s, e) in enumerate(chunks):
        assert s <= e
        if i:
            assert s == chunks[i - 1][1] + timedelta(days=1)
        for boundary in dst_boundaries(start, end):
            assert not (s < boundary <= e)


def test_empty_frame_raises_with_the_date_it_died_on():
    died = date(2025, 9, 15)

    def fetcher(ticker, start, end):
        if start <= died <= end:
            raise PanelFetchError(f"{ticker}: no rows for {start}..{end} — the fetch died inside this chunk")
        return _fake_series(start, end)

    with pytest.raises(PanelFetchError) as excinfo:
        refresh_panel(["COMI.CA"], years=2, fetcher=fetcher, path="/tmp/never.csv")
    # The message names the chunk window the fetch died in, not just "failed".
    message = str(excinfo.value)
    assert "the fetch died inside this chunk" in message
    assert "2025-04-26..2025-10-30" in message


def test_dst_day_alone_is_a_stated_gap_not_a_failure():
    boundary = date(2025, 10, 31)

    def fetcher(ticker, start, end):
        if start == end == boundary:
            raise PanelFetchError(f"{ticker}: no rows for {start}..{end}")
        return _fake_series(start, end)

    series = fetch_symbol("COMI.CA", date(2024, 12, 10), date(2026, 12, 10), fetcher=fetcher)
    assert str(boundary) not in series
    assert len(series) > 400


# --- no partial writes ----------------------------------------------------

def test_a_failed_ticker_writes_nothing(tmp_path):
    target = tmp_path / "panel.csv"

    def fetcher(ticker, start, end):
        if ticker == "EAST.CA":
            raise PanelFetchError(f"{ticker}: empty frame for {start}..{end}")
        return _fake_series(start, end)

    with pytest.raises(PanelFetchError):
        refresh_panel(SYMBOLS, years=2, fetcher=fetcher, path=target)
    assert not target.exists()


# --- stale-tail screening -------------------------------------------------

def test_stale_tail_is_excluded_with_a_reason():
    start, end = date(2024, 12, 10), date(2026, 12, 10)
    comi = _fake_series(start, end, base=100.0)
    oras = _fake_series(start, end, base=70.0)
    panel = {"COMI.CA": comi, "ORAS.CA": oras}
    comi_last = comi[max(comi)]["Close"]
    kept, dropped = screen_stale_tails(panel, reference={"COMI.CA": comi_last, "ORAS.CA": 735.0})
    assert "COMI.CA" in kept
    assert "ORAS.CA" in dropped
    assert "735" in dropped["ORAS.CA"]


def test_no_reference_price_keeps_the_series():
    start, end = date(2024, 12, 10), date(2026, 12, 10)
    kept, dropped = screen_stale_tails({"COMI.CA": _fake_series(start, end)}, reference={})
    assert "COMI.CA" in kept and not dropped


# --- round trip through the reader the engine uses ------------------------

def test_panel_round_trips_through_load_panel(tmp_path):
    target = tmp_path / "panel.csv"
    start, end = date(2024, 12, 10), date(2026, 12, 10)
    closes = {}
    for t in SYMBOLS:
        series = _fetcher_ok(t, start, end)
        closes[t] = series[max(series)]["Close"]
    summary = refresh_panel(SYMBOLS, years=2, fetcher=_fetcher_ok, path=target,
                            reference=closes)
    assert summary["symbols"] == 2
    panel = load_panel(target)
    assert set(SYMBOLS).issubset(set(panel))
    for symbol in SYMBOLS:
        assert len(panel[symbol]) == summary["rows"]
        assert panel[symbol][-1][0] == summary["last_date"].isoformat()
