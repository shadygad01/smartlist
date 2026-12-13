"""A failure has to be readable from the bottom of the workflow log.

Run #37 died in the assumptions write, but stdout was block-buffered and the
traceback went to stderr, so it landed in the middle of the log and the last
lines of the step looked like a normal ticker line. The wrapper pinned here
prints the type, the message and the failing file:line to stdout, flushed, as
the final lines.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from valuation.valuation_scheduler import _report_fatal  # noqa: E402


def test_fatal_report_names_the_type_the_message_and_the_line(capsys):
    def failing_helper():
        raise ValueError("tuple indices must be integers or slices, not str")

    try:
        failing_helper()
    except ValueError as exc:
        _report_fatal(exc)

    out = capsys.readouterr().out
    assert "[Scheduler] FATAL ValueError: tuple indices must be integers" in out
    assert "test_scheduler_fatal.py" in out
    assert "in failing_helper" in out
    assert "Traceback (most recent call last)" in out
