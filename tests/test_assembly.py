"""Bases, parts and locks: assembly gives the published packages byte for byte, the parts check gives the
specification's verdicts, and the version-bump check works out the bump a change needs (problem-definitions.mdx,
"Bases, parts and locks", "The definition check", "Changing a definition").

`tests/data/spec/` is a copy of the specification's bases, parts and locks (`scripts/sync_spec.py`), which also
records what the specification's `scripts/packages.py check` says of it as published and after each change in
`tests/part_mutations.py`.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import ROOT
from part_mutations import MIN_REST, MUTATIONS, SHIFTS_LOCK

from ocp_sdk import DefinitionPackage
from ocp_sdk.assembly import Layout, Resolved, assemble, caret, read_json, seal, write_json
from ocp_sdk.assembly_check import check, summary
from ocp_sdk.bump_check import compare, lock_compare
from ocp_sdk.canonical import file_sha256
from ocp_sdk.commands import definition_main
from ocp_sdk.schema import core_errors

SPEC = ROOT / "tests" / "data" / "spec"
RECORDED = json.loads((ROOT / "tests/data/definition_check_expected.json").read_text(encoding="utf-8"))["parts"]
SHIFTS = SPEC / "problems" / "scheduling.shifts"


def copied(tmp_path: Path) -> Path:
    root = tmp_path / "spec"
    shutil.copytree(SPEC / "problems", root / "problems")
    shutil.copytree(SPEC / "examples", root / "examples")
    return root


class SdkTools:
    """Sealing and assembling with this SDK, as `ocp-definition seal` and `assemble` do."""

    def seal(self, root: Path) -> None:
        seal(Layout.at(root))

    def assemble(self, root: Path) -> None:
        layout = Layout.at(root)
        for lock_dir in layout.all_locks():
            assemble(lock_dir, layout)


# Assembly --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lock_dir", Layout.at(SPEC).all_locks(), ids=lambda d: f"{d.parent.name}@{d.name}")
def test_each_lock_assembles_to_its_published_package_byte_for_byte(lock_dir):
    assert assemble(lock_dir, Layout.at(SPEC), check=True) == []
    package = DefinitionPackage(lock_dir)
    assert package.digest == package.definition["lock"]["digest"]["sha256"] and package.lock is not None
    package.check_assembler()  # the Evaluator holds the assembler the lock pins


def test_a_package_built_another_way_is_the_same_when_its_documents_are_equal_json(tmp_path):
    # problem-definitions.mdx, "Assembly": definition.json and the cases are compared in their RFC 8785 form, with
    # the digests definition.json gives its files set aside; the Evaluator byte for byte.
    root = copied(tmp_path)
    lock_dir = root / "problems" / "scheduling.shifts" / "0.3.0"
    definition = read_json(lock_dir / "definition.json")
    entry = definition["cases"][0]
    case = lock_dir / entry["path"]
    case.write_text(json.dumps(json.loads(case.read_text(encoding="utf-8")), indent=4), encoding="utf-8")
    entry["digest"] = {"sha256": file_sha256(case.read_bytes())}  # another tool's bytes, so another digest
    (lock_dir / "definition.json").write_text(json.dumps(definition, ensure_ascii=True), encoding="utf-8")
    assert assemble(lock_dir, Layout.at(root), check=True) == []
    evaluator = lock_dir / "evaluator.py"
    evaluator.write_text(evaluator.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert assemble(lock_dir, Layout.at(root), check=True) == [
        f"{Layout.at(root).relative(evaluator)} differs from the assembly"
    ]


def test_the_example_is_the_published_assembly():
    lock_dir = SPEC / "problems" / "routing.vehicles" / "0.3.0"
    example = ROOT / "examples" / "routing_vehicles" / "routing.vehicles" / "0.3.0"
    for path in sorted(p.relative_to(lock_dir) for p in lock_dir.rglob("*") if p.is_file()):
        assert (example / path).read_bytes() == (lock_dir / path).read_bytes(), path


def test_a_package_is_assembled_from_a_lock_into_a_folder(tmp_path):
    lock_dir = SPEC / "examples" / "definitions" / "com.example" / "shifts-with-hours" / "0.1.0"
    package = DefinitionPackage.from_lock(lock_dir, into=tmp_path / "assembled")
    assert package.digest == DefinitionPackage(lock_dir).digest
    assert set(package.combined_forms) == {"weighted_sum", "lexicographic"}  # every assembled definition offers both
    assert (tmp_path / "assembled" / "evaluator.py").read_bytes() == (lock_dir / "evaluator.py").read_bytes()
    combined = [c["name"] for c in package.cases() if c.get("package", {}).get("kind") == "lock"]
    assert combined == ["vendor-part-with-every-part"]  # the lock's combination case, copied into the package


def test_the_lock_pins_the_assembler_this_sdk_has(tmp_path):
    from ocp_sdk.assembly import assembler_pin

    assert read_json(SHIFTS / "0.3.0" / "lock.json")["assembler"] == assembler_pin()
    root = copied(tmp_path)
    lock = read_json(root / SHIFTS_LOCK)
    lock["assembler"]["version"], lock["assembler"]["digest"] = "0.2.0", {"sha256": "0" * 64}
    write_json(root / SHIFTS_LOCK, lock)
    with pytest.raises(ValueError, match="which this tool does not have"):
        Resolved(root / SHIFTS_LOCK.parent, Layout.at(root))


def test_caret_ranges():
    # The specification's own cases (its `scripts/versioning.json`), a pre-release's included.
    vectors = json.loads(Path(__file__).with_name("versioning.json").read_text(encoding="utf-8"))["caret"]
    assert [[wanted, version, caret(wanted, version)] for wanted, version, _ in vectors] == vectors


def test_a_pin_that_does_not_match_its_document_is_refused(tmp_path):
    root = copied(tmp_path)
    MUTATIONS["pin-changed"](root, SdkTools())
    with pytest.raises(ValueError, match="does not match the lock's pin"):
        Resolved(root / SHIFTS_LOCK.parent, Layout.at(root))


def test_a_part_of_an_unknown_kind_and_an_unknown_runtime_are_refused(tmp_path):
    root = copied(tmp_path)
    lock = read_json(root / SHIFTS_LOCK)
    # Every pinned part is part of what the definition means: there is no optional part (problem-definitions.mdx,
    # "Bases, parts and locks").
    lock["parts"] = [{"kind": "com.example/rule", "id": "com.example/x", "version": "1.0.0",
                      "digest": {"sha256": "0" * 64}}]  # fmt: skip
    write_json(root / SHIFTS_LOCK, lock)
    with pytest.raises(ValueError, match="does not know"):
        Resolved(root / SHIFTS_LOCK.parent, Layout.at(root))
    lock["parts"] = []
    write_json(root / SHIFTS_LOCK, lock)
    document = read_json(root / MIN_REST / "constraint.json")
    document["module"]["runtime"] = "com.example/wasm"
    write_json(root / MIN_REST / "constraint.json", document)
    seal(Layout.at(root))
    with pytest.raises(ValueError, match="unknown module runtime"):
        Resolved(root / SHIFTS_LOCK.parent, Layout.at(root))


def test_a_package_whose_lock_is_not_the_one_named_is_refused(tmp_path):
    folder = tmp_path / "0.3.0"
    shutil.copytree(SHIFTS / "0.3.0", folder)
    lock = read_json(folder / "lock.json")
    lock["title"] += " (changed)"
    write_json(folder / "lock.json", lock)
    with pytest.raises(ValueError, match="RFC 8785"):
        DefinitionPackage(folder)


# The parts check, against the specification's ------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_the_parts_check_gives_the_specifications_verdict(tmp_path, name):
    root = copied(tmp_path)
    MUTATIONS[name](root, SdkTools())
    layout = Layout.at(root)
    problems = check(layout)
    lines = problems or [summary(layout)]
    assert {"ok": not problems, "lines": lines} == RECORDED[name]


def test_every_change_has_a_recorded_verdict():
    assert set(RECORDED) == set(MUTATIONS), "run: uv run python scripts/sync_spec.py ../specification"


# The version-bump check ------------------------------------------------------------------------------------------
# The scenarios of the specification's `scripts/bump_check.py --self-test`.


def _variant(tmp_path: Path, version: str, edit) -> Path:
    folder = tmp_path / version
    shutil.copytree(SHIFTS / "constraints" / "min_rest" / "0.1.0", folder)
    document = read_json(folder / "constraint.json")
    document["version"] = version
    edit(folder, document)
    document["module"]["digest"] = {"sha256": file_sha256((folder / document["module"]["path"]).read_bytes())}
    write_json(folder / "constraint.json", document)
    return folder


def _meaning(folder, document):
    module = folder / document["module"]["path"]
    text = module.read_text(encoding="utf-8")
    module.write_text(text.replace('later["start"] - earlier["end"]', 'later["start"] - earlier["start"]'))


def _wording(folder, document):
    document["description"] += " Shifts in the history count."


def _silent(folder, document):
    module = folder / document["module"]["path"]
    module.write_text(module.read_text(encoding="utf-8") + "\n# A comment: the bytes change, the answers do not.\n")


@pytest.mark.parametrize(
    ("version", "edit", "accepted"),
    [("0.1.1", _meaning, False), ("0.2.0", _meaning, True), ("0.1.2", _wording, True)],
    ids=["meaning-as-patch", "meaning-as-minor", "wording-as-patch"],
)
def test_a_part_needs_the_bump_its_change_needs(tmp_path, version, edit, accepted):
    report = compare(SHIFTS / "constraints" / "min_rest" / "0.1.0", _variant(tmp_path, version, edit), SHIFTS / "0.3.0")
    assert report["accepted"] is accepted, report


def test_from_one_a_changed_module_needs_a_major_version_though_every_case_passes(tmp_path):
    old = _variant(tmp_path, "1.0.0", lambda folder, document: None)
    minor = compare(old, _variant(tmp_path, "1.1.0", _silent), SHIFTS / "0.3.0")
    assert not minor["accepted"] and minor["required"] == "major" and "cases alone" in minor["findings"][-1]
    assert compare(old, _variant(tmp_path, "2.0.0", _silent), SHIFTS / "0.3.0")["accepted"]


def _lock(version: str, edit=None) -> dict:
    lock = read_json(SHIFTS / "0.3.0" / "lock.json")
    lock["version"] = version
    if edit:
        edit(lock)
    return lock


def _moved(version):
    def edit(lock):
        pin = next(p for p in lock["constraints"] if p["id"] == "min_rest")
        pin["version"], pin["digest"] = version, {"sha256": "0" * 64}

    return edit


def _added(lock):
    lock["constraints"].append(
        {"id": "com.example/max_hours_per_week", "version": "0.1.0", "digest": {"sha256": "0" * 64}}
    )


def _removed(lock):
    lock["constraints"] = [p for p in lock["constraints"] if p["id"] != "min_rest"]


def _assembler_moved(part):
    """The lock's assembler pin moved by a patch or a minor version from the one it pins now."""

    def edit(lock):
        major, minor, patch = (int(n) for n in lock["assembler"]["version"].split("."))
        version = f"{major}.{minor}.{patch + 1}" if part == "patch" else f"{major}.{minor + 1}.0"
        lock["assembler"]["version"], lock["assembler"]["digest"] = version, {"sha256": "0" * 64}

    return edit


def _case_removed(lock):
    lock["cases"] = lock["cases"][1:]


def _case_added(lock):
    lock["cases"].append({"path": "combinations/another.json", "digest": {"sha256": "0" * 64}, "layer": "x"})


@pytest.mark.parametrize(
    ("version", "edit", "accepted"),
    [
        ("0.3.1", _moved("0.2.0"), False),
        ("0.4.0", _moved("0.2.0"), True),
        ("0.3.1", _moved("0.1.1"), True),
        ("0.3.1", _added, False),
        ("0.4.0", _added, True),
        ("0.3.1", _removed, False),
        ("0.3.1", _assembler_moved("patch"), True),
        ("0.3.1", _assembler_moved("minor"), False),
        ("0.4.0", _assembler_moved("minor"), True),
        ("0.3.1", _case_removed, False),
        ("0.4.0", _case_removed, True),
        ("0.3.1", _case_added, True),
    ],
)
def test_a_lock_moves_at_least_as_far_as_its_pins(version, edit, accepted):
    assert lock_compare(_lock("0.3.0"), _lock(version, edit))["accepted"] is accepted


INFEASIBLE = "problems/scheduling.shifts/0.3.0/combinations/infeasible-two-employees-three-days.json"


def _statement_problems(edit) -> list[str]:
    """`infeasible_problems` on the shifts lock's infeasible combination case after `edit` changes its statement."""
    from ocp_sdk.assembly import evaluator_namespace
    from ocp_sdk.assembly_check import infeasible_problems

    resolved = Resolved(SPEC / SHIFTS_LOCK.parent, Layout.at(SPEC))
    case = read_json(SPEC / INFEASIBLE)
    edit(case)
    return infeasible_problems(resolved, evaluator_namespace(resolved), [("case", case)])


def _members(*names, minimal=True):
    def edit(case):
        case["expected"]["infeasible"]["conflictSet"] = {"instances": list(names), "minimal": minimal}

    return edit


def test_a_case_that_admits_no_plan_is_checked_on_every_solution_of_its_input():
    # problem-definitions.mdx, "Cases that admit no plan": the base lists the solutions (`solutions`), at most
    # 100,000, and the check tries each; 729 schedules here.
    assert _statement_problems(lambda case: None) == []
    assert _statement_problems(_members("coverage")) == [
        "case: a solution of its input keeps the rules and every member of its conflict set"
    ]
    assert _statement_problems(_members("coverage", "max_consecutive_working_days", "min_rest")) == [
        "case: its conflict set is not minimal: without min_rest, no solution keeps the rest"
    ]
    assert _statement_problems(_members("coverage", "max_consecutive_working_days", "min_rest", minimal=False)) == []
    assert _statement_problems(_members("coverage", "nobody")) == [
        "case: conflict set member(s) nobody are not hard instances of its selection"
    ]

    def both(case):
        case["expected"]["infeasible"]["reason"] = "Every date needs both employees."

    assert _statement_problems(both) == ["case: gives a conflict set or a reason why not, one of them"]


def test_a_pin_names_no_protocol_version(tmp_path):
    # A new protocol version leaves every definition as it is (problem-definitions.mdx, "Assembly").
    root = copied(tmp_path)
    lock = read_json(root / SHIFTS_LOCK)
    lock["assembler"]["protocolVersions"] = ["2026-12-31"]
    assert core_errors("ProblemDefinitionLock", lock)


def test_from_one_a_removed_part_needs_a_major_version_of_the_definition():
    assert not lock_compare(_lock("1.0.0"), _lock("1.1.0", _removed))["accepted"]


def _pinned(kind, version):
    def edit(lock):
        pin = lock["base"] if kind == "base" else next(p for p in lock["constraints"] if p["id"] == "min_rest")
        pin["version"], pin["digest"] = version, {"sha256": f"{kind}{version}".encode().hex().ljust(64, "0")}

    return edit


def test_from_one_a_base_pins_minor_version_is_a_minor_version_of_the_definition():
    # problem-definitions.mdx, "Versions": from 1.0 the check accepts a base's minor version only for added optional
    # fields, its module unchanged, so a lock that moves its base so is a minor version; a part moved so is not.
    base_at_one = _lock("1.0.0", _pinned("base", "1.0.0"))
    assert lock_compare(base_at_one, _lock("1.1.0", _pinned("base", "1.1.0")))["accepted"]
    assert not lock_compare(base_at_one, _lock("1.0.1", _pinned("base", "1.1.0")))["accepted"]
    part_at_one = _lock("1.0.0", _pinned("constraint", "1.0.0"))
    assert not lock_compare(part_at_one, _lock("1.1.0", _pinned("constraint", "1.1.0")))["accepted"]


# The commands ----------------------------------------------------------------------------------------------------


def test_the_commands_seal_assemble_check_and_compare(tmp_path, capsys):
    root = copied(tmp_path)
    assert definition_main(["check", str(root)]) == 0
    out = capsys.readouterr().out
    assert summary(Layout.at(root)) in out and out.count("✓") == len(Layout.at(root).all_locks()) + 1
    MUTATIONS["meaning-changed"](root, SdkTools())  # the module changed and was sealed; the packages are stale
    assert definition_main(["assemble", str(root), "--check"]) == 1
    assert "differs from the assembly" in capsys.readouterr().out
    assert definition_main(["check", str(root)]) == 1
    assert "constraints differ" in capsys.readouterr().out
    assert definition_main(["assemble", str(root / SHIFTS_LOCK.parent)]) == 1  # written, but its own case fails
    assert "rest-too-short.json: constraints differ" in capsys.readouterr().out
    newer = _variant(tmp_path, "0.1.1", _meaning)
    lock = str(root / SHIFTS_LOCK.parent)
    assert definition_main(["bump-check", str(SHIFTS / "constraints/min_rest/0.1.0"), str(newer), "--lock", lock]) == 1
    assert json.loads(capsys.readouterr().out)["required"] == "minor"
    assert definition_main(["seal", str(root)]) == 0


def test_check_on_a_published_package_checks_its_lock_without_its_parts(capsys):
    assert definition_main(["check", str(ROOT / "examples" / "routing_vehicles" / "routing.vehicles")]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✓ routing.vehicles 0.3.0") and "bases and parts" not in out


def test_published_identities():
    from ocp_sdk.bump_check import patch_shape

    lock = read_json(SPEC / SHIFTS_LOCK)

    vectors = json.loads(Path(__file__).with_name("versioning.json").read_text())
    for key, value, allowed in vectors["schema"]:
        assert (patch_shape({"inputSchema": {key: value}}) == patch_shape({"inputSchema": {}})) == allowed
    for key, before, after in vectors["literals"]:
        assert patch_shape({"inputSchema": {key: before}}) != patch_shape({"inputSchema": {key: after}})
    for role, fresh, allowed in vectors["locks"]:
        candidate = json.loads(json.dumps(lock))
        candidate["version"] = "0.4.0"
        pin = candidate[role][0] if isinstance(candidate[role], list) else candidate[role]
        pin["digest"]["sha256"] = "f" * 64
        if fresh:
            pin["version"] = "0.9.0"
        report = lock_compare(lock, candidate)
        assert report["accepted"] == allowed
        assert ("IDENTITY_CONFLICT" in str(report["findings"])) != allowed
