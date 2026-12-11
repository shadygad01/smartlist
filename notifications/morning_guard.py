"""
Morning delivery guard — one morning report per calendar day.
Idempotency key: YYYY-MM-DD (one per trading day, morning slot).
Table: morning_delivery in notification_delivery.db.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from time_authority import now_cairo as _now_cairo_ta

_DB_PATH = Path(__file__).parent.parent / "notification_delivery.db"


def _now() -> str:
    return _now_cairo_ta().isoformat()


def _conn() -> sqlite3.Connection:
    con = sqlite3.connect(str(_DB_PATH), timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""
        CREATE TABLE IF NOT EXISTS morning_delivery (
            id            TEXT PRIMARY KEY,
            date          TEXT NOT NULL UNIQUE,
            generated_at  TEXT NOT NULL,
            sent_at       TEXT,
            status        TEXT NOT NULL DEFAULT 'pending',
            build_hash    TEXT,
            snapshot_hash TEXT
        )
    """)
    con.commit()
    return con


# A row that reads "sending" means a run has already committed to sending, and
# may be mid-send or may have died between the commit and the send. Either way a
# second send is unsafe: a duplicate brief is worse than a missing one, and the
# watchdog flags a stuck "sending" red instead of re-sending. Only "pending",
# which is written before the run does any work, leaves the day open.
SENT_STATES = ("sent", "sending")


class MorningStatusUnreadable(RuntimeError):
    """The delivery table could not be read, which is not the same as "no row"."""


def morning_status(date_str: str) -> str | None:
    """The raw morning_delivery status for a date, or None when there is no row.

    The watchdog needs the distinction the guard deliberately erases: "sending"
    blocks a re-send but is not delivery, so it must be reported red.

    None means the query ran and found nothing. A connection, lock or query
    failure raises MorningStatusUnreadable instead: reporting it as "no row"
    tells a caller nothing was sent when the truth is unknown, and a watchdog
    acting on that dispatches a duplicate brief. Fail closed, not open.
    """
    con = None
    try:
        con = _conn()
        row = con.execute(
            "SELECT status FROM morning_delivery WHERE date=?", (date_str,)
        ).fetchone()
        return row[0] if row else None
    except Exception as exc:
        raise MorningStatusUnreadable(str(exc)) from exc
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def is_morning_sent(date_str: str) -> bool:
    """True if this date's morning report was sent, or is being sent right now.

    "sending" counts: the row is written before the send so an overlapping or
    retried run cannot send a second copy. Use morning_status() when you need to
    tell a delivered day from one that stopped mid-send.
    """
    return morning_status(date_str) in SENT_STATES


def record_morning_start(date_str: str) -> str:
    """
    Insert a pending record for today. Returns UUID.
    If a record already exists (duplicate run), returns the existing UUID.
    """
    mid = str(uuid.uuid4())
    try:
        con = _conn()
        con.execute(
            "INSERT OR IGNORE INTO morning_delivery (id, date, generated_at) VALUES (?,?,?)",
            (mid, date_str, _now()),
        )
        con.commit()
        row = con.execute("SELECT id FROM morning_delivery WHERE date=?", (date_str,)).fetchone()
        con.close()
        return row[0] if row else mid
    except Exception:
        return mid


def record_morning_done(mid: str, status: str, build_hash: str = "", snapshot_hash: str = "") -> None:
    """Update record with final status, sent_at timestamp, and content hashes."""
    try:
        con = _conn()
        con.execute(
            "UPDATE morning_delivery SET status=?, sent_at=?, build_hash=?, snapshot_hash=? WHERE id=?",
            (status, _now(), build_hash, snapshot_hash, mid),
        )
        con.commit()
        con.close()
    except Exception:
        pass


def html_hash(html: str) -> str:
    return hashlib.md5(html.encode()).hexdigest()[:16]


def snap_hash(snap) -> str:
    import dataclasses
    try:
        return hashlib.md5(
            json.dumps(dataclasses.asdict(snap), default=str, sort_keys=True).encode()
        ).hexdigest()[:16]
    except Exception:
        return ""
