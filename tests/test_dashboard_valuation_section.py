"""Every covered name gets a valuation card, not only the top-ranked ones.

The card used to render only inside a signal card, so a name without an active
signal showed no fair value anywhere on the dashboard - which hid six of the
owner's eight covered names.
"""
from __future__ import annotations

import dashboard


class _Snap:
    def __init__(self, rows):
        self.universe_snapshot = rows


def test_valuation_section_renders_a_card_for_every_covered_name(monkeypatch):
    def fake_card(ticker, current_price):
        if ticker == "NOVAL.CA":
            return ""
        return f'<div id="vc-{ticker}">fair value</div>'

    monkeypatch.setattr(dashboard, "_ive_dash_card", fake_card)

    snap = _Snap([
        {"ticker": "COMI.CA", "current_price": 126.0},
        {"ticker": "ORAS.CA", "current_price": 738.0},
        {"ticker": "NOVAL.CA", "current_price": 5.0},
    ])
    html = dashboard._s_valuation(snap)

    assert "vc-COMI.CA" in html
    assert "vc-ORAS.CA" in html
    assert "Institutional Valuation (2 / 3)" in html
    assert "No valuation yet" in html
    assert "NOVAL" in html


def test_valuation_section_is_empty_without_universe(monkeypatch):
    monkeypatch.setattr(dashboard, "_ive_dash_card", lambda t, p: "<div>x</div>")
    assert dashboard._s_valuation(_Snap([])) == ""


def test_real_card_carries_the_model_range():
    """The renderer must show the range the models produced, not a scenario."""
    from valuation.card import render_dashboard_card

    card = render_dashboard_card("COMI.CA", 126.0)
    if not card:
        return  # no valuation DB in this checkout
    assert "Range" in card
    assert "Fair Value" in card
