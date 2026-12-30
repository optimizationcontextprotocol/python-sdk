"""The server's checks, measurements and status decisions, in process."""

from __future__ import annotations

import copy
import json
import time

import pytest
from conftest import CASES, FEASIBLE, PACKAGE, REFERENCE, example, message

from ocp_sdk import PROTOCOL_VERSION, Offer, Proposal, Server
from ocp_sdk.canonical import sha256 as canonical_sha256
from ocp_sdk.schema import core_errors

OVER_WEIGHT = next(c for c in CASES if c["name"] == "route-over-weight-capacity")


def solve_request(**changes):
    request = message("SolveRequest", FEASIBLE)
    request.update(changes)
    return request


def fixed(proposal: Proposal, **offer):
    """A server whose solver always proposes `proposal`."""
    return Server(example.PACKAGE, Offer(**{**example.OFFER.__dict__, **offer}), lambda task: copy.deepcopy(proposal))


def plan(case=FEASIBLE):
    return copy.deepcopy(case["request"]["solution"])


# Capability ---------------------------------------------------------------------------------------------------


def test_capability_serves_the_definition_and_its_digest(server):
    capability = server.handle("get_capability", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"})
    assert core_errors("GetCapabilityResult", capability) == []
    served = capability["problemDefinition"]
    # A definition assembled from a lock: its digest is the lock's RFC 8785 SHA-256, and the lock is served with it
    # (problem-definitions.mdx, "Digest"; capability.mdx, "Served definition").
    lock = json.loads((example.PACKAGE / "lock.json").read_text(encoding="utf-8"))
    assert served["lock"] == lock
    assert served["digest"] == {"sha256": canonical_sha256(lock)}
    assert served["digest"] == PACKAGE.definition["lock"]["digest"]
    assert served["inputSchema"] == PACKAGE.definition["inputSchema"]
    assert served["solutionSchema"] == PACKAGE.definition["solutionSchema"]
    assert capability["jobs"] == {
        "access": "anyone_with_job_id",
        "retentionSeconds": capability["jobs"]["retentionSeconds"],
        "maxUnfinishedPerCaller": capability["jobs"]["maxUnfinishedPerCaller"],
        "keptAcrossRestart": False,
    }


def test_a_capability_the_sdk_cannot_keep_is_refused():
    with pytest.raises(ValueError, match="does not define"):
        Server(example.PACKAGE, Offer(**{**example.OFFER.__dict__, "objectives": ["acme.example/x"]}), example.solve)
    bad = {"objectives": [], "constraints": [{"id": "shifts", "hardness": "soft", "weight": 1}]}
    with pytest.raises(ValueError, match="suggested_selection"):
        Server(
            example.PACKAGE,
            Offer(
                **{
                    **example.OFFER.__dict__,
                    "suggested_selection": bad,
                    "constraints": [example.OFFER.constraints[3].__class__("shifts")],
                }
            ),
            example.solve,
        )


def test_an_empty_limitation_is_refused_and_an_empty_note_left_out():
    # schema.mdx: every `limitations` item is Text, never empty.
    with pytest.raises(ValueError, match="the capability is not valid"):
        Server(example.PACKAGE, Offer(**{**example.OFFER.__dict__, "limitations": [""]}), example.solve)

    def noted(task):
        proposal = example.solve(task)
        proposal.notes = ["", "Stopped early"]
        return proposal

    answer = Server(example.PACKAGE, example.OFFER, noted).handle("solve", solve_request())
    assert answer["kind"] == "SolveResult" and "Stopped early" in answer["provenance"]["limitations"]
    assert "" not in answer["provenance"]["limitations"]


# Failures: calls that cannot be answered ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"kind": "ValidateRequest"}, "INVALID_REQUEST"),
        ({"extra": 1}, "INVALID_REQUEST"),
        ({"budget": {"timeLimitMs": 2**60}}, "INVALID_REQUEST"),
        ({"protocolVersion": "9.9.9"}, "VERSION_MISMATCH"),
        ({"problemDefinition": {"id": "routing.vehicles", "version": "0.2.0"}}, "VERSION_MISMATCH"),
        (
            {"extensions": {"com.example/x": {"version": "1", "required": True, "value": None}}},
            "UNSUPPORTED_EXTENSION",
        ),
        (  # a key that is not an identifier (basic/extensions.mdx)
            {"extensions": {"colors": {"version": "1", "required": False, "value": None}}},
            "INVALID_REQUEST",
        ),
        ({"solveParameters": {"note": "\ud800"}}, "INVALID_REQUEST"),  # not I-JSON: a lone surrogate
        ({"solveParameters": {"\ufdd0": 1}}, "INVALID_REQUEST"),  # not I-JSON: a noncharacter, as a key
    ],
)
def test_a_call_that_cannot_be_answered_is_a_failure(server, change, code):
    answer = server.handle("solve", solve_request(**change))
    assert answer["kind"] == "Failure" and answer["error"]["code"] == code
    assert answer["solveId"] == FEASIBLE["name"] + "-SolveRequest"


def test_a_constraint_selected_twice_is_an_issue_in_the_result(server):
    request = solve_request()
    request["constraints"].append(copy.deepcopy(request["constraints"][0]))
    answer = server.handle("solve", request)
    assert answer["kind"] == "SolveResult" and answer["termination"] == "invalid_request"
    assert [i["code"] for i in answer["issues"]] == ["DUPLICATE_ID"]


def test_a_time_limit_outside_the_budget_is_an_issue_in_the_result(server):
    answer = server.handle("solve", solve_request(budget={"timeLimitMs": 60001}))
    assert answer["kind"] == "SolveResult" and answer["termination"] == "invalid_request"
    assert answer["issues"] == [
        {"code": "UNSUPPORTED_SELECTION", "path": "/budget/timeLimitMs", "message": answer["issues"][0]["message"]}
    ]
    assert not server.handle("validate", message("ValidateRequest", FEASIBLE) | {"budget": {"timeLimitMs": 60001}})[
        "valid"
    ]


def test_evaluate_needs_no_solve_id(server):
    request = message("EvaluateRequest", FEASIBLE)
    request.pop("solveId")
    request["solution"] = server.handle("solve", solve_request())["solution"]
    answer = server.handle("evaluate", request)
    assert answer["kind"] == "EvaluateResult" and answer["solveId"] is None and answer["valid"]


def test_an_optional_unknown_extension_is_ignored(server):
    extension = {"com.example/colors": {"version": "1", "required": False, "value": {}}}
    assert server.handle("validate", message("ValidateRequest", FEASIBLE) | {"extensions": extension})["valid"]


def test_an_operation_not_offered_is_not_found():
    direct_only = fixed(Proposal(None, "completed"), job_support="forbidden")
    assert direct_only.handle("start_solve_job", solve_request())["error"]["code"] == "NOT_FOUND"
    jobs_only = fixed(Proposal(None, "completed"), job_support="required")
    assert jobs_only.handle("solve", solve_request())["error"]["code"] == "NOT_FOUND"


def test_a_message_that_is_not_an_object_is_an_invalid_request(server):
    assert server.handle("validate", [1, 2])["error"]["code"] == "INVALID_REQUEST"


# Issues: problems with the request's content ------------------------------------------------------------------


def test_get_input_schema_requires_what_the_selection_needs(server):
    request = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "GetInputSchemaRequest",
        "problemDefinition": REFERENCE,
        "objectives": [{"id": "minimize_total_distance", "weight": 1}, {"id": "minimize_vehicles_used", "weight": 1}],
        "constraints": [{"id": "volume_capacity", "hardness": "hard"}],
    }
    answer = server.handle("get_input_schema", request)
    assert answer["valid"] and answer["appliedSelection"]["objectives"][0]["parameters"] == {"scale": 1}
    paths = {f["path"] for f in answer["requiredFields"]}
    assert {"/input/visits/-/demand/volume", "/input/vehicles/-/capacity/volume"} <= paths
    visit = answer["inputSchema"]["properties"]["visits"]["items"]["properties"]["demand"]
    assert "volume" in visit["required"]
    assert "$id" not in answer["inputSchema"]
    assert "TimeWindow" in answer["inputSchema"]["$defs"]  # standalone: Core types copied in
    assert {f["path"] for f in answer["recommendedFields"]} == {
        "/objectives/0/parameters/scale",
        "/objectives/1/parameters/scale",
    }


def test_get_input_schema_reports_a_selection_not_offered(server):
    request = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "GetInputSchemaRequest",
        "problemDefinition": REFERENCE,
        "objectives": [{"id": "maximize_fun", "weight": 1}],
        "constraints": [],
    }
    answer = server.handle("get_input_schema", request)
    assert answer["valid"] is False and answer["inputSchema"] is None
    assert answer["issues"][0] == {
        "code": "UNSUPPORTED_SELECTION",
        "path": "/objectives/0/id",
        "message": "Objective maximize_fun is not offered",
    }


def test_hardness_and_solve_parameters_outside_the_capability_are_issues():
    server = fixed(
        Proposal(None, "completed"),
        constraints=[example.ConstraintOffer("weight_capacity")],
        suggested_selection={"objectives": [], "constraints": []},
    )
    request = solve_request(
        constraints=[{"id": "weight_capacity", "hardness": "soft", "weight": 1}], solveParameters={"seed": 3}
    )
    answer = server.handle("solve", request)
    assert answer["termination"] == "invalid_request"
    assert {i["path"] for i in answer["issues"]} == {"/constraints/0/hardness", "/solveParameters"}


# Judging what a solver proposes -------------------------------------------------------------------------------


def test_a_proven_optimum_is_reported_with_its_proof():
    # A gap within the solver's stated gap tolerance (1%): the bound below the objective is the gap.
    proposal = Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16400, relative_gap_tolerance=0.01)
    answer = fixed(proposal).handle("solve", solve_request())
    assert answer["status"] == "optimal"
    assert answer["proof"] == {
        "claim": "optimal",
        "kind": "solver_reported",
        "objective": 16500,
        "bound": 16400,
        "relativeGapTolerance": 0.01,
        "absoluteGapTolerance": 0.0,
    }
    assert not any(n.startswith("The solver claimed") for n in answer["provenance"]["limitations"])


def test_a_bound_a_last_digit_off_its_objective_is_the_same_value():
    # Above the objective, but within the agreement tolerance (absolute 1e-6): no gap, and not beaten.
    proposal = Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16500 + 5e-7)
    answer = fixed(proposal).handle("solve", solve_request())
    assert answer["status"] == "optimal" and answer["objectiveBound"] == 16500 + 5e-7


def test_an_optimal_claim_takes_the_evaluators_objective_when_the_solver_gives_none():
    answer = fixed(Proposal(plan(), "completed", claim="optimal", bound=16500)).handle("solve", solve_request())
    assert answer["status"] == "optimal" and answer["proof"]["objective"] == answer["combinedObjective"] == 16500


def test_a_gap_over_its_tolerances_is_feasible_with_its_bound_and_a_note():
    proposal = Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16400, relative_gap_tolerance=1e-4)
    answer = fixed(proposal).handle("solve", solve_request())
    assert answer["status"] == "feasible" and answer["proof"] is None and answer["objectiveBound"] == 16400
    (note,) = [n for n in answer["provenance"]["limitations"] if n.startswith("The solver claimed optimal")]
    assert "gap tolerances" in note and "16400" in note


def test_a_bound_the_plan_beats_is_dropped_and_said():
    proposal = Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16600)
    answer = fixed(proposal).handle("solve", solve_request())
    assert answer["status"] == "feasible" and answer["objectiveBound"] is None
    (note,) = [n for n in answer["provenance"]["limitations"] if n.startswith("The solver claimed optimal")]
    assert "16600 is beaten by" in note


@pytest.mark.parametrize(
    "proposal",
    [
        Proposal(None, "time_limit", claim="optimal", objective=16500, bound=16500),  # no plan
        Proposal(plan(), "time_limit", claim="optimal", objective=16500, bound=16500),  # stopped at a limit
        Proposal(plan(), "completed", claim="optimal", objective=15000, bound=15000),  # not the definition's value
        Proposal(plan(), "completed", claim="optimal", objective=16500),  # no bound
        Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16400),  # gap over its tolerances
        Proposal(plan(), "completed", claim="optimal", objective=16500, bound=16400, absolute_gap_tolerance=50),
    ],
)
def test_an_optimal_claim_the_evaluation_does_not_support_is_not_reported(proposal):
    answer = fixed(proposal).handle("solve", solve_request())
    assert answer["status"] in ("feasible", "unknown") and answer["proof"] is None
    assert any(n.startswith("The solver claimed optimal") for n in answer["provenance"]["limitations"])


def test_an_optimal_claim_with_a_certificate_the_server_cannot_carry_and_no_bound_is_feasible():
    # solve.mdx, "A certificate the server cannot carry": without a bound the optimality report cannot be made.
    checker = {"id": "com.example/check", "version": "1", "digest": {"sha256": "cd" * 32}}
    certificate = {"kind": "com.example/dual", "checker": checker, "data": {}}
    answer = fixed(Proposal(plan(), "completed", claim="optimal", objective=16500, certificate=certificate)).handle(
        "solve", solve_request()
    )
    assert answer["kind"] == "SolveResult" and answer["status"] == "feasible" and answer["proof"] is None
    limitations = answer["provenance"]["limitations"]
    assert any("com.example/dual is left out" in n for n in limitations)
    assert any(n.startswith("The solver claimed optimal") and "no bound" in n for n in limitations)


def test_a_bound_better_than_the_plan_is_dropped():
    answer = fixed(Proposal(plan(), "completed", bound=99999)).handle("solve", solve_request())
    assert answer["status"] == "feasible" and answer["objectiveBound"] is None


def test_an_infeasible_claim_with_a_feasible_plan_is_reported_feasible():
    answer = fixed(Proposal(plan(), "completed", claim="infeasible")).handle("solve", solve_request())
    assert answer["status"] == "feasible" and answer["proof"] is None
    assert any(n.startswith("The solver claimed infeasible") for n in answer["provenance"]["limitations"])


def test_a_hard_instance_the_evaluator_did_not_measure_is_not_kept():
    server = fixed(Proposal(None, "completed"))
    applied = {
        "constraints": [
            {"id": "weight_capacity", "instanceId": "weight_capacity", "hardness": "hard"},
            {"id": "shifts", "instanceId": "shifts", "hardness": "hard"},
        ]
    }
    measured = [
        {
            "id": "shifts",
            "instanceId": "shifts",
            "violation": 0,
        }
    ]
    assert server._keeps_hard(applied, []) is False
    assert server._keeps_hard(applied, measured) is False


def test_a_plan_breaking_a_hard_constraint_is_never_feasible():
    case = OVER_WEIGHT
    request = message("SolveRequest", case)
    request["constraints"] = [{"id": "weight_capacity", "hardness": "hard"}]
    answer = fixed(Proposal(plan(case), "completed")).handle("solve", request)
    assert answer["status"] == "unknown" and answer["solution"] is not None
    assert answer["constraints"][0]["violation"] > 0 and answer["constraints"][0]["locations"]
    proven = fixed(Proposal(plan(case), "completed", claim="infeasible")).handle("solve", request)
    assert proven["status"] == "infeasible" and proven["proof"] == {"claim": "infeasible", "kind": "solver_reported"}
    timeout = fixed(Proposal(plan(case), "time_limit", claim="infeasible")).handle("solve", request)
    assert timeout["status"] == "unknown"


def test_a_plan_that_breaks_a_rule_is_never_returned():
    broken = next(c for c in CASES if c["name"] == "visit-served-twice")
    answer = fixed(Proposal(plan(broken), "completed")).handle("solve", message("SolveRequest", broken))
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"


def test_a_plan_that_breaks_the_solution_schema_is_never_returned():
    answer = fixed(Proposal({"routes": "none"}, "completed")).handle("solve", solve_request())
    assert answer["error"]["code"] == "EXECUTION_ERROR"


def test_a_solver_fault_is_a_failure_without_its_traceback():
    def broken(task):
        raise RuntimeError("secret at /home/me/token")

    answer = Server(example.PACKAGE, example.OFFER, broken).handle("solve", solve_request())
    assert answer["error"]["code"] == "EXECUTION_ERROR" and "secret" not in answer["error"]["message"]


def test_a_result_shows_the_selection_and_solve_parameters_applied(server):
    answer = server.handle("solve", solve_request(objectives=[{"id": "minimize_total_distance", "weight": 2}]))
    assert answer["appliedSelection"]["objectives"] == [
        {"id": "minimize_total_distance", "weight": 2, "parameters": {"scale": 1}}
    ]
    assert answer["appliedSelection"]["constraints"][0]["weight"] is None
    assert answer["provenance"]["solveParameters"] == {}
    assert answer["provenance"]["solver"] == example.OFFER.solver_info


# Solve jobs ---------------------------------------------------------------------------------------------------


def wait_done(server, job_id, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = server.handle(
            "get_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetJobRequest", "jobId": job_id}
        )
        if job["state"] == "done":
            return job
        time.sleep(0.02)
    raise AssertionError("the job did not finish")


def test_a_job_runs_and_keeps_its_outcome(server):
    request = solve_request(solveId="job-1")
    job = server.handle("start_solve_job", request)
    assert job["kind"] == "SolveJob" and job["state"] in ("queued", "running") and job["outcome"] is None
    done = wait_done(server, job["jobId"])
    assert done["outcome"]["kind"] == "SolveResult" and done["outcome"]["solveId"] == "job-1"
    assert server.handle("start_solve_job", request)["jobId"] == job["jobId"]  # the same request: the same job
    conflict = server.handle("start_solve_job", request | {"budget": {"timeLimitMs": 999}})
    assert conflict["error"]["code"] == "SOLVE_ID_CONFLICT"


def test_a_job_request_with_issues_gets_its_result_directly(server):
    request = solve_request(solveId="job-2", objectives=[{"id": "maximize_fun", "weight": 1}])
    answer = server.handle("start_solve_job", request)
    assert answer["kind"] == "SolveResult" and answer["termination"] == "invalid_request"


def test_an_unknown_job_is_not_found(server):
    answer = server.handle(
        "get_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetJobRequest", "jobId": "nope"}
    )
    assert answer["error"]["code"] == "NOT_FOUND" and answer["solveId"] is None


def test_cancelling_a_job_stops_its_solve():
    started = []

    def slow(task):
        started.append(True)
        while not task.should_stop():
            time.sleep(0.01)
        return Proposal(None, "cancelled" if task.stop_requested() else "time_limit")

    server = Server(example.PACKAGE, example.OFFER, slow)
    job = server.handle("start_solve_job", solve_request(solveId="job-3", budget={"timeLimitMs": 30000}))
    while not started:
        time.sleep(0.01)
    cancel = {"protocolVersion": PROTOCOL_VERSION, "kind": "CancelJobRequest", "jobId": job["jobId"]}
    assert server.handle("cancel_solve_job", cancel)["cancelRequested"] is True
    done = wait_done(server, job["jobId"])
    assert done["outcome"]["termination"] == "cancelled" and done["outcome"]["status"] == "unknown"
    assert server.handle("cancel_solve_job", cancel)["state"] == "done"


def test_unfinished_jobs_are_limited():
    def slow(task):
        while not task.should_stop():
            time.sleep(0.01)
        return Proposal(None, "cancelled")

    server = Server(example.PACKAGE, Offer(**{**example.OFFER.__dict__, "max_unfinished_jobs": 1}), slow)
    first = server.handle("start_solve_job", solve_request(solveId="job-4", budget={"timeLimitMs": 30000}))
    second = server.handle("start_solve_job", solve_request(solveId="job-5"))
    assert second["error"]["code"] == "LIMIT_EXCEEDED" and second["error"]["retryable"] is True
    server.handle(
        "cancel_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "CancelJobRequest", "jobId": first["jobId"]}
    )


def test_each_missing_property_has_its_own_message():
    from jsonschema import Draft202012Validator

    from ocp_sdk.schema import schema_issues

    check = Draft202012Validator({"type": "object", "required": ["capacity", "items"], "additionalProperties": False})
    issues = schema_issues(check, {"foo": 1}, "/input", "INVALID_INPUT")
    by_path = {issue["path"]: issue["message"] for issue in issues}
    assert by_path["/input/capacity"] == "'capacity' is a required property"
    assert by_path["/input/items"] == "'items' is a required property"
    assert by_path["/input/foo"] == "Additional property 'foo' is not allowed"


# The solver's task: measuring a plan, the time limit and its stop margin ---------------------------------------


def test_the_solver_measures_its_plan_with_the_reference_evaluator():
    seen = {}

    def solver(task):
        seen["measured"] = task.measure(plan())
        seen["broken"] = task.measure({"routes": "not a list"})
        return Proposal(plan(), "completed", claim="optimal", bound=seen["measured"]["combinedObjective"])

    answer = Server(example.PACKAGE, example.OFFER, solver).handle("solve", solve_request())
    assert seen["measured"]["combinedObjective"] == answer["combinedObjective"]
    assert seen["measured"]["metrics"] == answer["metrics"] and seen["measured"]["feasible"] is True
    assert seen["broken"]["valid"] is False and seen["broken"]["combinedObjective"] is None
    assert answer["status"] == "optimal"


# How far apart two readings of time.monotonic() can be: about 16 ms on Windows before Python 3.13, where a
# 50 ms sleep can read as 47 ms.
TICK = time.get_clock_info("monotonic").resolution


def test_should_stop_turns_true_a_margin_before_the_time_limit():
    from ocp_sdk.offer import default_stop_margin_ms

    assert default_stop_margin_ms(100) == 50 and default_stop_margin_ms(300) == 100
    assert default_stop_margin_ms(1000) == 100 and default_stop_margin_ms(10000) == 1000
    assert default_stop_margin_ms(60000) == 2000 and default_stop_margin_ms(10) == 5
    seen = {}

    def solver(task):
        seen["margin"], seen["left"] = task.stop_margin_s, task.time_left_s()
        while not task.should_stop():
            time.sleep(0.001)
        seen["searched"] = time.monotonic() - task.started
        return Proposal(plan(), "time_limit")

    Server(example.PACKAGE, example.OFFER, solver).handle("solve", solve_request(budget={"timeLimitMs": 200}))
    assert seen["margin"] == pytest.approx(0.1) and seen["left"] <= 0.1 + 1e-9
    assert 0.1 - TICK <= seen["searched"] < 0.2
    # An offer may turn the margin off.
    Server(example.PACKAGE, Offer(**{**example.OFFER.__dict__, "stop_margin_ms": lambda limit: 0}), solver).handle(
        "solve", solve_request(budget={"timeLimitMs": 50})
    )
    assert seen["margin"] == 0 and seen["searched"] >= 0.05 - TICK


def test_the_time_limit_counts_from_the_start_of_the_search():
    seen = {}

    def solver(task):
        called = task.deadline
        time.sleep(0.05)  # building the model, on top of the time limit (solve.mdx, "Time budget")
        task.start_search()
        seen["moved"] = task.deadline - called
        seen["left"] = task.time_left_s()
        task.start_search()  # only the first call counts
        seen["again"] = task.deadline - called
        return Proposal(plan(), "completed")

    Server(example.PACKAGE, example.OFFER, solver).handle("solve", solve_request(budget={"timeLimitMs": 1000}))
    assert seen["moved"] >= 0.05 - TICK and seen["again"] == seen["moved"]
    assert seen["left"] > 0.85  # the whole limit less the margin, not less the model building


def test_a_solver_that_changes_its_task_does_not_change_the_result(server):
    """The task is the solver's own copy: the result reports the selection and parameters applied."""

    def careless(task):
        proposal = example.solve(task)
        task.objectives[0]["weight"] = 99
        task.constraints.clear()
        task.solve_parameters["changed"] = True
        return proposal

    request = message("SolveRequest", FEASIBLE)
    answer = Server(PACKAGE, example.OFFER, careless).handle("solve", request)
    honest = server.handle("solve", request)
    assert answer["appliedSelection"] == honest["appliedSelection"] and answer["status"] == "feasible"
    assert answer["provenance"]["solveParameters"] == honest["provenance"]["solveParameters"]
