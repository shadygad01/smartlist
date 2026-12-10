"""
The morning brief header must carry an Arabic date, not a Latin one.

On 2026-12-10 the first run on the three-section brief sent the header
"10 Dec 2026". telegram.build_morning_brief turns an ISO date into
"الخميس 10 ديسمبر" and returns anything else unchanged, and main.py handed it
"%d %b %Y". The shape tests called the builder with an ISO date themselves, so
they never exercised the call the sender really makes.

These checks go through that same call: main.send_telegram_alerts is the sender
path, telegram.send_morning_brief is stubbed at its boundary, and the date it
receives is fed to the real builder.
"""
import re
from datetime import date
from types import SimpleNamespace

import telegram
import main


def _capture_sender_date(monkeypatch):
    seen = {}

    def fake_send(date_str, snap=None):
        seen["date_str"] = date_str

    monkeypatch.setattr(telegram, "send_morning_brief", fake_send)
    main.send_telegram_alerts([], None)
    return seen["date_str"]


def test_the_sender_passes_an_iso_date(monkeypatch):
    date_str = _capture_sender_date(monkeypatch)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str), (
        f"send_telegram_alerts passed {date_str!r}; the brief builder only "
        "formats an ISO yyyy-mm-dd date and sends anything else through raw"
    )
    date.fromisoformat(date_str)


def test_the_header_the_sender_produces_is_arabic(monkeypatch):
    date_str = _capture_sender_date(monkeypatch)
    snap = SimpleNamespace(
        last_scan_ts="2026-12-10T07:05:43+02:00",
        market_status="PRE-MARKET (opens 10:00)",
        price_data_as_of="2026-12-09",
        market_date="2026-12-10",
    )
    monkeypatch.setattr(telegram, "_load_universe_rows", lambda: {})
    monkeypatch.setattr(telegram, "_load_eligible", lambda: [])
    monkeypatch.setattr(telegram, "_load_holdings", lambda: set())
    monkeypatch.setattr(telegram, "_prev_brief_state", lambda: {})
    header = telegram.build_morning_brief(snap, date_str).splitlines()[0]
    assert not re.search(r"[A-Za-z]", header), f"header has Latin letters: {header!r}"
    assert re.search(r"[\u0600-\u06FF]", header), f"header is not Arabic: {header!r}"
