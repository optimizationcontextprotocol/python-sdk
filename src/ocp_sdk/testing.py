"""Helpers for testing an OCP server against its problem definition's cases, as the specification compares.

Comparison follows the definition check (problem-definitions.mdx, "The definition check") and conformance
(conformance.mdx): numbers within the definition's tolerances; issues by code, path and rule, in any order (a
message may be worded freely); locations in any order; and, for a request that breaks a schema, a path matching
when one contains the other.

    from ocp_sdk import DefinitionPackage
    from ocp_sdk.testing import check_solve, issues_differ, request_message

    package = DefinitionPackage("my_server/routing.vehicles/0.1.1")
    for case in package.cases():
        result = client.validate(request_message(package, "ValidateRequest", case["request"], case["name"]))
        assert issues_differ(case["expected"]["issues"], result["issues"]) is None

Every function returns a readable difference, or raises `AssertionError` with one, so it works under pytest and
without it. None of them needs pytest.
"""

from __future__ import annotations

import copy
from typing import Any

from .canonical import digest, selection_fingerprint
from .definition import DefinitionPackage, metric_key
from .schema import PROTOCOL_VERSION

SCHEMA_CODES = ("INVALID_DATA", "UNSUPPORTED_SELECTION")
"""Issue codes a schema reports, whose path depends on the validator: matched when one path contains the other
(conformance.mdx, "How checks are judged"; `INVALID_DATA` also for a message that breaks Core's schema)."""


def request_selection(selection: dict[str, Any]) -> dict[str, Any]:
    """An applied selection (a case's, or a result's) as the request selection that means the same: without a
    hard instance's weight, an `instanceId` equal to the constraint's `id`, or empty `parameters`
    (conformance.mdx)."""
    objectives = []
    for o in selection["objectives"]:
        o = copy.deepcopy(o)
        if not o.get("parameters", True):
            o.pop("parameters")
        objectives.append(o)
    constraints = []
    for c in selection["constraints"]:
        c = copy.deepcopy(c)
        if c["hardness"] == "hard":
            c.pop("weight", None)
        if c.get("instanceId") == c["id"]:
            c.pop("instanceId")
        if not c.get("parameters", True):
            c.pop("parameters")
        constraints.append(c)
    return {"objectives": objectives, "constraints": constraints}


def evaluator_selection(selection: dict[str, Any]) -> dict[str, Any]:
    """A selection as the reference evaluator takes it: every instance has an `instanceId` and a `weight`."""
    return {
        "objectives": copy.deepcopy(selection["objectives"]),
        "constraints": [{"instanceId": c["id"], "weight": None} | copy.deepcopy(c) for c in selection["constraints"]],
    }


def request_message(
    package: DefinitionPackage,
    kind: str,
    request: dict[str, Any],
    name: str,
    time_limit_ms: int = 2000,
    solve_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A Core `ValidateRequest`, `SolveRequest` or `EvaluateRequest` built from an evaluator request (a case's
    `request`: input, applied selection and, to evaluate, a solution). The solve ID is `{name}-{kind}`."""
    built = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": kind,
        "solveId": f"{name}-{kind}",
        "problemDefinition": dict(package.reference),
        "input": copy.deepcopy(request["input"]),
        **request_selection(request),
    }
    if kind == "EvaluateRequest":
        built["solution"] = copy.deepcopy(request["solution"])
    else:
        built |= {"solveParameters": dict(solve_parameters or {}), "budget": {"timeLimitMs": time_limit_ms}}
    return built


def close(a: Any, b: Any, tolerance: dict[str, float]) -> bool:
    """Numbers within `absolute`, or within `relative` of the larger of the two (problem-definitions.mdx,
    "Tolerances"); lists item by item; objects key by key; anything else equal."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(tolerance["absolute"], tolerance["relative"] * max(abs(a), abs(b)))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y, tolerance) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k], tolerance) for k in a)
    return a == b


def below(a: Any, b: Any, tolerance: dict[str, float]) -> bool:
    """Whether combined objective value `a` is below `b` beyond the agreement tolerance: for numbers, lower by more
    than it; for the lists of `lexicographic`, lexicographically, the list whose item is lower at the first item where
    the two differ by more than the tolerance (solve.mdx, "Ranked objectives"). Lists compare on the ranks both have,
    as two bound lists do when one stops earlier (the solve progress extension, "Ranked lists"): `[10]` and `[10, 5]`
    are neither below the other, and `[9, 100]` is below `[10]`. For a sequence of incumbents or bounds, a value is
    "not above" or "not below" the one before when `below` says so."""
    if isinstance(a, list) and isinstance(b, list):
        for x, y in zip(a, b, strict=False):
            if below(x, y, tolerance):
                return True
            if below(y, x, tolerance):
                return False
        return False
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise TypeError(f"not combined objective values: {a!r}, {b!r}")
    return a < b and not close(a, b, tolerance)


def not_better(bound: Any, objective: Any, tolerance: dict[str, float]) -> bool:
    """Whether a bound is no better (no lower) than an objective value, within tolerance. Under `lexicographic`, item
    i of a bound bounds the i-th distinct rank used, in increasing order, among the plans equal to the result on every
    earlier item, the result's own plan among them, and the bound may stop early (solve.mdx, "Bound, gap and
    optimal"): so each item it has is no lower than the objective's item i."""
    if isinstance(bound, list) and isinstance(objective, list):
        return len(bound) <= len(objective) and all(
            not_better(b, o, tolerance) for b, o in zip(bound, objective, strict=False)
        )
    if close(bound, objective, tolerance):
        return True
    return isinstance(bound, (int, float)) and isinstance(objective, (int, float)) and bound <= objective


def gap_within(objective: Any, bound: Any, relative: float, absolute: float, tolerance: dict[str, float]) -> bool:
    """Whether `objective - bound` is within an optimality report's gap tolerances (solve.mdx, "Statuses and
    proofs"): at most `absolute`, or at most `relative` times |objective|, allowing the agreement tolerance. Under
    `lexicographic`, every rank is bounded and each rank's gap is within them (solve.mdx, "Bound, gap and
    optimal")."""
    if isinstance(objective, list) and isinstance(bound, list):
        return len(objective) == len(bound) and all(
            gap_within(o, b, relative, absolute, tolerance) for o, b in zip(objective, bound, strict=True)
        )
    if not isinstance(objective, (int, float)) or not isinstance(bound, (int, float)):
        return False
    slack = max(tolerance["absolute"], tolerance["relative"] * max(abs(objective), abs(bound)))
    return objective - bound <= max(absolute, relative * abs(objective)) + slack


def fingerprints_differ(package: DefinitionPackage, result: dict[str, Any], input: dict[str, Any]) -> str | None:
    """Where a solve result's fingerprints differ from the input as read and its applied selection, or its
    `problemDefinition.digest`, the definition's fingerprint, from the package's digest (solve.mdx, "Provenance");
    None when they match."""
    prints = result["provenance"]["fingerprints"]
    if result["problemDefinition"]["digest"] != {"sha256": package.digest}:
        return f"problemDefinition.digest {result['problemDefinition']['digest']} is not {package.digest}"
    if prints["input"] != digest(input):
        return f"fingerprints.input {prints['input']} is not the digest of the input, {digest(input)}"
    if prints["selection"] != selection_fingerprint(result["appliedSelection"]):
        return "fingerprints.selection is not the digest of appliedSelection"
    return None


def conflict_set_strays(result: dict[str, Any]) -> list[str]:
    """The instances a `conflict_set` proof names that are not hard instances of the result's applied selection."""
    proof, applied = result.get("proof"), result.get("appliedSelection")
    if not proof or proof.get("kind") != "conflict_set" or applied is None:
        return []
    hard = {c.get("instanceId", c["id"]) for c in applied["constraints"] if c["hardness"] == "hard"}
    return [i for i in proof["data"]["instances"] if i not in hard]


def _related(a: str, b: str) -> bool:
    """One JSON Pointer contains the other."""
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _matches(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    if expected["code"] != actual.get("code") or expected.get("rule") != actual.get("rule"):
        return False
    if expected["code"] in SCHEMA_CODES:
        return _related(expected["path"], actual.get("path", ""))
    return expected["path"] == actual.get("path")


def issues_differ(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> str | None:
    """Issues compared by code, path and rule, in any order; a schema code's path matches when one contains the
    other. No expected issue missing, none reported that is not expected. None when they agree."""
    left = list(actual)
    for issue in expected:
        match = next((a for a in left if _matches(issue, a)), None)
        if match is None:
            if issue["code"] in SCHEMA_CODES and any(_matches(issue, a) for a in actual):  # matched by containment
                continue
            return f"missing {issue['code']} at {issue['path']}; got {actual}"
        left.remove(match)
    unexpected = [a for a in left if not any(_matches(e, a) for e in expected)]
    return f"unexpected issues {unexpected}" if unexpected else None


def _locations(locations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(locations, key=lambda x: (x["path"], str(x.get("detail")), x["amount"]))


def measurements_differ(
    package: DefinitionPackage, expected: dict[str, Any], actual: dict[str, Any], selection: dict[str, Any]
) -> str | None:
    """The combined objective, the definition's metrics and the constraint evaluations of `actual` (a result) and
    `expected` (an evaluator response) within the definition's tolerances, locations in any order. `selection` is
    the applied selection, to find each instance's constraint and so its tolerance. None when they agree."""
    if not combined_agrees(package, expected, actual, selection):
        return f"combinedObjective {actual['combinedObjective']} != {expected['combinedObjective']}"
    got = {metric_key(m): m for m in actual["metrics"] if m["id"] in package.metrics}
    for m in expected["metrics"]:
        a = got.pop(metric_key(m), None)
        if a is None or a["reason"] != m["reason"] or not close(m["value"], a["value"], package.tolerance(m["id"])):
            return f"metric {m['id']}: {a} != {m}"
    if got:
        return f"metrics not expected: {sorted(got)}"
    id_of = {c.get("instanceId", c["id"]): c["id"] for c in selection["constraints"]}
    got = {c["instanceId"]: c for c in actual["constraints"]}
    if len(got) != len(expected["constraints"]):
        return f"{len(got)} constraint evaluations, expected {len(expected['constraints'])}"
    for c in expected["constraints"]:
        a, tol = got.get(c["instanceId"]), package.tolerance(constraint=id_of.get(c["instanceId"]))
        if a is None or not all(close(c[k], a[k], tol) for k in ("violation", "penalty", "reason")):
            return f"constraint {c['instanceId']}: {a} != {c}"
        if not close(_locations(c["locations"]), _locations(a.get("locations", [])), tol):
            return f"constraint {c['instanceId']} locations: {a.get('locations')} != {c['locations']}"
    return None


def combined_tolerance(package: DefinitionPackage, value: Any) -> dict[str, float]:
    """The agreement tolerance of a combined objective value: the `lexicographic` form's for a list, else the
    definition's `combinedObjective`'s (problem-definitions.mdx, "Tolerances")."""
    return package.tolerance(form="lexicographic" if isinstance(value, list) else None)


def combined_agrees(
    package: DefinitionPackage, expected: dict[str, Any], actual: dict[str, Any], selection: dict[str, Any]
) -> bool:
    """Whether `actual`'s combined objective agrees with `expected`'s, the reference evaluator's, within tolerance.

    A ranked value, a list, agrees when each item does within the `lexicographic` form's tolerance, or when it is the
    list the bucket rule gives from raw values, each objective's metric, that agree with the evaluator's: two
    computations of one plan can put a value on either side of a bucket edge (solve.mdx, "Ranked objectives",
    "Agreement"). `selection` is the applied selection."""
    want, got = expected["combinedObjective"], actual["combinedObjective"]
    if isinstance(want, list):
        return package.ranked_agrees(got, selection, expected)
    return close(want, got, combined_tolerance(package, want))


def keeps_hard(package: DefinitionPackage, selection: dict[str, Any], evaluations: list[dict[str, Any]]) -> bool:
    """Whether every hard instance is measured and satisfied within its constraint's `satisfiedWithin`."""
    hard = {c.get("instanceId", c["id"]): c["id"] for c in selection["constraints"] if c["hardness"] == "hard"}
    measured = {e["instanceId"]: e for e in evaluations}
    return all(
        (e := measured.get(instance)) is not None
        and e["violation"] is not None
        and e["violation"] <= package.constraints[cid]["satisfiedWithin"]
        for instance, cid in hard.items()
    )


def _require(condition: bool, text: str) -> None:
    if not condition:
        raise AssertionError(text)


def check_solve(package: DefinitionPackage, result: dict[str, Any], input: dict[str, Any]) -> dict[str, Any] | None:
    """Judge a `SolveResult` for a valid input on its own, as a client can (solve.mdx, "Statuses and proofs"):

    - the plan, if any, keeps every rule, and its numbers are the reference evaluator's, run here apart from the
      server;
    - `feasible` and `optimal` exactly when every hard instance holds; a plan that breaks one is `infeasible` or
      `unknown`;
    - `optimal` and `infeasible` only with a `completed` termination and a proof whose claim matches; a solver's
      optimality report's objective is the result's combined objective, its bound not above it, and their gap
      within its stated gap tolerances, each within the agreement tolerance and rank by rank under `lexicographic`;
      a conflict set names hard instances of the applied selection;
    - `optimal` only with a combined objective, never null (solve.mdx, "Statuses and proofs");
    - `objectiveBound` is not above the combined objective, within the agreement tolerance;
    - no proof for `feasible` and `unknown`, and no metrics without a plan;
    - the fingerprints are those of `input` (as the server read it) and the applied selection, and
      `problemDefinition.digest` is the package's.

    Returns the evaluator's own measurement of the plan, or None without one. Raises `AssertionError`."""
    _require(result.get("kind") == "SolveResult", f"not a SolveResult: {result}")
    _require(result["termination"] != "invalid_request", f"the request had issues: {result['issues']}")
    status, proof = result["status"], result["proof"]
    difference = fingerprints_differ(package, result, input)
    _require(difference is None, f"the fingerprints differ: {difference}")
    if status in ("optimal", "infeasible"):
        _require(result["termination"] == "completed", f"{status} with termination {result['termination']}")
        _require(proof is not None and proof["claim"] == status, f"{status} with proof {proof}")
        strays = conflict_set_strays(result)
        _require(not strays, f"the conflict set names {strays}, not hard instances of the applied selection")
    else:
        _require(proof is None, f"{status} with a proof")
    if result["solution"] is None:
        _require(status in ("infeasible", "unknown"), f"{status} without a plan")
        _require(result["metrics"] == [] and result["constraints"] == [], "numbers without a plan")
        return None
    applied = result["appliedSelection"]
    own = package.evaluate({"input": input, **evaluator_selection(applied), "solution": result["solution"]})
    _require(own["valid"], f"the plan breaks a rule: {own['issues']}")
    difference = measurements_differ(package, own, result, applied)
    _require(difference is None, f"the result's numbers are not the evaluator's: {difference}")
    _require(
        status != "optimal" or result["combinedObjective"] is not None,
        "optimal with a null combined objective, which cannot be compared with another plan",
    )
    if result["objectiveBound"] is not None and result["combinedObjective"] is not None:
        bound, combined = result["objectiveBound"], result["combinedObjective"]
        _require(
            not_better(bound, combined, combined_tolerance(package, combined)), f"bound {bound} is above {combined}"
        )
    kept = keeps_hard(package, applied, own["constraints"])
    _require(
        (status in ("feasible", "optimal")) is kept,
        f"status {status}, though the plan {'keeps' if kept else 'breaks'} every hard instance",
    )
    if status == "optimal" and proof["kind"] == "solver_reported":
        combined = result["combinedObjective"]  # the evaluator's, within tolerance: measurements_differ checked it
        tol = combined_tolerance(package, combined)
        _require(close(proof["objective"], combined, tol), f"proof objective {proof['objective']} != {combined}")
        bound, objective = proof["bound"], proof["objective"]
        _require(not_better(bound, objective, tol), f"bound {bound} is better than {objective}")
        _require(
            gap_within(objective, bound, proof["relativeGapTolerance"], proof["absoluteGapTolerance"], tol),
            f"the gap {objective} - {bound} is over the proof's gap tolerances",
        )
    return own
