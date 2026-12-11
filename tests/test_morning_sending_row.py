"""
A row reading "sending" must block a second send, and must not read as delivered.

main.py writes morning_delivery as "sending" in the COMMIT phase, before the
Telegram call, and as "sent" after it. The guard used to accept only "sent", so
a run that overlapped another, or that started after one died mid-send, would
send a second brief for the same day.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import notifications.morning_guard as mg  # noqa: E402


@pytest.fixture()
def guard(tmp_path, monkeypatch):
    monkeypatch.setattr(mg, "_DB_PATH", tmp_path / "notification_delivery.db")
    return mg


def _row(guard, date, status):
    con = guard._conn()
    con.execute(
        "INSERT OR REPLACE INTO morning_delivery (id, date, generated_at, status)"
        " VALUES (?,?,?,?)",
        (f"id-{status}", date, "2026-12-11T07:00:00+02:00", status),
    )
    con.commit()
    con.close()


class TestSendingBlocksASecondSend:

    def test_sending_counts_as_already_sent(self, guard):
        _row(guard, "2026-12-11", "sending")
        assert guard.is_morning_sent("2026-12-11") is True

    def test_sent_counts(self, guard):
        _row(guard, "2026-12-11", "sent")
        assert guard.is_morning_sent("2026-12-11") is True

    def test_pending_leaves_the_day_open(self, guard):
        _row(guard, "2026-12-11", "pending")
        assert guard.is_morning_sent("2026-12-11") is False

    def test_no_row_leaves_the_day_open(self, guard):
        assert guard.is_morning_sent("2026-12-11") is False


class TestTheWatchdogCanTellThemApart:

    def test_status_is_reported_verbatim(self, guard):
        _row(guard, "2026-12-11", "sending")
        assert guard.morning_status("2026-12-11") == "sending"

    def test_a_stuck_sending_row_is_not_delivery(self, guard):
        _row(guard, "2026-12-11", "sending")
        # Blocks a re-send...
        assert guard.is_morning_sent("2026-12-11") is True
        # ...but is not a delivered day, so the watchdog can flag it red.
        assert guard.morning_status("2026-12-11") != "sent"

    def test_missing_row_returns_none(self, guard):
        assert guard.morning_status("2026-12-11") is None


class TestUnreadableIsNotNoRow:
    """morning_status must not report a broken database as an absent row."""

    def test_a_database_error_raises_rather_than_returning_none(self, guard, monkeypatch):
        def _boom(*_a, **_k):
            raise RuntimeError("database is locked")

        monkeypatch.setattr(guard, "_conn", _boom)
        with pytest.raises(guard.MorningStatusUnreadable):
            guard.morning_status("2026-12-11")

    def test_a_missing_row_still_returns_none(self, guard):
        assert guard.morning_status("2026-12-11") is None
