#!/usr/bin/env bash
# The core gate: every test that needs no live data, in one list.
#
# Both the pull-request gate (.github/workflows/tests_core.yml) and the
# post-merge guard (.github/workflows/main_guard.yml) run this script, so a
# test cannot sit in one gate and be missing from the other. The list is
# explicit rather than a glob, so the set cannot grow or shrink by accident.
#
# What is deliberately NOT here: the data-dependent tests. They need the data
# branch's artifacts and fail on a bare checkout. They are not skipped
# silently; they are simply not part of this gate.
set -uo pipefail

cd "$(dirname "$0")/.."

TESTS=(
  tests/test_telegram_brief_sections.py
  tests/test_entry_reference_expiry.py
  tests/test_production_snapshot_schema.py
  tests/test_delivery_record_ordering.py
  tests/test_brief_sender_date.py
  tests/test_valuation_data_correctness.py
  tests/test_valuation_framework.py
  tests/test_valuation_withholding.py
  tests/test_peer_universe.py
  tests/test_ci_gates.py
  tests/test_price_source_fail_closed.py
  tests/test_quoted_prices.py
  tests/test_peer_medians_build.py
  tests/test_price_panel.py
  tests/test_multiples_only_card.py
  tests/test_epv_floor.py
  tests/test_brief_withheld.py
)

exec python -m pytest -q -p no:cacheprovider "${TESTS[@]}" "$@"
