"""A dead email path must never look green.

Regression cover for the Nov 29 - Dec 6 outage: every send failed with
SMTPServerDisconnected, the sender swallowed it, the transaction stamped
NOTIFY/send_email OK, and the workflow exited 0 for eight days.
"""
from __future__ import annotations

import smtplib

from notifications import email_sender, morning_guard


def _silence_delivery_store(monkeypatch):
    monkeypatch.setenv("EMAIL_USER", "sender@example.com")
    monkeypatch.setenv("EMAIL_PASS", "secret")
    monkeypatch.setattr(email_sender, "_ATTEMPTS", 1)
    monkeypatch.setattr(email_sender, "record_attempt", lambda *a, **k: "rid")
    monkeypatch.setattr(email_sender, "record_success", lambda *a, **k: None)
    monkeypatch.setattr(email_sender, "record_failure", lambda *a, **k: None)


class _FakeSMTP:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def set_debuglevel(self, *a):
        pass

    def ehlo(self):
        return (250, b"ok")

    def starttls(self):
        return (220, b"ok")

    def login(self, *a):
        return (235, b"ok")

    def sendmail(self, *a):
        return {}


def test_failed_send_records_reason_and_success_clears_it(monkeypatch):
    _silence_delivery_store(monkeypatch)

    def _drop(*a, **k):
        raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    monkeypatch.setattr(smtplib, "SMTP", _drop)
    assert email_sender.send(subject="s", html="<p>x</p>") is False
    assert "Connection unexpectedly closed" in email_sender.get_last_error()

    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    assert email_sender.send(subject="s", html="<p>x</p>") is True
    assert email_sender.get_last_error() == ""


def test_only_sent_status_counts_as_delivered(tmp_path, monkeypatch):
    monkeypatch.setattr(morning_guard, "_DB_PATH", tmp_path / "nd.db")
    mid = morning_guard.record_morning_start("2026-12-06")

    morning_guard.record_morning_done(mid, "sending")
    assert morning_guard.is_morning_sent("2026-12-06") is False

    morning_guard.record_morning_done(mid, "email_failed")
    assert morning_guard.is_morning_sent("2026-12-06") is False, (
        "a failed email must not block the retry"
    )

    morning_guard.record_morning_done(mid, "sent")
    assert morning_guard.is_morning_sent("2026-12-06") is True


def test_workflow_exits_nonzero_when_email_fails():
    """The workflow snippets must not force a zero exit."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for rel in (".github/workflows/morning_email.yml",
                ".github/workflows/external_dispatch.yml"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "sys.exit(0)" not in text, f"{rel} still swallows failures"
