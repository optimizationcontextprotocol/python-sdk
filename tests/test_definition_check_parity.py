"""The Python definition check gives the reference check's verdicts on every package this repository vendors.

`tests/data/definition_check_expected.json` records what the specification's `scripts/check-definitions.mjs` says
of each package (`scripts/sync_spec.py` regenerates it, and its `--check` fails when the reference has moved). A
rule changed in `ocp_sdk.definition_check` alone, or in the reference alone, fails here until the other follows.
"""

from __future__ import annotations

import json

import pytest
from conftest import ROOT

from ocp_sdk.definition_check import check_package, find_packages

EXPECTED = json.loads((ROOT / "tests/data/definition_check_expected.json").read_text(encoding="utf-8"))["packages"]
CHECKED_ROOTS = [ROOT / "examples", ROOT / "tests/data", ROOT / "src/ocp_sdk/starter"]
"""The same roots as `scripts/sync_spec.py`'s `CHECKED_ROOTS`."""


def test_every_vendored_package_has_a_recorded_verdict():
    found = {p.relative_to(ROOT).as_posix() for r in CHECKED_ROOTS for p in find_packages(r)}
    assert found == set(EXPECTED), "run: uv run python scripts/sync_spec.py ../specification"


@pytest.mark.parametrize("path", sorted(EXPECTED))
def test_same_verdict_as_the_reference_check(path):
    report = check_package(ROOT / path)
    got = {
        "ok": report.ok,
        "name": report.name,
        "cases": report.cases,
        "layers": report.by_layer,
        "evaluatorRuns": report.evaluator_runs,
        "schemaOnly": report.schema_only,
        "coverage": report.coverage,
    }
    assert got == EXPECTED[path], report.errors
