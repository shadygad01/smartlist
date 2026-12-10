"""A name with no value must appear in the brief with its reason, not vanish."""
from __future__ import annotations

import sqlite3

import telegram
from telegram import _valuation_note_line, _withheld_lines, _withheld_reason_ar

SCHEMA = """
CREATE TABLE valuation_history (
    ticker TEXT, date TEXT, fair_value REAL
);
CREATE TABLE valuation_model_status (
    ticker TEXT, valuation_date TEXT, model TEXT, reason TEXT
);
"""


def _db(tmp_path, history=(), withheld=()):
    p = tmp_path / "valuation.db"
    conn = sqlite3.connect(p)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO valuation_history VALUES (?,?,?)", history)
    conn.executemany(
        "INSERT INTO valuation_model_status VALUES (?,?,?,?)",
        [(t, d, "withheld", r) for t, d, r in withheld],
    )
    conn.commit()
    conn.close()
    return p


def test_single_model_line_carries_both_numbers(tmp_path):
    p = _db(tmp_path, withheld=[("EAST.CA", "2026-12-10", "only_one_model|pe=46.37 floor=8.40")])
    lines = [l for l in _withheld_lines({"EAST": {"current_price": 33.92}}, db_path=p)
             if "EAST" in l]
    assert len(lines) == 1
    line = lines[0]
    assert line.startswith("• EAST 33.92 — ")
    assert "46.37" in line and "8.40" in line
    assert "5.5" in line
    assert "محجوب" in line


def test_suppressed_names_are_listed_with_their_own_reason(tmp_path):
    p = _db(tmp_path)
    lines = _withheld_lines({"ORAS": {"current_price": 730.0}}, db_path=p)
    assert any("ORAS 730.00" in l and "محجوبة" in l for l in lines)


def test_a_name_is_never_listed_twice(tmp_path):
    p = _db(tmp_path, withheld=[("ORAS.CA", "2026-12-10", "no_usable_model|")])
    lines = _withheld_lines({"ORAS": {"current_price": 730.0}}, db_path=p)
    assert sum(1 for l in lines if "ORAS" in l) == 1


def test_unknown_codes_still_say_something(tmp_path):
    assert "محجوب" in _withheld_reason_ar("something_new|")
    assert "قديمة" in _withheld_reason_ar("stale_statements|latest_year=2023")
    assert "2023" in _withheld_reason_ar("stale_statements|latest_year=2023")


def test_note_names_the_biggest_movers_only(tmp_path):
    p = _db(tmp_path, history=[
        ("ARCC.CA", "2026-12-09", 65.94), ("ARCC.CA", "2026-12-10", 72.81),
        ("TMGH.CA", "2026-12-09", 57.95), ("TMGH.CA", "2026-12-10", 58.29),
        ("RAYA.CA", "2026-12-09", 6.99), ("RAYA.CA", "2026-12-10", 6.98),
    ])
    line = _valuation_note_line(db_path=p)
    assert "ARCC 72.81 (كان 65.94)" in line
    assert "RAYA" not in line, "a move under one percent is noise, not news"


def test_note_is_silent_without_an_earlier_run(tmp_path):
    p = _db(tmp_path, history=[("ARCC.CA", "2026-12-10", 72.81)])
    assert _valuation_note_line(db_path=p) == ""
