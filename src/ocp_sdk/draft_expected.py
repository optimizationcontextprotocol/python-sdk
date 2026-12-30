"""`ocp-definition draft-expected`: what the assembled Evaluator of a lock answers to each of its cases, set against
the case's expected response, showing only what changed; with `--write`, those answers written into the case files,
which are then sealed and the lock assembled again.

It is for a change whose effect on many cases the author already knows, such as a metric added to a part: every case
of that part and every combination case of the lock that measures a plan then reports one more number. The author
reads the numbers that changed, checks each against an independent calculation, and accepts them. It never writes
without `--write`: a case copied from the Evaluator's output tests nothing (the guide "Create a Problem Definition",
"Write the cases"), so the draft shows the author what to check instead of checking it.

What is compared is what the check compares (`ocp_sdk.assembly.expectation_differs`): validity, issues by code,
path and rule, the metrics, the constraint entries and, in a combination case, the combined objective, numbers within
the definition's agreement tolerances. A base's or a
part's case expects what that base or part defines (problem-definitions.mdx, "Cases of a base or part"), so its
draft is that part of the answer and never has `combinedObjective`. A field that is the same is kept as the case
wrote it, the issues' messages included; `infeasible`, the case's own statement, is always kept.

A case in a base's or a part's folder that another lock pins too is not written: changing it changes a version that
lock is built from. Write a new version first (`ocp-definition new-version`).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .assembly import (
    Layout,
    Resolved,
    agrees,
    assemble,
    fresh,
    issue_keys,
    load_evaluator,
    read_json,
    seal_lock,
    seal_package,
    write_json,
)
from .canonical import canonical
from .case_errors import CaseError, CaseRef, describe, lock_cases, run_case

FIELDS = ("valid", "metrics", "constraints", "issues")


@dataclass
class Draft:
    """One case whose expected response differs from what the assembled Evaluator answers."""

    ref: CaseRef
    expected: dict[str, Any]  # the drafted expected response
    lines: list[str]  # what changed, one number or entry each
    blocked: str | None = None  # why it cannot be written


@dataclass
class Report:
    lock: str
    run: int = 0
    matched: int = 0
    drafts: list[Draft] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _same(name: str, a: Any, b: Any, definition: dict[str, Any], request: dict[str, Any]) -> bool:
    if name == "valid":
        return a is b
    if name == "issues":
        return issue_keys(a) == issue_keys(b)
    try:
        return agrees(name, a, b, definition, request)
    except (AttributeError, KeyError, TypeError):  # the case's field does not have a response's shape
        return False


def drafted(
    old: dict[str, Any], answer: dict[str, Any], whole: bool, definition: dict[str, Any], request: dict[str, Any]
) -> dict[str, Any]:
    """The expected response the answer gives the case: each field the same as the case's kept as written, each other
    one the answer's, in the case's order of fields; `infeasible` kept; a base's or part's case never asserting the
    combined objective."""
    fields = ("valid", "combinedObjective", "metrics", "constraints", "issues") if whole else FIELDS
    out: dict[str, Any] = {}
    for name, value in old.items():
        if name in fields:
            out[name] = value if _same(name, value, answer[name], definition, request) else plain(answer[name])
        elif name == "infeasible":
            out[name] = value
    for name in fields:
        if name not in out:
            out[name] = plain(answer[name])
    return out


def plain(value: Any) -> Any:
    """A JSON value with each whole number written as RFC 8785 writes it, 148700 rather than 148700.0: the same
    number, as an author writes it."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def _json(value: Any) -> str:
    return json.dumps(plain(value), ensure_ascii=False, separators=(", ", ": "))


def _metric_name(entry: dict[str, Any]) -> str:
    return entry["id"] + (f" {_json(entry['parameters'])}" if "parameters" in entry else "")


def _keyed(entries: list[dict[str, Any]], key: Any) -> dict[Any, dict[str, Any]] | None:
    found = {key(e): e for e in entries}
    return found if len(found) == len(entries) else None


def changes(old: dict[str, Any], new: dict[str, Any], whole: bool) -> list[str]:
    """What changed from the case's expected response to the drafted one: a line per number, entry or issue."""
    lines = []
    if canonical(old.get("valid")) != canonical(new["valid"]):
        lines.append(f"valid: {_json(old.get('valid'))} → {_json(new['valid'])}")
    if whole and (
        "combinedObjective" not in old or canonical(old["combinedObjective"]) != canonical(new["combinedObjective"])
    ):
        was = _json(old["combinedObjective"]) if "combinedObjective" in old else "(none)"
        lines.append(f"combinedObjective: {was} → {_json(new['combinedObjective'])}")
    if not whole and "combinedObjective" in old:
        lines.append("- combinedObjective: a base's or a part's case does not assert it")
    lines += _metric_changes(old.get("metrics") or [], new["metrics"])
    lines += _constraint_changes(old.get("constraints") or [], new["constraints"])
    lines += _issue_changes(old.get("issues") or [], new["issues"])
    return lines


def _metric_changes(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    if canonical(old) == canonical(new):
        return []
    a, b = _keyed(old, _metric_name), _keyed(new, _metric_name)
    if a is None or b is None:
        return [f"metrics: {_json(old)} → {_json(new)}"]
    lines = []
    for name, entry in b.items():
        if name not in a:
            said = f" ({entry['reason']})" if entry.get("value") is None and entry.get("reason") else ""
            lines.append(f"+ metric {name} = {_json(entry.get('value'))}{said}")
        elif canonical(a[name].get("value")) != canonical(entry.get("value")):
            lines.append(f"metric {name}: {_json(a[name].get('value'))} → {_json(entry.get('value'))}")
        elif canonical(a[name].get("reason")) != canonical(entry.get("reason")):
            lines.append(f"metric {name} reason: {_json(a[name].get('reason'))} → {_json(entry.get('reason'))}")
    lines += [f"- metric {name} (was {_json(entry.get('value'))})" for name, entry in a.items() if name not in b]
    if not lines:
        lines.append(f"metrics: the same values, in the assembled order: {', '.join(b)}")
    return lines


def _constraint_changes(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    if canonical(old) == canonical(new):
        return []
    a, b = _keyed(old, lambda e: e.get("instanceId")), _keyed(new, lambda e: e.get("instanceId"))
    if a is None or b is None:
        return [f"constraints: {_json(old)} → {_json(new)}"]
    lines = []
    for iid, entry in b.items():
        if iid not in a:
            lines.append(
                f"+ constraint {iid}: violation {_json(entry['violation'])}, penalty {_json(entry['penalty'])}"
            )
            continue
        was = a[iid]
        for name in ("violation", "penalty", "reason"):
            if canonical(was.get(name)) != canonical(entry.get(name)):
                lines.append(f"constraint {iid} {name}: {_json(was.get(name))} → {_json(entry.get(name))}")
        lines += _location_changes(iid, was.get("locations") or [], entry.get("locations") or [])
    lines += [f"- constraint {iid}" for iid in a if iid not in b]
    if not lines:
        lines.append(f"constraints: the same entries, in the assembled order: {', '.join(map(str, b))}")
    return lines


def _location_changes(iid: str, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    if canonical(old) == canonical(new):
        return []
    a, b = _keyed(old, lambda e: e.get("path")), _keyed(new, lambda e: e.get("path"))
    if a is None or b is None:
        return [f"constraint {iid} locations: {_json(old)} → {_json(new)}"]
    lines = []
    for path, entry in b.items():
        if path not in a:
            lines.append(f"+ constraint {iid} location {path}: amount {_json(entry.get('amount'))}")
        else:
            for name in ("amount", "detail"):
                was, now = a[path].get(name), entry.get(name)
                if canonical(was) != canonical(now):
                    lines.append(f"constraint {iid} location {path}: {name} {_json(was)} → {_json(now)}")
    lines += [f"- constraint {iid} location {path}" for path in a if path not in b]
    return lines or [f"constraint {iid}: the same locations, in the assembled order"]


def _issue_changes(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    def said(issue: dict[str, Any]) -> str:
        rule = issue.get("rule")
        return f"{issue.get('code')} at {issue.get('path')!r}" + (f" (rule {rule})" if rule else "")

    a, b = Counter(map(said, old)), Counter(map(said, new))
    return [f"+ issue {s}" for s in (b - a).elements()] + [f"- issue {s}" for s in (a - b).elements()]


def _pinned_elsewhere(resolved: Resolved) -> dict[Path, list[str]]:
    """The base and part folders this lock pins that another lock under its roots pins too, with those locks."""
    own = {folder.resolve() for _, _, folder in resolved.packages()}
    found: dict[Path, list[str]] = {}
    for other in resolved.layout.all_locks():
        if other.resolve() == resolved.lock_dir.resolve():
            continue
        try:
            lock = read_json(other / "lock.json")
            layout = resolved.layout.for_lock(other, lock)
            base_id = lock["base"]["id"]
            pins = [("base", lock["base"])]
            pins += [("objective", p) for p in lock["objectives"]] + [("constraint", p) for p in lock["constraints"]]
            folders = [layout.package_dir(kind, base_id, p["id"], p["version"]).resolve() for kind, p in pins]
        except (OSError, ValueError, KeyError):
            continue
        for folder in folders:
            if folder in own:
                found.setdefault(folder, []).append(resolved.layout.relative(other))
    return found


def _matches(ref: CaseRef, pattern: str) -> bool:
    """Whether `--case PATTERN` names the case: its file name, or the end of its path, either as a glob."""
    return any(fnmatch.fnmatch(text, glob) for text in (ref.label, ref.path.name) for glob in (pattern, f"*/{pattern}"))


def draft(lock_dir: Path, layout: Layout | None = None, only: list[str] | None = None) -> Report:
    """Every case of the lock whose expected response differs from the assembled Evaluator's answer, with the drafted
    expected response; and a line for each case that raises."""
    resolved = Resolved(lock_dir, layout)
    evaluate, definition = load_evaluator(resolved), resolved.definition()
    report = Report(resolved.layout.relative(resolved.lock_dir))
    elsewhere = _pinned_elsewhere(resolved)
    for ref in lock_cases(resolved):
        if only and not any(_matches(ref, p) for p in only):
            continue
        report.matched += 1
        try:
            answer = run_case(evaluate, ref, definition)
        except CaseError as exc:
            if exc.step == "evaluate":
                report.errors.append(describe(exc, ref, resolved, evaluate))
                continue
            answer = evaluate(fresh(ref.case["request"]))  # the expected response is what is wrong
        if answer is None:  # its request breaks a schema: the Evaluator is not run on it
            continue
        report.run += 1
        whole = ref.doc is None
        old = ref.case.get("expected") or {}
        new = drafted(old, ref.response(answer), whole, definition, ref.case["request"])
        lines = changes(old, new, whole)
        if not lines and canonical(old) == canonical(new):
            continue
        blocked = None
        if ref.doc is not None and ref.folder.resolve() in elsewhere:
            locks = ", ".join(elsewhere[ref.folder.resolve()])
            folder = resolved.layout.relative(ref.folder)
            blocked = (
                f"not written: {ref.owner} is pinned by {locks} too; write a new version first "
                f"(ocp-definition new-version {folder} minor --lock {report.lock})"
            )
        dropped = [name for name in old if name not in new]
        lines = lines or [f"- {', '.join(dropped)}: not a field of an expected response"]
        report.drafts.append(Draft(ref, new, lines, blocked))
    return report


def write(report: Report, lock_dir: Path, layout: Layout | None = None) -> list[str]:
    """Write every draft that can be written into its case file, seal the folders and the lock, and assemble the
    lock again. Returns the assembly's problems."""
    layout = layout or Layout.around(lock_dir)
    folders = set()
    for d in report.drafts:
        if d.blocked:
            continue
        write_json(d.ref.path, {**d.ref.case, "expected": d.expected})
        if d.ref.doc is not None:
            folders.add(d.ref.folder)
    for folder in sorted(folders):
        seal_package(folder, layout, check=False)
    seal_lock(lock_dir, layout, check=False)
    return assemble(lock_dir, layout)


def add_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "draft-expected",
        help="each case's expected response from the assembled Evaluator, for you to check",
        description="Run the assembled Evaluator of a lock on each of its cases (the base's, each part's and its "
        "combination cases) and show, for each case whose expected response differs, only the numbers, entries and "
        "issues that changed. Nothing is written without --write. Check each number against your own calculation "
        "first: a case copied from the Evaluator's output tests nothing.",
        epilog="Example: after adding a metric to a part, ocp-definition draft-expected com.acme/routes/0.6.0 shows "
        "the metric in each case that measures a plan; --write writes them, seals and assembles.",
    )
    parser.add_argument("lock", nargs="?", type=Path, default=Path(), help="a lock's folder (default: here)")
    parser.add_argument(
        "--write",
        action="store_true",
        help="write the drafted expected responses into the case files, then seal and assemble the lock",
    )
    parser.add_argument(
        "--case",
        metavar="NAME",
        action="append",
        help="only this case: its file name, its path, or a glob such as 'combinations/*'; may repeat",
    )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    lock_dir: Path = args.lock
    if not (lock_dir / "lock.json").is_file():
        print(f"✗ {lock_dir}: no lock.json here; give a lock's folder", file=sys.stderr)
        return 1
    layout = Layout.around(lock_dir)
    try:
        report = draft(lock_dir, layout, args.case)
    except Exception as exc:  # noqa: BLE001  one line per case that raises, instead of a traceback
        from .case_errors import explain

        for line in explain(exc, [lock_dir], layout):
            print(f"✗ {line}", file=sys.stderr)
        return 1
    for d in report.drafts:
        print(f"{d.ref.label} ({d.ref.owner}):")
        print("\n".join(f"  {line}" for line in d.lines))
        if d.blocked:
            print(f"  ✗ {d.blocked}")
    for line in report.errors:
        print(f"✗ {line}")
    if args.case and not report.matched:
        print(f"✗ {report.lock}: no case matches --case {' --case '.join(args.case)}", file=sys.stderr)
        return 1
    if not report.drafts:
        print(
            f"✓ {report.lock}: {report.run} cases run; every expected response is what the assembled Evaluator answers"
            if not report.errors
            else f"✗ {report.lock}: {len(report.errors)} case(s) raised; nothing to draft for them"
        )
        return 1 if report.errors else 0
    writable = [d for d in report.drafts if not d.blocked]
    if not args.write:
        print(
            f"{len(report.drafts)} of {report.run} cases differ from what the assembled Evaluator answers. Check each "
            "number above against your own calculation, then write them with --write (one case: --case NAME)."
        )
        return 1
    problems = write(report, lock_dir, layout)
    print(f"wrote {len(writable)} case file(s); sealed and assembled {report.lock}")
    if problems:
        print(f"✗ {report.lock}: the assembly still fails:")
        print("\n".join(f"  - {p}" for p in problems))
    blocked = len(report.drafts) - len(writable)
    if blocked:
        print(f"✗ {blocked} case(s) not written; see above")
    return 1 if problems or blocked or report.errors else 0
