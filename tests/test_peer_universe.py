"""The peer lists that make a sector median real, and the names that cannot.

A peer median is only worth what its members are worth. These tests keep three
promises: a group either has enough members or says it does not; every peer is
labelled into the group it is meant to serve; and a name with no collectable
statements is recorded with a reason instead of quietly reappearing.
"""
from __future__ import annotations

from config.scanner_config import SECTORS
from valuation.model_selection import valuation_group
from valuation.peer_multiples import MIN_PEERS
from valuation.peer_universe import (
    NO_DATA_CANDIDATES,
    PEER_TICKERS,
    SECTOR_OVERRIDE,
    groups_with_enough_peers,
    peer_tickers,
    sector_override,
)


def test_a_group_with_peers_meets_the_minimum_or_says_it_does_not():
    """No group may look like it has peers while falling back to the market."""
    for group, members in PEER_TICKERS.items():
        if group in groups_with_enough_peers():
            assert len(members) >= MIN_PEERS, group
        else:
            # Recorded deliberately: the fallback stays, and it is visible.
            assert len(members) < MIN_PEERS, group


def test_every_peer_lands_in_the_group_it_serves():
    """A peer with no sector would sit in GENERAL and help nobody."""
    for group, members in PEER_TICKERS.items():
        for ticker in members:
            # A universe name already carries a sector; a peer-only name needs
            # an override, or it lands in GENERAL and helps nobody.
            sector = sector_override(ticker) or SECTORS.get(ticker)
            assert sector, f"{ticker} needs a sector or it falls into GENERAL"
            assert valuation_group(sector) == group, (ticker, sector, group)


def test_a_no_data_candidate_is_never_also_a_peer():
    assert not set(NO_DATA_CANDIDATES) & set(peer_tickers())


def test_every_no_data_candidate_carries_a_reason():
    for ticker, reason in NO_DATA_CANDIDATES.items():
        assert ticker.endswith(".CA"), ticker
        assert len(reason) > 15, f"{ticker} needs a real reason"


def test_phar_is_labelled_healthcare_so_it_leaves_general():
    assert valuation_group(sector_override("PHAR.CA")) == "HEALTHCARE"


def test_contractors_are_not_padded():
    """CONTRACTOR has one collectable member, so ORAS stays suppressed."""
    assert "CONTRACTOR" not in groups_with_enough_peers()
