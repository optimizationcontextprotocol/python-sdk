"""The version-bump check for bases, parts and locks: it works out the bump a change needs and refuses a smaller one,
as buf and cargo-semver-checks do for schemas and code (problem-definitions.mdx, "Changing a definition";
basic/versioning.mdx). It follows the specification's `scripts/bump_check.py`, with the same verdicts.

What `compare` compares, for two versions of one base or part:

- the documents, with what a patch may change set aside (titles, descriptions, the cases' `source` notes, a schema's
  `$comment` and `examples`, the version, the case list, the module's digest, and a part's base range, whose effect
  the answers show): any other difference changes what the package means. A field's `whenAbsent` and `whenEmpty`, a
  constraint's `location` and `penalty`, and a vendor data key's `definition` say what a value means, so changing
  them is not a patch;
- the module, by its digest;
- the cases: every old case kept, byte for byte or with only the entries of metrics the new version adds in its
  expected response (new ones may be added);
- the answers: every case and combination case of the lock that selects the package (for a base, every case), run
  through the Evaluator assembled with the old version and with the new one, compared as the definition check
  compares responses (issues by code, path and rule), on the metrics the old one defines. When the old version of a
  part is written for another base than the lock pins, each version runs under a lock written for it (`old_lock_dir`,
  or one found beside the lock that pins it), and the part's own old cases are compared on what the old version
  defines; the base's changes are the lock's to judge.

The bump it requires: a patch when only descriptions changed, or cases were added that the unchanged module passes,
or a part's base range changed with its module, its declarations and every case's answer the same; before 1.0 a
minor version for anything else; from 1.0 a minor version for a base whose document only adds optional input fields,
its module unchanged and every old case answered the same, and a major version for anything else, also when the
module or the document changed though every old case is answered the same, since cases show only that nothing they
test changed.

`lock_compare` compares two versions of one lock: the definition's version moves at least as far as its pins and its
assembler, and, given the two locks' folders, each pin that moves is checked against the version the earlier lock
pinned.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .assembly import (
    Layout,
    Resolved,
    caret,
    document,
    fresh,
    issue_keys,
    load_evaluator,
    locks_pinning,
    own_metric_ids,
    pins,
    projection,
    read_json,
    schema_case,
)
from .canonical import canonical

TEXT_KEYS = {"description", "title", "$comment"}
ORDER = {"none": 0, "patch": 1, "minor": 2, "major": 3}


def patch_shape(doc: dict[str, Any]) -> Any:
    """The document with what a patch may change set aside."""

    def strip(node: Any, under_properties: bool = False) -> Any:
        if isinstance(node, list):
            return [strip(v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, v in node.items():
            if not under_properties and k in ("const", "enum", "default"):
                out[k] = v
                continue
            if not under_properties and k == "examples" and isinstance(v, list):
                continue
            if not under_properties and k in TEXT_KEYS and (isinstance(v, str) or v is None):
                continue
            out[k] = strip(
                v,
                k in ("properties", "$defs", "patternProperties", "dependentSchemas", "definitions")
                and not under_properties,
            )
        return out

    shape = {k: v for k, v in doc.items() if k not in ("version", "cases", "module")}
    if isinstance(doc.get("base"), dict):
        # A part's base range: whether the part means the same under the new range is for its answers to show.
        shape["base"] = {"id": doc["base"].get("id")}
    return strip(shape)


def added_optional_fields(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Whether a base's new document differs from the old one only by optional input fields it adds: new properties,
    none required, each with a new entry in `inputFields`, and nothing else changed (basic/versioning.mdx, "A minor
    version")."""
    if old.get("kind") != "BasePackage":
        return False
    added: list[str] = []

    def walk(a: Any, b: Any, path: str) -> bool:
        if isinstance(a, dict) and isinstance(b, dict):
            if set(a) != set(b):
                return False
            for k in a:
                if k == "properties" and isinstance(a[k], dict) and isinstance(b[k], dict):
                    if not set(a[k]) <= set(b[k]):
                        return False
                    for name in set(b[k]) - set(a[k]):
                        if name in b.get("required", []):
                            return False
                        added.append(f"{path}/{name}")
                    if not all(walk(a[k][n], b[k][n], f"{path}/{n}") for n in a[k]):
                        return False
                elif not walk(a[k], b[k], f"{path}/-" if k == "items" else path):
                    return False
            return True
        return canonical(a) == canonical(b)

    if not walk(old["inputSchema"], new["inputSchema"], "") or not added:
        return False
    old_fields = {f["path"]: f for f in old["inputFields"]}
    new_fields = {f["path"]: f for f in new["inputFields"]}
    extra = set(new_fields) - set(old_fields)
    if (
        any(canonical(old_fields[p]) != canonical(new_fields[p]) for p in old_fields if p in new_fields)
        or set(old_fields) - set(new_fields)
        or not extra
        or not all(any(p == a or p.startswith(a + "/") for a in added) for p in extra)
    ):
        return False

    def rest(d: dict[str, Any]) -> Any:
        return patch_shape({k: v for k, v in d.items() if k not in ("inputSchema", "inputFields")})

    return canonical(rest(old)) == canonical(rest(new))


def claimed(old_version: str, new_version: str) -> str:
    """The bump from one version to the next: none, patch, minor or major."""
    a = [int(x) for x in old_version.split("-")[0].split(".")]
    b = [int(x) for x in new_version.split("-")[0].split(".")]
    if b <= a:
        return "none"
    if b[0] > a[0]:
        return "major"
    return "minor" if b[1] > a[1] else "patch"


def selects(request: dict[str, Any], kind: str, pid: str) -> bool:
    if kind == "base":
        return True
    return any(x["id"] == pid for x in request["objectives" if kind == "objective" else "constraints"])


def restricted(response: Any, metric_ids: set[str]) -> Any:
    """A response or an expected response with its metrics restricted to `metric_ids`, an earlier version's: the
    metrics a later version adds are set aside."""
    if not isinstance(response, dict) or not isinstance(response.get("metrics"), list):
        return response
    return {**response, "metrics": [m for m in response["metrics"] if m.get("id") in metric_ids]}


def compared(response: dict[str, Any], metric_ids: set[str]) -> dict[str, Any]:
    """What the definition check compares of a whole response: issues by code, path and rule; metrics restricted to
    `metric_ids`."""
    shown = restricted(response, metric_ids)
    return {**shown, "issues": issue_keys(shown.get("issues") or [])}


def package_part(kind: str, doc: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    """What a base's or a part's case asserts of a response (`projection`), issues by code, path and rule."""
    shown = projection(kind, doc, response)
    return {**shown, "issues": issue_keys(shown["issues"])}


def answer(evaluate: Any, request: dict[str, Any], shape: Callable[[dict[str, Any]], Any]) -> str:
    if evaluate is None:
        return "not run: the Evaluator does not load"
    try:
        return canonical(shape(evaluate(fresh(request))))
    except Exception as err:  # noqa: BLE001  an input the Evaluator's schemas would refuse first
        return f"error {type(err).__name__}"


def loaded(resolved: Resolved) -> Any:
    """The assembled Evaluator, or None when it does not load, such as parts written for a later base run on an
    earlier one: nothing can then show that an answer stayed the same."""
    try:
        return load_evaluator(resolved)
    except Exception:  # noqa: BLE001
        return None


def definition_metric_ids(resolved: Resolved) -> set[str]:
    """Every metric the definition a resolved lock builds defines: the base's and each part's."""
    return {m["id"] for _, doc, _ in resolved.packages() for m in doc.get("metrics", [])}


def old_cases_kept(
    old_cases: list[dict[str, Any]],
    old_folder: Path,
    new_cases: list[dict[str, Any]],
    new_folder: Path,
    metric_ids: set[str],
) -> tuple[list[str], list[str]]:
    """Each old case kept: the new version holds a case at the same path, byte for byte the old one, or equal to it
    as JSON once the entries of metrics the old version does not define (`metric_ids`) are set aside from its
    expected response. Returns the old cases changed or removed, and those kept with added metrics."""
    by_path = {c["path"]: c for c in new_cases}
    gone, extended = [], []
    for c in old_cases:
        found = by_path.get(c["path"])
        if found is None:
            gone.append(c["path"])
        elif found["digest"] != c["digest"]:
            old_case = read_json(old_folder / c["path"])
            new_case = read_json(new_folder / c["path"])
            # Changing a definition. Only the top-level provenance note is metadata.
            old_case.pop("source", None)
            new_case.pop("source", None)
            if canonical(old_case) == canonical(new_case):
                continue
            if canonical(old_case) == canonical({**new_case, "expected": restricted(new_case["expected"], metric_ids)}):
                extended.append(c["path"])
            else:
                gone.append(c["path"])
    return gone, extended


def _version_key(version: str) -> list[int]:
    return [int(x) for x in version.split("-")[0].split(".")]


def old_lock_for(old_dir: Path, lock_dir: Path, old_lock_dir: Path | None, layout: Layout | None) -> Path:
    if old_lock_dir is not None:
        return Path(old_lock_dir)
    found = sorted(
        locks_pinning(old_dir, lock_dir, layout),
        key=lambda d: _version_key(read_json(d / "lock.json")["version"]),
        reverse=True,
    )
    if not found:
        kind, doc = document(old_dir)
        raise ValueError(
            f"{kind} {doc['id']} {doc['version']} is written for base {doc['base']['version']}, which does not take "
            f"the base the lock pins, and no lock pins it: give a lock that pins {doc['version']} too, to run it "
            "under its own base"
        )
    return found[0]


def compare(
    old_dir: str | Path,
    new_dir: str | Path,
    lock_dir: str | Path,
    layout: Layout | None = None,
    old_lock_dir: str | Path | None = None,
) -> dict:
    """Two versions of one base or part, run through the Evaluator of the lock in `lock_dir` assembled with each; or,
    for a part whose old version does not take the base that lock pins, the old one under `old_lock_dir` (or a lock
    found that pins it) and the new one under `lock_dir`."""
    old_dir, new_dir, lock_dir = Path(old_dir), Path(new_dir), Path(lock_dir)
    kind, old = document(old_dir)
    kind_new, new = document(new_dir)
    if (kind, old["id"]) != (kind_new, new["id"]):
        raise ValueError("the two folders are not versions of one base or part")
    findings = []
    document_changed = canonical(patch_shape(old)) != canonical(patch_shape(new))
    if document_changed:
        findings.append("the document changes more than descriptions")
    if kind != "base" and old["base"]["version"] != new["base"]["version"]:
        findings.append(f"the base range {old['base']['version']} became {new['base']['version']}")
    module_changed = (old.get("module") or {}).get("digest") != (new.get("module") or {}).get("digest")
    if module_changed:
        findings.append("the module changed")
    removed, extended = old_cases_kept(old["cases"], old_dir, new["cases"], new_dir, own_metric_ids(kind, old))
    if removed:
        findings.append(f"old cases changed or removed: {', '.join(removed)}")
    if extended:
        findings.append(f"old cases kept, with only the metrics the new version adds: {', '.join(extended)}")

    key = ("base", None) if kind == "base" else (kind, old["id"])
    after = Resolved(lock_dir, layout, overrides={key: new_dir})
    cases: list[tuple[str, dict[str, Any]]] = []
    if kind == "base" or caret(old["base"]["version"], after.lock["base"]["version"]):
        # One lock, the package swapped: the answers differ only by what the package changed.
        before = Resolved(lock_dir, layout, overrides={key: old_dir})
        ids = definition_metric_ids(before)

        def shape(response: dict[str, Any]) -> Any:
            return compared(response, ids)

        for (k, _), doc, folder in before.packages():
            for c in doc["cases"]:
                case = read_json(folder / c["path"])
                if (k, doc["id"] if k != "base" else None) == key or selects(case["request"], kind, old["id"]):
                    cases.append((c["path"], case))
        for label, case in before.combination_cases():
            if selects(case["request"], kind, old["id"]):
                cases.append((label, case))
        for c in new["cases"]:
            cases.append((c["path"], read_json(new_dir / c["path"])))
    else:
        # The old version is not written for the base the lock pins: each version runs under its own base, on the
        # part's own old cases, compared on what the old version defines.
        before = Resolved(
            old_lock_for(old_dir, lock_dir, old_lock_dir and Path(old_lock_dir), layout),
            layout,
            overrides={key: old_dir},
        )
        findings.append(
            f"each version run under its own base: {before.lock['base']['version']} and {after.lock['base']['version']}"
        )

        def shape(response: dict[str, Any]) -> Any:
            return package_part(kind, old, response)

        cases = [(c["path"], read_json(old_dir / c["path"])) for c in old["cases"]]
    run_before, run_after = loaded(before), loaded(after)
    # A case whose request breaks a schema is confirmed by the schemas; the Evaluator is not run on it.
    changed = sorted(
        {
            path
            for path, case in cases
            if not schema_case(case)
            and answer(run_before, case["request"], shape) != answer(run_after, case["request"], shape)
        }
    )
    if changed:
        findings.append(f"{len(changed)} case(s) answered differently: {', '.join(changed)}")

    major = int(old["version"].split(".")[0])
    if not (document_changed or module_changed or removed or changed):
        required = "patch" if canonical(old) != canonical(new) else "none"
    elif major == 0 or (added_optional_fields(old, new) and not (module_changed or removed or changed)):
        # Before 1.0 any minor version may break; from 1.0 a base that only adds optional input fields is a minor one.
        required = "minor"
    else:
        required = "major"
        if not (changed or removed):
            findings.append(
                "every old case is answered the same, which shows only that nothing the cases test "
                "changed; the check does not approve a changed module or document on cases alone"
            )
    bump = claimed(old["version"], new["version"])
    conflict = old["version"] == new["version"] and canonical(old) != canonical(new)
    if conflict:
        findings.append(f"IDENTITY_CONFLICT {kind} {old['id']} {old['version']}. Create a new component version.")
    accepted = ORDER[bump] >= ORDER[required] and (bump != "none" or required == "none") and not conflict
    return {
        "package": f"{kind} {old['id']}",
        "from": old["version"],
        "to": new["version"],
        "claimed": bump,
        "required": required,
        "accepted": accepted,
        "findings": findings,
        "casesRun": len(cases),
    }


def identity_conflicts(locks: list[dict]) -> list[str]:
    """Changing a definition. Compare all pins across definition IDs and intervening releases."""
    seen = {}
    problems = []
    for lock in locks:
        entries = [("assembler", lock["assembler"]), *pins(lock)]
        entries.extend((p["kind"], p) for p in lock.get("parts", []))
        for kind, pin in entries:
            namespace = "" if kind in ("base", "assembler") else lock["base"]["id"]
            key = (kind, namespace, pin["id"], pin["version"])
            proposed = pin["digest"]["sha256"]
            previous = seen.setdefault(key, proposed)
            if previous != proposed:
                problems.append(
                    f"IDENTITY_CONFLICT {kind} {namespace} {pin['id']} {pin['version']} "
                    f"has digests {previous} and {proposed}. Create a new component version."
                )
    return problems


def lock_compare(
    old: dict[str, Any],
    new: dict[str, Any],
    old_dir: str | Path | None = None,
    new_dir: str | Path | None = None,
    run: Callable[..., dict] | None = None,
    layout: Layout | None = None,
) -> dict:
    """Two versions of one lock, that is of one assembled definition. The definition's version moves at least as far
    as its pins: a pin, or the assembler, moved by a patch is a patch; an added part is a minor version (a new choice,
    every old request means what it meant); so is the base moved by a minor version within a major version from 1.0,
    since from 1.0 the check accepts a base's minor version only when it adds optional input fields and leaves its
    module unchanged; a pin or the assembler moved by more than that, a removed part, or a combination case changed
    or removed changes what old requests mean, a minor version before 1.0 and a major one from 1.0. A new title or an
    added combination case alone is a patch (problem-definitions.mdx, "Versions"). A combination case whose expected
    response gains only entries of metrics the old definition does not define, such as an added part's, is kept.

    Given the two locks' folders, it also checks each pin that moves: the base or part the new lock pins is compared
    (`run`, `compare` by default) with the version the old lock pinned, so a version is not trusted for what it
    claims; a refused pin refuses the lock (problem-definitions.mdx, "Changing a definition")."""
    if old["id"] != new["id"]:
        raise ValueError("the two locks are not versions of one definition")

    def compare_in(old_folder: Path, new_folder: Path, lock_dir: Path, old_lock_dir: Path) -> dict:
        return compare(old_folder, new_folder, lock_dir, layout, old_lock_dir)

    run = run or compare_in
    resolved = (
        (Resolved(old_dir, layout), Resolved(new_dir, layout)) if old_dir is not None and new_dir is not None else None
    )

    def keyed(lock: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        found = {(kind, p["id"]): p for kind, p in pins(lock)}
        found.update({(p["kind"], p["id"]): p for p in lock.get("parts", [])})
        return found

    before, after = keyed(old), keyed(new)
    findings, levels, refused = [], [], identity_conflicts([old, new])
    if old["version"] == new["version"] and canonical(old) != canonical(new):
        refused.append(f"IDENTITY_CONFLICT definition {old['id']} {old['version']}. Create a new definition version.")
    for key in sorted(before.keys() | after.keys()):
        if key not in after:
            findings.append(f"{key[0]} {key[1]} removed")
            levels.append("meaning")
        elif key not in before:
            findings.append(f"{key[0]} {key[1]} added")
            levels.append("minor")
        elif before[key]["digest"] != after[key]["digest"]:
            bump = claimed(before[key]["version"], after[key]["version"])
            findings.append(f"{key[0]} {key[1]} {before[key]['version']} to {after[key]['version']}")
            from_one = int(before[key]["version"].split(".")[0]) >= 1
            base_minor = bump == "minor" and key[0] == "base" and from_one
            levels.append("patch" if bump == "patch" else "minor" if base_minor else "meaning")
            if resolved and bump != "none" and key[0] in ("base", "objective", "constraint"):
                folder_key = ("base", None) if key[0] == "base" else key
                report = run(resolved[0].folders[folder_key], resolved[1].folders[folder_key], new_dir, old_dir)
                if not report["accepted"]:
                    refused.append(f"the pinned {refusal(report)}")
    if old["assembler"]["digest"] != new["assembler"]["digest"]:
        bump = claimed(old["assembler"]["version"], new["assembler"]["version"])
        findings.append(f"assembler {old['assembler']['version']} to {new['assembler']['version']}")
        levels.append("patch" if bump == "patch" else "meaning")
    if resolved:
        gone, extended = old_cases_kept(
            old["cases"], Path(old_dir), new["cases"], Path(new_dir), definition_metric_ids(resolved[0])
        )
    else:
        kept = {(c["path"], c["digest"]["sha256"]) for c in new["cases"]}
        gone, extended = [c["path"] for c in old["cases"] if (c["path"], c["digest"]["sha256"]) not in kept], []
    if gone:
        findings.append(f"combination cases changed or removed: {', '.join(gone)}")
        levels.append("meaning")
    if extended:
        findings.append(f"combination cases kept, with only the metrics the new version adds: {', '.join(extended)}")
    if not levels and canonical(old) != canonical(new):
        levels.append("patch")
    major = int(old["version"].split(".")[0])
    level = max(levels, key=lambda x: {"patch": 1, "minor": 2, "meaning": 3}[x], default="none")
    required = {"none": "none", "patch": "patch", "minor": "minor", "meaning": "minor" if major == 0 else "major"}[
        level
    ]
    bump = claimed(old["version"], new["version"])
    accepted = ORDER[bump] >= ORDER[required] and (bump != "none" or required == "none") and not refused
    return {
        "package": f"definition {old['id']}",
        "from": old["version"],
        "to": new["version"],
        "claimed": bump,
        "required": required,
        "accepted": accepted,
        "findings": findings + refused,
    }


def refusal(report: dict) -> str:
    if conflicts := [f for f in report["findings"] if f.startswith("IDENTITY_CONFLICT")]:
        return " ".join(conflicts)
    return (
        f"{report['package']} {report['from']} to {report['to']}: a {report['claimed']} bump, but the change needs a "
        f"{report['required']} one ({'; '.join(report['findings'])})"
    )


def check_all(layout: Layout) -> list[str]:
    """Every pair of consecutive versions of a base or a part, against a lock that pins the newer one (and, when the
    base changed under it, one that pins the older); and every pair of consecutive versions of a lock, with each pin
    that moves checked against the version the earlier lock pinned."""
    locks = [(read_json(d / "lock.json"), d) for d in layout.all_locks()]
    pinned_by: dict[Path, list[Path]] = {}  # a base's or part's folder -> the locks that pin it
    for lock, lock_dir in locks:
        where = layout.for_lock(lock_dir, lock)
        for kind, pin in pins(lock):
            try:
                folder = where.package_dir(kind, lock["base"]["id"], pin["id"], pin["version"])
            except FileNotFoundError:
                continue  # the lock's own check reports the missing document
            pinned_by.setdefault(folder.resolve(), []).append(lock_dir)
    done: dict[tuple[str, ...], dict] = {}

    def run(old_dir: Path, new_dir: Path, lock_dir: Path, old_lock_dir: Path | None = None) -> dict:
        key = tuple(str(Path(x).resolve()) if x else "" for x in (old_dir, new_dir, lock_dir, old_lock_dir))
        if key not in done:
            done[key] = compare(old_dir, new_dir, lock_dir, layout, old_lock_dir)
        return done[key]

    by_id: dict[tuple[str, str, str], list[tuple[str, Path]]] = {}
    for folder in layout.all_packages():
        kind, doc = document(folder)
        by_id.setdefault((kind, doc["id"], str(folder.parent)), []).append((doc["version"], folder))
    problems = identity_conflicts([lock for lock, _ in locks])
    for (kind, pid, _), versions in by_id.items():
        versions.sort(key=lambda v: _version_key(v[0]))
        for (old_version, old_dir), (new_version, new_dir) in zip(versions, versions[1:], strict=False):
            new_locks = pinned_by.get(new_dir.resolve())
            if not new_locks:
                continue  # the check reports a version no lock pins
            old_locks = pinned_by.get(old_dir.resolve()) or [None]
            try:
                report = run(old_dir, new_dir, new_locks[0], old_locks[0])
            except (ValueError, FileNotFoundError, KeyError) as err:
                problems.append(f"{kind} {pid} {old_version} to {new_version}: not compared: {err}")
                continue
            if not report["accepted"]:
                problems.append(refusal(report))
    by_definition: dict[str, list[tuple[dict[str, Any], Path]]] = {}
    for lock, lock_dir in locks:
        by_definition.setdefault(lock["id"], []).append((lock, lock_dir))
    for versions in by_definition.values():
        versions.sort(key=lambda x: _version_key(x[0]["version"]))
        for (old, old_dir), (new, new_dir) in zip(versions, versions[1:], strict=False):
            try:
                report = lock_compare(old, new, old_dir, new_dir, run, layout)
            except (ValueError, FileNotFoundError, KeyError) as err:
                problems.append(f"definition {old['id']} {old['version']} to {new['version']}: not compared: {err}")
                continue
            if not report["accepted"]:
                problems.append(refusal(report))
    return problems
