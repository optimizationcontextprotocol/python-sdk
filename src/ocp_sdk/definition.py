"""A problem definition package and its reference evaluator (problem-definitions.mdx, "Packages" and "Digest").

A package is a folder with `definition.json`, the evaluator it names and the case files it lists; a definition
assembled from a lock also has `lock.json`, which `definition.json` names with its digest. Loading one checks that it
is a valid `ProblemDefinition`, that every file matches its SHA-256 and that the lock is the one named, so the
evaluator the server runs is the definition's own.

The definition's digest is its identity: for a definition assembled from a lock, the SHA-256 of the lock's RFC 8785
form; for one published without a lock (0.1.x and 0.2.0 of the published definitions), the SHA-256 of
`definition.json` exactly as published.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
from functools import cached_property
from importlib.resources import files
from pathlib import Path
from typing import Any

from .canonical import canonical
from .canonical import sha256 as canonical_sha256
from .schema import core_errors, validator
from .spec import assembler
from .wire import NotJson, loads, unsafe_value

PUBLISHED_WHOLE: list[dict[str, Any]] = json.loads(
    files("ocp_sdk").joinpath("spec", "published-whole.json").read_text(encoding="utf-8")
)["versions"]
"""The versions published whole, as one package without a lock, before the first release: every other version is built
from a lock (problem-definitions.mdx, "Versions published whole")."""


def published_whole(problem: str, version: str, sha256: str) -> bool:
    """Whether `problem` `version`, whose `definition.json` has SHA-256 `sha256`, is a version published whole."""
    return any(
        v["id"] == problem and v["version"] == version and v["digest"]["sha256"] == sha256 for v in PUBLISHED_WHOLE
    )


class EvaluatorError(RuntimeError):
    """The reference evaluator did not give a valid answer."""


class DefinitionPackage:
    """One problem definition version, loaded from its package folder."""

    def __init__(self, folder: str | Path, evaluator_timeout_s: float = 60.0) -> None:
        self.folder = Path(folder)
        self.raw = (self.folder / "definition.json").read_bytes()
        self.definition: dict[str, Any] = json.loads(self.raw)
        problems = core_errors("ProblemDefinition", self.definition)
        if problems:
            raise ValueError(f"{self.folder}: not a valid ProblemDefinition: {problems[:3]}")
        for entry in [self.definition["evaluator"], *self.definition["cases"]]:
            if _sha256((self.folder / entry["path"]).read_bytes()) != entry["digest"]["sha256"]:
                raise ValueError(f"{self.folder / entry['path']}: does not match its digest in definition.json")
        self.id: str = self.definition["id"]
        self.version: str = self.definition["version"]
        self.evaluator_timeout_s = evaluator_timeout_s
        self.lock: dict[str, Any] | None = self._read_lock()
        """The definition's lock (`ProblemDefinitionLock`), as published beside `definition.json`; None for a
        definition published without one."""

    def _read_lock(self) -> dict[str, Any] | None:
        """The lock `definition.json` names: beside it, a valid `ProblemDefinitionLock` for the same definition,
        whose RFC 8785 SHA-256 is the digest named (problem-definitions.mdx, "Packages" and "Digest")."""
        named = self.definition.get("lock")
        if named is None:
            return None
        path = self.folder / named["path"]
        try:
            lock = loads(path.read_bytes())
        except (OSError, NotJson) as exc:
            raise ValueError(f"{path}: named by definition.json, but not readable as JSON: {exc}") from exc
        problems = core_errors("ProblemDefinitionLock", lock)
        if problems:
            raise ValueError(f"{path}: not a valid ProblemDefinitionLock: {problems[:3]}")
        if canonical_sha256(lock) != named["digest"]["sha256"]:
            raise ValueError(f"{path}: its RFC 8785 SHA-256 is not the lock digest definition.json gives")
        if (lock["id"], lock["version"]) != (self.id, self.version):
            raise ValueError(f"{path}: names {lock['id']} {lock['version']}, not {self.id} {self.version}")
        return lock

    def check_assembler(self) -> None:
        """Raises `ValueError` when the copy of the assembler the Evaluator holds is not the one the lock pins
        (problem-definitions.mdx, "Assembly"). A definition published without a lock has none to check."""
        if self.lock is None:
            return
        path = self.folder / self.definition["evaluator"]["path"]
        source = _assigned(ast.parse(path.read_text(encoding="utf-8")), "ASSEMBLER")
        pinned = self.lock["assembler"]["digest"]["sha256"]
        if not isinstance(source, str) or _sha256(source.encode("utf-8")) != pinned:
            raise ValueError(f"{path}: does not hold the assembler its lock pins")

    @classmethod
    def from_lock(
        cls, lock_dir: str | Path, *roots: str | Path, into: str | Path | None = None, **options: Any
    ) -> DefinitionPackage:
        """The package a lock pins, assembled from its base and parts (problem-definitions.mdx, "Assembly"):
        `definition.json`, one Evaluator built from the parts, the cases, and the lock beside them, written to
        `into` (a new temporary folder by default) and loaded.

        The base and parts are found in the layout around `lock_dir` (the specification's `problems/` and
        `examples/definitions/`, or the folder above `{definition id}/{version}/`) and under `roots`. Every pin,
        module and case is checked against its digest. Raises `ValueError` when one differs, or when a base's or a
        part's case does not get its expected answer from the assembled Evaluator."""
        from .assembly import Layout, write_assembled

        layout = Layout.around(lock_dir, *roots)
        target = Path(into) if into is not None else Path(tempfile.mkdtemp(prefix="ocp-assembled-"))
        failures = write_assembled(lock_dir, target, layout)
        if failures:
            raise ValueError(f"{lock_dir}: the assembled Evaluator fails cases of its base or parts: {failures[:3]}")
        return cls(target, **options)

    @property
    def reference(self) -> dict[str, str]:
        return {"id": self.id, "version": self.version}

    @cached_property
    def digest(self) -> str:
        """The definition's digest, its identity (problem-definitions.mdx, "Digest"): the SHA-256 of the lock's RFC
        8785 form, or, without a lock, of `definition.json` exactly as published."""
        if self.lock is not None:
            return canonical_sha256(self.lock)
        return _sha256(self.raw)

    @property
    def version_entry(self) -> dict[str, Any]:
        """This exact version with its digest, as a result names it (`ProblemDefinitionVersion`; basic/versioning.mdx,
        "How a server matches a version")."""
        return {"id": self.id, "version": self.version, "digest": {"sha256": self.digest}}

    @property
    def served_entry(self) -> dict[str, Any]:
        """This exact version with its digest and its lock, as a capability lists it (`ServedProblemDefinitionVersion`;
        capability.mdx, "Served definition"), so a client can build any listed version from its lock."""
        return self.version_entry | {"lock": self.lock}

    def matches(self, reference: Any) -> bool:
        """Whether a request's `{id, version}` is answered by this package: the same ID, major and minor version,
        whatever the patch, since a published patch changes no schema and no number."""
        if not isinstance(reference, dict) or reference.get("id") != self.id:
            return False
        version = reference.get("version")
        return isinstance(version, str) and _minor(version) == _minor(self.version)

    def served(self) -> dict[str, Any]:
        """The capability's `problemDefinition` (capability.mdx, "Served definition"): with the lock as published, or
        null for a definition published without one."""
        return {
            "id": self.id,
            "version": self.version,
            "digest": {"sha256": self.digest},
            "lock": self.lock,
            "inputSchema": self.definition["inputSchema"],
            "solutionSchema": self.definition["solutionSchema"],
        }

    @cached_property
    def objectives(self) -> dict[str, dict[str, Any]]:
        return {o["id"]: o for o in self.definition["objectives"]}

    @cached_property
    def constraints(self) -> dict[str, dict[str, Any]]:
        return {c["id"]: c for c in self.definition["constraints"]}

    @cached_property
    def metrics(self) -> dict[str, dict[str, Any]]:
        return {m["id"]: m for m in self.definition["metrics"]}

    @cached_property
    def combined_forms(self) -> dict[str, dict[str, Any]]:
        """The combined objective forms the definition offers, by form (problem-definitions.mdx, "Combined
        objective"): for one assembled from a lock, Core's `weighted_sum` and `lexicographic`, which the client chooses
        by sending ranks or not; for one written whole, the one form its `combinedObjective` names."""
        forms = self.definition.get("combinedObjectiveForms") or [self.definition["combinedObjective"]]
        return {f["form"]: f for f in forms}

    def form_of(self, selection: dict[str, Any]) -> str:
        """The combined objective form a selection is combined with: `lexicographic` when any objective or soft
        instance has a rank, the weighted sum otherwise (selection.mdx, "Selected objectives and constraints"); for
        a definition written whole, its one form."""
        if "lexicographic" in self.combined_forms and ranked(selection):
            return "lexicographic"
        return self.definition["combinedObjective"]["form"]

    @cached_property
    def input_validator(self):
        return validator(self.definition["inputSchema"])

    @cached_property
    def solution_validator(self):
        return validator(self.definition["solutionSchema"])

    def cases(self) -> list[dict[str, Any]]:
        """Every case file the package lists, parsed."""
        return [json.loads((self.folder / c["path"]).read_text(encoding="utf-8")) for c in self.definition["cases"]]

    def tolerance(
        self, metric: str | None = None, constraint: str | None = None, form: str | None = None
    ) -> dict[str, float]:
        """The tolerance for a metric, a constraint or (with neither) the combined objective, in `form` when given
        (each combined objective form has its own, problem-definitions.mdx "Tolerances")."""
        return agreement_tolerance(self.definition, metric, constraint, form)

    def objective_metric(self, objective: dict[str, Any]) -> tuple[str, str | None]:
        """The key (`metric_key`) of the metric entry an applied objective's value is: its metric, measured with
        the objective's applied parameters that the metric's `parametersSchema` names and the metric's defaults for
        the rest (problem-definitions.mdx, "Modules", "Metric parameters")."""
        metric = self.objectives[objective["id"]]["metric"]
        schema = self.metrics.get(metric, {}).get("parametersSchema")
        if schema is None:
            return metric, None
        names = set(schema.get("properties", {})) if isinstance(schema, dict) else set()
        own = assembler.defaults(schema) | {k: v for k, v in objective["parameters"].items() if k in names}
        return metric, canonical(own)

    def ranked_agrees(self, value: Any, applied: dict[str, Any], evaluated: dict[str, Any]) -> bool:
        """Whether a ranked combined objective `value` agrees with the reference evaluator's (`evaluated`, its
        response for the plan under the `applied` selection), by solve.mdx, "Ranked objectives", "Agreement": each
        item within the `lexicographic` form's agreement tolerance of the evaluator's, or the list the bucket rule
        gives from raw values that each agree with the evaluator's value of the objective's metric within that
        metric's tolerance. An objective's raw value is its metric's; a soft instance in a rank adds the evaluator's
        penalty, which no bucket rounds."""
        want = evaluated.get("combinedObjective")
        if not (isinstance(value, list) and isinstance(want, list) and len(value) == len(want)):
            return False
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return False
        lex = self.tolerance(form="lexicographic")
        if all(_slack(a, b, lex) >= abs(a - b) for a, b in zip(value, want, strict=True)):
            return True
        metrics = {metric_key(m): m.get("value") for m in evaluated.get("metrics", [])}
        penalties = {c["instanceId"]: c.get("penalty") for c in evaluated.get("constraints", [])}
        # Per rank: the choices of each bucketed term, and the low and high ends of the other terms' sum.
        ranks: dict[int, tuple[list[list[float]], float, float]] = {}

        def add(rank: int, choices: list[float] | None = None, low: float = 0.0, high: float = 0.0) -> None:
            bucketed, lo, hi = ranks.get(rank, ([], 0.0, 0.0))
            ranks[rank] = (bucketed + ([choices] if choices is not None else []), lo + low, hi + high)

        for o in applied["objectives"]:
            declared = self.objectives.get(o["id"], {})
            v = metrics.get(self.objective_metric(o)) if declared else None
            if not isinstance(v, (int, float)) or "rank" not in o:
                return False
            sign = -1 if declared.get("direction") == "maximize" else 1
            scale = o["parameters"].get("scale", 1)
            t = _slack(v, v, self.tolerance(declared["metric"]))
            if o.get("resolution"):
                step = assembler.step_of(o["resolution"])
                buckets = range(assembler.bucket(v - t, o["resolution"]), assembler.bucket(v + t, o["resolution"]) + 1)
                add(o["rank"], [o["weight"] * sign * float(k * step) / scale for k in buckets])
            else:
                low, high = sorted(o["weight"] * sign * x / scale for x in (v - t, v + t))
                add(o["rank"], low=low, high=high)
        for c in applied["constraints"]:
            if c["hardness"] != "soft":
                continue
            penalty = penalties.get(c.get("instanceId", c["id"]))
            if not isinstance(penalty, (int, float)) or "rank" not in c:
                return False
            add(c["rank"], low=c["weight"] * penalty, high=c["weight"] * penalty)
        if len(ranks) != len(value):  # one item per distinct rank used, in increasing order: 10 and 20 give two
            return False
        for item, rank in zip(value, sorted(ranks), strict=True):
            bucketed, low, high = ranks[rank]
            slack = _slack(item, item, lex)
            if not any(low + sum(c) - slack <= item <= high + sum(c) + slack for c in itertools.product(*bucketed)):
                return False
        return True

    def evaluate(self, request: dict[str, Any]) -> dict[str, Any]:
        """Run the reference evaluator on one `EvaluatorRequest` and return its `EvaluatorResponse`.

        The evaluator runs as its `command` in the package folder. A command that starts with `python3` or
        `python` runs under this interpreter, so that the server needs no other Python on its PATH.
        """
        command = list(self.definition["evaluator"]["command"])
        if command[0] in ("python3", "python"):
            command[0] = sys.executable
        try:
            run = subprocess.run(
                command,
                cwd=self.folder,
                input=json.dumps(request),
                capture_output=True,
                text=True,
                timeout=self.evaluator_timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EvaluatorError(f"the evaluator could not run: {type(exc).__name__}") from exc
        if run.returncode != 0:
            raise EvaluatorError(f"the evaluator exited with status {run.returncode}")
        try:
            answer = json.loads(run.stdout)
        except ValueError as exc:
            raise EvaluatorError("the evaluator did not write JSON") from exc
        problems = core_errors("EvaluatorResponse", answer)
        # Such as a violation computed beyond 2^53-1 and written as an integer, which no message may carry.
        bad = unsafe_value(answer)
        if bad is not None:
            problems.append(f"{bad}: a value JSON cannot carry")
        if problems:
            raise EvaluatorError(f"the evaluator's answer is not an EvaluatorResponse: {problems[:3]}")
        return answer


def metric_key(entry: dict[str, Any]) -> tuple[str, str | None]:
    """What tells a result's metric entries apart: its ID and, for a metric with parameters, the parameters it was
    measured with, since such a metric has one entry for each different set its objectives give
    (problem-definitions.mdx, "Modules", "Metric parameters")."""
    return entry["id"], canonical(entry["parameters"]) if "parameters" in entry else None


def _assigned(tree: ast.Module, name: str) -> Any:
    """The literal value a module assigns to `name` at its top level, or None."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return None
    return None


def agreement_tolerance(
    definition: dict[str, Any], metric: str | None = None, constraint: str | None = None, form: str | None = None
) -> dict[str, float]:
    """What `DefinitionPackage.tolerance` gives, from the definition's document alone."""
    if metric is not None:
        named = [m for m in definition["metrics"] if m["id"] == metric]
    elif constraint is not None:
        named = [c for c in definition["constraints"] if c["id"] == constraint]
    else:
        named = [f for f in definition.get("combinedObjectiveForms") or [] if f["form"] == form]
        named = named or [definition["combinedObjective"]]
    return (named[0].get("tolerance") if named else None) or definition["tolerance"]


def _slack(a: float, b: float, tolerance: dict[str, float]) -> float:
    """How far apart two numbers may be and still agree: the absolute tolerance, or the relative one of the larger
    (problem-definitions.mdx, "Tolerances")."""
    return max(tolerance["absolute"], tolerance["relative"] * max(abs(a), abs(b)))


def ranked(selection: dict[str, Any]) -> bool:
    """Whether a selection gives any objective or soft instance a rank, and so is combined `lexicographic`
    (selection.mdx, "Selected objectives and constraints")."""
    return any("rank" in o for o in selection.get("objectives", [])) or any(
        "rank" in c for c in selection.get("constraints", []) if c.get("hardness") == "soft"
    )


def _minor(version: str) -> tuple[str, ...]:
    return tuple(version.split("-")[0].split("+")[0].split(".")[:2])


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
