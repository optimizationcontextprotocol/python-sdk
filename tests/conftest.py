"""Shared helpers: the example server and its definition's cases. Comparison is `ocp_sdk.testing`'s."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "routing_vehicles"
sys.path.insert(0, str(EXAMPLE))

import server as example  # noqa: E402

from ocp_sdk import DefinitionPackage  # noqa: E402
from ocp_sdk.testing import request_message  # noqa: E402

PACKAGE = DefinitionPackage(example.PACKAGE)
CASES = PACKAGE.cases()
REFERENCE = PACKAGE.reference
FEASIBLE = next(c for c in CASES if c["name"] == "page-example")
"""A feasible plan for a request that selects an objective and every hard constraint at once: one of the lock's
combination cases (problem-definitions.mdx, "Assembly")."""


@pytest.fixture(scope="session")
def server():
    return example.make_server()


def message(kind: str, case: dict[str, Any], solve_id: str | None = None) -> dict[str, Any]:
    """A Core request built from a case's evaluator request."""
    built = request_message(PACKAGE, kind, case["request"], case["name"])
    if solve_id is not None:
        built["solveId"] = solve_id
    return built
