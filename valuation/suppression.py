"""Names the engine must not publish a fair value for, and why.

A suppression is not a gate failure. The gates ask whether a number is
economically possible; this asks whether the model has the inputs to make a
claim about this business at all. When it does not, an empty cell is honest and
a number is not.

Every entry carries two texts, because the card and the record have different
readers:

  short_ar  one line the page can show at a glance, in the page's own language
  detail    the full English reasoning, kept for the inputs record and the
            tooltip, where a reader who wants the evidence can find it
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Suppression:
    """Why one name publishes no fair value."""

    short_ar: str   # the card face: one short line, Arabic, readable at a glance
    detail:   str   # the record: full reasoning, English, with the date added


SUPPRESSED: dict[str, Suppression] = {
    "ORAS.CA": Suppression(
        short_ar="القيمة محجوبة: لا توجد بعد مجموعة مقارنة موثوقة لشركات المقاولات.",
        detail=(
            "no contractor peer set (2026-12-10): the CONTRACTOR group has fewer "
            "than three members in the universe, so the multiples models fall back "
            "to the whole-market median (EV/EBITDA 6.89x) while the market prices "
            "ORAS at 1.59x, and the EGP 56.8bn of net cash credited at face is "
            "mostly customer advances. Lifts when the group has real peers."
        ),
    ),
}


def is_suppressed(ticker: str) -> bool:
    """True when this ticker must not publish a fair value."""
    return ticker.upper() in SUPPRESSED


def suppression_reason(ticker: str) -> str:
    """The full reasoning for the record, or an empty string."""
    entry = SUPPRESSED.get(ticker.upper())
    return entry.detail if entry else ""


def suppression_short_reason(ticker: str) -> str:
    """The one-line reason for the card face, or an empty string."""
    entry = SUPPRESSED.get(ticker.upper())
    return entry.short_ar if entry else ""


def card_allowed(ticker: str) -> bool:
    """Whether a valuation card for this ticker may carry a number."""
    return not is_suppressed(ticker)


def withheld_card(ticker: str) -> dict:
    """The card a suppressed name shows: no number, a short line, the detail.

    A holding must never vanish from the page because the engine cannot value
    it. The card keeps its place in the order, states in one glance why it is
    empty, and keeps the evidence available for anyone who asks.
    """
    return {
        "ticker":             ticker,
        "withheld":           True,
        "withheld_reason_ar": suppression_short_reason(ticker),
        "withheld_reason":    suppression_reason(ticker),
    }
