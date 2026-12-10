"""The CI gates themselves, because a gate that drifts is not a gate.

Two things went wrong that a test can catch and a promise cannot:

  * a manual valuation run looped run_ticker inline and skipped the peer
    collection, so PHAR was valued against the whole-market fallback and the
    peer set looked like it had not worked;
  * the core gate's test list lived in one workflow, so any second place that
    ran "the core gate" could quietly run a different set.

These tests read the workflow files and hold both shapes in place.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def test_a_manual_valuation_run_goes_through_the_full_entry_point():
    """A manual re-run must collect peers, exactly like a full run."""
    wf = (WORKFLOWS / "valuation_refresh.yml").read_text()
    assert "python -m valuation.valuation_scheduler" in wf
    assert "run_ticker(" not in wf, (
        "the workflow must not loop run_ticker directly: it skips collect_peer_data"
    )


def test_the_core_gate_list_lives_in_one_script():
    """Both the PR gate and the post-merge guard run the same list."""
    gate = (WORKFLOWS / "tests_core.yml").read_text()
    guard = (WORKFLOWS / "main_guard.yml").read_text()
    assert "ci/core_tests.sh" in gate
    assert "ci/core_tests.sh" in guard


def test_the_core_gate_still_covers_the_suites_that_matter():
    script = (ROOT / "ci" / "core_tests.sh").read_text()
    for name in (
        "test_valuation_data_correctness.py",
        "test_valuation_framework.py",
        "test_valuation_withholding.py",
        "test_peer_universe.py",
        "test_production_snapshot_schema.py",
    ):
        assert name in script, name


def test_the_guard_reverts_a_red_commit_and_says_so():
    guard = (WORKFLOWS / "main_guard.yml").read_text()
    assert "git revert --no-edit" in guard
    assert "gh issue create" in guard
    assert "contents: write" in guard
    assert "issues: write" in guard
    # a flaky test is not a reason to undo someone's work
    assert "Re-run once before calling it red" in guard
    # a revert of a revert would put the bad commit back
    assert "already a revert" in guard
