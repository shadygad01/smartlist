"""A held name that was judged and did not qualify is a row, not a silence.

On 2026-12-13 the run log said "outside it: CSAG, IRON, PHAR" while the message
and the page carried rows for two of the three. CSAG had been judged, scored
R2 35.06 against a 60 floor, and dropped by entries_for_brief without a word,
which reads to the owner as a holding nobody remembered. These tests pin the
third state: looked at, did not qualify, said so.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import portfolio_signals as ps  # noqa: E402
import telegram  # noqa: E402

DOC = {
    "session": "2026-12-10",
    "rows": [
        {"ticker": "CSAG.CA", "current_price": 37.5, "constitutional_entry_price": 34.2302,
         "candidate_r2": 35.06, "expected_reward_score": 0.0},
        {"ticker": "IRON.CA", "current_price": 24.25, "constitutional_entry_price": 28.54,
         "candidate_r2": 90.74, "expected_reward_score": 69.7},
        {"ticker": "PHAR.CA", "current_price": 99.20, "constitutional_entry_price": 115.60,
         "candidate_r2": 84.88, "expected_reward_score": 61.6},
    ],
    "unmonitored": [],
}


def test_a_judged_name_that_misses_the_floor_is_reported_with_its_number():
    rows = ps.held_not_signalled(DOC, "2026-12-10", held={"CSAG", "IRON", "PHAR"})
    assert [r["ticker"] for r in rows] == ["CSAG.CA"]
    assert rows[0]["reason"] == "below_gate"
    assert rows[0]["candidate_r2"] == 35.06
    assert rows[0]["current_price"] == 37.5


def test_names_that_cleared_the_chain_are_not_in_the_list():
    rows = ps.held_not_signalled(DOC, "2026-12-10", held={"CSAG", "IRON", "PHAR"})
    assert not {"IRON.CA", "PHAR.CA"} & {r["ticker"] for r in rows}


def test_the_held_filter_matches_bare_and_suffixed_symbols():
    bare = ps.held_not_signalled(DOC, "2026-12-10", held={"CSAG"})
    suffixed = ps.held_not_signalled(DOC, "2026-12-10", held={"CSAG.CA"})
    assert [r["ticker"] for r in bare] == [r["ticker"] for r in suffixed] == ["CSAG.CA"]


def test_a_name_nobody_could_fetch_keeps_its_reason():
    doc = {"session": "2026-12-10", "rows": [], "unmonitored": [
        {"ticker": "CSAG.CA", "reason": "no_history", "detail": "fetch failed: timeout"},
    ]}
    rows = ps.held_not_signalled(doc, "2026-12-10", held={"CSAG"})
    assert rows[0]["unmonitored"] is True
    assert rows[0]["reason"] == "no_history"


def test_the_brief_line_is_the_wording_the_user_asked_for():
    line = telegram._held_not_signalled_line(
        {"ticker": "CSAG.CA", "current_price": 37.5, "candidate_r2": 35.06}
    )
    assert line == "• CSAG 37.50 — من أسهمك، مش داخل الإشارات: R² 35 من 60"


def test_once_every_held_name_has_a_row_nothing_is_unaccounted():
    held = {"CSAG", "IRON", "PHAR"}
    entries = ps.entries_for_brief(DOC, "2026-12-10")
    excluded = ps.held_not_signalled(DOC, "2026-12-10", held=held)
    shown = {r["ticker"].replace(".CA", "") for r in entries} | {
        r["ticker"].replace(".CA", "") for r in excluded
    }
    assert held - shown == set()
