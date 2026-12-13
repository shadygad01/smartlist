"""One entry point, and it is the one that writes the status.

Run #38 (2026-12-14) went red with "[PanelGate] FAIL no
valuation_panel_status.json" on a panel that had refreshed perfectly: the
module had two `if __name__ == "__main__"` blocks, and the older one refreshed
the panel and called sys.exit(0) before main() ever ran, so nothing wrote the
verdict the gate reads. The unit tests called main() directly and never
exercised `python -m valuation.price_panel`, which is what the workflow runs.

A second entry point is the whole failure, so this pins that there is one.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

SOURCE = BASE / "valuation" / "price_panel.py"


def test_the_module_has_exactly_one_entry_point():
    text = SOURCE.read_text()
    assert text.count('if __name__ == "__main__"') == 1, (
        "price_panel.py has more than one __main__ block: the first one wins, "
        "and if it is not the one that calls main() the status file is never written"
    )


def test_the_entry_point_writes_the_verdict_the_gate_reads():
    text = SOURCE.read_text()
    assert "raise SystemExit(main())" in text, (
        "the module entry point must go through main(), which is what writes "
        "valuation_panel_status.json for the workflow gate"
    )
