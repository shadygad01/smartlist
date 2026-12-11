"""
The watchdog must name which of four states it found, not just check for "sent".

2026-12-11 is the case that matters: no row at all, no run, and the heartbeat
still reading the previous day. "Absent" and "pending" and "sending" mean three
different things and only one of them may be retried.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from notifications.morning_watchdog import DISPATCH, OK, RED, decide  # noqa: E402


class TestFourStates:

    def test_absent_on_the_first_attempt_dispatches(self):
        d = decide(None, 1, "2026-12-11")
        assert d.action == DISPATCH
        assert d.state == "absent"
        assert "no morning_delivery row exists" in d.message

    def test_pending_on_the_first_attempt_dispatches(self):
        d = decide("pending", 1, "2026-12-11")
        assert d.action == DISPATCH
        assert "never reached the send" in d.message

    def test_sending_is_red_and_never_retried(self):
        d = decide("sending", 1, "2026-12-11")
        assert d.action == RED
        assert d.state == "sending"
        assert "duplicate" in d.message

    def test_sent_is_quiet(self):
        d = decide("sent", 2, "2026-12-11")
        assert d.action == OK


class TestSecondAttempt:

    def test_absent_on_the_second_attempt_goes_red_naming_the_state(self):
        d = decide(None, 2, "2026-12-11")
        assert d.action == RED
        assert d.state == "absent"
        assert "second attempt" in d.message

    def test_pending_on_the_second_attempt_goes_red_naming_the_state(self):
        d = decide("pending", 2, "2026-12-11")
        assert d.action == RED
        assert d.state == "pending"

    def test_an_unknown_status_is_red_rather_than_guessed(self):
        d = decide("weird", 1, "2026-12-11")
        assert d.action == RED
        assert "unexpected status" in d.message


class TestUnreadableIsNotNothingSent:
    """A database error is unknown, not "no row". Failing open sends a duplicate."""

    def test_unreadable_goes_red_on_the_first_attempt(self):
        d = decide("unreadable", 1, "2026-12-11")
        assert d.action == RED
        assert "could not be read" in d.message
        assert "Refusing to dispatch" in d.message

    def test_unreadable_goes_red_on_the_second_attempt_too(self):
        assert decide("unreadable", 2, "2026-12-11").action == RED
