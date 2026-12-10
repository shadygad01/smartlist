"""Companies valued only as comparables, and the ones we could not get.

A peer median needs members. The 27-name constitutional universe leaves
CONTRACTOR and HEALTHCARE with fewer than three usable members, so the
multiples models fell back to the whole-market median and priced a contractor
like the market average. This module names the extra companies that make those
medians real.

Rules this module exists to enforce:
  • a peer name is fetched for its financials and its price, and is never
    valued, never published, and never added to STOCKS or the universe;
  • a name enters a group only if its own statements show the operating
    business, checked against the collector rather than the sector label;
  • a group that cannot reach MIN_PEERS keeps its fallback, and that is said
    out loud here rather than filled with names that have no data.
"""
from __future__ import annotations

MIN_PEERS = 3   # mirrors valuation.peer_multiples.MIN_PEERS

# Groups that need extra members, and the members that have statements the
# pipeline can actually collect. Verified 2026-12-10 with the collector:
# PHAR EGP 7.59bn revenue (FY2024), MIPH 6.44bn (FY2025), NIPH 1.29bn (FY2025),
# MCRO 0.73bn (FY2022), RMDA 4.10bn (FY2025) — all pharmaceutical manufacturing.
PEER_TICKERS: dict[str, tuple[str, ...]] = {
    "HEALTHCARE": ("PHAR.CA", "MIPH.CA", "NIPH.CA", "MCRO.CA", "RMDA.CA"),
    # ENGC (ICON) is a real contractor — revenue EGP 7.35bn FY2025, 6.17bn
    # FY2024 — but it is the only contractor whose statements the collector can
    # reach, so CONTRACTOR stays below MIN_PEERS and keeps the market fallback.
    # ORAS therefore stays suppressed. Do not pad this tuple.
    "CONTRACTOR": ("ENGC.CA",),
}

# The provider returns no sector for these names, which drops them into GENERAL
# and prices them on whole-market multiples. The override is a sector label
# from the same taxonomy, not a new one.
SECTOR_OVERRIDE: dict[str, str] = {
    # The provider returns no sector for these, which would put them in GENERAL
    # and leave HEALTHCARE with no members.
    "PHAR.CA": "Healthcare",   # EIPICO: pharmaceutical manufacturing
    "MIPH.CA": "Healthcare",   # Minapharm
    "NIPH.CA": "Healthcare",   # El-Nile Pharmaceuticals
    "MCRO.CA": "Healthcare",   # Macro Group Pharmaceuticals
    # ICON: construction and development, revenue EGP 7.35bn FY2025.
    "ENGC.CA": "Engineering & Construction",
}

# Names that were proposed as peers and cannot be used, with the reason, so
# nobody proposes them again. Kept out of every median.
NO_DATA_CANDIDATES: dict[str, str] = {
    "NCCW.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "GGCC.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "IEEC.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "CRST.CA": "no statements and no company name from the provider",
    "ADCI.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "AXPH.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "BIOC.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "CPCI.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "MPCI.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "OCPH.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "SIPC.CA": "no statements: collector returns 0 financial rows (yfinance empty)",
    "SIDC.CA": "not a valid symbol: provider returns 404",
}


def peer_tickers() -> tuple[str, ...]:
    """Every peer-only ticker, flattened and de-duplicated."""
    seen: dict[str, None] = {}
    for members in PEER_TICKERS.values():
        for t in members:
            seen.setdefault(t, None)
    return tuple(seen)


def groups_with_enough_peers() -> tuple[str, ...]:
    """Groups whose peer list can actually carry a median."""
    return tuple(g for g, members in PEER_TICKERS.items() if len(members) >= MIN_PEERS)


def sector_override(ticker: str) -> str | None:
    """The sector to use when the provider supplies none."""
    return SECTOR_OVERRIDE.get(ticker.upper())
