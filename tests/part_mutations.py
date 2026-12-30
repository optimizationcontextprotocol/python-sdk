"""Changes to a copy of the vendored bases, parts and locks (`tests/data/spec/`), each of which the definition check
must see as the specification's `scripts/packages.py check` sees it.

`scripts/sync_spec.py` applies each change to a copy and records what the specification's check says of it, sealing
and assembling with the specification's own `packages.py`; `tests/test_assembly.py` applies the same change, seals
and assembles with this SDK, and requires the same lines from `ocp_sdk.assembly_check`.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

SHIFTS = Path("problems/scheduling.shifts")
MIN_REST = SHIFTS / "constraints" / "min_rest" / "0.1.0"
REST_CASE = MIN_REST / "cases" / "rest-too-short.json"
SHIFTS_LOCK = SHIFTS / "0.3.0" / "lock.json"


class Tools(Protocol):
    """Sealing and assembling, as the side under test does them."""

    def seal(self, root: Path) -> None: ...

    def assemble(self, root: Path) -> None: ...


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _measure_from_start(folder: Path) -> None:
    """Rest measured from the start of the earlier shift: every short rest gets longer (a change of meaning)."""
    module = folder / "measure.py"
    text = module.read_text(encoding="utf-8")
    module.write_text(
        text.replace('later["start"] - earlier["end"]', 'later["start"] - earlier["start"]'),
        encoding="utf-8",
        newline="\n",
    )


def as_published(root: Path, tools: Tools) -> None:
    pass


def case_edited(root: Path, tools: Tools) -> None:
    path = root / REST_CASE
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="\n")


def pin_changed(root: Path, tools: Tools) -> None:
    lock = _read(root / SHIFTS_LOCK)
    next(p for p in lock["constraints"] if p["id"] == "min_rest")["digest"] = {"sha256": "0" * 64}
    _write(root / SHIFTS_LOCK, lock)


def meaning_changed(root: Path, tools: Tools) -> None:
    _measure_from_start(root / MIN_REST)
    tools.seal(root)


def case_selects_another_part(root: Path, tools: Tools) -> None:
    case = _read(root / REST_CASE)
    case["request"]["constraints"].append(
        {"id": "coverage", "instanceId": "coverage", "hardness": "hard", "weight": None, "parameters": {}}
    )
    _write(root / REST_CASE, case)
    tools.seal(root)


def patch_changes_meaning(root: Path, tools: Tools) -> None:
    """min_rest 0.1.1, a patch whose module measures rest differently, pinned by scheduling.shifts 0.3.0 and
    assembled: the bump check asks for a minor version."""
    newer = root / MIN_REST.parent / "0.1.1"
    shutil.copytree(root / MIN_REST, newer)
    doc = _read(newer / "constraint.json")
    doc["version"] = "0.1.1"
    _write(newer / "constraint.json", doc)
    _measure_from_start(newer)
    lock = _read(root / SHIFTS_LOCK)
    next(p for p in lock["constraints"] if p["id"] == "min_rest")["version"] = "0.1.1"
    _write(root / SHIFTS_LOCK, lock)
    tools.seal(root)
    tools.assemble(root)


def written_whole(root: Path, tools: Tools) -> None:
    """A new definition written whole, without a lock: not a version published whole before the first release, so
    refused (problem-definitions.mdx, "Versions published whole")."""
    package = root / "examples/definitions/com.example/written-whole/0.1.0"
    package.mkdir(parents=True)
    doc = _read(root / SHIFTS.parent / "routing.vehicles" / "0.3.0" / "definition.json")
    doc |= {"id": "com.example/written-whole", "version": "0.1.0"}
    del doc["lock"]
    _write(package / "definition.json", doc)


def lock_patches_a_version_published_whole(root: Path, tools: Tools) -> None:
    """routing.vehicles 0.2.1 built from a lock, a patch of 0.2.0, which was published whole: refused, since the
    lock adds more than a patch may. The list is written where the specification keeps it; the SDK reads its own
    copy of it."""
    _write(
        root / "problems" / "published-whole.json",
        {"versions": [{"id": "routing.vehicles", "version": "0.2.0", "digest": {"sha256": "0" * 64}}]},
    )
    newer = root / SHIFTS.parent / "routing.vehicles" / "0.2.1"
    shutil.copytree(root / SHIFTS.parent / "routing.vehicles" / "0.3.0", newer)
    lock = _read(newer / "lock.json")
    lock["version"] = "0.2.1"
    _write(newer / "lock.json", lock)
    tools.seal(root)
    tools.assemble(root)


def _pins_only(root: Path, tools: Tools, constraints: int) -> None:
    """A new lock on the published base with one objective, the first `constraints` constraints, and no combination
    case."""
    lock = _read(root / SHIFTS_LOCK)
    lock |= {"id": "com.example/few-parts", "version": "0.1.0", "cases": []}
    lock["objectives"] = lock["objectives"][:1]
    lock["constraints"] = lock["constraints"][:constraints]
    folder = root / "examples" / "definitions" / "com.example" / "few-parts" / "0.1.0"
    folder.mkdir(parents=True)
    _write(folder / "lock.json", lock)
    tools.seal(root)
    tools.assemble(root)


def one_part_and_no_combination_case(root: Path, tools: Tools) -> None:
    """A definition with one objective and no constraint has nothing to combine: accepted."""
    _pins_only(root, tools, constraints=0)


def two_parts_and_no_combination_case(root: Path, tools: Tools) -> None:
    """With a second part, each must be in a combination case: refused."""
    _pins_only(root, tools, constraints=1)


def _expected_moved(root: Path, tools: Tools, field: str, by: float) -> None:
    """One number of what scheduling.shifts 0.3.0's combination case weighted-sum-of-every-part expects, moved by `by`,
    sealed and assembled. The definition's default agreement tolerance is exact; labor cost and the combined
    objective have 1e-9 of their own, coverage's violation, a count, has none."""
    path = root / SHIFTS_LOCK.parent / "combinations" / "weighted-sum-of-every-part.json"
    case = _read(path)
    expected = case["expected"]
    if field == "combinedObjective":
        expected[field] += by
    elif field == "labor_cost":
        next(m for m in expected["metrics"] if m["id"] == field)["value"] += by
    else:
        next(c for c in expected["constraints"] if c["instanceId"] == field)["violation"] += by
    _write(path, case)
    tools.seal(root)
    tools.assemble(root)


def _moved(field: str, by: float) -> Callable[[Path, Tools], None]:
    return lambda root, tools: _expected_moved(root, tools, field, by)


MUTATIONS: dict[str, Callable[[Path, Tools], None]] = {
    "as-published": as_published,
    "case-edited": case_edited,
    "pin-changed": pin_changed,
    "meaning-changed": meaning_changed,
    "case-selects-another-part": case_selects_another_part,
    "patch-changes-meaning": patch_changes_meaning,
    "written-whole": written_whole,
    "lock-patches-a-version-published-whole": lock_patches_a_version_published_whole,
    "one-part-and-no-combination-case": one_part_and_no_combination_case,
    "two-parts-and-no-combination-case": two_parts_and_no_combination_case,
    "last-digits-of-a-cost": _moved("labor_cost", 1e-9),
    "cost-beyond-its-tolerance": _moved("labor_cost", 0.001),
    "last-digits-of-the-combined-objective": _moved("combinedObjective", 1e-9),
    "combined-objective-beyond-its-tolerance": _moved("combinedObjective", 0.001),
    "exact-count-off-by-one": _moved("coverage", 1),
}
