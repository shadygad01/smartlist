"""A group label that lists a DCF must not be shown for a value the DCF missed."""
from __future__ import annotations

from valuation.card import _method_str, _method_str_ar


def _card(**over):
    base = {
        "valuation_group": "HEALTHCARE",
        "dcf": 92.1,
        "ev_ebitda": 56.8,
        "pe": 133.3,
    }
    base.update(over)
    return base


def test_full_mix_keeps_the_group_label():
    card = _card()
    assert "DCF" in _method_str(card)
    assert "multiples only" not in _method_str(card)


def test_missing_dcf_is_called_out_in_the_record():
    card = _card(dcf=None)
    text = _method_str(card)
    assert "multiples only" in text
    assert "DCF unavailable" in text


def test_missing_dcf_is_called_out_on_the_page_in_arabic():
    card = _card(dcf=None)
    assert _method_str_ar(card) == "مضاعفات فقط — لا تدفق نقدي حر"


def test_page_line_is_the_group_label_when_the_dcf_ran():
    card = _card()
    assert _method_str_ar(card) == _method_str(card)


def test_no_model_at_all_is_not_reported_as_a_value():
    card = _card(dcf=None, ev_ebitda=None, pe=None)
    assert "no model produced a value" in _method_str(card)
