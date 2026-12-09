"""
Every rule the production snapshot emits must be allowed by its schema.

The entry-reference expiry work added a fourth gate rule, `reference_live`, to
`_build_rules_evaluated` and did not update
`schemas/production_decision_snapshot.schema.json`, which still allowed exactly
three rules. Nothing failed until the morning pipeline ran its consistency
certification, where Schema Compliance failed and blocked the dashboard deploy.

This test pins the producer's rule set to the schema, so adding or renaming a
rule without the schema fails here first.
"""
import json
from pathlib import Path

import pytest


def _schema_rules():
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "production_decision_snapshot.schema.json"
    schema = json.loads(schema_path.read_text())
    return schema["properties"]["decisions"]["items"]["properties"]["rules_evaluated"]


def test_every_emitted_rule_is_allowed_by_the_schema():
    from audit.build_production_decision_snapshot import _build_rules_evaluated

    rules = _build_rules_evaluated(r2=72.5, score=41.0, cp=10.0, ep=11.0, entry_date="2026-11-20")
    spec = _schema_rules()

    allowed = spec["items"]["properties"]["rule"]["enum"]
    emitted = [r["rule"] for r in rules]

    assert emitted == allowed, (
        "the snapshot emits rules the schema does not allow (or the other way "
        f"round): emitted {emitted}, schema allows {allowed}"
    )
    assert spec["minItems"] <= len(rules) <= spec["maxItems"], (
        f"schema allows {spec['minItems']}-{spec['maxItems']} rules, "
        f"the producer emits {len(rules)}"
    )


def test_the_rules_pass_schema_validation():
    jsonschema = pytest.importorskip("jsonschema")
    from audit.build_production_decision_snapshot import _build_rules_evaluated

    rules = _build_rules_evaluated(r2=72.5, score=41.0, cp=10.0, ep=11.0, entry_date="2026-11-20")
    spec = _schema_rules()

    jsonschema.validate(rules, spec)
