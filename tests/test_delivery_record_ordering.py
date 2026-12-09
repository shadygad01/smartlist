"""
The morning delivery record must be saved before the certification gate.

On 2026-12-09 the 05:02Z run sent the brief, then failed the final
certification on a schema violation. The guard record lives in
notification_delivery.db, which was only persisted by the step that runs after
that gate, so the record of the send never left the runner: the next run would
have found no record and sent a second brief.

These checks pin the ordering and the file that the guard depends on, so the
window in which a re-run could double-send cannot reopen unnoticed.
"""
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
WORKFLOW = BASE / ".github" / "workflows" / "morning_email.yml"
DATA_FILES = BASE / "ci" / "data_files.txt"


def test_the_guard_database_is_a_persisted_artifact():
    listed = {
        line.strip()
        for line in DATA_FILES.read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "notification_delivery.db" in listed, (
        "the morning guard reads notification_delivery.db, so it must be listed "
        "in ci/data_files.txt or the record can never reach the data branch"
    )


def test_the_delivery_record_is_saved_before_the_certification_gate():
    text = WORKFLOW.read_text()
    record_at = text.find("Record the morning delivery on the data branch")
    gate_at = text.find("run_consistency_report.py")

    assert record_at > 0, "the workflow no longer records the delivery on the data branch"
    assert gate_at > 0, "the workflow no longer runs the consistency certification"
    assert record_at < gate_at, (
        "the delivery record must be saved before the certification runs: a "
        "failed certification would otherwise leave the guard blind and allow a "
        "second brief on a re-run"
    )
