"""
His book comes from the repo-owned file, not from the frozen June snapshot.

portfolio_manager.db holds one portfolio_snapshots row dated 2026-06-21 with
fifteen names that are not his book. The brief marked seven of today's ten
entry lines "من أسهمك" from it, and only ORWE was his.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import holdings  # noqa: E402
import telegram  # noqa: E402

HIS_ELEVEN = {
    "EAST.CA", "TMGH.CA", "IRON.CA", "ORAS.CA", "ORHD.CA", "ARCC.CA",
    "CSAG.CA", "PHAR.CA", "ORWE.CA", "ABUK.CA", "COMI.CA",
}
JUNE_BOOK = {"PHDC.CA", "HELI.CA", "RMDA.CA", "EMFD.CA", "JUFO.CA", "ISPH.CA",
             "EFID.CA", "HRHO.CA", "GBCO.CA", "BTFH.CA"}


class TestHoldingsFile:

    def test_the_file_carries_his_eleven(self):
        assert set(holdings.load_holdings()) == HIS_ELEVEN

    def test_missing_file_raises_rather_than_returning_an_empty_set(self):
        with pytest.raises(holdings.HoldingsUnavailable):
            holdings.load_holdings(BASE / "no_such_holdings.json")

    def test_bare_tickers_get_the_ca_suffix(self, tmp_path):
        p = tmp_path / "h.json"
        p.write_text(json.dumps({"tickers": ["EAST", "tmgh.ca"]}))
        assert holdings.load_holdings(p) == ["EAST.CA", "TMGH.CA"]


class TestBriefUsesIt:

    def test_load_holdings_is_his_eleven(self):
        assert telegram._load_holdings() == HIS_ELEVEN

    def test_the_june_book_is_not_the_source(self):
        # Every name in that snapshot is absent from his book; none may be held.
        assert not (JUNE_BOOK & telegram._load_holdings())

    def test_no_name_he_does_not_hold_is_marked(self):
        held = telegram._load_holdings()
        for ticker in JUNE_BOOK:
            assert telegram._held_mark(ticker, held) == ""
        for ticker in ("ORWE.CA", "EAST.CA", "ABUK.CA"):
            assert telegram._held_mark(ticker, held) == "من أسهمك "
