"""One line for an exception raised while a command handles a case, instead of a traceback: the case file, the base,
part or lock it belongs to, and the rule it breaks (`ocp-definition check`, `assemble`, `draft-expected`).

The check and the assembly are left as they are. When one of them raises, the command calls `explain`, which runs
each case of the lock again, one at a time, the way the assembly runs it (`ocp_sdk.assembly.assembled_files`): the
assembled Evaluator on its request, then its expected response compared with the answer. Each case that raises gets a
line:

- a base's or a part's case whose expected response asserts the combined objective, which only a lock's combination
  case does (problem-definitions.mdx, "Cases of a base or part"; the schema's `PackageCaseExpectation`);
- an expected response without one of the fields every response has;
- any other exception: where it was raised, in the base's or a part's module file by its line, and the Evaluator's
  contract, which answers every request the schemas accept (problem-definitions.mdx, "The Evaluator's contract").

When no case raises again, the exception is not about a case: an `OSError` or a `ValueError` keeps its own message,
which the check's messages already are, and any other gets its type, its text and the line that raised it. With the
environment variable `OCP_TRACEBACK` set, the traceback is printed as well.
"""

from __future__ import annotations

import os
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .assembly import (
    DOC_NAME,
    KIND_FOLDER,
    Layout,
    Resolved,
    expectation_differs,
    fresh,
    load_evaluator,
    pins,
    projection,
    read_json,
    schema_case,
)

RESPONSE_FIELDS = ("valid", "metrics", "constraints", "issues")


@dataclass
class CaseRef:
    """One case of a lock: its file, its label in messages, and the base, part or lock it belongs to."""

    path: Path
    label: str
    kind: str  # "base", "objective", "constraint" or "lock"
    doc: dict[str, Any] | None  # the base's or part's document; None for a combination case
    folder: Path  # the base's or part's folder, or the lock's
    case: dict[str, Any]

    @property
    def owner(self) -> str:
        if self.doc is None:
            return "a combination case of the lock"
        return f"{self.kind} {self.doc['id']} {self.doc['version']}"

    def response(self, evaluated: dict[str, Any]) -> dict[str, Any]:
        """What the case's expected response is compared with: the whole response for a combination case, what the
        base or part defines for its own case."""
        return evaluated if self.doc is None else projection(self.kind, self.doc, evaluated)


def lock_cases(resolved: Resolved) -> list[CaseRef]:
    """Every case the assembly of a lock runs: the base's and each part's, in the lock's order, then the lock's
    combination cases."""
    relative = resolved.layout.relative
    out = []
    for (kind, _), doc, folder in resolved.packages():
        for entry in doc["cases"]:
            path = folder / entry["path"]
            out.append(CaseRef(path, relative(path), kind, doc, folder, read_json(path)))
    for entry in resolved.lock["cases"]:
        path = resolved.lock_dir / entry["path"]
        out.append(CaseRef(path, relative(path), "lock", None, resolved.lock_dir, read_json(path)))
    return out


class CaseError(Exception):
    """An exception raised while one case was handled, with the step it was raised in."""

    def __init__(self, step: str, error: BaseException) -> None:
        super().__init__(f"{step}: {error}")
        self.step, self.error = step, error


def run_case(evaluate: Any, ref: CaseRef, definition: dict[str, Any]) -> dict[str, Any] | None:
    """The assembled Evaluator's answer to a case, compared with its expected response as the assembly compares it;
    None for a case whose request breaks a schema, which the Evaluator is not run on. Raises `CaseError`."""
    try:
        if schema_case(ref.case):
            return None
    except Exception as exc:  # noqa: BLE001  an expected response without issues
        raise CaseError("compare", exc) from exc
    try:
        answer = evaluate(fresh(ref.case["request"]))
    except Exception as exc:  # noqa: BLE001  the definition's own code
        raise CaseError("evaluate", exc) from exc
    try:
        expectation_differs(ref.case["expected"], ref.response(answer), definition, ref.case["request"])
    except Exception as exc:  # noqa: BLE001
        raise CaseError("compare", exc) from exc
    return answer


def explain(error: BaseException, lock_dirs: list[Path], layout: Layout | None = None) -> list[str]:
    """One line per case of the locks in `lock_dirs` that raises when run again, or one line for `error` itself
    when none does."""
    if os.environ.get("OCP_TRACEBACK"):
        traceback.print_exception(error, file=sys.stderr)
    lines: list[str] = []
    if isinstance(error, FileNotFoundError):
        lines += missing_pins(lock_dirs, layout)
    elif not isinstance(error, (OSError, ValueError)) or _in_definition_code(error):
        for lock_dir in lock_dirs:
            try:
                resolved = Resolved(lock_dir, layout)
                evaluate, definition = load_evaluator(resolved), resolved.definition()
                refs = lock_cases(resolved)
            except Exception:  # noqa: BLE001  the lock itself does not resolve: not a case's error
                continue
            for ref in refs:
                try:
                    run_case(evaluate, ref, definition)
                except CaseError as exc:
                    line = describe(exc, ref, resolved, evaluate)
                    if line not in lines:
                        lines.append(line)
    if lines:
        return lines
    if isinstance(error, (OSError, ValueError)):
        return [str(error)]
    return [f"{type(error).__name__}: {error}{_where(error)}"]


def missing_pins(lock_dirs: list[Path], layout: Layout | None = None) -> list[str]:
    """A line for each base or part a lock pins whose folder is not there: the lock, the pin, and where the document
    was looked for (problem-definitions.mdx, "Locks": a lock pins one version of each base and part by its digest)."""
    lines = []
    for lock_dir in lock_dirs:
        try:
            lock = read_json(lock_dir / "lock.json")
            around = (layout or Layout.around(lock_dir)).for_lock(lock_dir, lock)
            base_id = lock["base"]["id"]
            pinned = list(pins(lock))
        except (OSError, ValueError, KeyError):
            continue
        for kind, pin in pinned:
            try:
                around.package_dir(kind, base_id, pin["id"], pin["version"])
            except FileNotFoundError:
                folder = Path(base_id) / "base" if kind == "base" else Path(base_id) / KIND_FOLDER[kind] / pin["id"]
                wanted = around.relative(around.roots[0] / folder / pin["version"] / DOC_NAME[kind])
                lines.append(
                    f"{around.relative(lock_dir / 'lock.json')} pins {kind} {pin['id']} {pin['version']}, but there is "
                    f"no {wanted}: write that version there, or pin a version that exists, then seal again"
                )
    return lines


def describe(failure: CaseError, ref: CaseRef, resolved: Resolved, evaluate: Any) -> str:
    """The line for one case that raised: the case file, what it belongs to, and the rule."""
    head = f"{ref.label} ({ref.owner})"
    error, expected = failure.error, ref.case.get("expected") or {}
    if failure.step == "compare":
        missing = [name for name in RESPONSE_FIELDS if name not in expected]
        if isinstance(error, KeyError) and error.args == ("combinedObjective",) and ref.doc is not None:
            return (
                f"{head}: its expected response asserts combinedObjective, which a base's or a part's case leaves "
                'out, since it depends on what else is selected; remove it (problem-definitions.mdx, "Cases of a '
                'base or part"; schema PackageCaseExpectation)'
            )
        if missing and isinstance(error, KeyError):
            return (
                f"{head}: its expected response has no {', '.join(missing)}; every expected response has valid, "
                "metrics, constraints and issues, and a combination case's has combinedObjective too "
                '(problem-definitions.mdx, "Packages")'
            )
        return f"{head}: its expected response cannot be compared: {type(error).__name__}: {error}{_where(error)}"
    return (
        f"{head}: {_raised_in(error, resolved)} raised {type(error).__name__}: {error}; the assembled Evaluator "
        "answers every request its schemas accept with a response (problem-definitions.mdx, \"The Evaluator's "
        'contract")'
    )


def _frames(error: BaseException) -> list[traceback.FrameSummary]:
    return list(traceback.extract_tb(error.__traceback__))


def _in_definition_code(error: BaseException) -> bool:
    """Whether the exception passed through an assembled Evaluator: the assembler it embeds, or a module."""
    return any(f.filename.startswith("<ocp_") or f.filename == "<evaluator.py>" for f in _frames(error))


def _raised_in(error: BaseException, resolved: Resolved) -> str:
    """The module file and line that raised, as the author knows it: an assembled Evaluator names each module
    `ocp_base`, `ocp_objective_{id}` or `ocp_constraint_{id}` (the assembler's `EVALUATOR`)."""
    for frame in reversed(_frames(error)):
        name = frame.filename[1:-1] if frame.filename.startswith("<ocp_") else None
        if name is None or name == "ocp_assembler":
            continue
        for (kind, pid), doc, folder in resolved.packages():
            module = f"ocp_{kind}" if kind == "base" else f"ocp_{kind}_{pid}"
            if name == module and doc.get("module"):
                path = resolved.layout.relative(folder / doc["module"]["path"])
                return f"{path} line {frame.lineno} ({kind} {doc['id']} {doc['version']})"
    return "the assembled Evaluator" + _where(error)


def _where(error: BaseException) -> str:
    frames = _frames(error)
    if not frames:
        return ""
    last = frames[-1]
    return f" (at {Path(last.filename).name} line {last.lineno}, in {last.name})"
