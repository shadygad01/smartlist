"""
The persist phase must run end to end with the names it references.

A one-line leftover from the email removal (`build_hash=html_hash(html)`, where
both `html` and `html_hash` went with the email block) passed pytest, CI and
review, then took the whole morning run down on its first real execution: the
scan raised NameError in PERSIST, before the NOTIFY phase, so no summary reached
the owner that morning.

This test walks the persist phase with the scan's collaborators stubbed, so a
reference to a name that no longer exists in that block fails here instead of in
production.
"""
import dataclasses
import sys
import types


@dataclasses.dataclass
class _FakeSnap:
    approaching_entries: list = dataclasses.field(default_factory=list)
    active_positions: list = dataclasses.field(default_factory=list)
    universe_snapshot: list = dataclasses.field(default_factory=list)


def test_persist_phase_writes_snapshot_with_the_snapshot_hash(monkeypatch):
    import main
    from notifications.morning_guard import snap_hash

    written = {}

    class _FakePhase:
        DECISION = "DECISION"
        PERSIST = "PERSIST"
        VALIDATE = "VALIDATE"
        COMMIT = "COMMIT"
        NOTIFY = "NOTIFY"
        PUBLISH = "PUBLISH"

    class _FakeTx:
        def __init__(self, scan_id=None):
            self.scan_id = scan_id

        def step(self, phase, name, fn=None, *args, **kwargs):
            if fn is None:
                return None
            return fn(*args, **kwargs)

        def complete(self, phase):
            return None

        def abort(self, reason):
            raise AssertionError(f"transaction aborted: {reason}")

    monkeypatch.setitem(
        sys.modules,
        "production.transaction",
        types.SimpleNamespace(ProductionTransaction=_FakeTx, Phase=_FakePhase),
    )

    fake_snap = _FakeSnap()

    def _write_snapshot(snap, build_hash="", **kwargs):
        written["snap"] = snap
        written["build_hash"] = build_hash
        return "presentation_snapshot.json"

    monkeypatch.setitem(
        sys.modules,
        "presentation.presentation_snapshot",
        types.SimpleNamespace(
            build_presentation_snapshot=lambda *a, **k: fake_snap,
            write_presentation_snapshot_json=_write_snapshot,
        ),
    )

    # Everything the scan touches around the snapshot write is stubbed: the point
    # of this test is the block itself, not the data it would fetch.
    stubs = {
        "build_report": lambda **k: ({}, fake_snap),
        "_warn_stale_unnotified": lambda: None,
        "backfill_pattern_scores": lambda: None,
        "_register_new_positions": lambda results: None,
        "_collect_current_prices": lambda results: {},
        "monitor_positions": lambda prices: None,
        "monitor_reinforcement": lambda prices, results: None,
        "check_outcomes": lambda prices: None,
        "detect_signal_changes": lambda snap: [],
        "register_alert_events": lambda changes, artifact=None: 0,
        "save_scan_results": lambda results: None,
        "save_signal_history": lambda results: None,
        "save_rank_history": lambda results: None,
        "send_telegram_alerts": lambda results, snap=None: True,
        "send_change_alert": lambda changes: True,
        "log_signal": lambda s, r: None,
        "db_log_signals": lambda *a, **k: None,
        "tracker_run_all": lambda **k: None,
        "maybe_run_weekly_report": lambda: None,
        "run_discount_scan": lambda **k: [],
        "is_ramadan": lambda: False,
        "is_cbe_window": lambda: False,
        "STOCKS": (),
        "SECTORS": {},
    }
    for name, value in stubs.items():
        monkeypatch.setattr(main, name, value, raising=False)

    main._run_scan_workflow(holiday_mode=False, last_trading=False)

    assert written.get("snap") is fake_snap, (
        "the persist phase never wrote the presentation snapshot"
    )
    build_hash = written.get("build_hash")
    assert build_hash == snap_hash(fake_snap), (
        "the snapshot write must carry the snapshot hash as build_hash, "
        f"got {build_hash!r}"
    )
