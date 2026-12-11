"""
His book: the single source of truth for which names he holds.

The daily brief marks holdings with "من أسهمك" and protects them from the
message-length cap, and the dashboard portfolio panel reads the same list. That
list used to come from portfolio_manager.db, whose only snapshot is dated
2026-06-21: a frozen fifteen-name book that marked names he does not own and
missed names he does. A stale book is worse than no book, so this module reads
portfolio_holdings.json and never falls back to a database snapshot.

When the file is missing or unreadable the loader raises HoldingsUnavailable.
Callers must decide what the reader sees; they must not substitute another book.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_BASE = Path(os.path.dirname(os.path.abspath(__file__)))
HOLDINGS_PATH = _BASE / "portfolio_holdings.json"


class HoldingsUnavailable(RuntimeError):
    """The holdings file is missing, unreadable or carries no tickers."""


def load_holdings(path: Path | None = None) -> list[str]:
    """His tickers, normalised to the EGX `.CA` suffix. Raises on a bad file."""
    p = Path(path) if path is not None else HOLDINGS_PATH
    if not p.exists():
        raise HoldingsUnavailable(f"holdings file not found: {p}")
    try:
        raw = json.loads(p.read_text())
    except Exception as exc:
        raise HoldingsUnavailable(f"holdings file unreadable: {p}: {exc}") from exc

    tickers = raw.get("tickers") if isinstance(raw, dict) else raw
    if not isinstance(tickers, list) or not tickers:
        raise HoldingsUnavailable(f"holdings file carries no tickers: {p}")

    out: list[str] = []
    for t in tickers:
        s = str(t).strip().upper()
        if not s:
            continue
        out.append(s if "." in s else f"{s}.CA")
    if not out:
        raise HoldingsUnavailable(f"holdings file carries no usable tickers: {p}")
    return out


def load_holdings_set(path: Path | None = None) -> set[str]:
    return set(load_holdings(path))
