"""The tools a server's own tests use: `ocp_sdk.sync` and `ocp_sdk.testing`."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import pytest
from conftest import FEASIBLE, PACKAGE, ROOT, message

from ocp_sdk import sync
from ocp_sdk.testing import check_solve, issues_differ, request_selection

SPEC = Path(os.environ.get("OCP_SPEC_DIR", ROOT.parent / "specification"))


@pytest.mark.skipif(not (SPEC / "problems").is_dir(), reason="no specification checkout")
def test_sync_copies_a_package_and_core_and_checks_them(tmp_path):
    folder = tmp_path / "routing.vehicles"
    sync.sync(SPEC, "routing.vehicles@0.1.1", folder)
    assert (folder / "0.1.1" / "definition.json").is_file() and (folder / "core.schema.json").is_file()
    assert "commit" in (folder / "SOURCE.json").read_text()
    assert sync.main([str(SPEC), "routing.vehicles@0.1.1", str(folder), "--check"]) == 0
    (folder / "0.1.1" / "definition.json").write_text("{}")
    assert sync.main([str(SPEC), "routing.vehicles@0.1.1", str(folder), "--check"]) == 1


def test_sync_needs_id_at_version():
    with pytest.raises(ValueError):
        sync.copies("routing.vehicles")


def test_issues_compare_in_any_order_and_schema_paths_by_containment():
    a = {"code": "UNKNOWN_REFERENCE", "path": "/input/visits/0"}
    b = {"code": "DUPLICATE_ID", "path": "/input/visits/1/id"}
    assert issues_differ([a, b], [b, a]) is None
    assert issues_differ([a], [a, b]) is not None
    assert issues_differ([a, b], [a]) is not None
    schema = {"code": "INVALID_DATA", "path": "/input/visits/0"}
    assert issues_differ([schema], [{"code": "INVALID_DATA", "path": "/input/visits/0/demand"}]) is None
    assert issues_differ([{"code": "INVALID_DATA", "path": "/input/visits/0/demand"}], [schema]) is None
    assert issues_differ([a], [{"code": "UNKNOWN_REFERENCE", "path": "/input/visits/0/x"}]) is not None


def test_request_selection_has_the_short_form():
    applied = {
        "objectives": [{"id": "minimize_total_distance", "weight": 1, "parameters": {}}],
        "constraints": [{"id": "shifts", "instanceId": "shifts", "hardness": "hard", "weight": None, "parameters": {}}],
    }
    assert request_selection(applied) == {
        "objectives": [{"id": "minimize_total_distance", "weight": 1}],
        "constraints": [{"id": "shifts", "hardness": "hard"}],
    }


def test_check_solve_rejects_an_optimal_claim_over_its_gap_tolerances(server):
    result = server.handle("solve", message("SolveRequest", FEASIBLE))
    check_solve(PACKAGE, result, FEASIBLE["request"]["input"])
    if result["status"] != "feasible":
        pytest.skip("the example found no feasible plan")
    combined = result["combinedObjective"]
    claimed = copy.deepcopy(result) | {
        "status": "optimal",
        "termination": "completed",
        "proof": {
            "claim": "optimal",
            "kind": "solver_reported",
            "objective": combined,
            "bound": combined - 100,
            "relativeGapTolerance": 0.0,
            "absoluteGapTolerance": 0.0,
        },
    }
    with pytest.raises(AssertionError, match="gap"):
        check_solve(PACKAGE, claimed, FEASIBLE["request"]["input"])
    claimed["proof"]["absoluteGapTolerance"] = 100
    check_solve(PACKAGE, claimed, FEASIBLE["request"]["input"])


def test_a_leap_second_is_a_date_time():
    from ocp_sdk.schema import validator

    check = validator({"type": "string", "format": "date-time"})
    assert check.is_valid("2016-12-31T23:59:60Z") and check.is_valid("2016-12-31T15:59:60-08:00")
    assert not check.is_valid("2016-12-31T23:58:60Z") and not check.is_valid("2016-02-30T00:00:00Z")
