"""The watchdog has to be runnable from anywhere, or it watches nothing.

On 2026-12-13 its 05:20Z cron did not fire, so the thing built to notice a
missing morning report was itself missing. The decision logic was already a
function; the attempt resolution, the Cairo window guard and the dispatch call
were a heredoc in the workflow, which made them unreachable from the pinger.
These tests pin the extracted runner: same guard, same escalation, no copy.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import notifications.morning_watchdog as wd  # noqa: E402

CAIRO = ZoneInfo("Africa/Cairo")


def _at(h, m=0):
    return datetime(2026, 12, 13, h, m, tzinfo=CAIRO)


class TestTheWindowGuard:
    def test_outside_the_morning_window_a_scheduled_fire_does_nothing(self):
        attempt, skip = wd.resolve_attempt(None, _at(6, 30))
        assert attempt == 0 and "outside the Cairo morning window" in skip

    def test_before_nine_is_the_first_attempt(self):
        assert wd.resolve_attempt(None, _at(7, 20)) == (1, "")

    def test_after_nine_is_the_second_attempt(self):
        assert wd.resolve_attempt(None, _at(9, 30)) == (2, "")

    def test_a_manual_fire_uses_the_number_it_was_given(self):
        assert wd.resolve_attempt("2", _at(6, 30)) == (2, "")


class TestTheRunner:
    def test_nothing_to_do_when_the_report_was_sent(self, tmp_path, monkeypatch):
        import notifications.morning_guard as guard

        db = tmp_path / "notification_delivery.db"
        db.write_text("")
        monkeypatch.setattr(guard, "morning_status", lambda d: "sent")
        calls = []
        rc = wd.run_watchdog("1", now=_at(7, 20), db_path=str(db), repo="o/r", token="t",
                             dispatch=lambda *a: calls.append(a), out=lambda *a: None)
        assert rc == 0 and calls == []

    def test_a_missing_report_is_dispatched_once(self, tmp_path, monkeypatch):
        import notifications.morning_guard as guard

        db = tmp_path / "notification_delivery.db"
        db.write_text("")
        monkeypatch.setattr(guard, "morning_status", lambda d: "absent")
        calls = []
        rc = wd.run_watchdog("1", now=_at(7, 20), db_path=str(db), repo="o/r", token="t",
                             dispatch=lambda *a: calls.append(a[:3]), out=lambda *a: None)
        assert rc == 0
        assert calls == [("o/r", "t", "2026-12-13")]

    def test_an_unreadable_table_goes_red_and_never_dispatches(self, tmp_path):
        calls = []
        rc = wd.run_watchdog("1", now=_at(7, 20), db_path=str(tmp_path / "absent.db"),
                             repo="o/r", token="t",
                             dispatch=lambda *a: calls.append(a), out=lambda *a: None)
        assert rc == 1 and calls == []
