"""The definition check, in Python: a Problem Definition package against the Core schema, its digests, its own
schemas and its reference evaluator (problem-definitions.mdx, "The definition check").

This follows the specification repository's `scripts/check-definitions.mjs`, which checks the published packages
in `npm run check` and stays the reference: run here, the same rules need no specification checkout and no Node.

A package passes when:

- `definition.json` is a valid `ProblemDefinition`; the evaluator and every case match their SHA-256 digests;
  every case file in `cases/` is listed;
- it is assembled from a lock, or it is a version published whole before the first release: its ID, version and digest
  (the SHA-256 of `definition.json`) are listed in the specification's `problems/published-whole.json`, vendored as
  `spec/published-whole.json` (problem-definitions.mdx, "Versions published whole");
- for a definition assembled from a lock: `lock.json` is beside it, names the same definition, and its RFC 8785
  SHA-256 is the digest `definition.json` gives it (`ocp_sdk.assembly_check` checks the assembly itself, as the
  specification's `scripts/packages.py check` does); every metric, objective and constraint names in `definedBy`
  the base or part the lock pins that defines it, an objective or a constraint its own part; a definition written
  whole has no `definedBy`;
- a case that states its input and selection admit no plan (`expected.infeasible`) is accepted (valid), a plan it
  carries breaks a hard instance it selects, it gives a conflict set or a reason (one of them), and every member of
  its conflict set is a hard instance of its selection; a definition written whole has no base module to list its
  solutions, so it gives a reason (`ocp_sdk.assembly_check` tries every solution of a definition with a lock);
- every case is a valid `ProblemDefinitionCaseFile` whose layer matches its listing, and every issue code is
  Core's or one the definition adds;
- a case whose request breaks the input schema or a parameters schema is an input case expecting exactly those
  `INVALID_DATA` or `UNSUPPORTED_SELECTION` issues (a path matching when one contains the other, an unknown ID's
  exactly), with the issues of Selection's rules it breaks, which read no input (a repeated ID, a missing or
  misplaced rank or resolution), matched exactly; the evaluator is not run on it;
- every other case's solution satisfies the solution schema, every location `detail` its constraint's
  `locationDetailSchema`, and the evaluator, run in the package folder, gives the case its expected response
  (numbers within tolerance, issues by code, path and rule, locations in any order);
- every `requiredBy` and `requiredWhenSoft` entry names something defined; every objective a defined metric;
- every input field's path reaches its schema through `properties` and array `items` alone, and its `presence` is
  `required` exactly when its object's schema lists it in `required`;
- every case's request is an applied selection: each selected objective's and constraint's parameters hold every
  parameter its schema gives a default for;
- every object of the input schema has the vendor data slot, and vendor data added to an accepted input changes
  no answer (packages from protocol version 2026-12-11 on);
- a vendor data key the definition declares (`vendorData`, from a vendor part) is read by parts it defines, is
  checked against its schema only on a case that selects a part that reads it, as `INVALID_DATA` at the key, and
  on a case that selects none of them, a value its schema refuses is still accepted by the input schema;
- a patch of a version published whole changes nothing but descriptions and added cases, against the previous patch
  next to it (a definition assembled from a lock names its own version and lock digest in its Evaluator and cases,
  so its version is judged on its lock, by `ocp_sdk.bump_check`); from 1.0 a minor version's evaluator answers every
  case of the previous minor version the same, for what it defines;
- coverage: every metric computed, objective measured, rule broken, constraint violated, added issue code
  reported and optional input field left out by at least one case; for a definition assembled from a lock, every
  selection a field's `requiredBy` or `requiredWhenSoft` names shown requiring it: a case selects that objective or
  constraint (soft, for `requiredWhenSoft`), or has that open enum value at its field, and expects
  `MISSING_REQUIRED_DATA` at the field. The declaration says which selections need the field; only a case shows that
  the Evaluator refuses an input without it (problem-definitions.mdx, "The definition check").
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .canonical import sha256 as canonical_sha256
from .definition import DefinitionPackage, EvaluatorError, published_whole
from .schema import core_errors, schema_issues, validator
from .spec.assembler import objects_at
from .testing import close, combined_tolerance
from .wire import pointer

CORE_ISSUE_CODES = {
    "INVALID_DATA",
    "UNSUPPORTED_SELECTION",
    "UNKNOWN_REFERENCE",
    "MISSING_REQUIRED_DATA",
    "RULE_BROKEN",
    "DUPLICATE_ID",
}
PUBLISHED_BEFORE_VENDOR_DATA = {
    f"{p}@0.1.{n}" for p in ("inventory.replenishment", "routing.vehicles", "scheduling.shifts") for n in (0, 1)
}
"""Packages published before vendor data slots and checked patches (2026-12-11): kept as published."""
VENDOR_DATA_REF = "https://optimizationcontextprotocol.io/schemas/draft/core.json#/$defs/VendorData"
VENDOR_KEY = "org.example.check/noise"
EXACT = {"absolute": 0.0, "relative": 0.0}
UNKNOWN_ID = re.compile(r"^/(objectives|constraints)/[0-9]+/id$")


@dataclass
class Report:
    """What the check found for one package."""

    folder: Path
    name: str
    errors: list[str] = field(default_factory=list)
    cases: int = 0
    by_layer: dict[str, int] = field(default_factory=dict)
    evaluator_runs: int = 0
    schema_only: int = 0
    coverage: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def __str__(self) -> str:
        lines = [f"{'✓' if self.ok else '✗'} {self.name} ({self.folder})", *(f"  {e}" for e in self.errors)]
        if any(e.endswith("digest does not match") for e in self.errors):
            lines.append(
                "  a file changed after its digest was pinned: re-run your build script (`write_package`, such as "
                "`uv run python build.py`) to pin the files again"
            )
        if self.errors and not self.cases:
            return "\n".join(lines)  # stopped before any case was read
        layers = ", ".join(f"{n} {layer}" for layer, n in self.by_layer.items())
        lines.append(
            f"  {self.cases} cases ({layers}); {self.evaluator_runs} run through the Evaluator, "
            f"{self.schema_only} confirmed by the schemas alone"
        )
        if self.coverage:
            lines.append(f"  coverage: {'; '.join(self.coverage)}")
        return "\n".join(lines)


def find_packages(root: str | Path) -> list[Path]:
    """`root` if it holds `definition.json`, else every package folder under it."""
    root = Path(root)
    if (root / "definition.json").is_file():
        return [root]
    from .assembly import files_named

    return sorted(p.parent for p in files_named(root, "definition.json"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def differs(expected: Any, actual: Any, tol: dict[str, float], path: str = "") -> str | None:
    """The first difference between two JSON values, numbers within `tol`; None when they agree."""
    here = path or "/"
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return f"{here}: expected {len(expected)} items"
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            if found := differs(e, a, tol, f"{path}/{i}"):
                return found
        return None
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{here}: expected an object"
        for k in expected.keys() | actual.keys():
            if k not in actual:
                return f"{path}/{k}: missing"
            if k not in expected:
                return f"{path}/{k}: not expected"
            if found := differs(expected[k], actual[k], tol, f"{path}/{k}"):
                return found
        return None
    return (
        None if close(expected, actual, tol) else f"{here}: expected {json.dumps(expected)}, got {json.dumps(actual)}"
    )


def _issue_key(i: dict[str, Any]) -> str:
    return json.dumps({"code": i.get("code"), "path": i.get("path"), "rule": i.get("rule")}, sort_keys=True)


def _sorted_locations(e: dict[str, Any]) -> dict[str, Any]:
    return {**e, "locations": sorted(e.get("locations") or [], key=lambda x: json.dumps(x, sort_keys=True))}


def response_differs(expected: dict, actual: dict, package: DefinitionPackage, request: dict) -> str | None:
    """An evaluator response against a case's expected one, metric by metric with each one's tolerance. A case's
    statement that its input admits no plan (`infeasible`) is not part of the response."""
    expected = {k: v for k, v in expected.items() if k != "infeasible"}
    base = package.definition["tolerance"]
    id_of = {a["instanceId"]: a["id"] for a in request["constraints"]}
    rest_e = {k: v for k, v in expected.items() if k not in ("metrics", "constraints", "issues")}
    rest_a = {k: v for k, v in actual.items() if k not in ("metrics", "constraints", "issues")}
    found = differs(rest_e, rest_a, combined_tolerance(package, expected.get("combinedObjective"))) or differs(
        sorted(map(_issue_key, expected.get("issues", []))), sorted(map(_issue_key, actual.get("issues", []))), base
    )
    if found:
        return found
    em, am = expected.get("metrics", []), actual.get("metrics", [])
    if len(em) != len(am):
        return f"/metrics: expected {len(em)}, got {len(am)}"
    for i, (e, a) in enumerate(zip(em, am, strict=True)):
        own = package.metrics.get(e.get("id"), {}).get("tolerance") or base
        if found := differs(e, a, own, f"/metrics/{i}"):
            return found
    ec, ac = expected.get("constraints", []), actual.get("constraints", [])
    if len(ec) != len(ac):
        return f"/constraints: expected {len(ec)}, got {len(ac)}"
    for i, (e, a) in enumerate(zip(ec, ac, strict=True)):
        own = package.constraints.get(id_of.get(e.get("instanceId")), {}).get("tolerance") or base
        if found := differs(_sorted_locations(e), _sorted_locations(a), own, f"/constraints/{i}"):
            return found
    return None


def left_out(value: Any, path: str) -> bool:
    """Whether a JSON Pointer with `-` for "every item" is absent somewhere in `value`."""
    steps = path.split("/")[1:]

    def walk(v: Any, i: int) -> bool:
        if i == len(steps):
            return False
        if steps[i] == "-":
            return isinstance(v, list) and any(walk(item, i + 1) for item in v)
        if not isinstance(v, dict):
            return False
        return True if steps[i] not in v else walk(v[steps[i]], i + 1)

    return walk(value, 0)


def at_field(issue_path: str, field_path: str) -> bool:
    """Whether an issue's path is at an input field's place: `/input` and the field's path, each `-` an array
    index."""
    got = issue_path.split("/")[1:]
    want = ["input", *field_path.split("/")[1:]]
    return len(got) == len(want) and all(w == g or (w == "-" and g.isdigit()) for w, g in zip(want, got, strict=True))


def values_at(value: Any, path: str) -> list[Any]:
    """The values at a JSON Pointer with `-` for "every item"."""
    out: list[Any] = []

    def walk(v: Any, steps: list[str]) -> None:
        if not steps:
            out.append(v)
            return
        step, rest = steps[0], steps[1:]
        if step == "-":
            if isinstance(v, list):
                for item in v:
                    walk(item, rest)
            return
        if isinstance(v, dict) and step in v:
            walk(v[step], rest)

    walk(value, path.split("/")[1:])
    return out


def schema_presence(schema: Any, path: str) -> str | None:
    """What the input schema says of the field at `path` (a JSON Pointer, `-` for every array item): `required` when
    the object schema that holds it lists it in `required`, else `optional`. None when the path does not reach the
    field's schema through `properties` and array `items` alone, such as a field inside a `oneOf` branch
    (problem-definitions.mdx, "The definition check")."""
    steps = path.split("/")[1:]
    node = schema
    for i, step in enumerate(steps):
        if not isinstance(node, dict):
            return None
        if step == "-":
            node = node.get("items")
            continue
        properties = node.get("properties")
        if not isinstance(properties, dict) or step not in properties:
            return None
        if i == len(steps) - 1:
            return "required" if step in (node.get("required") or []) else "optional"
        node = properties[step]
    return None


def selection_rule_issues(request: dict[str, Any], definition: dict[str, Any]) -> list[dict[str, str]]:
    """The issues of Selection's rules, which read no input (basic/selection.mdx, "Selected objectives and
    constraints"), as the assembled Evaluator checks them: item by item, objectives first, an item whose ID the
    definition does not have skipped; a repeated objective or instance ID is DUPLICATE_ID at the second item; in a
    ranked selection, an objective without its rank or resolution, or a soft instance without its rank, is
    UNSUPPORTED_SELECTION at the item; without ranks, a resolution is UNSUPPORTED_SELECTION at the field."""
    found = []
    objectives, constraints = request.get("objectives") or [], request.get("constraints") or []
    ranked = any("rank" in o for o in objectives) or any(k["hardness"] == "soft" and "rank" in k for k in constraints)
    objective_ids = {o["id"] for o in definition["objectives"]}
    constraint_ids = {k["id"] for k in definition["constraints"]}
    seen: set[str] = set()
    for i, o in enumerate(objectives):
        if o["id"] not in objective_ids:
            continue
        if o["id"] in seen:
            found.append({"code": "DUPLICATE_ID", "path": f"/objectives/{i}"})
            continue
        seen.add(o["id"])
        if ranked and ("rank" not in o or "resolution" not in o):
            found.append({"code": "UNSUPPORTED_SELECTION", "path": f"/objectives/{i}"})
        if not ranked and "resolution" in o:
            found.append({"code": "UNSUPPORTED_SELECTION", "path": f"/objectives/{i}/resolution"})
    seen = set()
    for i, k in enumerate(constraints):
        if k["id"] not in constraint_ids:
            continue
        instance = k.get("instanceId") or k["id"]
        if instance in seen:
            found.append({"code": "DUPLICATE_ID", "path": f"/constraints/{i}"})
            continue
        seen.add(instance)
        if ranked and k["hardness"] == "soft" and "rank" not in k:
            found.append({"code": "UNSUPPORTED_SELECTION", "path": f"/constraints/{i}"})
    return found


def _is_object_schema(node: Any) -> bool:
    if not isinstance(node, dict) or not isinstance(node.get("properties"), dict):
        return False
    kind = node.get("type")
    return kind is None or kind == "object" or (isinstance(kind, list) and "object" in kind)


def missing_slots(schema: Any) -> list[str]:
    """Every object schema of the input that declares properties but not the vendor data slot, by path."""
    missing: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}/{i}")
            return
        if not isinstance(node, dict):
            return
        if node.get("$ref") == VENDOR_DATA_REF:  # a slot itself, with the keys a vendor part declares under it
            return
        if _is_object_schema(node) and (node["properties"].get("vendorData") or {}).get("$ref") != VENDOR_DATA_REF:
            missing.append(path or "/")
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                for name, sub in v.items():
                    walk(sub, f"{path}/properties/{name}")
            else:
                walk(v, f"{path}/{k}")

    walk(schema, "")
    return missing


def with_vendor_data(value: Any, accepts: Any) -> Any:
    """`value` with vendor data on every object the input schema still accepts it on."""
    copied = copy.deepcopy(value)
    objects: list[dict] = []

    def walk(v: Any) -> None:
        if isinstance(v, list):
            for item in v:
                walk(item)
        elif isinstance(v, dict):
            objects.append(v)
            for item in list(v.values()):
                walk(item)

    walk(copied)
    for o in objects:
        if "vendorData" in o:
            continue
        o["vendorData"] = {VENDOR_KEY: {"seed": random.random(), "items": [1, "two", None]}}
        if not accepts(copied):
            del o["vendorData"]
    return copied


def _version(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("-")[0].split("."))


def _patch_shape(definition: dict) -> Any:
    def strip(node: Any, under_properties: bool) -> Any:
        if isinstance(node, list):
            return [strip(v, False) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, v in node.items():
            if not under_properties and k in ("const", "enum", "default"):
                out[k] = v
                continue
            if not under_properties and (
                k in ("examples", "$comment") or (k in ("description", "title") and isinstance(v, str))
            ):
                continue
            out[k] = strip(
                v,
                k in ("properties", "$defs", "patternProperties", "dependentSchemas", "definitions")
                and not under_properties,
            )
        return out

    return strip({k: v for k, v in definition.items() if k not in ("version", "cases")}, False)


def _load(folder: Path) -> dict:
    return json.loads((folder / "definition.json").read_text(encoding="utf-8"))


def check_versions(folder: Path, definition: dict) -> list[str]:
    """The patch and minor-version rules against the package's siblings (basic/versioning.mdx)."""
    if f"{definition['id']}@{definition['version']}" in PUBLISHED_BEFORE_VENDOR_DATA:
        return []
    errors: list[str] = []
    major, minor, patch = _version(definition["version"])[:3]
    others = [(d, _version(_load(d)["version"])) for d in folder.parent.iterdir() if (d / "definition.json").is_file()]
    earlier_patches = sorted((v, d) for d, v in others if v[0] == major and v[1] == minor and v[2] < patch)
    # A definition assembled from a lock gets its patch judged on its lock and pins (ocp_sdk.bump_check.lock_compare;
    # basic/versioning.mdx, "A patch version").
    if patch > 0 and earlier_patches and not definition.get("lock"):
        older = _load(earlier_patches[-1][1])
        label = f"{definition['id']} {definition['version']} as a patch of {older['version']}"
        if older["evaluator"] != definition["evaluator"]:
            errors.append(f"{label}: the evaluator changed")
        if found := differs(_patch_shape(older), _patch_shape(definition), EXACT):
            errors.append(f"{label}: definition.json changes more than descriptions, at {found}")
        kept = {(c["path"], c["digest"]["sha256"]) for c in definition["cases"]}
        errors += [
            f"{label}: case {c['path']} was changed or removed"
            for c in older["cases"]
            if (c["path"], c["digest"]["sha256"]) not in kept
        ]
    earlier_minors = sorted((v, d) for d, v in others if v[0] == major and v[1] < minor)
    if major >= 1 and minor > 0 and earlier_minors:
        older_dir = earlier_minors[-1][1]
        older = DefinitionPackage(older_dir)
        newer = DefinitionPackage(folder)
        label = f"{definition['id']} {definition['version']} as an addition to {older.version}"
        for entry, case in zip(older.definition["cases"], older.cases(), strict=True):
            issues = case["expected"].get("issues") or []
            if (
                case["layer"] == "problem_definition_input"
                and case["expected"].get("valid") is False
                and all(i["code"] in ("INVALID_DATA", "UNSUPPORTED_SELECTION") for i in issues)
            ):
                continue
            try:
                answer = newer.evaluate(case["request"])
            except EvaluatorError:
                errors.append(f"{label}: {entry['path']}: the evaluator did not answer")
                continue
            answer = {**answer, "metrics": [m for m in answer.get("metrics", []) if m["id"] in older.metrics]}
            if found := response_differs(case["expected"], answer, older, case["request"]):
                errors.append(f"{label}: {entry['path']} is answered differently, at {found}")
    return errors


def check_package(folder: str | Path, expect_folder_name: bool = False) -> Report:
    """Check one package folder; `expect_folder_name` also requires it to sit at `<id>/<version>/`."""
    folder = Path(folder)
    report = Report(folder, folder.name)
    fail = report.errors.append
    try:
        definition = _load(folder)
    except (OSError, ValueError) as exc:
        fail(f"definition.json: {exc}")
        return report
    if problems := core_errors("ProblemDefinition", definition):
        fail(f"definition.json is not a valid ProblemDefinition: {problems[:3]}")
        return report
    report.name = f"{definition['id']} {definition['version']}"
    if expect_folder_name and not folder.resolve().as_posix().endswith(f"/{definition['id']}/{definition['version']}"):
        fail(f"folder {folder} does not match {definition['id']}/{definition['version']}")
    if definition.get("lock"):
        # A definition assembled from a lock: the lock is beside it, its RFC 8785 SHA-256 is the definition's digest,
        # and it names the same definition (problem-definitions.mdx, "The definition check").
        named, lock_path = definition["lock"], folder / definition["lock"]["path"]
        if not lock_path.is_file():
            fail(f"{named['path']}: named by definition.json but missing")
        else:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            if canonical_sha256(lock) != named["digest"]["sha256"]:
                fail(f"{named['path']}: its RFC 8785 SHA-256 is not definition.json's lock digest")
            if (lock.get("id"), lock.get("version")) != (definition["id"], definition["version"]):
                fail(f"{named['path']}: names {lock.get('id')} {lock.get('version')}, not {report.name}")
            # Who defines each metric, objective and constraint: a base or part the lock pins, at its pinned version
            # (problem-definitions.mdx, "Assembly").
            pinned = {f"base {lock['base']['id']} {lock['base']['version']}"}
            pinned |= {
                f"{kind} {p['id']} {p['version']}" for kind in ("objective", "constraint") for p in lock[kind + "s"]
            }

            def named_by(d: dict) -> str | None:
                by = d.get("definedBy")
                return by and f"{by['kind']} {by['id']} {by['version']}"

            for m in definition["metrics"]:
                if named_by(m) not in pinned:
                    fail(f"metric {m['id']}: definedBy {named_by(m) or 'is missing'}, not a base or part the lock pins")
            for kind in ("objective", "constraint"):
                for d in definition[kind + "s"]:
                    by = d.get("definedBy")
                    if not by or by["kind"] != kind or by["id"] != d["id"] or named_by(d) not in pinned:
                        fail(
                            f"{kind} {d['id']}: definedBy {named_by(d) or 'is missing'}, not its own {kind} part as "
                            "the lock pins it"
                        )
    else:
        # Written whole: only a version published that way before the first release, as the list names it.
        if not published_whole(definition["id"], definition["version"], _sha256(folder / "definition.json")):
            fail(
                "written whole, without a lock, and not a version published whole before the first release "
                "(problems/published-whole.json): build it from a base and parts pinned by a lock"
            )
        for d in [*definition["metrics"], *definition["objectives"], *definition["constraints"]]:
            if d.get("definedBy"):
                fail(f"{d['id']}: definedBy names a base or part, but the definition is written whole, without a lock")
    evaluator = folder / definition["evaluator"]["path"]
    if not evaluator.is_file() or _sha256(evaluator) != definition["evaluator"]["digest"]["sha256"]:
        fail(f"{definition['evaluator']['path']}: digest does not match")
    listed = {c["path"] for c in definition["cases"]}
    for c in definition["cases"]:
        if not (folder / c["path"]).is_file():
            fail(f"{c['path']}: listed but missing")
        elif _sha256(folder / c["path"]) != c["digest"]["sha256"]:
            fail(f"{c['path']}: digest does not match")
    if (folder / "cases").is_dir():
        fail_unlisted = [f"cases/{p.name}" for p in sorted((folder / "cases").glob("*.json"))]
        for path in fail_unlisted:
            if path not in listed:
                fail(f"{path}: not listed in definition.json")
    if report.errors:
        return report
    package = DefinitionPackage(folder)

    input_check = validator(definition["inputSchema"])
    slotted = f"{definition['id']}@{definition['version']}" not in PUBLISHED_BEFORE_VENDOR_DATA
    if slotted:
        for where in missing_slots(definition["inputSchema"]):
            fail(
                f"inputSchema{'' if where == '/' else where}: an object without the vendor data slot "
                f"(vendorData, $ref {VENDOR_DATA_REF})"
            )
    key_checks = [(vd, validator(vd["schema"])) for vd in definition.get("vendorData") or []]
    defined_ids = {o["id"] for o in definition["objectives"]} | {k["id"] for k in definition["constraints"]}
    for vd in definition.get("vendorData") or []:
        for name in vd["readBy"]:
            if name not in defined_ids:
                fail(f"vendorData {vd['key']}: read by {name}, which the definition does not define")
    solution_check = validator(definition["solutionSchema"])

    def params_check(d: dict) -> Any:
        schema = d.get("parametersSchema", True)
        return validator(({} if schema else {"not": {}}) if isinstance(schema, bool) else schema)

    details = {
        k["id"]: validator(k["locationDetailSchema"])
        for k in definition["constraints"]
        if k.get("locationDetailSchema")
    }
    added = {i["code"] for i in definition.get("issueCodes") or []}
    selectable = {o["id"] for o in definition["objectives"]} | {k["id"] for k in definition["constraints"]}
    enum_values = [
        (e["field"], v["value"]) for e in definition.get("openEnums") or [] for v in e.get("knownValues") or []
    ]
    selectable |= {value for _, value in enum_values}
    # Each selection that requires a field, as `{field} for {id}`, ` soft` added for requiredWhenSoft.
    requirements = [
        (f["path"], name, soft)
        for f in definition["inputFields"]
        for soft, key in ((False, "requiredBy"), (True, "requiredWhenSoft"))
        for name in f.get(key) or []
    ]

    def requirement_name(r: tuple[str, str, bool]) -> str:
        return f"{r[0]} for {r[1]}{' soft' if r[2] else ''}"

    def requires(r: tuple[str, str, bool], request: dict[str, Any]) -> bool:
        _, name, soft = r
        return (
            any(not soft and o["id"] == name for o in request.get("objectives") or [])
            or any(
                k["id"] == name and (not soft or k.get("hardness") == "soft") for k in request.get("constraints") or []
            )
            or (
                not soft and any(value == name and name in values_at(request["input"], at) for at, value in enum_values)
            )
        )

    for f in definition["inputFields"]:
        for name in [*(f.get("requiredBy") or []), *(f.get("requiredWhenSoft") or [])]:
            if name not in selectable:
                fail(f"inputFields {f['path']}: requiredBy names {name}, which the definition does not define")
        if f["presence"] == "optional" and not f.get("whenAbsent"):
            fail(f"inputFields {f['path']}: optional, but whenAbsent is null")
        if f["presence"] == "required" and (f.get("requiredBy") or f.get("requiredWhenSoft")):
            fail(f"inputFields {f['path']}: required always, yet lists selections that require it")
        # `presence` says whether every input has the field; the input schema decides whether an input may leave it
        # out (schema.mdx, InputFieldDefinition).
        declared, by_schema = f["presence"], schema_presence(definition["inputSchema"], f["path"])
        if by_schema is None:
            fail(
                f"inputFields {f['path']}: the path does not reach a field of the input schema through properties "
                "and items"
            )
        elif by_schema != declared:
            fail(
                f"inputFields {f['path']}: declared {declared}, but the input schema "
                + ("lists it in its object's required" if by_schema == "required" else "lets an input leave it out")
            )
        for name in f.get("requiredWhenSoft") or []:
            if name not in package.constraints:
                fail(f"inputFields {f['path']}: requiredWhenSoft names {name}, which is not a constraint")
    for o in definition["objectives"]:
        if o["metric"] not in package.metrics:
            fail(f"objective {o['id']}: optimizes {o['metric']}, which the definition does not define")
    seen: dict[str, set[str]] = {
        k: set() for k in ("rules", "constraints", "codes", "left_out", "metrics", "objs", "required")
    }

    for entry in definition["cases"]:
        path = entry["path"]
        case = json.loads((folder / path).read_text(encoding="utf-8"))
        if problems := core_errors("ProblemDefinitionCaseFile", case):
            fail(f"{path} is not a valid ProblemDefinitionCaseFile: {problems[:3]}")
            continue
        if case["layer"] != entry["layer"]:
            fail(f"{path}: layer {case['layer']} differs from definition.json's {entry['layer']}")
        report.cases += 1
        report.by_layer[case["layer"]] = report.by_layer.get(case["layer"], 0) + 1
        request, expected = case["request"], case["expected"]
        for i in expected.get("issues") or []:
            seen["codes"].add(i["code"])
            if i.get("rule"):
                seen["rules"].add(i["rule"])
            if i["code"] not in CORE_ISSUE_CODES and i["code"] not in added:
                fail(f"{path}: issue code {i['code']} is neither Core's nor in the definition's issueCodes")
        # The Evaluator reads an applied selection: nothing left to a default (schema.mdx, AppliedObjective and
        # AppliedConstraint), so every parameter its schema gives a default for is written out.
        for kind, defined in (("objectives", package.objectives), ("constraints", package.constraints)):
            for i, chosen in enumerate(request.get(kind) or []):
                d = defined.get(chosen["id"])
                schema = d.get("parametersSchema") if d else None
                properties = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
                sent = chosen.get("parameters") if isinstance(chosen.get("parameters"), dict) else {}
                for name, s in properties.items():
                    if isinstance(s, dict) and "default" in s and name not in sent:
                        fail(
                            f"{path}: /{kind}/{i}/parameters leaves out {name}, which its schema gives a default "
                            "for: a case's request is an applied selection"
                        )
        # Schema checks come before the evaluator.
        rejected = schema_issues(input_check, request["input"], "/input", "INVALID_DATA")
        # A declared vendor data key is checked against its schema only when a part that reads it is selected.
        chosen_ids = {x["id"] for x in [*(request.get("objectives") or []), *(request.get("constraints") or [])]}
        for vd, check in key_checks:
            if not chosen_ids & set(vd["readBy"]):
                continue
            for where, o in objects_at(request["input"], vd["at"]):
                slot = o.get("vendorData")
                if isinstance(slot, dict) and vd["key"] in slot:
                    at = f"{where}/vendorData{pointer([vd['key']])}"
                    rejected += schema_issues(check, slot[vd["key"]], at, "INVALID_DATA")
        for kind, defined in (("objectives", package.objectives), ("constraints", package.constraints)):
            for i, chosen in enumerate(request.get(kind) or []):
                d = defined.get(chosen["id"])
                if d is None:
                    rejected.append({"code": "UNSUPPORTED_SELECTION", "path": f"/{kind}/{i}/id"})
                    continue
                prefix = f"/{kind}/{i}/parameters"
                rejected += schema_issues(
                    params_check(d), chosen.get("parameters", {}), prefix, "UNSUPPORTED_SELECTION"
                )
        if rejected:
            report.schema_only += 1
            issues = expected.get("issues") or []
            shown = ", ".join(f"{r['code']} {r['path']}" for r in rejected)
            if case["layer"] != "problem_definition_input" or expected.get("valid") is not False or not issues:
                fail(f"{path}: the request breaks a schema: {shown}")
                continue

            # With a schema broken, none of the definition's own checks run, but Selection's rules, which read no
            # input, still do (server/validate.mdx, "Rules"), each at the one path Selection's table gives.
            given = [r | {"exact": False} for r in rejected]
            given += [r | {"exact": True} for r in selection_rule_issues(request, definition)]

            def related(a: str, b: str) -> bool:
                unknown = UNKNOWN_ID.match(a) or UNKNOWN_ID.match(b)
                return a == b or (not unknown and (a.startswith(b + "/") or b.startswith(a + "/")))

            def match(i: dict, r: dict) -> bool:
                same = i["path"] == r["path"] if r["exact"] else related(i["path"], r["path"])
                return i["code"] == r["code"] and same and not i.get("rule")

            for i in issues:
                if not any(match(i, r) for r in given):
                    rule = f" for rule {i['rule']}" if i.get("rule") else ""
                    fail(f"{path}: expects {i['code']} at {i['path']}{rule}, but the schemas reject {shown}")
            for r in given:
                if not any(match(i, r) for i in issues):
                    said = "Selection's rules" if r["exact"] else "the schemas"
                    fail(f"{path}: {said} also give {r['code']} {r['path']}, which the case does not expect")
            continue
        judged = expected.get("valid") is not False or (
            request.get("solution") is not None
            and any(i["code"] != "MISSING_REQUIRED_DATA" for i in expected.get("issues") or [])
        )
        if judged:
            for f in definition["inputFields"]:
                if f["presence"] == "optional" and left_out(request["input"], f["path"]):
                    seen["left_out"].add(f["path"])
        seen["metrics"].update(m["id"] for m in expected.get("metrics") or [])
        for i in expected.get("issues") or []:
            if i["code"] == "MISSING_REQUIRED_DATA":
                for r in requirements:
                    if at_field(i["path"], r[0]) and requires(r, request):
                        seen["required"].add(requirement_name(r))
        if (
            request.get("solution")
            and expected.get("valid") is not False
            and expected.get("combinedObjective") is not None
        ):
            seen["objs"].update(o["id"] for o in request.get("objectives") or [])
        if request.get("solution") is not None and (errs := list(solution_check.iter_errors(request["solution"]))):
            fail(f"{path}: solution breaks the solution schema: {[e.message[:120] for e in errs[:2]]}")
        id_of = {a["instanceId"]: a["id"] for a in request["constraints"]}
        for e in expected.get("constraints") or []:
            if (e.get("violation") or 0) > 0:
                seen["constraints"].add(id_of.get(e["instanceId"]))
            for i, loc in enumerate(e.get("locations") or []):
                if "detail" not in loc:
                    continue
                check = details.get(id_of.get(e["instanceId"]))
                if check is None:
                    fail(
                        f"{path}: {e['instanceId']} location {i} has a detail, but its constraint has no "
                        "locationDetailSchema"
                    )
                elif errs := list(check.iter_errors(loc["detail"])):
                    fail(f"{path}: {e['instanceId']} location {i} detail: {errs[0].message[:120]}")
        # A case that states its input and selection admit no plan (problem-definitions.mdx, "Cases that admit no
        # plan").
        if claim := expected.get("infeasible"):
            hard = {(k.get("instanceId") or k["id"]): k for k in request["constraints"] if k.get("hardness") == "hard"}
            within = {k["id"]: k["satisfiedWithin"] for k in definition["constraints"]}
            if expected.get("valid") is not True:
                fail(f"{path}: states that no plan exists, so its request must be accepted (valid)")
            elif request.get("solution") and all(
                e["violation"] is not None and e["violation"] <= within[hard[e["instanceId"]]["id"]]
                for e in expected.get("constraints") or []
                if e["instanceId"] in hard
            ):
                fail(f"{path}: its own plan keeps every hard instance, so a plan exists")
            if (claim["conflictSet"] is None) == (claim["reason"] is None):
                fail(f"{path}: gives a conflict set or a reason why not, one of them")
            elif claim["conflictSet"]:
                for m in claim["conflictSet"]["instances"]:
                    if m not in hard:
                        fail(f"{path}: conflict set member {m} is not a hard instance of its selection")
                if not definition.get("lock"):
                    fail(
                        f"{path}: a definition written whole has no base module to list its solutions, so the check "
                        "cannot try them; give a reason instead of a conflict set"
                    )
        report.evaluator_runs += 1
        try:
            answer = package.evaluate(request)
        except EvaluatorError as exc:
            fail(f"{path}: {exc}")
            continue
        if found := response_differs(expected, answer, package, request):
            fail(f"{path}: the evaluator differs at {found}")
        if slotted:
            noisy = {**request, "input": with_vendor_data(request["input"], input_check.is_valid)}
            try:
                again = package.evaluate(noisy)
            except EvaluatorError as exc:
                fail(f"{path}: with vendor data, {exc}")
                continue
            if found := differs(answer, again, EXACT):
                fail(f"{path}: vendor data changed the evaluator's answer, at {found}")
        # A declared key whose readers are not selected is opaque: a value its schema refuses is still accepted.
        for vd, _ in key_checks:
            if chosen_ids & set(vd["readBy"]):
                continue
            refused = copy.deepcopy(request["input"])
            places = list(objects_at(refused, vd["at"]))
            for _, o in places:
                o["vendorData"] = {**(o.get("vendorData") or {}), vd["key"]: {"notWhatTheSchemaSays": True}}
            if places and not input_check.is_valid(refused):
                fail(f"{path}: the input schema refuses {vd['key']} though no part that reads it is selected")

    def coverage(what: str, label: str, every: list[str], got: set) -> None:
        missing = [x for x in every if x not in got]
        report.coverage.append(f"{label} {len(every) - len(missing)}/{len(every)}")
        if missing:
            fail(f"no case {what}: {', '.join(missing)}")

    coverage("breaks rule", "rules broken", [r["id"] for r in definition.get("rules") or []], seen["rules"])
    coverage("violates constraint", "constraints violated", list(package.constraints), seen["constraints"])
    coverage("reports issue code", "added issue codes reported", sorted(added), seen["codes"])
    coverage("computes metric", "metrics computed", list(package.metrics), seen["metrics"])
    coverage("measures objective", "objectives measured", list(package.objectives), seen["objs"])
    optional = [f["path"] for f in definition["inputFields"] if f["presence"] == "optional"]
    coverage("leaves out optional field", "optional fields left out", optional, seen["left_out"])
    # Versions published whole keep the rules they were published with.
    if definition.get("lock"):
        coverage(
            "refuses an input without a field its selection requires",
            "required fields refused",
            [requirement_name(r) for r in requirements],
            seen["required"],
        )
    report.errors += check_versions(folder, definition)
    return report
