"""
Decide what the morning watchdog does, given what morning_delivery actually says.

The 05:02Z external cron that was supposed to fire the morning report fired
nothing on 2026-12-10 and again on 2026-12-11: no run was created, no
morning_delivery row existed for the date, and the heartbeat still read the
previous day. A person noticed both times. This module is the decision the
machine makes instead, kept out of the workflow file so it can be tested.

Four states, and they are not interchangeable:

  absent    no row at all for the date. Nothing started. Today's case.
  pending   a row exists but the run never reached the send.
  sending   a run committed to sending and never wrote "sent". A send may or
            may not have happened, so a second one is unsafe: this goes red and
            names the state rather than retrying.
  sent      delivered. Nothing to do.
"""
from __future__ import annotations

from dataclasses import dataclass

DISPATCH = "dispatch"
RED = "red"
OK = "ok"

UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Decision:
    action: str
    state: str
    message: str


def decide(status: str | None, attempt: int, date_str: str) -> Decision:
    """What to do for one date, given the row's status and which attempt this is."""
    state = (status or "absent").strip() or "absent"

    if state == UNREADABLE:
        # The table could not be read: unknown, not "nothing sent". Dispatching
        # on unknown is how a duplicate brief goes out.
        return Decision(
            RED, state,
            f"{date_str}: the delivery table could not be read, so whether the "
            f"morning report went out is unknown. Refusing to dispatch: a "
            f"duplicate brief is worse than a missing one. Check the database.",
        )

    if state == "sent":
        return Decision(OK, state, f"{date_str}: morning report sent, nothing to do")

    if state == "sending":
        return Decision(
            RED, state,
            f"{date_str}: morning_delivery reads 'sending' and never reached 'sent'. "
            f"A send may have gone out and died before the row was updated, so this "
            f"does not re-dispatch: a duplicate brief is worse than a missing one. "
            f"Check the Telegram thread and the run log for that date by hand.",
        )

    if state not in ("absent", "pending"):
        return Decision(
            RED, state,
            f"{date_str}: morning_delivery carries an unexpected status {state!r}.",
        )

    what = ("no morning_delivery row exists for the date" if state == "absent"
            else "the run recorded itself as pending and never reached the send")

    if attempt <= 1:
        return Decision(
            DISPATCH, state,
            f"{date_str}: {what}. Dispatching the morning report by hand; the "
            f"in-code guard still blocks a second send for the same date.",
        )

    return Decision(
        RED, state,
        f"{date_str}: {what}, and this is the second attempt. The morning report "
        f"has still not gone out. Nothing else will be tried today.",
    )
