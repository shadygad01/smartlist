"""
valuation.peer_multiples — sector medians measured on the 27 names we hold.

The multiples models used to carry hand-typed reference multiples ("analyst
consensus estimates for EGX sectors") that no one could reproduce and that did
not move when the market did.  They are replaced here by medians computed from
the same universe the scanner trades, on the same sector taxonomy as
model_selection, using the price each name is actually quoted at.

A group with fewer than MIN_PEERS usable members does not get its own median:
it falls back to the whole-universe median and the fallback is recorded, because
a "sector median" of one company is that company.
"""
from __future__ import annotations

import sqlite3
from statistics import median

from valuation.model_selection import valuation_group

MIN_PEERS = 3

# Bands outside which a ratio is a data problem rather than a comparable.
PE_MAX = 40.0
PB_MAX = 10.0
EV_EBITDA_MAX = 25.0


def _latest_rows(conn: sqlite3.Connection) -> dict[str, dict]:
    """Latest financial row per ticker, as stored (already unit- and FX-corrected)."""
    cols = ("ticker", "year", "eps", "equity", "shares", "ebitda", "debt", "cash")
    out: dict[str, dict] = {}
    cur = conn.execute(
        """SELECT ticker, year, eps, equity, shares, ebitda, debt, cash
           FROM financials
           ORDER BY ticker, year"""
    )
    for row in cur.fetchall():
        record = dict(zip(cols, row))
        out[record["ticker"]] = record
    return out


def _ratios(row: dict, price: float) -> dict:
    """P/E, P/B and EV/EBITDA for one name, with unusable ratios left out."""
    out: dict[str, float] = {}
    eps = row.get("eps")
    equity = row.get("equity")
    shares = row.get("shares")
    ebitda = row.get("ebitda")

    if eps and eps > 0:
        pe = price / eps
        if 0 < pe <= PE_MAX:
            out["pe"] = pe

    if equity and shares and shares > 0:
        bvps = equity / shares
        if bvps > 0:
            pb = price / bvps
            if 0 < pb <= PB_MAX:
                out["pb"] = pb

    if ebitda and ebitda > 0 and shares and shares > 0:
        ev = price * shares + (row.get("debt") or 0.0) - (row.get("cash") or 0.0)
        if ev > 0:
            ev_ebitda = ev / ebitda
            if 0 < ev_ebitda <= EV_EBITDA_MAX:
                out["ev_ebitda"] = ev_ebitda

    return out


def _median(values: list[float]) -> float | None:
    return round(median(values), 4) if values else None


def compute_peer_multiples(
    conn: sqlite3.Connection,
    prices: dict[str, float],
    as_of: str,
) -> dict:
    """Sector and market medians for P/E, P/B and EV/EBITDA.

    prices: {ticker: price}, ticker with or without the .CA suffix.
    """
    normalised_prices = {
        (t if "." in t else f"{t}.CA"): p for t, p in prices.items() if p and p > 0
    }

    sectors = {
        row[0]: row[1]
        for row in conn.execute("SELECT ticker, sector FROM companies").fetchall()
    }
    latest = _latest_rows(conn)

    per_name: dict[str, dict] = {}
    by_group: dict[str, dict[str, list[float]]] = {}
    all_values: dict[str, list[float]] = {"pe": [], "pb": [], "ev_ebitda": []}

    for ticker, price in normalised_prices.items():
        row = latest.get(ticker)
        if not row:
            continue
        ratios = _ratios(row, price)
        if not ratios:
            continue
        group = valuation_group(sectors.get(ticker))
        per_name[ticker] = {"group": group, **{k: round(v, 4) for k, v in ratios.items()}}
        bucket = by_group.setdefault(group, {"pe": [], "pb": [], "ev_ebitda": []})
        for key, value in ratios.items():
            bucket[key].append(value)
            all_values[key].append(value)

    market = {
        key: _median(values) for key, values in all_values.items()
    }
    market["n"] = max(len(v) for v in all_values.values()) if all_values else 0

    groups: dict[str, dict] = {}
    for group, bucket in by_group.items():
        counts = {k: len(v) for k, v in bucket.items()}
        members = [t for t, r in per_name.items() if r["group"] == group]
        if max(counts.values()) >= MIN_PEERS:
            basis = "group"
            values = {k: _median(v) for k, v in bucket.items()}
            for key, value in list(values.items()):
                if value is None:            # thin metric: fall back per ratio
                    values[key] = market.get(key)
        else:
            basis = "market (fewer than 3 peers in the group)"
            values = {k: market.get(k) for k in ("pe", "pb", "ev_ebitda")}
        groups[group] = {**values, "n": max(counts.values()), "basis": basis,
                         "members": sorted(members)}

    return {
        "as_of": as_of,
        "market": market,
        "groups": groups,
        "names": per_name,
    }


def multiples_for(peer: dict | None, group: str) -> dict:
    """The multiple set a given company is valued against."""
    if not peer:
        return {}
    entry = (peer.get("groups") or {}).get(group)
    if not entry:
        entry = dict(peer.get("market") or {})
        entry["basis"] = "market (group has no peers)"
    return entry
