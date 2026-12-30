"""The one-line messages `ocp-definition check` and `assemble` give for an exception raised while handling a case:
the case file, the base, part or lock it belongs to, and the rule (`ocp_sdk.case_errors`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ocp_sdk.assembly import Resolved, fresh, load_evaluator
from ocp_sdk.commands import definition_main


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


def _sealed(home: Path, capsys) -> None:
    assert definition_main(["seal", str(home.parents[1])]) == 0
    capsys.readouterr()


def _one_line_each(text: str) -> list[str]:
    assert "Traceback" not in text
    return [line for line in text.splitlines() if line.startswith("  - ")]


def test_a_base_case_that_asserts_the_combined_objective_is_named(home, capsys):
    _edit(home / "base" / "0.1.0" / "cases" / "two-bins.json", lambda d: d["expected"].update(combinedObjective=None))
    _sealed(home, capsys)
    for command in (["assemble", str(home / "0.1.0")], ["check", str(home / "0.1.0")]):
        assert definition_main(command) == 1
        lines = _one_line_each(capsys.readouterr().out)
        assert any("base/0.1.0/cases/two-bins.json" in line and "combinedObjective" in line for line in lines), lines


def test_a_selected_objective_whose_metric_is_null_gives_a_null_combined_objective(home, capsys):
    """A metric with no value leaves the combined objective null, with nothing guessed (problem-definitions.mdx,
    "Combined objective"); the assembly then names each case whose expected numbers it no longer gives."""
    module = home / "base" / "0.1.0" / "base.py"
    module.write_text(
        module.read_text().replace(
            '"bins_used": lambda view, parameters: value(len(view.solution["bins"])),',
            '"bins_used": lambda view, parameters: value(len(view.solution["bins"])) if view.solution["bins"] '
            'else {"value": None, "reason": "no bins are used"},',
        )
    )
    _sealed(home, capsys)
    case = json.loads((home / "0.1.0" / "combinations" / "nothing-to-pack.json").read_text())
    assert any(o["id"] == "minimize_bins_used" for o in case["request"]["objectives"])
    answer = load_evaluator(Resolved(home / "0.1.0"))(fresh(case["request"]))
    assert answer["valid"] and answer["combinedObjective"] is None
    assert {"id": "bins_used", "value": None, "reason": "no bins are used"} in answer["metrics"]
    assert definition_main(["assemble", str(home / "0.1.0")]) == 1
    lines = _one_line_each(capsys.readouterr().out)
    assert any("0.1.0/combinations/nothing-to-pack.json: metrics differ" in line for line in lines), lines


def test_a_module_that_raises_is_named_by_its_file_and_line(home, capsys):
    module = home / "constraints" / "max_bins" / "0.1.0" / "measure.py"
    module.write_text(module.read_text().replace("    over = len(", "    1 / 0\n    over = len("))
    _sealed(home, capsys)
    assert definition_main(["assemble", str(home / "0.1.0")]) == 1
    lines = _one_line_each(capsys.readouterr().out)
    assert lines and all("constraints/max_bins/0.1.0/measure.py line 6" in line for line in lines)
    assert any(line.startswith("  - com.example/bin-packing/constraints/max_bins/0.1.0/cases/") for line in lines)
    assert all("ZeroDivisionError" in line and "The Evaluator's contract" in line for line in lines)


def test_a_lock_that_pins_a_missing_folder_is_named_by_seal_and_assemble(home, capsys):
    part = home / "objectives" / "maximize_packed_weight"
    part.rename(home.parent / "moved-away")
    said = (
        "com.example/bin-packing/0.1.0/lock.json pins objective maximize_packed_weight 0.1.0, but there is no "
        "com.example/bin-packing/objectives/maximize_packed_weight/0.1.0/objective.json"
    )
    assert definition_main(["seal", str(home.parents[1])]) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err and err.splitlines() == [
        f"✗ {said}: write that version there, or pin a version that exists, then seal again"
    ]
    assert definition_main(["assemble", str(home / "0.1.0")]) == 1
    assert _one_line_each(capsys.readouterr().out) == [
        f"  - {said}: write that version there, or pin a version that exists, then seal again"
    ]
