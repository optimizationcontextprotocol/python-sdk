"""The authoring commands for new versions and expected responses: `ocp-definition new-version` and
`draft-expected`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ocp_sdk.commands import definition_main
from ocp_sdk.new_version import NewVersionError, bumped, range_bump

PARTS = {
    "objectives": ("minimize_bins_used", "maximize_packed_weight"),
    "constraints": ("bin_capacity", "all_items_packed", "max_bins"),
}


@pytest.fixture
def home(tmp_path, capsys) -> Path:
    """The starter's definition, com.example/bin-packing: base, parts and lock 0.1.0."""
    assert definition_main(["init", str(tmp_path / "mine")]) == 0
    capsys.readouterr()
    return tmp_path / "mine" / "com.example" / "bin-packing"


def _edit(path: Path, change) -> None:
    doc = json.loads(path.read_text())
    change(doc)
    path.write_text(json.dumps(doc, indent=2) + "\n")


def _bytes(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*.json"))}


# --- new-version ------------------------------------------------------------------------------------------------


def test_versions_are_bumped_as_named():
    assert [bumped("0.1.2", how) for how in ("patch", "minor", "major")] == ["0.1.3", "0.2.0", "1.0.0"]
    assert bumped("0.1.2", "0.4.0") == "0.4.0"
    for bad in ("0.1.2", "0.1.0", "next", "1.0"):
        with pytest.raises(NewVersionError):
            bumped("0.1.2", bad)
    # A part whose only change is its base range, its module, declarations and answers the same, is a patch, before
    # 1.0 and from 1.0 (problem-definitions.mdx, "Changing a definition").
    assert (range_bump("0.3.1"), range_bump("1.2.0")) == ("patch", "patch")


def test_a_new_lock_version_carries_its_combination_cases_and_is_assembled(home, capsys):
    assert definition_main(["new-version", str(home / "0.1.0"), "minor"]) == 0
    out = capsys.readouterr().out
    new = home / "0.2.0"
    assert "made lock com.example/bin-packing 0.2.0 from 0.1.0" in out and "5 combination cases carried" in out
    assert json.loads((new / "lock.json").read_text())["version"] == "0.2.0"
    assert _bytes(new / "combinations") == _bytes(home / "0.1.0" / "combinations")
    assert json.loads((new / "definition.json").read_text())["version"] == "0.2.0"
    assert definition_main(["check", str(new)]) == 0
    # The lock's bump: the same pins and combination cases, so a patch would do; a minor version is more than enough.
    assert definition_main(["bump-check", str(home / "0.1.0"), str(new)]) == 0


def test_a_new_base_version_moves_every_part_the_lock_pins(home, capsys):
    assert definition_main(["new-version", str(home / "0.1.0"), "minor"]) == 0
    lock = home / "0.2.0"
    before = (lock / "lock.json").read_bytes()
    # Without --parts, nothing is written: the lock would pin parts whose range does not take the new base.
    assert definition_main(["new-version", str(home / "base" / "0.1.0"), "minor", "--lock", str(lock)]) == 1
    assert "add --parts" in capsys.readouterr().err
    assert not (home / "base" / "0.2.0").exists() and (lock / "lock.json").read_bytes() == before

    assert definition_main(["new-version", str(home / "base" / "0.1.0"), "minor", "--lock", str(lock), "--parts"]) == 0
    out = capsys.readouterr().out
    assert "made base com.example/bin-packing 0.2.0 from 0.1.0" in out and "✓ com.example/bin-packing/0.2.0" in out
    pinned = json.loads((lock / "lock.json").read_text())
    assert pinned["base"]["version"] == "0.2.0"
    for folder, ids in PARTS.items():
        for pid in ids:
            # Only the base range changes, so each part is released as a patch.
            new = home / folder / pid / "0.1.1"
            doc = json.loads(next(new.glob("*.json")).read_text())
            assert (doc["version"], doc["base"]["version"]) == ("0.1.1", "^0.2.0"), pid
            # Every case carried byte for byte, so the bump check sees each old case kept.
            assert _bytes(new / "cases") == _bytes(home / folder / pid / "0.1.0" / "cases"), pid
            assert next(p["version"] for p in pinned[folder] if p["id"] == pid) == "0.1.1"
    assert _bytes(home / "base" / "0.2.0" / "cases") == _bytes(home / "base" / "0.1.0" / "cases")
    assert definition_main(["check", str(lock)]) == 0

    # A part whose meaning changes too needs more than the patch: its author removes the patch and writes the version
    # the change needs from the old one, explicitly; the lock's pin moves to it and the range follows the base.
    part = home / "constraints" / "max_bins"
    shutil.rmtree(part / "0.1.1")
    assert definition_main(["new-version", str(part / "0.1.0"), "0.2.0", "--lock", str(lock)]) == 0
    assert "lock.json pins constraint max_bins 0.2.0 (was 0.1.1)" in capsys.readouterr().out
    doc = json.loads((part / "0.2.0" / "constraint.json").read_text())
    assert (doc["version"], doc["base"]["version"]) == ("0.2.0", "^0.2.0")
    assert definition_main(["check", str(lock)]) == 0


def test_a_new_part_version_is_pinned_in_the_lock(home, capsys):
    assert definition_main(["new-version", str(home / "0.1.0"), "minor"]) == 0
    lock = home / "0.2.0"
    part = home / "constraints" / "max_bins" / "0.1.0"
    # A range that does not take the base the lock pins is refused.
    assert definition_main(["new-version", str(part), "minor", "--lock", str(lock), "--base-range", "^0.2.0"]) == 1
    assert "does not take base 0.1.0" in capsys.readouterr().err
    assert definition_main(["new-version", str(part), "minor", "--lock", str(lock)]) == 0
    assert "lock.json pins constraint max_bins 0.2.0 (was 0.1.0)" in capsys.readouterr().out
    assert json.loads((home / "constraints" / "max_bins" / "0.2.0" / "constraint.json").read_text())["base"] == {
        "id": "com.example/bin-packing",
        "version": "^0.1.0",
    }
    assert definition_main(["check", str(lock)]) == 0
    # The folder exists now; and a lock that is not the definition's newest is not changed in place.
    assert definition_main(["new-version", str(part), "minor"]) == 1
    assert "already exists" in capsys.readouterr().err
    other = home / "constraints" / "bin_capacity" / "0.1.0"
    assert definition_main(["new-version", str(other), "patch", "--lock", str(home / "0.1.0")]) == 1
    assert "not the newest version" in capsys.readouterr().err
    assert not (home / "constraints" / "bin_capacity" / "0.1.1").exists()


def test_new_version_says_what_a_folder_is_not(home, capsys):
    assert definition_main(["new-version", str(home), "minor"]) == 1
    assert "holds no base.json" in capsys.readouterr().err
    assert definition_main(["new-version", str(home / "0.1.0"), "minor", "--parts"]) == 1
    assert "takes no --lock, --parts" in capsys.readouterr().err


# --- draft-expected ---------------------------------------------------------------------------------------------


def _add_metric(part: Path) -> None:
    """A metric added to bin_capacity: the number of bins over capacity."""
    _edit(
        part / "constraint.json",
        lambda d: d.update(
            metrics=[
                {
                    "id": "bins_over_capacity",
                    "unit": "1",
                    "description": "The number of bins loaded above the bin capacity.",
                    "tolerance": {"relative": 0, "absolute": 0},
                }
            ]
        ),
    )
    module = part / "measure.py"
    module.write_text(
        module.read_text().replace(
            "METRICS = {}",
            'METRICS = {\n    "bins_over_capacity": lambda view, parameters: {\n        "value": sum(1 for load in '
            'view.loads if load - view.input["binCapacity"] > SATISFIED_WITHIN),\n        "reason": None,\n    },\n}',
        )
    )


def test_draft_expected_shows_a_new_metric_and_writes_it_only_with_write(home, capsys):
    assert definition_main(["new-version", str(home / "0.1.0"), "minor"]) == 0
    lock = home / "0.2.0"
    part = home / "constraints" / "bin_capacity"
    assert definition_main(["new-version", str(part / "0.1.0"), "minor", "--lock", str(lock)]) == 0
    _add_metric(part / "0.2.0")
    assert definition_main(["seal", str(home.parents[1])]) == 0
    capsys.readouterr()
    assert definition_main(["assemble", str(lock)]) == 1  # every case that measures a plan has one more number
    capsys.readouterr()

    files = _bytes(part / "0.2.0") | _bytes(lock / "combinations")
    assert definition_main(["draft-expected", str(lock)]) == 1
    out = capsys.readouterr().out
    assert "constraints/bin_capacity/0.2.0/cases/bin-over-capacity.json (constraint bin_capacity 0.2.0):" in out
    assert "  + metric bins_over_capacity = 1" in out
    assert "0.2.0/combinations/soft-penalties.json (a combination case of the lock):" in out
    assert "6 of 21 cases differ" in out and "--write" in out
    assert _bytes(part / "0.2.0") | _bytes(lock / "combinations") == files  # nothing written

    # One case at a time, by a glob on its path; a name that matches nothing is said.
    assert definition_main(["draft-expected", str(lock), "--case", "nothing-here.json"]) == 1
    assert "no case matches --case nothing-here.json" in capsys.readouterr().err
    # Written alone, the other cases still fail the assembly, which says so.
    assert definition_main(["draft-expected", str(lock), "--case", "combinations/ranked.json", "--write"]) == 1
    out = capsys.readouterr().out
    assert "wrote 1 case file(s)" in out and "the assembly still fails" in out
    assert definition_main(["draft-expected", str(lock), "--write"]) == 0
    assert "wrote 5 case file(s)" in capsys.readouterr().out
    ranked = json.loads((lock / "combinations" / "ranked.json").read_text())
    # The metric where the assembled Evaluator reports it: the base's, then the parts' in the lock's order.
    assert [m["id"] for m in ranked["expected"]["metrics"]][-2:] == ["bins_over_capacity", "unpacked_penalty"]
    assert definition_main(["draft-expected", str(lock)]) == 0
    assert "every expected response is what the assembled Evaluator answers" in capsys.readouterr().out
    assert definition_main(["check", str(lock)]) == 0


def test_draft_expected_keeps_what_did_not_change_and_drops_a_base_cases_combined_objective(home, capsys):
    case = home / "base" / "0.1.0" / "cases" / "two-bins.json"

    def wrong(doc):
        doc["expected"]["combinedObjective"] = None
        doc["expected"]["metrics"][0]["value"] = 3  # bins_used is 2
        doc["expected"]["issues"] = []

    _edit(case, wrong)
    assert definition_main(["seal", str(home.parents[1])]) == 0
    capsys.readouterr()
    assert definition_main(["draft-expected", str(home / "0.1.0")]) == 1
    out = capsys.readouterr().out
    assert "metric bins_used: 3 → 2" in out
    assert "- combinedObjective: a base's or a part's case does not assert it" in out
    assert "metric packed_weight" not in out  # unchanged numbers are not shown
    assert definition_main(["draft-expected", str(home / "0.1.0"), "--write"]) == 0
    capsys.readouterr()
    written = json.loads(case.read_text())["expected"]
    assert list(written) == ["valid", "metrics", "constraints", "issues"]
    assert written["metrics"][0] == {"id": "bins_used", "value": 2, "reason": None}
    assert definition_main(["check", str(home / "0.1.0")]) == 0


def test_draft_expected_keeps_a_number_within_its_agreement_tolerance(home, capsys):
    """The check accepts a last digit off, so there is nothing to draft; a count is exact."""
    case = home / "base" / "0.1.0" / "cases" / "two-bins.json"
    for metric, by, status in (("packed_weight", 1e-9, 0), ("bins_used", 1e-9, 1)):
        before = case.read_bytes()

        def moved(doc, metric=metric, by=by):
            next(m for m in doc["expected"]["metrics"] if m["id"] == metric)["value"] += by

        _edit(case, moved)
        assert definition_main(["seal", str(home.parents[1])]) == 0
        assert definition_main(["draft-expected", str(home / "0.1.0")]) == status, metric
        case.write_bytes(before)
    capsys.readouterr()


def test_draft_expected_does_not_write_a_case_another_lock_pins(home, capsys):
    assert definition_main(["new-version", str(home / "0.1.0"), "minor"]) == 0
    case = home / "base" / "0.1.0" / "cases" / "two-bins.json"
    _edit(case, lambda d: d["expected"]["metrics"][0].update(value=3))
    assert definition_main(["seal", str(home.parents[1])]) == 0
    capsys.readouterr()
    before = case.read_bytes()
    assert definition_main(["draft-expected", str(home / "0.2.0"), "--write"]) == 1
    out = capsys.readouterr().out
    assert "not written: base com.example/bin-packing 0.1.0 is pinned by com.example/bin-packing/0.1.0 too" in out
    assert "ocp-definition new-version com.example/bin-packing/base/0.1.0 minor --lock" in out
    assert case.read_bytes() == before
