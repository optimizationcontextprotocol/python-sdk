"""Check a server's result yourself, with the problem definition's reference evaluator (solve.mdx, "Statuses and
proofs"; problem-definitions.mdx, "Reference evaluator").

A result's numbers and its status are claims. `verify` runs the client's own copy of the definition's evaluator on
the returned plan and says, claim by claim, whether the evaluator confirms it, contradicts it, or cannot check it.
`definition_for` finds that copy and checks that it is the package the server serves, by the digest in the
capability.

    package = definition_for(capability, "path/to/specification/problems")
    result = client.solve(request)
    report = client.verify(result, package, request)
    if not report.ok:
        print(report)

An evaluator measures one plan. It confirms or contradicts numbers and feasibility, never optimality: no single
plan shows that no better plan exists, so an `optimal` claim is reported as not checkable, whatever its proof. What a
certificate must show is set by its kind, and any complete method can check it (solve.mdx, "Statuses and proofs");
this SDK runs no such check, so it is reported as not checkable, after the parts a client can check (a conflict
set's instances are hard instances of the applied selection).

The result's fingerprints tie it to what was solved (solve.mdx, "Provenance"): `verify` confirms that they are the
digests of the input given and of the applied selection, and that the result's `problemDefinition.digest`, the
definition's fingerprint, is the digest of the package it measures with.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .canonical import digest, selection_fingerprint
from .definition import DefinitionPackage, metric_key
from .testing import (
    close,
    combined_agrees,
    combined_tolerance,
    conflict_set_strays,
    evaluator_selection,
    gap_within,
    keeps_hard,
    not_better,
)

Verdict = Literal["confirmed", "contradicted", "not_checkable"]


@dataclass(frozen=True)
class Check:
    """One claim of a result and what the evaluator found: `reported` is the server's value, `measured` the
    evaluator's (for the status check, the hard constraint instances the plan breaks)."""

    claim: str
    verdict: Verdict
    reported: Any = None
    measured: Any = None
    note: str = ""

    def __str__(self) -> str:
        values = ""
        if self.verdict == "contradicted":
            pairs = (("reported", self.reported), ("measured", self.measured))
            shown = [f"{name} {value!r}" for name, value in pairs if value is not None]
            values = f" ({', '.join(shown)})" if shown else ""
        return f"{self.verdict}: {self.claim}{values}{': ' + self.note if self.note else ''}"


@dataclass
class Verification:
    """Every check made on one result, and the evaluator's own measurement of its plan (None without a plan)."""

    checks: list[Check] = field(default_factory=list)
    evaluation: dict[str, Any] | None = None

    @property
    def contradicted(self) -> list[Check]:
        return [c for c in self.checks if c.verdict == "contradicted"]

    @property
    def not_checkable(self) -> list[Check]:
        return [c for c in self.checks if c.verdict == "not_checkable"]

    @property
    def ok(self) -> bool:
        """No claim is contradicted. Claims that cannot be checked are listed in `not_checkable`."""
        return not self.contradicted

    def __str__(self) -> str:
        return "\n".join(str(c) for c in self.checks)


class DefinitionNotFound(LookupError):
    """No copy of the served definition was found, or the copy found is not the package the server serves."""


def served_version(capability: dict[str, Any], definition: Any = None) -> dict[str, Any]:
    """The served version `definition` (`(id, version)` or `{id, version}`) names, with its digest, from the
    capability's `problemDefinitions`; without it, the version the capability describes (`problemDefinition`).
    Raises `DefinitionNotFound` when the server does not list that version (capability.mdx, "Served definition")."""
    if definition is None:
        return capability["problemDefinition"]
    wanted = (definition["id"], definition["version"]) if isinstance(definition, dict) else tuple(definition)
    described = capability["problemDefinition"]
    if (described["id"], described["version"]) == wanted:
        return described
    for listed in capability.get("problemDefinitions", []):
        if (listed["id"], listed["version"]) == wanted:
            return listed
    offered = [f"{v['id']}@{v['version']}" for v in capability.get("problemDefinitions", [])]
    raise DefinitionNotFound(f"the server does not serve {wanted[0]}@{wanted[1]}; it lists {offered}")


def digest_differs(package: DefinitionPackage, capability: dict[str, Any], definition: Any = None) -> str | None:
    """Why `package` is not the definition the capability serves (id, version or package digest); None when it is
    (capability.mdx, "Served definition"). `definition` names one of the served versions, as for `served_version`."""
    served = served_version(capability, definition)
    if (served["id"], served["version"]) != (package.id, package.version):
        return f"the server serves {served['id']}@{served['version']}, the package is {package.id}@{package.version}"
    if served["digest"]["sha256"] != package.digest:
        return (
            f"{package.id}@{package.version}: the server's package digest is {served['digest']['sha256']}, "
            f"this copy's {package.digest}"
        )
    return None


BELOW = 4
"""How many levels below a root `definition_for` looks for a package after the usual places: enough for
`<folder>/<version>/` that `ocp-definition sync` writes under the root, and `problems/<id>/<version>/` with a
vendor prefix."""


def _below(root: Path) -> list[Path]:
    """Every folder holding `definition.json` up to `BELOW` levels below `root`, hidden folders, `node_modules` and
    `__pycache__` skipped, in a stable order."""
    found: list[Path] = []
    for folder, subfolders, files in os.walk(root):
        depth = len(Path(folder).relative_to(root).parts)
        subfolders[:] = sorted(
            d
            for d in subfolders
            if depth < BELOW and not d.startswith(".") and d not in ("node_modules", "__pycache__")
        )
        if depth and "definition.json" in files:
            found.append(Path(folder))
    return found


def _named(folder: Path) -> str | None:
    try:
        document = json.loads((folder / "definition.json").read_text(encoding="utf-8"))
        return f"{document['id']}@{document['version']}"
    except (OSError, ValueError, KeyError, TypeError):
        return None


def definition_for(capability: dict[str, Any], *roots: str | Path, definition: Any = None) -> DefinitionPackage:
    """The client's own copy of the definition a capability serves, checked against its digest.

    Each root is a package folder, the folder `ocp-definition sync` copies into (`<version>/`), a folder of packages
    by id (`<id>/<version>/`, as `ocp-definition fetch` writes), or a specification checkout's `problems` folder or
    the checkout itself (`problems/<id>/<version>/`). Those places come first; then any package up to `BELOW` levels
    below the root, such as `<root>/<name>/<version>/` after `ocp-definition sync ... <root>/<name>`. Raises
    `DefinitionNotFound` when no root holds the version served or a copy's digest differs, saying where it looked
    and what it found there.

    For a server that serves several versions, `definition` (`(id, version)` or `{id, version}`) names the one to
    find, checked against the digest the capability lists for it; without it, the version the capability describes.

    When no root holds the package but the capability serves the definition's lock (capability.mdx, "Served
    definition"), the package is assembled from that lock with the base and parts it pins, found under the roots
    (laid out as the specification's `problems/` and `examples/definitions/`), every pin checked against its digest
    (problem-definitions.mdx, "Assembly")."""
    served = served_version(capability, definition)
    wanted = f"{served['id']}@{served['version']}"
    differing: list[str] = []
    others: set[str] = set()
    where = Path(served["id"]) / served["version"]
    for root in map(Path, roots):
        usual = [root, root / served["version"], root / where, root / "problems" / where]
        seen: set[Path] = set()
        for folder in [*usual, *(_below(root) if root.is_dir() else [])]:
            if folder.resolve() in seen or not (folder / "definition.json").is_file():
                continue
            seen.add(folder.resolve())
            if _named(folder) != wanted:
                others.add(f"{_named(folder) or 'an unreadable definition.json'} in {folder}")
                continue
            package = DefinitionPackage(folder)
            difference = digest_differs(package, capability, served)
            if difference is None:
                return package
            differing.append(f"{difference} (in {folder})")
    if differing:
        raise DefinitionNotFound("; ".join(differing))
    assembled, why = _assembled(served, roots)
    if assembled is not None:
        return assembled
    places = "; ".join(
        f"in {r}, {Path(r) / served['version']}, {Path(r) / where} and {Path(r) / 'problems' / where}" for r in roots
    )
    found = f"found {', '.join(sorted(others))}" if others else "found no definition.json"
    found += f"; {why}" if why else ""
    raise DefinitionNotFound(f"no definition.json of {wanted} {places}, nor up to {BELOW} levels below; {found}")


def _assembled(served: dict[str, Any], roots: tuple[str | Path, ...]) -> tuple[DefinitionPackage | None, str | None]:
    """The package assembled from a served lock and the base and parts under `roots`, or why it could not be."""
    lock = served.get("lock")
    if not lock or not roots:
        return None, None
    from .assembly import write_json

    folder = Path(tempfile.mkdtemp(prefix="ocp-lock-")) / lock["id"] / lock["version"]
    write_json(folder / "lock.json", lock)
    try:
        package = DefinitionPackage.from_lock(folder, *roots, into=folder.parent.parent / "assembled")
    except (OSError, ValueError, KeyError) as e:
        return None, f"could not assemble it from the served lock: {e}"
    if package.digest != served["digest"]["sha256"]:
        return None, "the package assembled from the served lock does not have the served digest"
    return package, None


def verify(package: DefinitionPackage, result: dict[str, Any], input: dict[str, Any]) -> Verification:
    """Check a `SolveResult` for `input` against the reference evaluator run here, apart from the server.

    `input` is the input as the server read it, any reference resolved (`Client.verify` resolves it).

    Checked: the fingerprints are those of `input`, the applied selection and `package`; the plan keeps the
    definition's rules; the combined objective, each of the definition's metrics and each constraint evaluation are
    the evaluator's within the definition's tolerances (a `lexicographic` value as a list, item by item); the status
    fits the plan (`feasible` and `optimal` exactly when every hard constraint holds); a proof is consistent with the
    plan. Not checkable: optimality and infeasibility themselves, a certificate's checker, and metrics the
    definition does not define."""
    report = Verification()
    add = report.checks.append
    status, proof, plan = result["status"], result.get("proof"), result.get("solution")
    _fingerprints(add, package, result, input)
    if result.get("termination") == "invalid_request":
        add(Check("the request was solved", "not_checkable", note=f"the server found issues: {result['issues']}"))
        return report
    if status in ("optimal", "infeasible") and (proof is None or proof.get("claim") != status):
        add(Check(f"status {status} carries a matching proof", "contradicted", proof, None))
    if plan is None:
        numbers = bool(result.get("metrics") or result.get("constraints"))
        add(Check("no numbers without a plan", "contradicted" if numbers else "confirmed"))
        if status in ("feasible", "optimal"):
            add(Check(f"status {status} without a plan", "contradicted", status, None))
        if status == "infeasible":
            _infeasibility(add, result)
        return report

    applied = result["appliedSelection"]
    own = package.evaluate({"input": input, **evaluator_selection(applied), "solution": plan})
    report.evaluation = own
    if not own["valid"]:
        add(Check("the plan keeps the definition's rules", "contradicted", None, own["issues"]))
        return report
    add(Check("the plan keeps the definition's rules", "confirmed"))

    reported, measured = result["combinedObjective"], own["combinedObjective"]
    if combined_agrees(package, own, result, applied):
        # A ranked value agrees when its raw objective values do (solve.mdx, "Ranked objectives", "Agreement").
        add(Check("combinedObjective", "confirmed", reported, measured))
    else:
        add(Check("combinedObjective", "contradicted", reported, measured))
    # A metric with parameters has one entry for each set it was measured with (problem-definitions.mdx, "Modules").
    reported = {metric_key(m): m for m in result["metrics"]}
    for m in own["metrics"]:
        mine = reported.pop(metric_key(m), None)
        got = None if mine is None else mine.get("value")
        _number(add, f"metric {_metric_name(m)}", got, m["value"], package.tolerance(m["id"]))
    for m in reported.values():
        add(Check(f"metric {_metric_name(m)}", "not_checkable", m.get("value"), note="not defined by the definition"))
    id_of = {c.get("instanceId", c["id"]): c["id"] for c in applied["constraints"]}
    reported = {c["instanceId"]: c for c in result["constraints"]}
    for c in own["constraints"]:
        mine = reported.get(c["instanceId"]) or {}
        tolerance = package.tolerance(constraint=id_of.get(c["instanceId"]))
        for name in ("violation", "penalty"):
            _number(add, f"constraint {c['instanceId']} {name}", mine.get(name), c[name], tolerance)

    kept = keeps_hard(package, applied, own["constraints"])
    broken = [
        c["instanceId"]
        for c in own["constraints"]
        if c["instanceId"] in _hard(applied)
        and (c["violation"] is None or c["violation"] > package.constraints[id_of[c["instanceId"]]]["satisfiedWithin"])
    ]
    if status in ("feasible", "optimal"):
        add(Check("every hard constraint holds", "confirmed" if kept else "contradicted", status, broken))
    elif kept:
        add(Check(f"status {status}: some hard constraint is broken", "contradicted", status, "feasible"))
    else:
        add(Check(f"status {status}: some hard constraint is broken", "confirmed", note=f"broken: {broken}"))

    if result.get("objectiveBound") is not None and result.get("combinedObjective") is not None:
        # A lower bound of the minimized combined objective (solve.mdx, "Statuses and proofs"). With no combined
        # objective (a selected objective's metric is null) there is nothing to bound, and the result is never optimal.
        combined = result["combinedObjective"]
        held = not_better(result["objectiveBound"], combined, combined_tolerance(package, combined))
        verdict = "confirmed" if held else "contradicted"
        add(Check("objectiveBound is not above combinedObjective", verdict, result["objectiveBound"], combined))
    if status == "optimal" and proof and proof["kind"] == "solver_reported":
        objective, bound = proof["objective"], proof["bound"]
        tolerance = combined_tolerance(package, objective)
        # The report's objective is the result's combinedObjective, which was held to the evaluator's above.
        combined = result["combinedObjective"]
        _number(add, "the proof's objective is the combinedObjective", objective, combined, tolerance)
        consistent = not_better(bound, objective, tolerance) and gap_within(
            objective, bound, proof["relativeGapTolerance"], proof["absoluteGapTolerance"], tolerance
        )
        add(
            Check(
                "the proof's bound is within its gap tolerances",
                "confirmed" if consistent else "contradicted",
                bound,
                objective,
            )
        )
    if status == "optimal" and proof:
        add(Check("optimal: no better plan exists", "not_checkable", note=_checker_note(proof) or _ONE_PLAN))
    if status == "infeasible" and not kept:
        _infeasibility(add, result)
    return report


def _fingerprints(add: Any, package: DefinitionPackage, result: dict[str, Any], input: dict[str, Any]) -> None:
    """The result's fingerprints against the input and the applied selection, and its `problemDefinition.digest`, the
    definition's fingerprint, against the package (solve.mdx, "Provenance")."""
    prints = (result.get("provenance") or {}).get("fingerprints")
    if prints is None:
        return
    definition = (result.get("problemDefinition") or {}).get("digest")
    for claim, reported, measured in (
        ("fingerprints.input is the input's digest", prints["input"], digest(input)),
        ("problemDefinition.digest is this package's digest", definition, {"sha256": package.digest}),
        (
            "fingerprints.selection is the applied selection's digest",
            prints["selection"],
            selection_fingerprint(result.get("appliedSelection")),
        ),
    ):
        add(Check(claim, "confirmed" if reported == measured else "contradicted", reported, measured))


def _infeasibility(add: Any, result: dict[str, Any]) -> None:
    proof = result.get("proof") or {}
    strays = conflict_set_strays(result)
    if proof.get("kind") == "conflict_set":
        verdict = "contradicted" if strays else "confirmed"
        add(Check("the conflict set names hard instances of the applied selection", verdict, strays or None))
    note = _checker_note(proof) or _SOLVERS_WORD
    add(Check("infeasible: no plan keeps every hard constraint", "not_checkable", note=note))


def _checker_note(proof: dict[str, Any]) -> str | None:
    checker = proof.get("checker")
    if not checker:
        return None
    return (
        f"a {proof['kind']} certificate, which the server checked with {checker['id']} {checker['version']} "
        f"(sha256 {checker['digest']['sha256'][:12]}); what it must show is set by its kind, and this client runs no "
        "check of it, so it is the server's word"
    )


_ONE_PLAN = (
    "not checkable from one plan: the evaluator measures this plan, it cannot show that no better one exists; "
    "the proof is the solver's word, and a better plan from another server would refute it"
)
_SOLVERS_WORD = "not checkable from one plan: the proof is the solver's word"


def _hard(selection: dict[str, Any]) -> set[str]:
    return {c.get("instanceId", c["id"]) for c in selection["constraints"] if c["hardness"] == "hard"}


def _metric_name(metric: dict[str, Any]) -> str:
    """A metric entry's name in a check: its ID, with the parameters it was measured with when it has some."""
    return metric["id"] + (f" {json.dumps(metric['parameters'], sort_keys=True)}" if "parameters" in metric else "")


def _number(add: Any, claim: str, reported: Any, measured: Any, tolerance: dict[str, float]) -> None:
    if reported is None and measured is None:
        add(Check(claim, "confirmed", None, None))
    elif reported is None or measured is None:
        add(Check(claim, "contradicted", reported, measured))
    else:
        add(Check(claim, "confirmed" if close(reported, measured, tolerance) else "contradicted", reported, measured))
