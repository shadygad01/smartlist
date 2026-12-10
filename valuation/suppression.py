"""Names the engine must not publish a fair value for, and why.

A suppression is not a gate failure. The gates ask whether a number is
economically possible; this asks whether the model has the inputs to make a
claim about this business at all. When it does not, an empty cell is honest and
a number is not.

Every entry carries the reason and the date it was added, because a suppression
with no reason becomes a permanent hole nobody can review.
"""
from __future__ import annotations

SUPPRESSED: dict[str, str] = {
    "ORAS.CA": (
        "no contractor peer set (2026-12-10): the CONTRACTOR group has fewer "
        "than three members in the universe, so the multiples models fall back "
        "to the whole-market median (EV/EBITDA 6.89x) while the market prices "
        "ORAS at 1.59x, and the EGP 56.8bn of net cash credited at face is "
        "mostly customer advances. Lifts when the group has real peers."
    ),
}


def is_suppressed(ticker: str) -> bool:
    """True when this ticker must not publish a fair value."""
    return ticker.upper() in SUPPRESSED


def suppression_reason(ticker: str) -> str:
    """Why the ticker is suppressed, or an empty string."""
    return SUPPRESSED.get(ticker.upper(), "")


def card_allowed(ticker: str) -> bool:
    """Whether a valuation card for this ticker may reach the dashboard."""
    return not is_suppressed(ticker)


def withheld_card(ticker: str) -> dict:
    """The card a suppressed name shows: no number, the reason stated.

    A holding must never vanish from the page because the engine cannot value
    it. The card keeps its place in the order and says why it is empty.
    """
    return {
        "ticker":          ticker,
        "withheld":        True,
        "withheld_reason": suppression_reason(ticker),
    }
