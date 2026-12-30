"""The definition check for bases, parts and locks (problem-definitions.mdx, "The definition check", the items for
a definition assembled from a lock), as the specification's `scripts/packages.py check` runs it, with the same
verdicts and messages.

`check(layout)` refuses, with one line per problem, when:

- a module, a case, a pin or the assembler does not match its digest, a part's base range does not take the pinned
  base, or a lock pins a part of a kind, or a document uses a required extension, this SDK does not know;
- assembling a lock again with its pinned assembler does not give the published package: the Evaluator byte for
  byte, `definition.json` and the cases equal in their RFC 8785 form, the digests `definition.json` gives its files
  set aside;
- a base's or a part's case selects anything but that part, or its input has a field of another part, or the
  assembled Evaluator of a lock that pins the package does not give the case's expected answer for what the
  package defines (validity, issues by code, path and rule, the package's metrics, its constraint entries),
  numbers within the definition's agreement tolerances;
- a lock's combination case selects fewer than two parts (one, when the lock pins only one), or the Evaluator does
  not give its whole expected response, the combined objective included, within the same tolerances; or a lock
  pins two parts or more and one is in none of its combination cases;
- a case that states its input and selection admit no plan (`expected.infeasible`) is not accepted, carries a plan
  that keeps every hard instance, gives neither or both of a conflict set and a reason, or names a member that is
  not a hard instance of its selection; or its conflict set does not hold when every solution of its input that
  the base's module lists (`solutions`) is tried, or is not minimal when it says so;
- a part breaks the input rules: a public part adds only optional fields and no vendor data key; a vendor part adds
  no field and only keys under its own prefix; and the assembled Evaluator answers every case the same with vendor
  data added under a key no part declares, and with each declared key, holding a value its schema accepts or one it
  refuses, added to a request that does not select the part that reads it;
- a base or a part is pinned by no lock, so nothing checks its cases;
- a version gets a smaller bump than its change needs (`ocp_sdk.bump_check`);
- a definition package (`definition.json`) without a lock beside it is not a version published whole before the first
  release, as the specification's `problems/published-whole.json` lists them by ID, version and digest; or a lock is
  the same version, or a patch, of a version published whole, which needs at least a new minor version
  (problem-definitions.mdx, "Versions published whole").
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .assembly import (
    VENDOR_DATA_REF,
    Evaluate,
    Layout,
    Resolved,
    assemble,
    evaluator_namespace,
    files_named,
    fresh,
    prefix,
    present,
    read_json,
    schema_case,
    seal_lock,
    seal_package,
)
from .canonical import canonical
from .spec import assembler

NOISE_KEY = "org.example.check/noise"


def input_rule_problems(resolved: Resolved) -> list[str]:
    """What a part adds to the input (problem-definitions.mdx, "Parts"): a public part only optional fields, a vendor
    part only vendor data keys under its own prefix; and what it requires is a field of the base."""
    problems = []
    for doc in resolved.objectives + resolved.constraints:
        vendor = prefix(doc["id"])
        label = f"{doc['id']} {doc['version']}"
        if "/" in doc["id"] and not vendor:
            problems.append(f"{label}: a vendor part's ID is a VendorId, {{vendor-prefix}}/{{name}}")
        if vendor and doc["input"]["fields"]:
            problems.append(
                f"{label}: a vendor part adds no input field; its data goes in vendor data under its prefix"
            )
        if not vendor and doc["input"]["vendorData"]:
            problems.append(f"{label}: a public part adds no vendor data key")
        for vd in doc["input"]["vendorData"]:
            if prefix(vd["key"]) != vendor:
                problems.append(f"{label}: vendor data key {vd['key']} is not under the part's prefix {vendor}")
        for add in doc["input"]["fields"]:
            parent, name = assembler._parent(resolved.base["inputSchema"], add["path"])
            if name in parent.get("required", []):
                problems.append(f"{label}: {add['path']} would be required; a part adds only optional fields")
        own = {f["path"] for f in doc["inputFields"]}
        added = {a["path"] for a in doc["input"]["fields"]}
        if not own <= {p for p in own if any(p == a or p.startswith(a + "/") for a in added)}:
            problems.append(f"{label}: declares input fields it does not add")
        base_fields = {f["path"] for f in resolved.base["inputFields"]}
        for path in doc["input"]["requires"] + doc["input"]["requiresWhenSoft"]:
            if path not in base_fields:
                problems.append(f"{label}: requires {path}, which is not a field of the base")
    return problems


def with_vendor_data(value: Any, key: str, data: Any) -> Any:
    """The value with `vendorData[key] = data` on every object."""
    if isinstance(value, list):
        return [with_vendor_data(v, key, data) for v in value]
    if isinstance(value, dict):
        out = {k: with_vendor_data(v, key, data) for k, v in value.items()}
        if "vendorData" not in value or isinstance(value.get("vendorData"), dict):
            out["vendorData"] = {**value.get("vendorData", {}), key: data}
        return out
    return value


def slot_paths(schema: Any, here: str = "") -> list[str]:
    """Pointers (with `-`) to every object of a schema that has the vendor data slot."""
    out = []
    if isinstance(schema, dict):
        props = schema.get("properties", {})
        if props.get("vendorData", {}).get("$ref") == VENDOR_DATA_REF:
            out.append(here)
        for name, sub in props.items():
            if name != "vendorData":
                out += slot_paths(sub, f"{here}/{name}")
        if isinstance(schema.get("items"), dict):
            out += slot_paths(schema["items"], f"{here}/-")
    return out


def put_at(value: Any, path: str, key: str, data: Any) -> Any:
    """The value with `vendorData[key] = data` on each object a pointer (with `-`) names."""
    steps = [s for s in path.strip("/").split("/") if s]

    def walk(node: Any, rest: list[str]) -> Any:
        if not rest:
            if isinstance(node, dict):
                return {**node, "vendorData": {**node.get("vendorData", {}), key: data}}
            return node
        step, tail = rest[0], rest[1:]
        if step == "-":
            return [walk(item, tail) for item in node] if isinstance(node, list) else node
        if isinstance(node, dict) and step in node:
            return {**node, step: walk(node[step], tail)}
        return node

    return walk(value, steps)


def vendor_data_problems(resolved: Resolved, evaluate: Evaluate, cases: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Vendor data under a key no part declares changes nothing; nor does a declared key on a request that does not
    select the part that reads it, whether its value is one the key's schema accepts or not: the schema applies only
    when the part is selected (problem-definitions.mdx, "Vendor data")."""
    problems = []
    schema = assembler.merged_input_schema(resolved.documents())
    for label, case in cases:
        if schema_case(case):
            continue
        request, want = case["request"], evaluate(fresh(case["request"]))
        noisy = dict(fresh(request), input=with_vendor_data(request["input"], NOISE_KEY, {"any": [1, "x"]}))
        if canonical(evaluate(noisy)) != canonical(want):
            problems.append(f"{label}: vendor data under {NOISE_KEY} changes the answer")
        chosen = {x["id"] for x in request["objectives"] + request["constraints"]}
        for doc in resolved.objectives + resolved.constraints:
            if doc["id"] in chosen:
                continue
            for vd in doc["input"]["vendorData"]:
                if vd["at"] not in slot_paths(schema):
                    problems.append(f"{doc['id']}: {vd['at']} has no vendor data slot")
                    continue
                for sample in (vd.get("example", 0), "not what the key's schema says"):
                    sent = dict(fresh(request), input=put_at(request["input"], vd["at"], vd["key"], sample))
                    if canonical(evaluate(sent)) != canonical(want):
                        problems.append(
                            f"{label}: {vd['key']} = {sample!r} changes the answer though {doc['id']} is not selected"
                        )
    return problems


def other_fields(resolved: Resolved, label: str, case: dict[str, Any]) -> list[str]:
    """Fields of pinned parts other than the one whose case this is, present in the case's input."""
    relative = resolved.layout.relative
    home = next(
        (
            doc["id"]
            for (kind, _), doc, folder in resolved.packages()
            if kind != "base" and label.startswith(relative(folder) + "/")
        ),
        None,
    )
    found = []
    for doc in resolved.objectives + resolved.constraints:
        if doc["id"] == home:
            continue
        found += [a["path"] for a in doc["input"]["fields"] if present(case["request"]["input"], a["path"])]
    return found


def check_lock(lock_dir: Path, layout: Layout) -> tuple[list[str], set[str]]:
    """Every problem of one lock and the base and parts it pins; and the folders it pins."""
    relative = layout.relative
    try:
        resolved = Resolved(lock_dir, layout)
    except (ValueError, FileNotFoundError) as err:
        return [f"{relative(lock_dir / 'lock.json')}: {err}"], set()
    pinned = {str(f.resolve()) for _, _, f in resolved.packages()}
    problems = [f"{relative(lock_dir / 'lock.json')}: {p}" for p in input_rule_problems(resolved)]
    problems += assemble(lock_dir, layout, check=True)
    namespace = evaluator_namespace(resolved)
    evaluate = namespace["evaluate"]
    cases = [
        (relative(folder / c["path"]), read_json(folder / c["path"]))
        for _, doc, folder in resolved.packages()
        for c in doc["cases"]
    ]
    for label, case in cases:
        for path in other_fields(resolved, label, case):
            problems.append(f"{label}: the input has {path}, a field of a part the case does not test")
    problems += vendor_data_problems(resolved, evaluate, cases + resolved.combination_cases())
    problems += infeasible_problems(resolved, namespace, cases + resolved.combination_cases())
    return problems, pinned


MOST_SOLUTIONS = 100_000
"""The most solutions the check tries for one case's input (problem-definitions.mdx, "Cases that admit no plan")."""


def infeasible_problems(
    resolved: Resolved, namespace: dict[str, Any], cases: list[tuple[str, dict[str, Any]]]
) -> list[str]:
    """A case that states its input and selection admit no plan (`expected.infeasible`, problem-definitions.mdx,
    "Cases that admit no plan"): its request is accepted, and a plan it carries breaks a hard instance it selects;
    it gives a conflict set or, without one, a reason; every member is an instance its selection has hard; and,
    trying every solution of its input that the base's module lists (`solutions`), none that keeps the rules
    satisfies every member, each within its `satisfiedWithin`, and, when the set says minimal, leaving out any one
    member admits one."""
    evaluate, base = namespace["evaluate"], namespace["_base"]
    satisfied_within = {d["id"]: d["satisfiedWithin"] for d in resolved.constraints}
    problems = []
    for label, case in cases:
        claim = case["expected"].get("infeasible")
        if claim is None:
            continue
        request, expected = case["request"], case["expected"]
        if not expected["valid"]:
            problems.append(f"{label}: states that no plan exists, so its request must be accepted (valid)")
            continue
        hard = {(c.get("instanceId") or c["id"]): c for c in request["constraints"] if c.get("hardness") == "hard"}
        if "solution" in request and all(
            e["violation"] is not None
            and e["instanceId"] in hard
            and e["violation"] <= satisfied_within[hard[e["instanceId"]]["id"]]
            for e in expected["constraints"]
            if e["instanceId"] in hard
        ):
            problems.append(f"{label}: its own plan keeps every hard instance, so a plan exists")
        if (claim["conflictSet"] is None) == (claim["reason"] is None):
            problems.append(f"{label}: gives a conflict set or a reason why not, one of them")
            continue
        if claim["conflictSet"] is None:
            continue
        members = claim["conflictSet"]["instances"]
        unknown = [m for m in members if m not in hard]
        if unknown:
            problems.append(
                f"{label}: conflict set member(s) {', '.join(unknown)} are not hard instances of its selection"
            )
            continue
        if not hasattr(base, "solutions"):
            problems.append(
                f"{label}: the base's module lists no solutions (`solutions`), so the check cannot try them; give a "
                "reason instead of a conflict set"
            )
            continue
        _, view = base.check_input(fresh(request["input"]))
        listed: list[Any] = []
        for solution in base.solutions(view):
            listed.append(solution)
            if len(listed) > MOST_SOLUTIONS:
                break
        if len(listed) > MOST_SOLUTIONS:
            problems.append(
                f"{label}: its input has more than {MOST_SOLUTIONS} solutions to try; give a reason instead of a "
                "conflict set"
            )
            continue

        def admits(instances: list[str], listed: list[Any] = listed, case: dict[str, Any] = case) -> bool:
            hard = {(c.get("instanceId") or c["id"]): c for c in case["request"]["constraints"]}
            chosen = [hard[m] for m in instances]
            for solution in listed:
                request = {"input": case["request"]["input"], "objectives": [], "constraints": chosen}
                answer = evaluate(fresh(request | {"solution": solution}))
                if answer["valid"] and all(
                    e["violation"] is not None and e["violation"] <= satisfied_within[c["id"]]
                    for e, c in zip(answer["constraints"], chosen, strict=False)
                ):
                    return True
            return False

        if admits(members):
            problems.append(f"{label}: a solution of its input keeps the rules and every member of its conflict set")
        elif claim["conflictSet"]["minimal"]:
            for m in members:
                if not admits([x for x in members if x != m]):
                    problems.append(
                        f"{label}: its conflict set is not minimal: without {m}, no solution keeps the rest"
                    )
    return problems


def check(layout: Layout) -> list[str]:
    """Every problem of the bases, parts and locks under the layout's roots; empty when they hold."""
    problems = []
    for folder in layout.all_packages():
        problems += [f"stale digest: {s}" for s in seal_package(folder, layout, check=True)]
    for folder in layout.all_locks():
        problems += [f"stale pin: {s}" for s in seal_lock(folder, layout, check=True)]
    if problems:
        return problems
    pinned: set[str] = set()
    for lock_dir in layout.all_locks():
        found, folders = check_lock(lock_dir, layout)
        problems += found
        pinned |= folders
    for folder in layout.all_packages():
        if str(folder.resolve()) not in pinned:
            problems.append(f"{layout.relative(folder)}: no lock pins it, so nothing checks its cases")
    from .bump_check import check_all

    problems += check_all(layout)
    problems += published_whole_problems(layout)
    return problems


def minor_line(version: str) -> tuple[int, int]:
    major, minor, _ = (int(x) for x in version.split("-")[0].split("."))
    return major, minor


def published_whole_problems(layout: Layout) -> list[str]:
    """Every new version is built from a lock: a definition without one is a version published whole, by its ID,
    version and digest; and a lock is never the same version, or a patch, of a version published whole."""
    from .definition import PUBLISHED_WHOLE, published_whole

    problems = []
    for root in layout.roots:
        for path in files_named(root, "definition.json"):
            if (path.parent / "lock.json").exists():
                continue
            doc = read_json(path)
            if not published_whole(doc["id"], doc["version"], hashlib.sha256(path.read_bytes()).hexdigest()):
                problems.append(
                    f"{layout.relative(path)}: written whole, without a lock, and not a version published whole "
                    "before the first release (problems/published-whole.json): build it from a base and parts "
                    "pinned by a lock"
                )
    for lock_dir in layout.all_locks():
        lock = read_json(lock_dir / "lock.json")
        for v in PUBLISHED_WHOLE:
            if v["id"] == lock["id"] and minor_line(v["version"]) == minor_line(lock["version"]):
                problems.append(
                    f"{layout.relative(lock_dir / 'lock.json')}: {lock['id']} {lock['version']} is built from a "
                    f"lock, so it cannot be the same version or a patch of {v['version']}, published whole: give it "
                    "a new minor version"
                )
    return problems


def summary(layout: Layout) -> str:
    """The line the check prints when everything holds."""
    return (
        f"{len(layout.all_packages())} bases and parts, {len(layout.all_locks())} locks: digests, assembly, cases, "
        "input rules and version bumps hold"
    )


def has_documents(folder: str | Path) -> bool:
    """Whether bases or parts lie under `folder`, or around the lock in it: the documents the parts check reads. A
    published package copied on its own, its lock without the bases and parts it pins, has none."""
    folder = Path(folder)
    if (folder / "lock.json").is_file():
        return bool(Layout.around(folder).all_packages())
    return bool(Layout.at(folder).all_packages())
