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
MAIN = BASE / "main.py"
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

def test_the_delivery_record_is_written_before_the_brief_is_sent():
    """The record has to exist before the send, or a re-run sends twice.

    morning_email.yml carried this ordering as workflow steps and was the file
    this test read. The send moved into main.py, which external_dispatch runs
    through the orchestrator, and the workflow stopped running at all, so the
    check now pins the order in the code that sends: mark 'sending' first, hand
    the brief to Telegram, then mark 'sent'.
    """
    text = MAIN.read_text()
    sending_at = text.find('record_morning_done, morning_mid, "sending"')
    send_at = text.find('"send_telegram", send_telegram_alerts')
    sent_at = text.find('morning_mid, "sent"')

    assert sending_at > 0, "main.py no longer marks the morning record 'sending'"
    assert send_at > 0, "main.py no longer sends the brief through send_telegram_alerts"
    assert sent_at > 0, "main.py no longer marks the morning record 'sent'"
    assert sending_at < send_at < sent_at, (
        "the record must be marked 'sending' before the brief goes out and 'sent' "
        "after it: any other order can double-send on a re-run"
    )
