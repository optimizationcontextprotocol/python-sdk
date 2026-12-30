"""Definitions assembled from parts, served with ranks: every case, the locks' combination cases among them, over
every binding; ranked selections; lexicographic values and proofs; fingerprints; a vendor part's vendor data
(selection.mdx; solve.mdx, "Ranked objectives", "Statuses and proofs", "Provenance"; problem-definitions.mdx,
"Assembly", "Vendor data"; capability.mdx, "Combined objective forms").

The definitions are the specification's `scheduling.shifts` 0.3.0 and its example `com.example/shifts-with-hours`
0.1.0, which adds a vendor part, both in `tests/data/spec/`. Every assembled definition offers `weighted_sum` and
`lexicographic`: a selection with any rank is ranked (problem-definitions.mdx, "Combined objective"). A replaying
solver (`tests/replay.py`) proposes the plan a case gives.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import ROOT
from replay import offer, replaying, server_for

from ocp_sdk import PROTOCOL_VERSION, Client, DefinitionPackage, InProcessTransport, Proposal, Server
from ocp_sdk.canonical import digest, selection_fingerprint
from ocp_sdk.client import ResponseMismatch
from ocp_sdk.extensions import ServerExtension
from ocp_sdk.http_binding import HttpTransport, running
from ocp_sdk.mcp_binding import McpTransport, running_mcp_http
from ocp_sdk.schema import core_validator, validator
from ocp_sdk.testing import below, check_solve, issues_differ, measurements_differ, request_message

SPEC = ROOT / "tests" / "data" / "spec"
SHIFTS = DefinitionPackage(SPEC / "problems/scheduling.shifts/0.3.0")
WITH_HOURS = DefinitionPackage(SPEC / "examples/definitions/com.example/shifts-with-hours/0.1.0")
PACKAGES = {"shifts": SHIFTS, "with-hours": WITH_HOURS}
REPLAY = Path(__file__).parent / "replay.py"
REST = "rest-too-short"
HOURS_KEY = "com.example/maxWeeklyHours"


def case_named(package: DefinitionPackage, name: str) -> dict[str, Any]:
    return next(c for c in package.cases() if c["name"] == name)


def message(package: DefinitionPackage, kind: str, case: dict[str, Any]) -> dict[str, Any]:
    return request_message(package, kind, case["request"], case["name"])


# Every case, over every binding ---------------------------------------------------------------------------------


@contextlib.contextmanager
def _transport(binding: str, package: DefinitionPackage):
    server = server_for(package)
    if binding == "in-process":
        yield InProcessTransport(server)
    elif binding == "http":
        with running(server) as base:
            yield HttpTransport(base)
    elif binding == "mcp":
        with McpTransport([sys.executable, str(REPLAY), str(package.folder)]) as transport:
            yield transport
    else:
        with running_mcp_http(server) as url, McpTransport(url=url) as transport:
            yield transport


@pytest.fixture(scope="module", params=["in-process", "http", "mcp", "mcp-http"])
def connect(request):
    """A client for a package's replaying server over this binding, one server per package."""
    with contextlib.ExitStack() as stack:
        clients: dict[Path, Client] = {}

        def client(package: DefinitionPackage) -> Client:
            if package.folder not in clients:
                clients[package.folder] = Client(stack.enter_context(_transport(request.param, package)))
            return clients[package.folder]

        yield client


CASES = [(name, case) for name, package in PACKAGES.items() for case in package.cases()]


@pytest.mark.parametrize(("name", "case"), CASES, ids=[f"{n}-{c['name']}" for n, c in CASES])
def test_every_case(connect, name, case):
    package = PACKAGES[name]
    client = connect(package)
    expected = case["expected"]
    if case["layer"] == "problem_definition_input":
        result = client.validate(message(package, "ValidateRequest", case))
    else:
        result = client.evaluate(message(package, "EvaluateRequest", case))
        if expected["valid"]:
            assert measurements_differ(package, expected, result, case["request"]) is None
    assert result["valid"] is expected["valid"]
    assert issues_differ(expected["issues"], result["issues"]) is None
    solved = client.solve(message(package, "SolveRequest", case))
    if case["layer"] == "problem_definition_input" and not expected["valid"]:
        assert solved["termination"] == "invalid_request" and solved["provenance"]["fingerprints"]["selection"] is None
    elif solved["solution"] is not None:
        check_solve(package, solved, case["request"]["input"])
        applied = solved["appliedSelection"]  # a case's request is an applied selection, defaults written out
        assert [applied["objectives"], applied["constraints"]] == [
            case["request"][k] for k in ("objectives", "constraints")
        ]


def test_the_locks_combination_cases_are_among_them():
    combined = {(n, c["name"]) for n, c in CASES if c.get("package", {}).get("kind") == "lock"}
    assert {
        ("shifts", "ranked"),
        ("shifts", "ranked-without-a-rank"),
        ("shifts", "instance-id-in-two-parts"),
    } <= combined
    assert ("with-hours", "vendor-part-with-every-part") in combined


# Ranks and resolutions in the selection ---------------------------------------------------------------------------


def _issues(server: Server, request: dict[str, Any]) -> list[tuple[str, str]]:
    answer = server.handle("validate", request)
    return sorted((i["code"], i["path"]) for i in answer["issues"])


def test_a_ranked_selection_needs_every_rank_and_resolution():
    server, case = server_for(SHIFTS), case_named(SHIFTS, "ranked")
    request = message(SHIFTS, "ValidateRequest", case)
    for name in ("rank", "resolution"):
        request["objectives"][0].pop(name)
    found = _issues(server, request)
    assert found == [("UNSUPPORTED_SELECTION", "/objectives/0")]  # one at the item, though both are missing
    applied = case["request"] | {"objectives": request["objectives"]}
    evaluator = SHIFTS.evaluate({k: v for k, v in applied.items() if k != "solution"})
    assert sorted((i["code"], i["path"]) for i in evaluator["issues"]) == found  # the Evaluator says the same


def test_a_resolution_without_ranks_is_an_issue_at_the_field():
    server, case = server_for(SHIFTS), case_named(SHIFTS, "weighted-sum-of-every-part")
    request = message(SHIFTS, "ValidateRequest", case)
    request["objectives"][1]["resolution"] = 10
    assert _issues(server, request) == [("UNSUPPORTED_SELECTION", "/objectives/1/resolution")]


def test_a_hard_instance_with_a_rank_is_an_invalid_request():
    request = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "ranked"))
    request["constraints"][0]["rank"] = 1
    answer = server_for(SHIFTS).handle("validate", request)
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "INVALID_REQUEST"
    # Where a JSON Schema validator reports a member its object does not allow (selection.mdx).
    assert issues_differ([{"code": "INVALID_DATA", "path": "/constraints/0/rank"}], answer["error"]["issues"]) is None


def test_a_server_without_lexicographic_answers_ranks_at_the_first_rank():
    server = server_for(SHIFTS, lexicographic=False)
    assert server.capability["combinedObjectiveForms"] == ["weighted_sum"]
    assert server_for(SHIFTS).capability["combinedObjectiveForms"] == ["weighted_sum", "lexicographic"]
    request = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "ranked"))
    assert _issues(server, request) == [("UNSUPPORTED_SELECTION", "/objectives/0/rank")]
    request["objectives"] = []  # the first rank is then a soft instance's
    assert _issues(server, request) == [("UNSUPPORTED_SELECTION", "/constraints/4/rank")]


def test_validation_lists_every_issue_of_the_selection():
    case = case_named(SHIFTS, "ranked")
    request = message(SHIFTS, "ValidateRequest", case)
    request["objectives"][0]["id"] = "com.example/unknown"
    request["objectives"][1].pop("resolution")
    request["constraints"][2]["instanceId"] = request["constraints"][1]["id"]  # min_rest's instance ID
    request["constraints"][4].pop("rank")
    assert _issues(server_for(SHIFTS), request) == [
        ("DUPLICATE_ID", "/constraints/2"),
        ("UNSUPPORTED_SELECTION", "/constraints/4"),
        ("UNSUPPORTED_SELECTION", "/objectives/0/id"),
        ("UNSUPPORTED_SELECTION", "/objectives/1"),
    ]


def test_the_definitions_checks_run_after_selections_rules_and_not_after_a_broken_schema():
    # validate.mdx, "Rules": Selection's rules read no input, so the definition's checks still run after a repeated
    # ID; a selection that breaks a schema, such as an unknown ID, gets the first step's issues and no others.
    request = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "labor-cost-without-hourly-cost"))
    request["objectives"].append(copy.deepcopy(request["objectives"][0]))
    server = server_for(SHIFTS)
    assert _issues(server, request) == [
        ("DUPLICATE_ID", "/objectives/1"),
        ("MISSING_REQUIRED_DATA", "/input/employees/1/hourlyCost"),
    ]
    request["constraints"] = [{"id": "com.example/unknown", "hardness": "hard"}]
    assert _issues(server, request) == [
        ("DUPLICATE_ID", "/objectives/1"),
        ("UNSUPPORTED_SELECTION", "/constraints/0/id"),
    ]


def test_the_definitions_checks_leave_a_repeated_item_out_and_keep_the_requests_paths():
    # problem-definitions.mdx, "Assembly": a repeated instance ID is DUPLICATE_ID at the second item, which later
    # checks leave out; the issues of the items after it keep their paths in the request.
    request = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "scope-names-unknown-employee"))
    first = {"id": "min_rest", "instanceId": "a", "hardness": "hard", "parameters": {"minutes": 600}}
    request["constraints"] = [first, copy.deepcopy(first), request["constraints"][0]]
    assert _issues(server_for(SHIFTS), request) == [
        ("DUPLICATE_ID", "/constraints/1"),
        ("UNKNOWN_REFERENCE", "/constraints/2/parameters/employees/0"),
    ]


def test_a_refused_time_limit_holds_back_nothing_and_a_broken_solution_does():
    # validate.mdx, "Rules": no definition check reads the budget; a solution's schema holds back the second step.
    case = case_named(SHIFTS, "labor-cost-without-hourly-cost")
    server = server_for(SHIFTS)
    request = message(SHIFTS, "ValidateRequest", case) | {"budget": {"timeLimitMs": 60001}}
    assert _issues(server, request) == [
        ("MISSING_REQUIRED_DATA", "/input/employees/1/hourlyCost"),
        ("UNSUPPORTED_SELECTION", "/budget/timeLimitMs"),
    ]
    request = message(
        SHIFTS, "EvaluateRequest", case | {"request": case["request"] | {"solution": {"schedule": "none"}}}
    )
    answer = server.handle("evaluate", request)
    assert [(i["code"], i["path"]) for i in answer["issues"]] == [("INVALID_DATA", "/solution/schedule")]


def test_the_selection_schema_follows_the_forms():
    ranked = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "ranked"))
    unranked = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "weighted-sum-of-every-part"))
    partly = message(SHIFTS, "ValidateRequest", case_named(SHIFTS, "ranked-without-a-rank"))

    def accepts(server: Server, request: dict[str, Any]) -> bool:
        selection = {"objectives": request["objectives"], "constraints": request["constraints"]}
        return validator(server.capability["selectionSchema"]).is_valid(selection)

    both, plain = server_for(SHIFTS), server_for(SHIFTS, lexicographic=False)
    assert accepts(both, ranked) and accepts(both, unranked) and not accepts(both, partly)
    assert accepts(plain, unranked) and not accepts(plain, ranked)


# Lexicographic values and proofs ------------------------------------------------------------------------------------


def _solve(package: DefinitionPackage, name: str, **claims: Any) -> dict[str, Any]:
    return server_for(package, **claims).handle("solve", message(package, "SolveRequest", case_named(package, name)))


def test_a_ranked_optimum_is_judged_rank_by_rank():
    value = _solve(SHIFTS, "ranked")["combinedObjective"]
    assert value == [1600.0, 11.0]
    optimal = _solve(SHIFTS, "ranked", claim="optimal", bound=[1600.0, 11.0 - 1e-12])
    assert optimal["status"] == "optimal" and optimal["proof"]["bound"] == [1600.0, 11.0 - 1e-12]
    # A bound may stop early; a rank without a bound item has no known gap, so it is not optimal.
    short = _solve(SHIFTS, "ranked", claim="optimal", bound=[1600.0])
    assert short["status"] == "feasible" and short["objectiveBound"] == [1600.0]
    # Item 2 bounds rank 2 among the plans equal on rank 1, this plan among them: 12 is beaten by its 11.
    beaten = _solve(SHIFTS, "ranked", claim="optimal", bound=[1500.0, 12.0])
    assert beaten["status"] == "feasible" and beaten["objectiveBound"] is None
    gap = _solve(SHIFTS, "ranked", claim="optimal", bound=[1600.0, 10.0], relative_gap_tolerance=1e-4)
    assert gap["status"] == "feasible" and gap["objectiveBound"] == [1600.0, 10.0]
    within = _solve(SHIFTS, "ranked", claim="optimal", bound=[1600.0, 10.0], absolute_gap_tolerance=1)
    assert within["status"] == "optimal"  # rank 2's gap, 1, is at most the absolute gap tolerance
    # The report's objective is the plan's list; one a bucket off where no raw value is near an edge is not.
    reported = _solve(SHIFTS, "ranked", claim="optimal", objective=[1600.0, 11.0], bound=[1600.0, 11.0])
    assert reported["status"] == "optimal" and reported["proof"]["objective"] == [1600.0, 11.0]
    off = _solve(SHIFTS, "ranked", claim="optimal", objective=[1700.0, 11.0], bound=[1600.0, 11.0])
    assert off["status"] == "feasible" and off["proof"] is None


def test_a_plan_whose_combined_objective_is_null_is_never_optimal():
    # problem-definitions.mdx, "Combined objective": a selected objective's metric without a value leaves the
    # combined objective null, and solve.mdx, "Statuses and proofs": such a result is feasible at best.
    for name, bound in (("ranked", [1600.0, 11.0]), ("weighted-sum-of-every-part", None)):
        server = server_for(SHIFTS, claim="optimal", bound=bound or _solve(SHIFTS, name)["combinedObjective"])
        measure = server._measure
        server._measure = lambda *args, measure=measure: {**measure(*args), "combinedObjective": None}
        result = server.handle("solve", message(SHIFTS, "SolveRequest", case_named(SHIFTS, name)))
        assert result["status"] == "feasible" and result["proof"] is None and result["combinedObjective"] is None
        assert any("combined objective is null" in note for note in result["provenance"]["limitations"])
        assert core_validator("SolveResult").is_valid(result)
        optimal = {
            **result,
            "status": "optimal",
            "proof": {
                "claim": "optimal",
                "kind": "solver_reported",
                "objective": 0,
                "bound": 0,
                "relativeGapTolerance": 0,
                "absoluteGapTolerance": 0,
            },
        }
        assert not core_validator("SolveResult").is_valid(optimal)


def test_a_ranked_list_agrees_by_its_raw_values_at_a_bucket_edge():
    # solve.mdx, "Ranked objectives", "Agreement": labor cost 1600 - 1.7e-6 is in bucket 15 (1500), but within the
    # metric's tolerance (1e-9 relative) of a value in bucket 16, so a list with 1600 agrees as well.
    case = case_named(SHIFTS, "ranked")
    applied = {k: case["request"][k] for k in ("objectives", "constraints")}
    evaluated = copy.deepcopy(case["expected"])
    evaluated["metrics"][0]["value"] = 1600 - 1.7e-6
    evaluated["combinedObjective"] = [1500.0, 11.0]
    assert SHIFTS.ranked_agrees([1500.0, 11.0], applied, evaluated)
    assert SHIFTS.ranked_agrees([1600.0, 11.0], applied, evaluated)
    assert not SHIFTS.ranked_agrees([1700.0, 11.0], applied, evaluated)
    assert not SHIFTS.ranked_agrees([1600.0, 12.0], applied, evaluated)
    evaluated["metrics"][0]["value"] = 1628.0  # far from an edge: only the evaluator's own list
    evaluated["combinedObjective"] = [1600.0, 11.0]
    assert not SHIFTS.ranked_agrees([1700.0, 11.0], applied, evaluated)


def test_a_metric_with_parameters_has_an_entry_for_each_set():
    # problem-definitions.mdx, "Modules", "Metric parameters": measured once for each different set of parameters
    # its objectives give, each its own entry; an objective's value is its own set's. No published metric has any.
    package = DefinitionPackage(SHIFTS.folder)
    metric = package.definition["metrics"][0]  # labor_cost, minimize_labor_cost's metric
    metric["parametersSchema"] = {"type": "object", "properties": {"premium": {"type": "number", "default": 0}}}
    objective = {"id": "minimize_labor_cost", "weight": 1, "parameters": {"scale": 1, "premium": 2}}
    assert package.objective_metric(objective) == ("labor_cost", '{"premium":2}')
    assert package.objective_metric(objective | {"parameters": {"scale": 1}}) == ("labor_cost", '{"premium":0}')
    one, two = (
        {"id": "labor_cost", "parameters": {"premium": p}, "value": v, "reason": None} for p, v in ((0, 1), (2, 3))
    )
    expected = {"combinedObjective": 1.0, "metrics": [one, two], "constraints": []}
    selection = {"objectives": [], "constraints": []}
    assert measurements_differ(package, expected, copy.deepcopy(expected), selection) is None
    swapped = copy.deepcopy(expected) | {"metrics": [one | {"value": 3.0}, two | {"value": 1.0}]}
    assert measurements_differ(package, expected, swapped, selection) is not None


def test_lists_compare_lexicographically_on_the_ranks_both_have():
    # solve.mdx, "Ranked objectives"; the solve progress extension, "Ranked lists".
    tol = {"absolute": 1e-9, "relative": 1e-9}
    assert below([9.0, 100.0], [10.0], tol) and not below([10.0], [9.0, 100.0], tol)
    assert not below([10.0], [10.0, 5.0], tol) and not below([10.0, 5.0], [10.0], tol)
    assert below([10.0, 4.0], [10.0, 5.0], tol) and not below([10.0, 5.0 - 1e-12], [10.0, 5.0], tol)
    assert below([10.0, 6.0], [11.0, 0.0], tol)  # the first item that differs decides
    assert below(1.0, 2.0, tol) and not below(2.0, 2.0 + 1e-12, tol)


def test_ranks_need_not_be_consecutive():
    # solve.mdx, "Ranked objectives": item i is the i-th distinct rank used, in increasing order.
    case = case_named(SHIFTS, "ranked")
    request = copy.deepcopy(case["request"])
    for item in request["objectives"] + request["constraints"]:
        if "rank" in item:
            item["rank"] *= 10
    applied = {k: request[k] for k in ("objectives", "constraints")}
    evaluated = SHIFTS.evaluate(request)
    assert evaluated["combinedObjective"] == case["expected"]["combinedObjective"] == [1600.0, 11.0]
    assert SHIFTS.ranked_agrees([1600.0, 11.0], applied, evaluated)


CONFLICT = {
    "kind": "conflict_set",
    "checker": {"id": "com.example/shifts-enumeration", "version": "1.0.0", "digest": {"sha256": "ab" * 32}},
}


def test_a_conflict_set_of_hard_instances_proves_infeasible():
    # The plan breaks min_rest, a hard instance: not feasible, so an infeasible claim can stand.
    proof = CONFLICT | {"data": {"instances": ["min_rest"], "minimal": True}}
    answer = _solve(SHIFTS, REST, claim="infeasible", certificate=proof)
    assert answer["status"] == "infeasible" and answer["proof"] == {"claim": "infeasible", **proof}
    report = Client(InProcessTransport(server_for(SHIFTS))).verify(
        answer, SHIFTS, message(SHIFTS, "SolveRequest", case_named(SHIFTS, REST))
    )
    assert report.ok and any("conflict set" in c.claim and c.verdict == "confirmed" for c in report.checks)
    assert any("shifts-enumeration 1.0.0 (sha256 abababababab)" in c.note for c in report.not_checkable)


def test_a_conflict_set_from_a_server_that_does_not_list_the_kind_is_left_out():
    # capability.mdx, "Certificate kinds"; solve.mdx, "A certificate the server cannot carry".
    proof = CONFLICT | {"data": {"instances": ["min_rest"], "minimal": True}}
    plain = dataclasses.replace(offer(SHIFTS), conflict_sets=False)
    server = Server(SHIFTS, plain, replaying(SHIFTS, claim="infeasible", certificate=proof))
    assert server.capability["certificateKinds"] == []
    answer = server.handle("solve", message(SHIFTS, "SolveRequest", case_named(SHIFTS, REST)))
    assert answer["status"] == "infeasible" and answer["proof"] == {"claim": "infeasible", "kind": "solver_reported"}


def test_a_conflict_set_that_names_no_hard_instance_of_the_selection_is_not_reported():
    proof = CONFLICT | {"data": {"instances": ["coverage"], "minimal": False}}
    answer = _solve(SHIFTS, REST, claim="infeasible", certificate=proof)
    assert answer["status"] == "unknown" and answer["proof"] is None
    assert any("not hard instances" in n for n in answer["provenance"]["limitations"])


class Drat(ServerExtension):
    """An extension that defines a vendor's certificate kind (solve.mdx, "Statuses and proofs")."""

    id, version, certificate_kinds = "com.example/drat-proofs", "1.0.0", ("com.example/drat",)


def solver_none(task: Any) -> Proposal:
    return Proposal(None, "completed")


def test_a_vendor_certificate_passes_through_its_extension_and_a_malformed_one_is_the_solvers_error():
    checker = {"id": "com.example/drat-trim", "version": "2", "digest": {"sha256": "cd" * 32}}
    proof = {"kind": "com.example/drat", "checker": checker, "data": {}}
    request = message(SHIFTS, "SolveRequest", case_named(SHIFTS, REST))

    def solved(certificate: dict[str, Any], *extensions: ServerExtension) -> dict[str, Any]:
        solver = replaying(SHIFTS, claim="infeasible", certificate=certificate)
        return Server(SHIFTS, offer(SHIFTS), solver, extensions=extensions).handle("solve", request)

    answer = solved(proof, Drat())
    assert answer["status"] == "infeasible" and answer["proof"]["kind"] == "com.example/drat"
    assert Server(SHIFTS, offer(SHIFTS), solver_none, extensions=[Drat()]).capability["certificateKinds"] == [
        "conflict_set",
        "com.example/drat",
    ]
    # A kind the capability does not list: the claim is the solver's own report, the certificate left out (solve.mdx,
    # "Statuses and proofs", "A certificate the server cannot carry").
    answer = solved(proof)
    assert answer["status"] == "infeasible" and answer["proof"] == {"claim": "infeasible", "kind": "solver_reported"}
    assert any("com.example/drat is left out" in n for n in answer["provenance"]["limitations"])
    answer = solved({"kind": "solver_reported"}, Drat())
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"
    unpinned = {"kind": "com.example/drat", "checker": {"id": "com.example/drat-trim", "version": "2"}, "data": {}}
    answer = solved(unpinned, Drat())  # a checker names its digest
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"


# Fingerprints ---------------------------------------------------------------------------------------------------


def test_fingerprints_are_the_input_and_the_selection_and_the_definitions_is_its_digest():
    case = case_named(SHIFTS, "ranked")
    answer = _solve(SHIFTS, "ranked")
    assert answer["problemDefinition"]["digest"] == {"sha256": SHIFTS.digest}
    assert answer["provenance"]["fingerprints"] == {
        "input": digest(case["request"]["input"]),
        "selection": selection_fingerprint(answer["appliedSelection"]),
    }
    refused = _solve(SHIFTS, "labor-cost-without-hourly-cost")
    assert refused["appliedSelection"] is None and refused["provenance"]["fingerprints"]["selection"] is None


def test_the_capability_lists_each_version_with_its_lock():
    capability = server_for(SHIFTS).capability
    (listed,) = capability["problemDefinitions"]
    assert listed == {k: capability["problemDefinition"][k] for k in ("id", "version", "digest", "lock")}


def test_the_client_refuses_a_result_whose_fingerprints_do_not_match():
    server = server_for(SHIFTS)

    class Tampering:
        def call(self, operation, sent):
            answer = server.handle(operation, sent)
            if operation == "solve":
                answer["provenance"]["fingerprints"]["selection"] = {"sha256": "0" * 64}
            if operation == "get_capability":
                answer["problemDefinitions"][0]["lock"] = copy.deepcopy(answer["problemDefinitions"][0]["lock"])
                answer["problemDefinitions"][0]["lock"]["title"] = "changed"
            return answer

    client = Client(Tampering())
    with pytest.raises(ResponseMismatch, match="fingerprints.selection"):
        client.solve(message(SHIFTS, "SolveRequest", case_named(SHIFTS, "ranked")))
    with pytest.raises(ResponseMismatch, match="problemDefinitions"):
        client.get_capability()


# A vendor part's vendor data ----------------------------------------------------------------------------------------


def test_the_solver_sees_a_vendor_parts_key_only_while_the_part_is_selected():
    seen: list[dict[str, Any]] = []

    def solve(task):
        seen.append(copy.deepcopy(task.input))
        return Proposal(None, "completed")

    server = Server(WITH_HOURS, server_for(WITH_HOURS).offer, solve)
    case = next(c for c in WITH_HOURS.cases() if c["request"]["constraints"] and "solution" in c["request"])
    request = message(WITH_HOURS, "SolveRequest", case)
    for employee in request["input"]["employees"]:
        employee["vendorData"] = {HOURS_KEY: 40, "org.example/other": 1}
    request["constraints"] = [{"id": "coverage", "hardness": "hard"}]
    server.handle("solve", request)
    selected = copy.deepcopy(request) | {"solveId": "with-the-part"}
    selected["constraints"].append(
        {"id": "com.example/max_hours_per_week", "hardness": "hard", "parameters": {"hours": 48}}
    )
    server.handle("solve", selected)
    assert all("vendorData" not in e for e in seen[0]["employees"])
    assert all(e["vendorData"] == {HOURS_KEY: 40} for e in seen[1]["employees"])


def test_a_keys_schema_applies_only_while_a_part_that_reads_it_is_selected():
    case = case_named(WITH_HOURS, "limit-not-a-number")
    server = server_for(WITH_HOURS)
    request = message(WITH_HOURS, "ValidateRequest", case)
    assert _issues(server, request) == [("INVALID_DATA", "/input/employees/0/vendorData/com.example~1maxWeeklyHours")]
    request["constraints"] = []  # the reader left out: the value is opaque
    assert _issues(server, request) == []


def test_get_input_schema_lists_a_key_required_when_read(tmp_path):
    folder = tmp_path / "with-hours"
    shutil.copytree(WITH_HOURS.folder, folder)
    definition = json.loads((folder / "definition.json").read_text(encoding="utf-8"))
    definition["vendorData"][0]["requiredWhenRead"] = True
    (folder / "definition.json").write_text(json.dumps(definition), encoding="utf-8")
    package = DefinitionPackage(folder)
    server = server_for(package)
    reader = [{"id": "com.example/max_hours_per_week", "hardness": "hard", "parameters": {"hours": 48}}]
    base = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "GetInputSchemaRequest",
        "problemDefinition": package.reference,
    }
    plain = server.handle("get_input_schema", base | {"objectives": [], "constraints": []})
    read = server.handle("get_input_schema", base | {"objectives": [], "constraints": reader})
    path = "/input/employees/-/vendorData/com.example~1maxWeeklyHours"
    assert path in {f["path"] for f in read["requiredFields"]} and path not in {
        f["path"] for f in plain["requiredFields"]
    }
    slot = read["inputSchema"]["properties"]["employees"]["items"]["properties"]["vendorData"]
    assert slot["required"] == [HOURS_KEY] and slot["properties"][HOURS_KEY] == {"type": "number", "minimum": 0}
