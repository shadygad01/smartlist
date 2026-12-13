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

# ── The runner ───────────────────────────────────────────────────────────────
# The workflow used to carry this in a heredoc: the attempt input, the Cairo
# window guard, the delivery-table read and the dispatch call. That made the
# watchdog unreachable from anywhere but a scheduled workflow, and on
# 2026-12-13 its own cron did not fire at all, so nothing watched the watcher.
# The same function is now called by morning_watchdog.yml and by
# external_dispatch.yml's watchdog job_type, so it can ride the pinger.

MORNING_WINDOW_HOURS = (7, 8, 9, 10)


def resolve_attempt(attempt_input: str | None, now) -> tuple[int, str]:
    """Which attempt this is, or a reason to do nothing.

    A scheduled fire before 09:00 Cairo is the first attempt and after it the
    second; a manual fire passes the number. Outside 07:00-10:59 Cairo the cron
    is early or late and must not touch anything: the guard is the same one the
    workflow carried, moved here so both callers share it.
    """
    raw = (attempt_input or "").strip()
    if raw.isdigit():
        return int(raw), ""
    if now.hour not in MORNING_WINDOW_HOURS:
        return 0, f"outside the Cairo morning window ({now:%H:%M} local); nothing to do"
    return (1 if now.hour <= 8 else 2), ""


def run_watchdog(attempt_input: str | None = None, *, now=None, db_path: str = "notification_delivery.db",
                 repo: str | None = None, token: str | None = None,
                 dispatch=None, out=print) -> int:
    """Decide whether today's morning report went out, and dispatch if not.

    Returns the exit code: 0 when there is nothing to do, 1 when the run must
    be red. `dispatch` is injected so a test can watch the call without a token.
    """
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from notifications.morning_guard import morning_status

    now = now or datetime.now(ZoneInfo("Africa/Cairo"))
    date_str = now.date().isoformat()

    attempt, skip = resolve_attempt(attempt_input, now)
    if skip:
        out(f"::notice::{skip}")
        return 0

    # An unreadable table is not "nothing sent": it goes red and never
    # dispatches, because acting on unknown is how a duplicate goes out.
    if not os.path.exists(db_path):
        out("::error::notification_delivery.db is not on the data branch")
        status = UNREADABLE
    else:
        try:
            status = morning_status(date_str)
        except Exception as exc:
            out(f"::error::could not read morning_delivery: {exc}")
            status = UNREADABLE

    decision = decide(status, attempt, date_str)
    out(f"[watchdog] state={decision.state} attempt={attempt}: {decision.message}")

    if decision.action == OK:
        return 0
    if decision.action != DISPATCH:
        out(f"::error::{decision.message}")
        return 1

    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    token = token or os.environ.get("GH_TOKEN")
    if dispatch is not None:
        dispatch(repo, token, date_str, out)
        return 0

    import json
    import urllib.request

    payload = json.dumps({"ref": "main", "inputs": {"job_type": "morning_report"}}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/external_dispatch.yml/dispatches",
        method="POST",
        data=payload,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "morning-watchdog",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            out(f"::notice::dispatched morning_report for {date_str} (HTTP {r.status})")
    except Exception as exc:
        out(f"::error::dispatch failed for {date_str}: {exc}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    import os
    import sys

    raise SystemExit(run_watchdog(os.environ.get("ATTEMPT_INPUT")))
