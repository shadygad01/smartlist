"""
A panel that stops before the last closed session is a silent failure.

The 2026-12-11 run wrote a panel ending 2026-12-09 and reported success: the
age gate is 30 days, so a missing session was invisible. These tests pin the
expectation the refresh now has to meet.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from valuation.price_panel import (  # noqa: E402
    expected_last_session, gap_is_tolerable, market_closed_today,
)

CAIRO = ZoneInfo("Africa/Cairo")


def _at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=CAIRO)


class TestExpectedSession:

    def test_friday_morning_expects_thursday(self):
        # 11 Dec 2026 is a Friday; the last session was Thursday the 10th.
        assert expected_last_session(_at(2026, 12, 11, 7, 30)) == date(2026, 12, 10)

    def test_saturday_expects_thursday(self):
        assert expected_last_session(_at(2026, 12, 12, 9, 0)) == date(2026, 12, 10)

    def test_after_thursdays_close_expects_thursday(self):
        # 16:32 Cairo, two hours after the 14:30 close: Thursday's bar belongs in the panel.
        assert expected_last_session(_at(2026, 12, 10, 16, 32)) == date(2026, 12, 10)

    def test_before_thursdays_close_expects_wednesday(self):
        assert expected_last_session(_at(2026, 12, 10, 9, 0)) == date(2026, 12, 9)

    def test_sunday_morning_expects_thursday(self):
        assert expected_last_session(_at(2026, 12, 13, 7, 0)) == date(2026, 12, 10)


class TestHolidayIsNotAMissingSession:
    """The calendar knows Sunday-Thursday, not Eid or Coptic Christmas.

    Without this, a holiday would make the panel look short and the refresh
    would fail on a day when the exchange never opened: a new way to lose the
    brief, which is the failure this module exists to prevent.
    """

    def test_one_session_gap_is_not_excused_by_a_closed_market(self):
        # The 2026-12-13 failure: a pre-open morning reads as "closed" and the
        # missing Thursday passed as a holiday. A trading day is missing.
        assert not gap_is_tolerable("2026-12-09", date(2026, 12, 10), closed=True)

    def test_a_holiday_named_by_the_snapshot_is_not_a_gap(self):
        assert gap_is_tolerable("2026-12-09", date(2026, 12, 10), closed=True,
                                holidays=["2026-12-10"])

    def test_one_session_gap_on_an_open_market_is_not_tolerated(self):
        assert not gap_is_tolerable("2026-12-09", date(2026, 12, 10), closed=False)

    def test_a_long_gap_is_never_tolerated(self):
        assert not gap_is_tolerable("2026-12-01", date(2026, 12, 10), closed=True)

    def test_closed_market_is_read_from_the_snapshot(self, tmp_path):
        p = tmp_path / "snap.json"
        p.write_text(json.dumps({"market_status": "CLOSED (Holiday)"}))
        assert market_closed_today(p)
        p.write_text(json.dumps({"market_status": "OPEN"}))
        assert not market_closed_today(p)

    def test_a_missing_snapshot_is_not_a_closed_market(self, tmp_path):
        assert not market_closed_today(tmp_path / "nope.json")
