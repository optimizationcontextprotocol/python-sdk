"""Bases, parts and locks: find the documents a lock pins, check their digests, and assemble the Problem Definition
package it pins (problem-definitions.mdx, "Bases, parts and locks", "Assembly" and "Modules").

A Problem Definition is written as a base, one part per constraint and one per objective, and a lock that pins the
assembler, one version of each base and part by the SHA-256 of the document's RFC 8785 form, and the lock's
combination cases. Assembly turns the lock into the package that clients, servers and runners read:
`definition.json`, one Evaluator (`evaluator.py`) and the cases. It is a reproducible build: the pinned assembler
always gives the same files from the same lock. The package a lock means is the one its pinned assembler builds: a
package built another way is the same when its Evaluator is byte for byte the assembler's and `definition.json` and
the cases are equal in their RFC 8785 form, the digests `definition.json` gives its files set aside
(problem-definitions.mdx, "Assembly").

The lock pins the assembler, `io.optimizationcontextprotocol/assembler`, by the SHA-256 of its one file, which builds
the package and runs inside every Evaluator it builds. This SDK carries that file unchanged
(`ocp_sdk/spec/assembler.py`, copied by `scripts/sync_spec.py`) and builds with it, so the package it writes is the
specification's; this module finds the documents on disk and checks them, as the specification's
`scripts/packages.py` does, which it follows line by line.

Documents are found under one or more roots laid out as the specification lays them out:

    {base id}/base/{version}/base.json, base.py, cases/
    {base id}/constraints/{part id}/{version}/constraint.json, measure.py, cases/
    {base id}/objectives/{part id}/{version}/objective.json, measure.py, cases/
    {definition id}/{version}/lock.json, combinations/, and beside them the assembled definition.json, evaluator.py,
        cases/

A vendor-prefixed ID, `com.example/max_hours_per_week`, is two folders. A specification checkout has two roots,
`problems/` and `examples/definitions/`; `Layout.at` finds them.

    layout = Layout.at("path/to/specification")
    files, failures = assembled_files(layout.home / "problems/routing.vehicles/0.3.0", layout)
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.resources import files as resource_files
from pathlib import Path
from typing import Any

from .canonical import canonical, digest, file_sha256
from .definition import agreement_tolerance
from .spec import assembler
from .testing import close
from .wire import loads

DOC_NAME = {"base": "base.json", "constraint": "constraint.json", "objective": "objective.json"}
KIND_FOLDER = {"constraint": "constraints", "objective": "objectives"}
VENDOR_DATA_REF = "https://optimizationcontextprotocol.io/schemas/draft/core.json#/$defs/VendorData"
VENDOR_ID = re.compile(
    r"^([a-z]([a-z0-9-]*[a-z0-9])?(\.[a-z]([a-z0-9-]*[a-z0-9])?)+)/[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$"
)
"""The one grammar of every vendor-prefixed identifier, `{vendor-prefix}/{name}` (core.ts, `VendorId`;
basic/extensions.mdx, "Identifier"); its first group is the prefix."""

Key = tuple[str, str | None]
"""A base or a part within a lock: `("base", None)`, `("objective", id)` or `("constraint", id)`."""


def assembler_source() -> str:
    """The assembler's source, exactly the bytes a lock pins: every assembled Evaluator embeds it as text."""
    return resource_files("ocp_sdk").joinpath("spec", "assembler.py").read_bytes().decode("utf-8")


def assembler_pin() -> dict[str, Any]:
    """The `Assembler` a lock pins to be built by this SDK: the assembler it carries, by the SHA-256 of its bytes
    (problem-definitions.mdx, "Assembly", "The assembler and the protocol")."""
    data = assembler_source().encode("utf-8")
    return {
        "id": assembler.ID,
        "version": assembler.VERSION,
        "digest": {"sha256": file_sha256(data)},
    }


def read_json(path: Path) -> Any:
    """A JSON document, refusing a repeated member name, so a digest names one meaning."""
    return loads(path.read_text(encoding="utf-8"))


def dumps(value: Any) -> str:
    """A document as assembly and sealing write it: two-space indentation, UTF-8, a final newline."""
    return assembler.dumps(value)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(value), encoding="utf-8", newline="\n")


def prefix(identifier: str) -> str | None:
    """The vendor prefix of a `VendorId`, or None for a plain ID (or one that is not a `VendorId`)."""
    found = VENDOR_ID.match(identifier)
    return found.group(1) if found else None


def pins(lock: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """(kind, pin) for the base, then each objective, then each constraint, in the lock's order."""
    yield "base", lock["base"]
    for p in lock["objectives"]:
        yield "objective", p
    for p in lock["constraints"]:
        yield "constraint", p


def version_key(version: str) -> tuple[list[int], list[tuple[int, int, str]]]:
    """A version's numbers, and its pre-release identifiers in SemVer's order: numbers by value, before words."""
    numbers, _, pre = version.partition("-")
    return (
        [int(x) for x in numbers.split(".")],
        [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in pre.split(".") if pre],
    )


def caret(range_text: str, version: str) -> bool:
    """npm's and Cargo's caret ranges, which allow changes that keep the left-most non-zero part: ^1.2.0 is >=1.2.0
    <2.0.0; ^0.3.0 is >=0.3.0 <0.4.0; ^0.0.3 is 0.0.3 only. A pre-release is taken only by a range that names one of the
    same x.y.z: ^0.3.0-beta.1 takes 0.3.0-beta.2, and ^0.3.0 does not (problem-definitions.mdx, "Parts"). Without a
    caret, one exact version."""
    if not range_text.startswith("^"):
        return range_text == version
    (want, want_pre), (have, have_pre) = version_key(range_text[1:]), version_key(version)
    if have_pre and not (want_pre and have == want and have_pre >= want_pre):
        return False
    if have < want:
        return False
    fixed = next((n for n, part in enumerate(want) if part > 0), 2) + 1  # up to the left-most non-zero part
    return have[:fixed] == want[:fixed]


# --- Finding documents ---------------------------------------------------------------------------------------


class Layout:
    """Where bases, parts and locks are found: `roots`, each laid out as the specification lays out `problems/`.
    Paths in messages are relative to `home`."""

    def __init__(self, home: str | Path, roots: list[Path] | None = None) -> None:
        self.home = Path(home)
        self.roots = [Path(r) for r in (roots if roots is not None else [self.home])]

    @classmethod
    def at(cls, folder: str | Path, *more: str | Path) -> Layout:
        """The roots under `folder`: `problems/` and `examples/definitions/` for a specification checkout (or a
        copy laid out as one), else `folder` itself; `more` adds roots, each expanded the same way."""
        home = Path(folder)
        roots: list[Path] = []
        for place in [home, *map(Path, more)]:
            for root in _expanded(place):
                if root.resolve() not in {r.resolve() for r in roots}:
                    roots.append(root)
        return cls(home, roots)

    @classmethod
    def around(cls, lock_dir: str | Path, *more: str | Path) -> Layout:
        """The layout a lock's folder sits in: the root above `{definition id}/{version}/`, with the specification's
        other root when the lock is in a checkout's `problems/` or `examples/definitions/`; `more` adds roots."""
        lock_dir = Path(lock_dir)
        lock = read_json(lock_dir / "lock.json")
        root = lock_dir.parents[len(lock["id"].split("/"))]
        if root.name == "problems" and (root.parent / "examples" / "definitions").is_dir():
            return cls.at(root.parent, *more)
        if root.name == "definitions" and root.parent.name == "examples" and (root.parent.parent / "problems").is_dir():
            return cls.at(root.parent.parent, *more)
        layout = cls.at(root, *more)
        if root.resolve() not in {r.resolve() for r in layout.roots}:
            layout.roots.insert(0, root)
        return layout

    def for_lock(self, lock_dir: str | Path, lock: dict[str, Any] | None = None) -> Layout:
        """This layout with the folder above the lock's `{definition id}/{version}/` searched first, as the
        specification's `scripts/packages.py` does, so a lock finds the bases and parts kept beside it."""
        lock_dir = Path(lock_dir)
        lock = lock or read_json(lock_dir / "lock.json")
        own = lock_dir.resolve().parents[len(lock["id"].split("/"))]
        if self.roots and self.roots[0].resolve() == own:
            return self
        return Layout(self.home, [own, *(r for r in self.roots if r.resolve() != own)])

    def relative(self, path: str | Path) -> str:
        try:
            return Path(path).resolve().relative_to(self.home.resolve()).as_posix()
        except ValueError:
            return Path(path).as_posix()

    def package_dir(self, kind: str, base_id: str, pid: str | None, version: str) -> Path:
        """The folder of a base or a part, in the first root that has it."""
        if kind == "base":
            tail = Path(base_id) / "base" / version
        else:
            tail = Path(base_id) / KIND_FOLDER[kind] / str(pid) / version
        for root in self.roots:
            if (root / tail / DOC_NAME[kind]).exists():
                return root / tail
        where = ", ".join(self.relative(r) for r in self.roots)
        raise FileNotFoundError(f"no {kind} {pid or base_id} {version} under {where}")

    def all_packages(self) -> list[Path]:
        """Every base and part folder under the roots."""
        found: list[Path] = []
        for root in self.roots:
            for name in DOC_NAME.values():
                found += [p.parent for p in files_named(root, name) if "cases" not in p.parent.parts]
        return sorted(found)

    def all_locks(self) -> list[Path]:
        """Every lock under the roots in its own `{definition id}/{version}/` folder. A copy of a published package
        elsewhere, such as the one a server reads (`ocp-definition sync`), is not a lock to seal or assemble."""
        found = []
        for root in self.roots:
            for path in files_named(root, "lock.json"):
                lock = read_json(path)
                if path.parent.resolve().as_posix().endswith(f"/{lock.get('id')}/{lock.get('version')}"):
                    found.append(path.parent)
        return sorted(found)


def locks_pinning(folder: str | Path, near: str | Path, layout: Layout | None = None) -> list[Path]:
    """The locks that pin the base or part in `folder`, found where the lock at `near` finds its documents: the
    folder above its `{definition id}/{version}/`, then the layout's roots (the specification's
    `scripts/packages.py`, `locks_pinning`)."""
    folder, near = Path(folder), Path(near)
    kind, doc = document(folder)
    near_lock = read_json(near / "lock.json")
    where = (layout or Layout.around(near)).for_lock(near, near_lock)
    found: list[Path] = []
    for lock_dir in where.all_locks():
        lock = read_json(lock_dir / "lock.json")
        if lock["base"]["id"] != near_lock["base"]["id"] or lock_dir in found:
            continue
        for k, pin in pins(lock):
            if (k, pin["id"], pin["version"]) != (kind, doc["id"], doc["version"]):
                continue
            try:
                there = where.for_lock(lock_dir, lock).package_dir(kind, lock["base"]["id"], pin["id"], pin["version"])
            except FileNotFoundError:
                continue
            if there.resolve() == folder.resolve():
                found.append(lock_dir)
    return found


def files_named(root: Path, name: str) -> list[Path]:
    """Every file called `name` under `root`, outside hidden folders such as `.venv` and `.git`, `__pycache__` and
    `node_modules`."""
    found = []
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = sorted(d for d in subfolders if not d.startswith(".") and d not in SKIPPED)
        if name in names:
            found.append(Path(folder) / name)
    return found


SKIPPED = {"__pycache__", "node_modules"}


def _expanded(place: Path) -> list[Path]:
    spec_like = [place / "problems", place / "examples" / "definitions"]
    found = [p for p in spec_like if p.is_dir()]
    return found or [place]


def document(folder: Path) -> tuple[str, dict[str, Any]]:
    """A base's or a part's kind and document."""
    for kind, name in DOC_NAME.items():
        if (folder / name).exists():
            return kind, read_json(folder / name)
    raise FileNotFoundError(f"{folder} has no base or part document")


# --- Sealing ---------------------------------------------------------------------------------------------------


def listed_cases(folder: Path, subfolder: str) -> list[dict[str, Any]]:
    """Every case file in a subfolder, in name order, with the SHA-256 of its bytes and its layer."""
    files = sorted((folder / subfolder).glob("*.json")) if (folder / subfolder).exists() else []
    return [
        {
            "path": f"{subfolder}/{p.name}",
            "digest": {"sha256": file_sha256(p.read_bytes())},
            "layer": read_json(p)["layer"],
        }
        for p in files
    ]


def seal_package(folder: Path, layout: Layout, check: bool) -> list[str]:
    """A base's or a part's module and case digests: the SHA-256 of each file's bytes. With `check`, nothing is
    written; returns what is stale."""
    kind, doc = document(folder)
    stale = []
    if doc.get("module"):
        found = {"sha256": file_sha256((folder / doc["module"]["path"]).read_bytes())}
        if doc["module"]["digest"] != found:
            stale.append(layout.relative(folder / doc["module"]["path"]))
            doc["module"]["digest"] = found
    cases = listed_cases(folder, "cases")
    if cases != doc["cases"]:
        stale.append(f"{layout.relative(folder / DOC_NAME[kind])} (cases)")
        doc["cases"] = cases
    if stale and not check:
        write_json(folder / DOC_NAME[kind], doc)
    return stale


def seal_lock(folder: Path, layout: Layout, check: bool) -> list[str]:
    """A lock's pins (the SHA-256 of each pinned document's RFC 8785 form), its assembler (of the assembler's bytes)
    and its combination cases (of each file's bytes)."""
    lock = read_json(folder / "lock.json")
    layout = layout.for_lock(folder, lock)
    stale = []
    base_id = lock["base"]["id"]
    label = layout.relative(folder / "lock.json")
    for kind, pin in pins(lock):
        want = digest(read_json(layout.package_dir(kind, base_id, pin["id"], pin["version"]) / DOC_NAME[kind]))
        if pin["digest"] != want:
            stale.append(f"{label}: {kind} {pin['id']} {pin['version']}")
            pin["digest"] = want
    if lock["assembler"] != assembler_pin():
        stale.append(f"{label}: assembler")
        lock["assembler"] = assembler_pin()
    cases = listed_cases(folder, "combinations")
    if cases != lock["cases"]:
        stale.append(f"{label} (cases)")
        lock["cases"] = cases
    if stale and not check:
        write_json(folder / "lock.json", lock)
    return stale


def seal(layout: Layout) -> list[str]:
    """Fill every module, case, pin and assembler digest under the layout's roots; returns what was sealed."""
    done = [s for folder in layout.all_packages() for s in seal_package(folder, layout, check=False)]
    return done + [s for folder in layout.all_locks() for s in seal_lock(folder, layout, check=False)]


# --- Resolving a lock -------------------------------------------------------------------------------------------


def required_extensions(label: str, doc: dict[str, Any]) -> list[str]:
    """This SDK knows no extension in a base, part or lock, so a document that requires one is refused; an optional
    one changes nothing (basic/extensions.mdx, "Extensions in definitions")."""
    return [
        f"{label} requires the extension {key}, which this tool does not know"
        for key, ext in (doc.get("extensions") or {}).items()
        if ext.get("required")
    ]


class Resolved:
    """A lock with its documents, module sources and case files, every digest checked."""

    def __init__(self, lock_dir: str | Path, layout: Layout | None = None, overrides: dict[Key, Path] | None = None):
        """`overrides`: `{(kind, id): folder}` used in place of a pin, unchecked (the version-bump check)."""
        self.lock_dir = Path(lock_dir)
        self.lock: dict[str, Any] = read_json(self.lock_dir / "lock.json")
        self.layout = (layout or Layout.around(self.lock_dir)).for_lock(self.lock_dir, self.lock)
        self.digest: dict[str, str] = digest(self.lock)
        overrides = overrides or {}
        base_id = self.lock["base"]["id"]
        relative = self.layout.relative
        self.folders: dict[Key, Path] = {}
        self.docs: dict[Key, dict[str, Any]] = {}
        self.sources: dict[Key, str] = {}
        problems = required_extensions("the lock", self.lock)
        # Core defines no other part kind, and every pinned part is part of the definition: a tool that does not know
        # a pinned part's kind refuses the lock (problem-definitions.mdx, "Parts").
        for other in self.lock["parts"]:
            problems.append(f"the lock pins a part of kind {other['kind']}, which this tool does not know")
        pinned, have = self.lock["assembler"], assembler_pin()
        if [pinned.get(k) for k in ("id", "version", "digest")] != [have[k] for k in ("id", "version", "digest")]:
            problems.append(
                f"the lock pins the assembler {pinned['id']} {pinned['version']} "
                f"({pinned['digest']['sha256'][:12]}), which this tool does not have"
            )
        self.assembler_source = assembler_source()
        for kind, pin in pins(self.lock):
            key: Key = ("base", None) if kind == "base" else (kind, pin["id"])
            folder = overrides.get(key) or self.layout.package_dir(kind, base_id, pin["id"], pin["version"])
            doc = read_json(folder / DOC_NAME[kind])
            # A document used in place of its pin is named by its own version, not the pin's.
            label = f"{kind} {pin['id']} {doc['version'] if key in overrides else pin['version']}"
            if key not in overrides and (
                digest(doc) != pin["digest"] or doc["version"] != pin["version"] or doc["id"] != pin["id"]
            ):
                problems.append(f"{label}: the document does not match the lock's pin")
            if kind != "base" and (
                doc["base"]["id"] != base_id or not caret(doc["base"]["version"], self.lock["base"]["version"])
            ):
                problems.append(
                    f"{label} is written for base {doc['base']['id']} {doc['base']['version']}; the lock pins "
                    f"{base_id} {self.lock['base']['version']}"
                )
            problems += required_extensions(label, doc)
            if doc.get("module"):
                if doc["module"]["runtime"] != assembler.RUNTIME:
                    problems.append(f"{label}: unknown module runtime {doc['module']['runtime']}")
                data = (folder / doc["module"]["path"]).read_bytes()
                if {"sha256": file_sha256(data)} != doc["module"]["digest"]:
                    problems.append(f"{relative(folder / doc['module']['path'])}: does not match its digest")
                self.sources[key] = data.decode("utf-8")
            for c in doc["cases"]:
                if {"sha256": file_sha256((folder / c["path"]).read_bytes())} != c["digest"]:
                    problems.append(f"{relative(folder / c['path'])}: does not match its digest")
            self.folders[key], self.docs[key] = folder, doc
        for c in self.lock["cases"]:
            if {"sha256": file_sha256((self.lock_dir / c["path"]).read_bytes())} != c["digest"]:
                problems.append(f"{relative(self.lock_dir / c['path'])}: does not match its digest")
        if problems:
            raise ValueError("; ".join(problems))
        self.base: dict[str, Any] = self.docs[("base", None)]
        self.objectives: list[dict[str, Any]] = [self.docs[("objective", p["id"])] for p in self.lock["objectives"]]
        self.constraints: list[dict[str, Any]] = [self.docs[("constraint", p["id"])] for p in self.lock["constraints"]]

    def packages(self) -> list[tuple[Key, dict[str, Any], Path]]:
        """(key, document, folder) for the base, then each objective, then each constraint, in the lock's order."""
        keys: list[Key] = [("base", None)]
        keys += [("objective", d["id"]) for d in self.objectives] + [("constraint", d["id"]) for d in self.constraints]
        return [(k, self.docs[k], self.folders[k]) for k in keys]

    def documents(self) -> dict[str, Any]:
        return {"base": self.base, "objectives": self.objectives, "constraints": self.constraints}

    def module_sources(self) -> dict[str, str]:
        """Each module's source by the assembler's names: `base`, `objective:{id}`, `constraint:{id}`."""
        return {("base" if k[0] == "base" else f"{k[0]}:{k[1]}"): v for k, v in self.sources.items()}

    def combination_cases(self) -> list[tuple[str, dict[str, Any]]]:
        """(label, case) for each of the lock's combination cases."""
        relative = self.layout.relative
        return [(relative(self.lock_dir / c["path"]), read_json(self.lock_dir / c["path"])) for c in self.lock["cases"]]

    def case_list(self) -> list[tuple[dict[str, str], str, dict[str, Any]]]:
        """What the assembler's `build` takes: (package, file name, case) for every case, in the package's order."""
        out = []
        for (kind, _), doc, folder in self.packages():
            for entry in doc["cases"]:
                package = {"kind": kind, "id": doc["id"], "version": doc["version"]}
                out.append((package, Path(entry["path"]).name, read_json(folder / entry["path"])))
        lock = {"kind": "lock", "id": self.lock["id"], "version": self.lock["version"]}
        for entry in self.lock["cases"]:
            out.append((lock, Path(entry["path"]).name, read_json(self.lock_dir / entry["path"])))
        return out

    def definition(self) -> dict[str, Any]:
        """The assembled `definition.json` without its `evaluator` and `cases`, which need every case run."""
        return assembler.definition_document(self.lock, self.documents())

    def build(self) -> dict[str, str]:
        """The package's files, `{name: text}`, as the pinned assembler builds them."""
        with _bundle_modules():
            return assembler.build(
                self.lock, self.documents(), self.module_sources(), self.case_list(), self.assembler_source
            )


Evaluate = Callable[[dict[str, Any]], dict[str, Any]]


@contextmanager
def _bundle_modules() -> Iterator[None]:
    """An assembled Evaluator registers its modules under fixed names, which every Evaluator uses; each Evaluator keeps
    its own, so they are taken out of `sys.modules` again, and two loaded in one process never meet."""
    before = set(sys.modules)
    try:
        yield
    finally:
        for name in [n for n in sys.modules if n not in before and _bundle_module(n)]:
            del sys.modules[name]


def _bundle_module(name: str) -> bool:
    return name in ("ocp_assembler", "ocp_base") or name.startswith(("ocp_objective_", "ocp_constraint_"))


def evaluator_namespace(resolved: Resolved) -> dict[str, Any]:
    """The assembled Evaluator's globals in this process, built exactly as `evaluator.py` builds it: `evaluate`, and
    the base's module as `_base`. For checks, which run it on many requests; a server runs `evaluator.py` as its own
    process (`DefinitionPackage.evaluate`)."""
    namespace: dict[str, Any] = {"__name__": "ocp_bundle"}
    source = assembler.evaluator_text(
        resolved.lock, resolved.documents(), resolved.module_sources(), resolved.assembler_source
    )
    with _bundle_modules():
        exec(compile(source, "<evaluator.py>", "exec"), namespace)  # the definition's own code
    return namespace


def load_evaluator(resolved: Resolved) -> Evaluate:
    """The assembled Evaluator in this process, exactly as `evaluator.py` runs it."""
    return evaluator_namespace(resolved)["evaluate"]


def fresh(request: Any) -> Any:
    """A deep copy through JSON, as a request crosses a process boundary."""
    return json.loads(json.dumps(request))


# --- A base's or a part's cases -------------------------------------------------------------------------------


def own_metric_ids(kind: str, doc: dict[str, Any]) -> set[str]:
    ids = {m["id"] for m in doc["metrics"]}
    if kind == "objective":
        ids.add(doc["metric"])
    return ids


def projection(kind: str, doc: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    """What a base's or a part's case expects of a response: what that package defines (`PackageCaseExpectation`)."""
    ids = own_metric_ids(kind, doc)
    return {
        "valid": response["valid"],
        "metrics": [m for m in response["metrics"] if m["id"] in ids],
        "constraints": response["constraints"],
        "issues": response["issues"],
    }


def issue_keys(issues: list[dict[str, Any]]) -> list[str]:
    return sorted(canonical({"code": i["code"], "path": i["path"], "rule": i.get("rule")}) for i in issues)


def agrees(name: str, expected: Any, got: Any, definition: dict[str, Any], request: dict[str, Any]) -> bool:
    """Whether one field of a response, the metrics, the constraint entries or the combined objective, is the expected
    one: each entry in order, its numbers within its own agreement tolerance or the definition's, and the combined
    objective's within its form's (problem-definitions.mdx, "Tolerances"). `request` says which constraint each
    instance is."""
    if canonical(expected) == canonical(got):
        return True
    if name == "combinedObjective":
        form = "lexicographic" if isinstance(expected, list) else None
        return close(expected, got, agreement_tolerance(definition, form=form))
    if len(expected) != len(got):
        return False
    if name == "metrics":
        own = [agreement_tolerance(definition, metric=e.get("id", "")) for e in expected]
    else:
        constraint = {c["instanceId"]: c["id"] for c in request["constraints"]}
        own = [agreement_tolerance(definition, constraint=constraint.get(e.get("instanceId"), "")) for e in expected]
    return all(close(e, g, tolerance) for e, g, tolerance in zip(expected, got, own, strict=True))


def expectation_differs(
    expected: dict[str, Any], got: dict[str, Any], definition: dict[str, Any], request: dict[str, Any]
) -> str | None:
    """Where a response differs from what a case expects: validity, issues by code, path and rule, and each of the
    metrics, the constraint entries and the combined objective that the expectation has, as `agrees` compares them."""
    if expected["valid"] != got["valid"]:
        return f"valid is {got['valid']}, expected {expected['valid']}"
    if issue_keys(expected["issues"]) != issue_keys(got["issues"]):
        return f"issues {issue_keys(got['issues'])}, expected {issue_keys(expected['issues'])}"
    for name in ("metrics", "constraints", "combinedObjective"):
        if name in expected and not agrees(name, expected[name], got[name], definition, request):
            return f"{name} differ: {canonical(got[name])}, expected {canonical(expected[name])}"
    return None


schema_case = assembler.schema_case
"""Whether a case's request breaks a schema: it expects INVALID_DATA, which only a schema check reports, and the
Evaluator is not run on it (the Evaluator's contract)."""


def selection_problem(kind: str, doc: dict[str, Any], request: dict[str, Any], known: set[str]) -> str | None:
    """A base's case selects no part; a part's selects that part only, or nothing (problem-definitions.mdx, "Cases of
    a base or part")."""
    chosen = [o["id"] for o in request["objectives"]] + [c["id"] for c in request["constraints"]]
    if kind == "base":
        # It may select an ID no part has, to show how an unknown ID is answered.
        parts = sorted({x for x in chosen if x in known})
        return f"a base case selects {', '.join(parts)}" if parts else None
    others = sorted({x for x in chosen if x != doc["id"]})
    if others:
        return f"a {kind} case selects {', '.join(others)}"
    return None


# --- Assembly --------------------------------------------------------------------------------------------------


def assembled_files(lock_dir: str | Path, layout: Layout | None = None) -> tuple[dict[str, str], list[str]]:
    """The assembled package's files `{name: text}` (`definition.json`, `evaluator.py`, `cases/*.json`; the lock is
    beside them already), and every case whose expectation fails: a base's or a part's, for what that package
    defines, and a combination case, for the whole response; and every pinned part that no combination case selects
    (problem-definitions.mdx, "Locks" and "The definition check")."""
    resolved = Resolved(lock_dir, layout)
    relative = resolved.layout.relative
    files = resolved.build()
    evaluate = load_evaluator(resolved)
    definition = resolved.definition()
    failures: list[str] = []
    known = {d["id"] for d in resolved.objectives + resolved.constraints}
    for (kind, _), doc, folder in resolved.packages():
        for entry in doc["cases"]:
            case = read_json(folder / entry["path"])
            label = relative(folder / entry["path"])
            problem = selection_problem(kind, doc, case["request"], known)
            if problem:
                failures.append(f"{label}: {problem}")
            if schema_case(case):
                continue
            answer = projection(kind, doc, evaluate(fresh(case["request"])))
            differs = expectation_differs(case["expected"], answer, definition, case["request"])
            if differs:
                failures.append(f"{label}: {differs}")
    covered: set[str] = set()
    for label, case in resolved.combination_cases():
        chosen = {o["id"] for o in case["request"]["objectives"]} | {c["id"] for c in case["request"]["constraints"]}
        covered |= chosen & known
        if len(chosen & known) < min(2, len(known)):  # a definition with one part has nothing to combine
            failures.append(f"{label}: a combination case selects at least two parts")
        if schema_case(case):
            failures.append(f"{label}: a combination case is run, so it cannot break a schema")
            continue
        differs = expectation_differs(case["expected"], evaluate(fresh(case["request"])), definition, case["request"])
        if differs:
            failures.append(f"{label}: {differs}")
    lock_label = relative(resolved.lock_dir / "lock.json")
    for pid in sorted(known - covered) if len(known) > 1 else ():
        failures.append(f"{lock_label}: {pid} is in none of the lock's combination cases")
    return files, failures


def assemble(lock_dir: str | Path, layout: Layout | None = None, check: bool = False) -> list[str]:
    """Write the assembled package beside the lock, or with `check` compare it with what is there. Returns the cases
    whose expectation fails and, with `check`, every file that differs from the assembly."""
    lock_dir = Path(lock_dir)
    layout = layout or Layout.around(lock_dir)
    files, failures = assembled_files(lock_dir, layout)
    stale = []
    cases_dir = lock_dir / "cases"
    existing = {f"cases/{p.name}" for p in cases_dir.glob("*.json")} if cases_dir.exists() else set()
    for name in sorted(existing - set(files)):
        stale.append(f"{layout.relative(lock_dir / name)} is not assembled from the lock")
        if not check:
            (lock_dir / name).unlink()
    for name, text in files.items():
        path = lock_dir / name
        if not path.exists() or path.read_bytes() != text.encode("utf-8"):
            if check and path.exists() and name.endswith(".json") and same_document(path.read_bytes(), text):
                continue  # the same JSON value, written in another spelling
            stale.append(f"{layout.relative(path)} differs from the assembly")
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text.encode("utf-8"))
    return failures + (stale if check else [])


def same_document(published: bytes, assembled: str) -> bool:
    """Whether two JSON files of a package hold the same document: equal in their RFC 8785 form, with the digests
    `definition.json` gives its files (the Evaluator's and each case's, of their bytes) set aside."""

    def shape(value: Any) -> str:
        if isinstance(value, dict) and value.get("kind") == "ProblemDefinition":
            value = json.loads(json.dumps(value))
            for entry in [value.get("evaluator") or {}, *(value.get("cases") or [])]:
                if isinstance(entry, dict):
                    entry.pop("digest", None)
        return canonical(value)

    try:
        return shape(loads(published)) == shape(loads(assembled))
    except ValueError:
        return False


def write_assembled(lock_dir: str | Path, into: str | Path, layout: Layout | None = None) -> list[str]:
    """Assemble the lock in `lock_dir` into the folder `into`, with a copy of `lock.json` beside the assembled files,
    as a package is published. Returns the cases whose expectation fails."""
    lock_dir, into = Path(lock_dir), Path(into)
    files, failures = assembled_files(lock_dir, layout)
    into.mkdir(parents=True, exist_ok=True)
    (into / "lock.json").write_bytes((lock_dir / "lock.json").read_bytes())
    for name, text in files.items():
        (into / name).parent.mkdir(parents=True, exist_ok=True)
        (into / name).write_bytes(text.encode("utf-8"))
    return failures


def present(value: Any, path: str) -> bool:
    """Whether an input has the field at a pointer (`-` for any array item)."""
    steps = [s for s in path.strip("/").split("/") if s]

    def walk(node: Any, rest: list[str]) -> bool:
        if not rest:
            return True
        step, tail = rest[0], rest[1:]
        if step == "-":
            return isinstance(node, list) and any(walk(item, tail) for item in node)
        return isinstance(node, dict) and step in node and walk(node[step], tail)

    return walk(value, steps)
