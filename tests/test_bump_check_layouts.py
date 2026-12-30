"""The version-bump check on copies of `scheduling.shifts` laid out as a definition's folders, and the definition
check's rule that each selection that requires a field has a case: the scenarios of the specification's
`scripts/bump_check.py --self-test` (`layout_tests`) and `scripts/test_ranked_and_proofs.py`
(problem-definitions.mdx, "Changing a definition", "The definition check").

- A part whose only change is its base range is a patch when its answers stay the same under each base.
- A lock's moved pins are checked against the versions the earlier lock pinned: a pin's version is not trusted.
- A metric a new version adds leaves old cases and combination cases kept.
- A lock patch that only adds a combination case passes the definition check and is a patch by the lock's bump
  check; one that removes a combination case needs a minor version (on a copy of the bin-packing starter).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import ROOT

from ocp_sdk.assembly import (
    DOC_NAME,
    KIND_FOLDER,
    Layout,
    Resolved,
    assemble,
    document,
    fresh,
    load_evaluator,
    pins,
    projection,
    read_json,
    schema_case,
    seal_lock,
    seal_package,
    write_json,
)
from ocp_sdk.bump_check import compare, lock_compare
from ocp_sdk.canonical import digest
from ocp_sdk.commands import definition_main
from ocp_sdk.definition_check import check_package

SPEC = ROOT / "tests" / "data" / "spec"
SHIFTS = SPEC / "problems" / "scheduling.shifts"
LOCK_030 = SHIFTS / "0.3.0"
BASE = SHIFTS / "base" / "0.3.0"
MIN_REST = SHIFTS / "constraints" / "min_rest" / "0.1.0"
TEMPLATE = read_json(LOCK_030 / "lock.json")


class Home:
    """A folder of new versions beside the copy of the specification's: the bump check finds both."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.layout = Layout.at(SPEC, folder)

    def version_of(self, src: Path, version: str, edit=None, base_range: str | None = None) -> Path:
        kind, doc = document(src)
        rest = Path("base") if kind == "base" else Path(KIND_FOLDER[kind]) / doc["id"]
        folder = self.folder / "scheduling.shifts" / rest / version
        shutil.copytree(src, folder)
        doc["version"] = version
        if base_range:
            doc["base"]["version"] = base_range
        if edit:
            edit(folder, doc)
        write_json(folder / DOC_NAME[kind], doc)
        seal_package(folder, self.layout, check=False)
        return folder

    def lock_at(self, version: str, base: Path, objectives=(), constraints=(), combinations: Path | None = None):
        folder = self.folder / "scheduling.shifts" / version
        folder.mkdir(parents=True)
        if combinations:
            shutil.copytree(combinations, folder / "combinations")

        def pin(f: Path) -> dict:
            _, doc = document(f)
            return {"id": doc["id"], "version": doc["version"], "digest": digest(doc)}

        lock = {
            **TEMPLATE,
            "version": version,
            "base": pin(base),
            "cases": [],
            "objectives": [pin(f) for f in objectives],
            "constraints": [pin(f) for f in constraints],
        }
        write_json(folder / "lock.json", lock)
        seal_lock(folder, self.layout, check=False)
        return folder

    def lock_compare(self, old_dir: Path, new_dir: Path, folders: bool = True) -> dict:
        old, new = read_json(old_dir / "lock.json"), read_json(new_dir / "lock.json")
        if not folders:
            return lock_compare(old, new)
        return lock_compare(old, new, old_dir, new_dir, layout=self.layout)


def _meaning(folder, doc):  # rest measured from the start of the earlier shift: every short rest gets longer
    module = folder / doc["module"]["path"]
    text = module.read_text(encoding="utf-8")
    module.write_text(text.replace('later["start"] - earlier["end"]', 'later["start"] - earlier["start"]'))


def _later_ends(folder, doc):  # every shift ends an hour later: rests are shorter
    module = folder / doc["module"]["path"]
    text = module.read_text(encoding="utf-8")
    module.write_text(text.replace('"end": base + end + (1440', '"end": base + end + 60 + (1440'))


def _skills(folder, doc):
    employee = doc["inputSchema"]["properties"]["employees"]["items"]["properties"]
    employee["skills"] = {"type": "array", "items": {"type": "string", "minLength": 1}}
    doc["inputFields"].append(
        {
            "path": "/employees/-/skills",
            "description": "What the employee is trained for.",
            "unit": None,
            "presence": "optional",
            "requiredBy": [],
            "requiredWhenSoft": [],
            "whenAbsent": "No skills.",
            "whenEmpty": "No skills.",
        }
    )


def _skills_and_rule(folder, doc):
    _skills(folder, doc)
    _later_ends(folder, doc)


def _others() -> tuple[list[Path], list[Path]]:
    """The shifts lock's objectives, and its constraints other than min_rest, as published."""
    layout = Layout.at(SPEC)
    objectives = [
        layout.package_dir("objective", "scheduling.shifts", p["id"], p["version"]) for p in TEMPLATE["objectives"]
    ]
    constraints = [
        layout.package_dir(k, "scheduling.shifts", p["id"], p["version"])
        for k, p in pins(TEMPLATE)
        if k == "constraint" and p["id"] != "min_rest"
    ]
    return objectives, constraints


def test_the_edits_change_what_they_mean_to():
    for edit, text in ((_meaning, 'later["start"] - earlier["end"]'), (_later_ends, '"end": base + end + (1440')):
        _, doc = document(MIN_REST if edit is _meaning else BASE)
        source = (MIN_REST if edit is _meaning else BASE) / doc["module"]["path"]
        assert text in source.read_text(encoding="utf-8"), edit.__name__


# A part released again for a new base --------------------------------------------------------------------------


def test_a_part_whose_only_change_is_its_base_range_is_a_patch(tmp_path):
    home = Home(tmp_path)
    lock_040 = home.lock_at(
        "0.4.0", home.version_of(BASE, "0.4.0"), (), [home.version_of(MIN_REST, "0.1.1", base_range="^0.4.0")]
    )
    new = tmp_path / "scheduling.shifts/constraints/min_rest/0.1.1"
    report = compare(MIN_REST, new, lock_040, home.layout)
    assert report["accepted"] and report["required"] == "patch", report
    assert "the base range ^0.3.0 became ^0.4.0" in report["findings"]
    assert any(f.startswith("each version run under its own base") for f in report["findings"])

    changed = compare(MIN_REST, home.version_of(MIN_REST, "0.1.2", _meaning, "^0.4.0"), lock_040, home.layout)
    assert not changed["accepted"] and changed["required"] == "minor", changed


def test_a_part_whose_case_the_new_base_answers_differently_is_not_a_patch(tmp_path):
    home = Home(tmp_path)
    lock_050 = home.lock_at(
        "0.5.0",
        home.version_of(BASE, "0.5.0", _later_ends),
        (),
        [home.version_of(MIN_REST, "0.1.3", base_range="^0.5.0")],
    )
    report = compare(MIN_REST, tmp_path / "scheduling.shifts/constraints/min_rest/0.1.3", lock_050, home.layout)
    assert not report["accepted"] and report["required"] == "minor", report


def test_a_part_used_in_place_of_its_pin_is_named_by_its_own_version(tmp_path):
    home = Home(tmp_path)
    lock_040 = home.lock_at(
        "0.4.0", home.version_of(BASE, "0.4.0"), (), [home.version_of(MIN_REST, "0.1.1", base_range="^0.4.0")]
    )
    with pytest.raises(ValueError, match="min_rest 0.1.0 is written for base"):
        Resolved(lock_040, home.layout, overrides={("constraint", "min_rest"): MIN_REST})


def test_a_part_for_another_base_without_a_lock_that_pins_it_is_not_compared(tmp_path):
    home = Home(tmp_path)
    old = home.version_of(MIN_REST, "0.1.5", base_range="^0.6.0")  # no lock pins it
    lock_040 = home.lock_at(
        "0.4.0", home.version_of(BASE, "0.4.0"), (), [home.version_of(MIN_REST, "0.1.6", base_range="^0.4.0")]
    )
    with pytest.raises(ValueError, match="no lock pins it"):
        compare(old, tmp_path / "scheduling.shifts/constraints/min_rest/0.1.6", lock_040, home.layout)


# A lock checks the versions its pins claim ---------------------------------------------------------------------


@pytest.mark.parametrize(("version", "part_version", "accepted"), [("0.3.1", "0.1.1", False), ("0.4.0", "0.2.0", True)])
def test_a_lock_checks_each_moved_pin_against_the_earlier_one(tmp_path, version, part_version, accepted):
    home = Home(tmp_path)
    objectives, others = _others()
    new_dir = home.lock_at(
        version,
        BASE,
        objectives,
        [home.version_of(MIN_REST, part_version, _meaning), *others],
        LOCK_030 / "combinations",
    )
    report = home.lock_compare(LOCK_030, new_dir)
    assert report["accepted"] is accepted, report
    if not accepted:
        assert any(f.startswith("the pinned constraint min_rest 0.1.0 to 0.1.1") for f in report["findings"])
    # Without the locks' folders, the pins' versions are taken as they claim, as before.
    assert home.lock_compare(LOCK_030, new_dir, folders=False)["accepted"] is True


def test_the_bump_check_command_compares_across_bases_and_checks_pins(tmp_path, capsys):
    home = Home(tmp_path)
    lock_040 = home.lock_at(
        "0.4.0", home.version_of(BASE, "0.4.0"), (), [home.version_of(MIN_REST, "0.1.1", base_range="^0.4.0")]
    )
    new = tmp_path / "scheduling.shifts/constraints/min_rest/0.1.1"
    # The lock beside the new version does not pin the old one: the command says so, and --old-lock gives one.
    assert definition_main(["bump-check", str(MIN_REST), str(new), "--lock", str(lock_040)]) == 2
    assert "no lock pins it" in capsys.readouterr().err
    assert (
        definition_main(["bump-check", str(MIN_REST), str(new), "--lock", str(lock_040), "--old-lock", str(LOCK_030)])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["required"] == "patch"

    objectives, others = _others()
    new_dir = home.lock_at(
        "0.3.1", BASE, objectives, [home.version_of(MIN_REST, "0.1.2", _meaning), *others], LOCK_030 / "combinations"
    )
    assert definition_main(["bump-check", str(LOCK_030), str(new_dir)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert any(f.startswith("the pinned constraint min_rest 0.1.0 to 0.1.2") for f in report["findings"]), report


@pytest.mark.parametrize(
    ("version", "edit", "accepted"), [("1.1.0", _skills, True), ("1.2.0", _skills_and_rule, False)]
)
def test_from_one_a_base_that_changes_its_module_and_claims_a_minor_is_refused_in_the_lock(
    tmp_path, version, edit, accepted
):
    home = Home(tmp_path)
    part = home.version_of(MIN_REST, "1.0.0", base_range="^1.0.0")
    one = home.lock_at("1.0.0", home.version_of(BASE, "1.0.0"), (), [part])
    new_dir = home.lock_at(version, home.version_of(BASE, version, edit), (), [part])
    report = home.lock_compare(one, new_dir)
    assert report["accepted"] is accepted, report


# A metric a new version adds -----------------------------------------------------------------------------------


def _short_rests(folder, doc):
    module = folder / doc["module"]["path"]
    text = module.read_text(encoding="utf-8")
    module.write_text(
        text.replace(
            "METRICS = {}",
            'METRICS = {"short_rests": lambda view, parameters: '
            '{"value": len(measure(view, {"minutes": 660})["locations"]), "reason": None}}',
        )
    )
    doc["metrics"] = [
        {
            "id": "short_rests",
            "description": "Rests shorter than 11 hours.",
            "unit": "1",
            "direction": None,
            "tolerance": {"relative": 0, "absolute": 0},
        }
    ]


def test_a_metric_a_new_version_adds_leaves_old_cases_kept(tmp_path):
    assert "METRICS = {}" in (MIN_REST / document(MIN_REST)[1]["module"]["path"]).read_text(encoding="utf-8")
    home = Home(tmp_path)
    objectives, others = _others()
    part = home.version_of(MIN_REST, "0.2.0", _short_rests)
    new_dir = home.lock_at("0.4.0", BASE, objectives, [part, *others], LOCK_030 / "combinations")
    evaluate = load_evaluator(Resolved(new_dir, home.layout))
    _, part_doc = document(part)
    for case_file in (part / "cases").glob("*.json"):
        case = read_json(case_file)
        if not schema_case(case):
            case["expected"]["metrics"] = projection("constraint", part_doc, evaluate(fresh(case["request"])))[
                "metrics"
            ]
        write_json(case_file, case)
    for case_file in (new_dir / "combinations").glob("*.json"):
        case = read_json(case_file)
        if case["expected"]["metrics"]:
            case["expected"]["metrics"] = evaluate(fresh(case["request"]))["metrics"]
        write_json(case_file, case)
    seal_package(part, home.layout, check=False)
    seal_lock(new_dir, home.layout, check=False)
    assert any(json.dumps(read_json(c)).count("short_rests") for c in (part / "cases").glob("*.json")), (
        "no old case lists the added metric"
    )

    report = compare(MIN_REST, part, new_dir, home.layout)
    assert report["accepted"] and report["required"] == "minor", report
    assert not any(f.startswith("old cases changed") for f in report["findings"]), report
    assert any(f.startswith("old cases kept, with only the metrics") for f in report["findings"]), report
    report = home.lock_compare(LOCK_030, new_dir)
    assert not any(f.startswith("combination cases changed") for f in report["findings"]), report

    changed = new_dir / "combinations" / "ranked.json"
    case = read_json(changed)
    case["expected"]["metrics"][0]["value"] += 1
    write_json(changed, case)
    seal_lock(new_dir, home.layout, check=False)
    report = home.lock_compare(LOCK_030, new_dir)
    assert any(f.startswith("combination cases changed") for f in report["findings"]), report


# A selection that requires a field is shown by a case ----------------------------------------------------------


def test_a_selection_that_requires_a_field_needs_a_case(tmp_path):
    """The shifts package without its case for `coverage` selected and `/coverage` left out: the definition check
    finds the requirement unshown."""
    folder = tmp_path / "scheduling.shifts" / "0.3.0"
    shutil.copytree(LOCK_030, folder)
    assert check_package(folder).ok
    (folder / "cases" / "coverage-selected-without-rows.json").unlink()
    definition = read_json(folder / "definition.json")
    definition["cases"] = [c for c in definition["cases"] if c["path"] != "cases/coverage-selected-without-rows.json"]
    write_json(folder / "definition.json", definition)
    report = check_package(folder)
    assert "no case refuses an input without a field its selection requires: /coverage for coverage" in report.errors


# A lock patch judged on its lock ---------------------------------------------------------------------------------

BIN_PACKING = ROOT / "src" / "ocp_sdk" / "starter" / "bin-packing" / "com.example" / "bin-packing"


def _lock_patch(home: Path, version: str, edit) -> Path:
    """A new version of the bin-packing example's lock beside 0.1.0, with `edit` applied to its combination cases,
    sealed and assembled."""
    old_dir, new_dir = home / "0.1.0", home / version
    new_dir.mkdir()
    shutil.copytree(old_dir / "combinations", new_dir / "combinations")
    lock = read_json(old_dir / "lock.json")
    lock["version"] = version
    write_json(new_dir / "lock.json", lock)
    edit(old_dir, new_dir)
    layout = Layout.around(new_dir)
    seal_lock(new_dir, layout, check=False)
    assert assemble(new_dir, layout) == []
    return new_dir


def _three_bins_allowed(old_dir: Path, new_dir: Path) -> None:
    case = read_json(new_dir / "combinations" / "too-many-bins.json")
    case["name"] = "three-bins-allowed"
    case["source"] = "Written for the lock patch test: the plan of too-many-bins with max_bins limit 3."
    case["request"]["constraints"][0]["parameters"]["limit"] = 3
    answer = load_evaluator(Resolved(old_dir))(fresh(case["request"]))
    case["expected"] = {k: answer[k] for k in case["expected"]}
    write_json(new_dir / "combinations" / "three-bins-allowed.json", case)


def _nothing_to_pack_removed(old_dir: Path, new_dir: Path) -> None:
    (new_dir / "combinations" / "nothing-to-pack.json").unlink()


def test_a_lock_patch_that_only_adds_a_combination_case_passes_and_is_a_patch(tmp_path):
    home = tmp_path / "com.example" / "bin-packing"
    shutil.copytree(BIN_PACKING, home, ignore=shutil.ignore_patterns("__pycache__"))
    old_dir = home / "0.1.0"
    new_dir = _lock_patch(home, "0.1.1", _three_bins_allowed)
    # The assembled package names its own version and lock digest, so its Evaluator and cases differ from 0.1.0's;
    # the package check leaves the patch to the lock's bump check.
    assert read_json(new_dir / "definition.json")["evaluator"] != read_json(old_dir / "definition.json")["evaluator"]
    report = check_package(new_dir)
    assert report.ok, report.errors
    verdict = lock_compare(read_json(old_dir / "lock.json"), read_json(new_dir / "lock.json"), old_dir, new_dir)
    assert verdict["accepted"] and verdict["required"] == "patch", verdict

    removed = _lock_patch(home, "0.1.2", _nothing_to_pack_removed)
    verdict = lock_compare(read_json(old_dir / "lock.json"), read_json(removed / "lock.json"), old_dir, removed)
    assert not verdict["accepted"] and verdict["required"] == "minor", verdict
