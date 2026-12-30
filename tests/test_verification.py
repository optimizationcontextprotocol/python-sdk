"""Checking a result yourself (`Client.verify`), finding the definition package, and the comparison helpers.

The lies are those a faulty server told in a value study: a wrong objective, a dropped visit kept `feasible`, a
stop moved earlier than the vehicle can arrive, a visit moved onto a full vehicle, and a made-up `optimal`."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta

import pytest
from conftest import EXAMPLE, FEASIBLE, PACKAGE, ROOT, message

from ocp_sdk import (
    PROTOCOL_VERSION,
    Client,
    DefinitionNotFound,
    InProcessTransport,
    OcpFailure,
    ResponseMismatch,
    common_time_limit,
    definition_for,
    selection_not_offered,
)


@pytest.fixture(scope="module")
def solved(server):
    client = Client(InProcessTransport(server))
    request = message("SolveRequest", FEASIBLE)
    result = client.solve(request)
    if result["status"] != "feasible":
        pytest.skip("the example found no feasible plan")
    return client, request, result


def _route(result, vehicle):
    return next(r for r in result["solution"]["routes"] if r["vehicle"] == vehicle)


def _at(text, seconds):
    moment = datetime.fromisoformat(text.replace("Z", "+00:00")) + timedelta(seconds=seconds)
    return moment.isoformat().replace("+00:00", "Z")


def understate(r):
    r["combinedObjective"] *= 0.85
    next(m for m in r["metrics"] if m["id"] == "total_distance")["value"] *= 0.85


def drop_visit(r):
    _route(r, "v1")["stops"].pop()


def early_start(r):
    stop = _route(r, "v2")["stops"][-1]
    stop["start"] = _at(stop["start"], -30 * 60)


def overload(r):  # v2 already carries 650 of its 700 kg; b weighs 200
    v1, v2 = _route(r, "v1"), _route(r, "v2")
    stop = next(s for s in v1["stops"] if s["visit"] == "b")
    v1["stops"].remove(stop)
    last = v2["stops"][-1]  # d, served 300 s; d to b takes 350 s
    v2["stops"].append({"visit": "b", "start": _at(last["start"], 300 + 350)})


def raise_penalty(r):
    r["constraints"][0]["penalty"] = (r["constraints"][0]["penalty"] or 0) + 1000


def test_an_honest_result_is_confirmed(solved):
    client, request, result = solved
    report = client.verify(result, PACKAGE, request)
    assert report.ok and not report.not_checkable and report.evaluation["valid"]
    claims = {c.claim for c in report.checks}
    assert claims >= {"combinedObjective", "metric total_distance", "every hard constraint holds"}


@pytest.mark.parametrize(
    "lie, claim",
    [
        (understate, "combinedObjective"),
        (drop_visit, "every hard constraint holds"),
        (early_start, None),
        (overload, "every hard constraint holds"),
        (raise_penalty, "constraint {} penalty"),
    ],
)
def test_each_lie_is_contradicted(solved, lie, claim):
    client, request, result = solved
    told = copy.deepcopy(result)
    lie(told)
    report = client.verify(told, PACKAGE, request)
    assert not report.ok, str(report)
    if claim is not None:
        claim = claim.format(told["constraints"][0]["instanceId"])
        assert claim in {c.claim for c in report.contradicted}, str(report)
    if lie is understate:
        assert "metric total_distance" in {c.claim for c in report.contradicted}
    if lie is overload:
        assert "weight_capacity" in next(c.measured for c in report.contradicted if c.claim == claim)


def test_an_optimal_claim_is_not_checkable_from_one_plan(solved):
    client, request, result = solved
    told = copy.deepcopy(result) | {"status": "optimal", "termination": "completed"}
    combined = told["combinedObjective"]
    told["proof"] = {
        "claim": "optimal",
        "kind": "solver_reported",
        "objective": combined,
        "bound": combined,
        "relativeGapTolerance": 0,
        "absoluteGapTolerance": 0,
    }
    report = client.verify(told, PACKAGE, request)
    assert report.ok
    assert [c.claim for c in report.not_checkable] == ["optimal: no better plan exists"]
    assert "not checkable from one plan" in report.not_checkable[0].note
    told["proof"]["bound"] = combined - 100  # a gap over the proof's own tolerances
    assert "the proof's bound is within its gap tolerances" in {
        c.claim for c in client.verify(told, PACKAGE, request).contradicted
    }


def test_a_bound_above_the_combined_objective_is_contradicted(solved):
    # The combined objective is minimized, so a bound is a lower bound (solve.mdx, "Statuses and proofs").
    client, request, result = solved
    told = copy.deepcopy(result) | {"objectiveBound": result["combinedObjective"] + 100}
    assert "objectiveBound is not above combinedObjective" in {
        c.claim for c in client.verify(told, PACKAGE, request).contradicted
    }
    told["objectiveBound"] = result["combinedObjective"] - 100
    assert client.verify(told, PACKAGE, request).ok


def test_a_bound_beside_a_null_combined_objective_is_not_compared(solved):
    # A feasible result whose combined objective is null (a selected objective's metric is null) may still carry a
    # bound; verify compares nothing against it instead of failing on the missing number.
    client, request, result = solved
    told = copy.deepcopy(result) | {"status": "feasible", "proof": None, "combinedObjective": None}
    told["objectiveBound"] = 0
    claims = {c.claim for c in client.verify(told, PACKAGE, request).checks}
    assert "objectiveBound is not above combinedObjective" not in claims


def test_verify_needs_the_request_s_definition(solved):
    client, request, result = solved
    with pytest.raises(ValueError):
        client.verify(result, PACKAGE, request | {"problemDefinition": {"id": "routing.vehicles", "version": "9.0.0"}})


def test_a_failure_without_a_solve_id_is_an_ocp_failure():
    def oversize(operation, request):
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "Failure",
            "solveId": None,
            "error": {"code": "LIMIT_EXCEEDED", "message": "too large", "retryable": False, "issues": []},
        }

    transport = type("T", (), {"call": staticmethod(oversize)})()
    with pytest.raises(OcpFailure) as raised:
        Client(transport).solve(message("SolveRequest", FEASIBLE))
    assert raised.value.code == "LIMIT_EXCEEDED"

    def other(operation, request):
        return oversize(operation, request) | {"solveId": "someone-else"}

    transport = type("T", (), {"call": staticmethod(other)})()
    with pytest.raises(ResponseMismatch):
        Client(transport).solve(message("SolveRequest", FEASIBLE))


def test_definition_for_finds_the_served_package_by_digest(server, tmp_path):
    capability = server.capability
    assert definition_for(capability, tmp_path, EXAMPLE).digest == PACKAGE.digest
    assert definition_for(capability, PACKAGE.folder).digest == PACKAGE.digest
    assert definition_for(capability, EXAMPLE / "routing.vehicles").digest == PACKAGE.digest  # as sync copies
    changed = copy.deepcopy(capability)
    changed["problemDefinition"]["digest"]["sha256"] = "0" * 64
    with pytest.raises(DefinitionNotFound, match="digest"):
        definition_for(changed, EXAMPLE)
    with pytest.raises(DefinitionNotFound, match="no definition.json of routing.vehicles@0.3.0"):
        definition_for(capability, tmp_path)


def test_definition_for_assembles_the_served_lock_from_its_base_and_parts(server):
    # No copy of the package, but the bases and parts the served lock pins (capability.mdx, "Served definition";
    # problem-definitions.mdx, "Assembly").
    package = definition_for(server.capability, ROOT / "tests/data/spec")
    assert package.digest == PACKAGE.digest and package.lock == PACKAGE.lock
    assert (package.folder / "evaluator.py").read_bytes() == (PACKAGE.folder / "evaluator.py").read_bytes()


def test_common_time_limit():
    a = {"budget": {"minTimeLimitMs": 100, "maxTimeLimitMs": 5000}}
    b = {"budget": {"maxTimeLimitMs": 2000}}
    assert common_time_limit([a, b], 3000) == 2000
    assert common_time_limit([a, b], 10) == 100
    assert common_time_limit([a, b], 1500) == 1500
    with pytest.raises(ValueError):
        common_time_limit([a, {"budget": {"maxTimeLimitMs": 50}}], 1000)


def test_selection_not_offered(server):
    capability = server.capability
    assert selection_not_offered(capability, capability["suggestedSelection"]) == []
    wrong = {
        "objectives": [{"id": "maximize_fun", "weight": 1}],
        "constraints": [{"id": "no_such_rule", "hardness": "hard"}],
    }
    assert len(selection_not_offered(capability, wrong)) == 2
    twice = copy.deepcopy(capability["suggestedSelection"])
    twice["objectives"][0]["weight"] = -1
    assert selection_not_offered(capability, twice)[0].startswith("selectionSchema:")
