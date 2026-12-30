"""The developer commands: ocp-definition (check, sync, fetch, init) and ocp-call."""

from __future__ import annotations

import hashlib
import http.server
import json
import shutil
import sys
import threading
from pathlib import Path

import pytest
from conftest import EXAMPLE, FEASIBLE, ROOT

from ocp_sdk import PROTOCOL_VERSION, Server
from ocp_sdk.commands import call_main, definition_main
from ocp_sdk.http_binding import running

PACKAGE = EXAMPLE / "routing.vehicles" / "0.3.0"


def test_check_passes_a_good_package(capsys):
    assert definition_main(["check", str(PACKAGE)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✓ routing.vehicles 0.3.0") and "coverage:" in out


def test_check_finds_a_broken_case(tmp_path, capsys):
    copy = tmp_path / "routing.vehicles" / "0.3.0"
    shutil.copytree(PACKAGE, copy)
    case = sorted((copy / "cases").glob("*.json"))[0]
    case.write_text(case.read_text().replace("{", "{ ", 1))  # same JSON, other bytes: the digest no longer matches
    assert definition_main(["check", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "digest does not match" in out and "re-run your build script" in out
    assert "0 cases" not in out  # stopped before any case: no empty count


@pytest.mark.parametrize(
    ("path", "declared", "said"),
    [
        ("/vehicles/-/shift", "required", "declared required, but the input schema lets an input leave it out"),
        ("/vehicles/-/id", "optional", "declared optional, but the input schema lists it in its object's required"),
    ],
)
def test_check_compares_declared_presence_with_the_schema(tmp_path, capsys, path, declared, said):
    copy = tmp_path / "routing.vehicles" / "0.3.0"
    shutil.copytree(PACKAGE, copy)
    document = json.loads((copy / "definition.json").read_text())
    field = next(f for f in document["inputFields"] if f["path"] == path)
    field["presence"] = declared
    if declared == "optional":
        field["whenAbsent"] = "No ID."
    else:
        field.update(whenAbsent=None, requiredBy=[], requiredWhenSoft=[])
    (copy / "definition.json").write_text(json.dumps(document))
    assert definition_main(["check", str(copy)]) == 1
    assert f"inputFields {path}: {said}" in capsys.readouterr().out


def test_a_field_the_path_does_not_reach_through_properties_and_items_is_refused(tmp_path, capsys):
    # problem-definitions.mdx, "The definition check": a field inside a `oneOf` branch cannot be declared.
    copy = tmp_path / "routing.vehicles" / "0.3.0"
    shutil.copytree(PACKAGE, copy)
    document = json.loads((copy / "definition.json").read_text())
    document["inputFields"][0]["path"] = "/nowhere"
    (copy / "definition.json").write_text(json.dumps(document))
    assert definition_main(["check", str(copy)]) == 1
    said = "inputFields /nowhere: the path does not reach a field of the input schema through properties and items"
    assert said in capsys.readouterr().out


def test_check_holds_who_defines_each_number_to_the_lock(tmp_path, capsys):
    # problem-definitions.mdx, "Assembly": definition.json gives every metric, objective and constraint `definedBy`,
    # a base or part the lock pins; an objective or a constraint its own part.
    copy = tmp_path / "routing.vehicles" / "0.3.0"
    shutil.copytree(PACKAGE, copy)
    document = json.loads((copy / "definition.json").read_text())
    del document["metrics"][0]["definedBy"]
    document["objectives"][0]["definedBy"]["id"] = document["constraints"][0]["id"]
    (copy / "definition.json").write_text(json.dumps(document))
    assert definition_main(["check", str(copy)]) == 1
    out = capsys.readouterr().out
    assert f"metric {document['metrics'][0]['id']}: definedBy is missing, not a base or part the lock pins" in out
    assert f"objective {document['objectives'][0]['id']}: definedBy objective" in out


def test_check_holds_a_case_that_admits_no_plan_to_its_statements_form(tmp_path, capsys):
    # problem-definitions.mdx, "Cases that admit no plan": a conflict set or a reason, one of them, of hard members.
    copy = tmp_path / "routing.vehicles" / "0.3.0"
    shutil.copytree(PACKAGE, copy)
    document = json.loads((copy / "definition.json").read_text())
    entry, case, hard = next(
        (e, c, k.get("instanceId", k["id"]))
        for e in document["cases"]
        if (c := json.loads((copy / e["path"]).read_text()))["expected"]["valid"]
        for k in c["request"]["constraints"]
        if k["hardness"] == "hard"
    )
    case["expected"]["infeasible"] = {"conflictSet": {"instances": [hard, "nobody"], "minimal": True}, "reason": "x"}
    data = json.dumps(case).encode()
    (copy / entry["path"]).write_bytes(data)
    entry["digest"] = {"sha256": hashlib.sha256(data).hexdigest()}
    (copy / "definition.json").write_text(json.dumps(document))
    assert definition_main(["check", str(copy)]) == 1
    out = capsys.readouterr().out
    assert f"{entry['path']}: gives a conflict set or a reason why not, one of them" in out
    case["expected"]["infeasible"]["reason"] = None
    data = json.dumps(case).encode()
    (copy / entry["path"]).write_bytes(data)
    entry["digest"] = {"sha256": hashlib.sha256(data).hexdigest()}
    (copy / "definition.json").write_text(json.dumps(document))
    assert definition_main(["check", str(copy)]) == 1
    out = capsys.readouterr().out
    assert f"{entry['path']}: conflict set member nobody is not a hard instance of its selection" in out


def test_presence_is_read_through_properties_and_items_alone():
    from ocp_sdk.definition_check import schema_presence

    schema = {
        "type": "object",
        "properties": {
            "a": {"type": "object", "properties": {"b": {"type": "number"}}, "required": ["b"]},
            "m": {"oneOf": [{"type": "object", "properties": {"x": {}}, "required": ["x"]}]},
            "list": {"type": "array", "items": {"type": "object", "properties": {"c": {}}}},
        },
        "required": ["a"],
    }
    assert schema_presence(schema, "/a") == "required"
    assert schema_presence(schema, "/a/b") == "required"
    assert schema_presence(schema, "/list/-/c") == "optional"
    assert schema_presence(schema, "/m/x") is None
    assert schema_presence(schema, "/nowhere") is None
    assert schema_presence(schema, "/list/-") is None


def test_check_needs_a_package(tmp_path, capsys):
    assert definition_main(["check", str(tmp_path)]) == 1


def test_init_writes_a_starter_that_passes_the_check(tmp_path, capsys):
    target = tmp_path / "mine"
    assert definition_main(["init", str(target)]) == 0
    home = target / "com.example" / "bin-packing"
    # Built from a lock: a base, a part per constraint and per objective, and the package assembled beside the lock
    # (problem-definitions.mdx, "Bases, parts and locks").
    assert (home / "base" / "0.1.0" / "base.json").is_file() and (home / "0.1.0" / "lock.json").is_file()
    assert {p.name for p in (home / "constraints").iterdir()} == {"bin_capacity", "all_items_packed", "max_bins"}
    assert {p.name for p in (home / "objectives").iterdir()} == {"minimize_bins_used", "maximize_packed_weight"}
    assert (target / "server.py").is_file() and (target / "bin-packing" / "0.1.0" / "lock.json").is_file()
    assert definition_main(["check", str(home / "0.1.0")]) == 0
    assert definition_main(["check", str(target / "com.example")]) == 0
    out = capsys.readouterr().out
    # The next steps are the guide's: inside the folder, through uv, after adding the SDK.
    assert f"cd {target}" in out and "uv init --bare" in out and 'uv add "ocp-sdk[mcp]' in out
    assert "uv run ocp-definition check com.example/bin-packing/0.1.0" in out
    assert "uv run ocp-definition seal" in out and "uv run ocp-definition assemble" in out
    assert "uv run python server.py --http 8765" in out
    record = json.loads((target / "bin-packing" / "SOURCE.json").read_text())
    assert record["folder"] == "../com.example/bin-packing/0.1.0"
    assert definition_main(["init", str(target)]) == 1  # not empty


def test_seal_and_assemble_in_the_starter_leave_the_servers_copy_and_hidden_folders_alone(tmp_path, monkeypatch):
    # From the starter's folder, as the guide runs them: a project's `.venv` (here a copy of the starter, as an
    # installed SDK holds one) and the server's copy of the package are not documents to seal or assemble.
    target = tmp_path / "mine"
    assert definition_main(["init", str(target)]) == 0
    shutil.copytree(target / "com.example", target / ".venv" / "lib" / "com.example")
    from ocp_sdk.assembly import Layout

    layout = Layout.at(target)
    assert layout.all_locks() == [target / "com.example" / "bin-packing" / "0.1.0"]
    assert all(".venv" not in p.parts for p in layout.all_packages()) and len(layout.all_packages()) == 6
    monkeypatch.chdir(target)
    assert definition_main(["seal"]) == 0
    assert definition_main(["assemble", "--check"]) == 0


def test_init_with_an_id_renames_the_starter(tmp_path, capsys):
    target = tmp_path / "knap"
    assert definition_main(["init", str(target), "--id", "com.acme/knapsack"]) == 0
    out = capsys.readouterr().out
    home = target / "com.acme" / "knapsack"
    package = home / "0.1.0"
    assert json.loads((package / "definition.json").read_text())["id"] == "com.acme/knapsack"
    lock = json.loads((package / "lock.json").read_text())
    assert lock["id"] == lock["base"]["id"] == "com.acme/knapsack"
    assert json.loads((home / "base" / "0.1.0" / "base.json").read_text())["id"] == "com.acme/knapsack"
    for part in home.glob("constraints/*/0.1.0/constraint.json"):
        assert json.loads(part.read_text())["base"]["id"] == "com.acme/knapsack", part
    assert not (target / "com.example").exists() and not (target / "bin-packing").exists()
    assert (target / "knapsack" / "0.1.0" / "definition.json").is_file()
    for name in ("build.py", "make_cases.py", "server.py", "client.py"):
        text = (target / name).read_text()
        assert "bin-packing" not in text.replace("ffd-bin-packing", ""), name
    assert '"knapsack" / "0.1.0"' in (target / "server.py").read_text()
    assert "uv run python server.py --http 8765" in (target / "server.py").read_text()
    assert definition_main(["check", str(package)]) == 0
    assert definition_main(["assemble", str(package), "--check"]) == 0
    assert "uv run ocp-definition check com.acme/knapsack/0.1.0" in out and "uv run python build.py" in out
    assert "uv run ocp-definition sync . com.acme/knapsack@0.1.0 knapsack" in out
    record = json.loads((target / "knapsack" / "SOURCE.json").read_text())
    assert record["folder"] == "../com.acme/knapsack/0.1.0"


def test_check_accepts_a_definition_without_a_lock_only_when_it_was_published_whole(tmp_path, capsys):
    # problem-definitions.mdx, "Versions published whole": routing.vehicles 0.2.0 is listed; the same package with
    # one byte changed is not, so it must be built from a lock.
    published = ROOT / "tests" / "data" / "routing.vehicles" / "0.2.0"
    assert definition_main(["check", str(published)]) == 0
    copy = tmp_path / "routing.vehicles" / "0.2.0"
    shutil.copytree(published, copy)
    document = json.loads((copy / "definition.json").read_text())
    document["title"] += "."
    (copy / "definition.json").write_text(json.dumps(document))
    capsys.readouterr()
    assert definition_main(["check", str(copy)]) == 1
    assert "not a version published whole before the first release" in capsys.readouterr().out


def test_init_refuses_an_id_without_a_vendor_prefix(tmp_path, capsys):
    assert definition_main(["init", str(tmp_path / "x"), "--id", "knapsack"]) == 2
    assert "com.acme/knapsack" in capsys.readouterr().err and not (tmp_path / "x").exists()


def test_sync_copies_and_checks(tmp_path, capsys):
    source = tmp_path / "source"
    shutil.copytree(PACKAGE, source)
    assert definition_main(["sync", str(source), "routing.vehicles@0.3.0", str(tmp_path / "copy")]) == 0
    assert definition_main(["sync", str(source), "routing.vehicles@0.3.0", str(tmp_path / "copy"), "--check"]) == 0
    (tmp_path / "copy" / "0.3.0" / "evaluator.py").write_text("# changed\n")
    assert definition_main(["sync", str(source), "routing.vehicles@0.3.0", str(tmp_path / "copy"), "--check"]) == 1
    assert "ocp-definition sync" in capsys.readouterr().err


def test_fetch_reports_a_registry_it_cannot_reach(tmp_path, capsys):
    assert definition_main(["fetch", "http://127.0.0.1:9", "routing.vehicles@0.3.0", "--into", str(tmp_path)]) == 1
    assert definition_main(["fetch", "http://127.0.0.1:9", "routing.vehicles"]) == 2


@pytest.fixture(scope="module")
def url(server: Server):
    with running(server) as base:
        yield base


def test_call_capability(url, capsys):
    assert call_main(["--http", url, "capability"]) == 0
    assert json.loads(capsys.readouterr().out)["kind"] == "GetCapabilityResult"


def test_call_solve_from_input_and_verify(url, tmp_path, capsys):
    case = json.loads(json.dumps(FEASIBLE))
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    code = call_main(["--http", url, "solve", "--input", str(tmp_path / "input.json"), "--verify", str(PACKAGE)])
    captured = capsys.readouterr()
    assert json.loads(captured.out)["kind"] == "SolveResult"
    assert code == 0, captured.err


def test_call_warns_before_solving_when_verify_has_another_definition(url, tmp_path, capsys):
    # A different server on the expected port: the copy under --verify is not what it serves.
    other = tmp_path / "other"
    starter = ROOT / "src" / "ocp_sdk" / "starter" / "bin-packing"
    shutil.copytree(starter / "com.example" / "bin-packing" / "0.1.0", other)
    case = FEASIBLE
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    code = call_main(["--http", url, "solve", "--input", str(tmp_path / "input.json"), "--verify", str(other)])
    captured = capsys.readouterr()
    assert code == 1
    err = captured.err
    assert "the server serves routing.vehicles@0.3.0" in err and "Is this the server you meant?" in err
    assert "--verify has no copy of it" in err and "found com.example/bin-packing@0.1.0 in" in err
    assert "Not solved" in err
    assert captured.out == ""  # nothing solved, nothing printed


def test_call_verify_finds_the_folder_sync_wrote_below_the_one_named(url, tmp_path, capsys):
    # `ocp-definition sync SOURCE ID@VERSION server-package/routing.vehicles` writes
    # server-package/routing.vehicles/0.3.0/; --verify takes server-package, the folder above it, too.
    assert definition_main(["sync", str(PACKAGE), "routing.vehicles@0.3.0", str(tmp_path / "pkg" / "rv")]) == 0
    for named in (tmp_path / "pkg" / "rv", tmp_path / "pkg"):
        code = call_main(["--http", url, "solve", "--input", _feasible_input(tmp_path), "--verify", str(named)])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        assert "confirmed: the plan keeps the definition's rules" in captured.err


def test_call_verify_says_where_it_looked(url, tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    code = call_main(
        ["--http", url, "solve", "--input", _feasible_input(tmp_path), "--verify", str(tmp_path / "empty")]
    )
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    err = captured.err
    assert "the server serves routing.vehicles@0.3.0" in err
    assert f"no definition.json of routing.vehicles@0.3.0 in {tmp_path / 'empty'}" in err
    assert str(Path("routing.vehicles") / "0.3.0") in err and "levels below" in err  # the places looked
    assert "found no definition" in err and "--verify holds" not in err


def test_call_with_input_says_which_definition_it_builds_for(url, tmp_path, capsys):
    case = next(c for c in _cases() if c["name"] == "valid-input")
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    assert call_main(["--http", url, "validate", "--input", str(tmp_path / "input.json")]) == 0
    assert "the server serves routing.vehicles@0.3.0" in capsys.readouterr().err


@pytest.mark.parametrize("named", ["com.example/knapsack", "routing.vehicles@0.2.0"])
def test_call_stops_when_the_server_serves_another_definition(url, tmp_path, capsys, named):
    case = FEASIBLE
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    code = call_main(["--http", url, "solve", "--input", str(tmp_path / "input.json"), "--definition", named])
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert f"the server serves routing.vehicles@0.3.0, not {named}" in captured.err
    assert "Nothing sent" in captured.err and "\n" not in captured.err.strip()


@pytest.mark.parametrize("named", ["routing.vehicles", "routing.vehicles@0.3", "routing.vehicles@0.3.1"])
def test_call_goes_ahead_when_the_server_serves_the_definition_named(url, tmp_path, capsys, named):
    case = FEASIBLE
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    code = call_main(["--http", url, "solve", "--input", str(tmp_path / "input.json"), "--definition", named])
    assert code == 0 and json.loads(capsys.readouterr().out)["kind"] == "SolveResult"
    assert call_main(["--http", url, "capability", "--definition", named]) == 0
    assert json.loads(capsys.readouterr().out)["problemDefinition"]["id"] == "routing.vehicles"


def test_call_evaluate_from_input_and_a_solution(url, tmp_path, capsys):
    case = FEASIBLE
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    assert call_main(["--http", url, "solve", "--input", str(tmp_path / "input.json")]) == 0
    (tmp_path / "solve.json").write_text(capsys.readouterr().out)  # a SolveResult: its solution is taken
    args = ["--http", url, "evaluate", "--input", str(tmp_path / "input.json")]
    assert call_main([*args, "--solution", str(tmp_path / "solve.json")]) == 0
    evaluated = json.loads(capsys.readouterr().out)
    solved = json.loads((tmp_path / "solve.json").read_text())
    assert evaluated["kind"] == "EvaluateResult" and evaluated["combinedObjective"] == solved["combinedObjective"]
    (tmp_path / "plan.json").write_text(json.dumps(solved["solution"]))  # a bare solution
    assert call_main([*args, "--solution", str(tmp_path / "plan.json")]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    with pytest.raises(SystemExit):
        call_main(args)  # evaluate --input needs --solution


def _feasible_input(tmp_path):
    case = FEASIBLE
    (tmp_path / "input.json").write_text(json.dumps(case["request"]["input"]))
    return str(tmp_path / "input.json")


def test_call_solves_with_the_suggested_selection_by_default(url, tmp_path, capsys):
    assert call_main(["--http", url, "solve", "--input", _feasible_input(tmp_path)]) == 0
    captured = capsys.readouterr()
    applied = json.loads(captured.out)["appliedSelection"]
    assert [c["id"] for c in applied["constraints"]] == [
        "weight_capacity",
        "time_windows",
        "shifts",
        "all_visits_assigned",
    ]
    assert "→ selection" not in captured.err


def test_call_changes_the_suggested_selection_from_flags(url, tmp_path, capsys):
    args = ["--http", url, "solve", "--input", _feasible_input(tmp_path), "--without", "time_windows"]
    args += ["--constraint", "shifts=soft:5", "--constraint", "volume_capacity=hard"]
    args += ["--objective", "minimize_vehicles_used=2", "--param", "minimize_total_distance", "scale=1000"]
    assert call_main(args) == 0
    captured = capsys.readouterr()
    applied = json.loads(captured.out)["appliedSelection"]
    constraints = {c["id"]: c for c in applied["constraints"]}
    assert set(constraints) == {"weight_capacity", "shifts", "all_visits_assigned", "volume_capacity"}
    assert constraints["shifts"]["hardness"] == "soft" and constraints["shifts"]["weight"] == 5
    assert constraints["volume_capacity"]["hardness"] == "hard"
    objectives = {o["id"]: o for o in applied["objectives"]}
    assert objectives["minimize_vehicles_used"]["weight"] == 2
    assert objectives["minimize_total_distance"]["parameters"]["scale"] == 1000
    assert "→ selection: without time_windows; objective minimize_vehicles_used weight 2" in captured.err
    assert "constraint shifts soft weight 5" in captured.err and "minimize_total_distance scale=1000" in captured.err


def test_call_sends_ranks_and_resolutions(url, tmp_path, capsys):
    flags = [
        *("--objective", "minimize_vehicles_used=1:1:1", "--objective", "minimize_total_distance=1:2:1000"),
        *("--constraint", "all_visits_assigned=soft:1:3"),
    ]
    assert call_main(["--http", url, "solve", "--input", _feasible_input(tmp_path), *flags]) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    objectives = {o["id"]: o for o in result["appliedSelection"]["objectives"]}
    assert (objectives["minimize_total_distance"]["rank"], objectives["minimize_total_distance"]["resolution"]) == (
        2,
        1000,
    )
    shown = {c["id"]: c for c in result["appliedSelection"]["constraints"]}
    assert shown["all_visits_assigned"]["rank"] == 3
    assert isinstance(result["combinedObjective"], list)  # a ranked selection is combined lexicographic
    assert "objective minimize_total_distance weight 1 rank 2 resolution 1000" in captured.err
    assert "constraint all_visits_assigned soft weight 1 rank 3" in captured.err


def test_call_sends_a_resolution_of_zero(url, tmp_path, capsys):
    # A resolution of 0 compares exact values (Core schema, `resolution`: minimum 0).
    flags = ["--objective", "minimize_vehicles_used=1:1:0", "--objective", "minimize_total_distance=1:2:0"]
    assert call_main(["--http", url, "solve", "--input", _feasible_input(tmp_path), *flags]) == 0
    result = json.loads(capsys.readouterr().out)
    objectives = {o["id"]: o for o in result["appliedSelection"]["objectives"]}
    assert objectives["minimize_total_distance"]["resolution"] == 0
    assert isinstance(result["combinedObjective"], list)


def test_call_takes_a_selection_file_or_a_result(url, tmp_path, capsys):
    selection = {"objectives": [{"id": "minimize_total_duration", "weight": 1}], "constraints": []}
    (tmp_path / "selection.json").write_text(json.dumps(selection))
    base = ["--http", url, "solve", "--input", _feasible_input(tmp_path)]
    assert call_main([*base, "--selection", str(tmp_path / "selection.json")]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["appliedSelection"]["objectives"][0]["id"] == "minimize_total_duration"
    (tmp_path / "result.json").write_text(out)  # a result: its appliedSelection is reused
    assert call_main([*base, "--selection", str(tmp_path / "result.json"), "--constraint", "shifts=hard"]) == 0
    applied = json.loads(capsys.readouterr().out)["appliedSelection"]
    assert applied["objectives"][0]["id"] == "minimize_total_duration"
    assert [c["id"] for c in applied["constraints"]] == ["shifts"]


def test_call_changes_a_request_files_selection(url, tmp_path, capsys):
    case = FEASIBLE
    request = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "ValidateRequest",
        "solveId": "what-if-1",
        "problemDefinition": {"id": "routing.vehicles", "version": "0.3.0"},
        "input": case["request"]["input"],
        "objectives": [{"id": "minimize_total_distance", "weight": 1}],
        "constraints": [{"id": "shifts", "hardness": "hard"}],
        "solveParameters": {},
        "budget": {"timeLimitMs": 1000},
    }
    (tmp_path / "request.json").write_text(json.dumps(request))
    args = ["--http", url, "validate", str(tmp_path / "request.json"), "--constraint", "shifts=soft:3"]
    assert call_main(args) == 0
    assert "constraint shifts soft weight 3" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("flags", "said"),
    [
        (["--without", "nope"], "the selection has no objective or constraint nope; it has minimize_total_distance"),
        (["--constraint", "shifts=soft"], "a soft instance has a weight; give shifts=soft:WEIGHT"),
        (["--constraint", "shifts=maybe"], "give ID=hard, ID=soft:WEIGHT or ID=soft:WEIGHT:RANK"),
        (["--constraint", "shifts=soft:1:0"], "RANK is an integer from 1"),
        (["--constraint", "shifts=hard:1"], "give ID=hard, ID=soft:WEIGHT or ID=soft:WEIGHT:RANK"),
        (["--objective", "minimize_total_distance"], "give ID=WEIGHT"),
        (["--objective", "minimize_total_distance=1:1"], "give ID=WEIGHT, or ID=WEIGHT:RANK:RESOLUTION"),
        (["--objective", "minimize_total_distance=1:1:-1"], "RESOLUTION a number from 0"),
        (["--param", "nope", "limit=3"], "--param nope: the selection has no objective or constraint nope"),
        (["--param", "shifts", "limit"], "give the parameter as NAME=VALUE"),
    ],
)
def test_call_says_which_selection_flag_names_nothing(url, tmp_path, capsys, flags, said):
    assert call_main(["--http", url, "solve", "--input", _feasible_input(tmp_path), *flags]) == 1
    captured = capsys.readouterr()
    assert said in captured.err and captured.out == ""


def test_call_selection_flags_need_a_request_that_carries_one(url, capsys):
    with pytest.raises(SystemExit):
        call_main(["--http", url, "capability", "--without", "shifts"])
    assert "change a validate, solve or evaluate request" in capsys.readouterr().err


def test_call_help_says_where_the_verdict_goes(capsys):
    with pytest.raises(SystemExit):
        call_main(["--help"])
    assert "stderr" in capsys.readouterr().out


def test_call_failure_exits_1(url, tmp_path, capsys):
    request = {"protocolVersion": PROTOCOL_VERSION, "kind": "EvaluateRequest"}
    (tmp_path / "bad.json").write_text(json.dumps(request))
    assert call_main(["--http", url, "evaluate", str(tmp_path / "bad.json")]) == 1


def test_call_over_mcp(capfd):
    command = f"{sys.executable} {EXAMPLE / 'server.py'} --mcp"
    assert call_main(["--mcp", command, "capability"]) == 0
    assert json.loads(capfd.readouterr().out)["kind"] == "GetCapabilityResult"


def test_an_mcp_command_keeps_windows_paths(monkeypatch):
    from ocp_sdk.commands import _split_command

    monkeypatch.setattr(sys, "platform", "win32")
    line = r'"C:\Program Files\Python\python.exe" D:\work\server.py --mcp'
    assert _split_command(line) == [r"C:\Program Files\Python\python.exe", r"D:\work\server.py", "--mcp"]


def test_call_over_mcp_streamable_http(server, capsys):
    from ocp_sdk.mcp_binding import running_mcp_http

    with running_mcp_http(server) as endpoint:
        assert call_main(["--mcp-url", endpoint, "--definition", "routing.vehicles", "capability"]) == 0
    assert json.loads(capsys.readouterr().out)["kind"] == "GetCapabilityResult"


def test_installed_scripts_and_the_old_module():
    import subprocess

    for argv in (["ocp-definition", "--help"], ["ocp-call", "--help"], [sys.executable, "-m", "ocp_sdk.sync", "-h"]):
        run = subprocess.run(argv, capture_output=True, text=True, cwd=ROOT)
        assert run.returncode == 0, run.stderr


def _cases():
    from conftest import CASES

    return CASES


@pytest.fixture(scope="module")
def proxy_page():
    """A server of something else: it answers everything with a proxy's own 413 page."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            page = b"<html><h1>413 Request Entity Too Large</h1></html>"
            self.send_response(413)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def test_call_says_what_answered_instead_of_an_ocp_server(proxy_page, capsys):
    assert call_main(["--http", proxy_page, "capability"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("✗ NotJson: HTTP 413 with content type text/html") and said.count("\n") == 1
    assert "something other than the OCP server probably answered" in said


def test_call_says_in_one_line_that_no_mcp_server_is_there(proxy_page, capsys):
    for where in (["--mcp-url", f"{proxy_page}/mcp"], ["--mcp-url", "http://127.0.0.1:9/mcp"], ["--mcp", "no-such-x"]):
        assert call_main([*where, "capability"]) == 1
        said = capsys.readouterr().err
        assert said.startswith(f"✗ no MCP server at {where[1]}: ") and said.count("\n") == 1, said


def test_sync_says_in_one_line_that_the_package_is_not_there(tmp_path, capsys):
    source = str(tmp_path / "missing")
    for flags in ([], ["--check"]):
        assert definition_main(["sync", source, "routing.vehicles@0.3.0", str(tmp_path / "copy"), *flags]) == 1
        said = capsys.readouterr().err
        assert said.startswith("✗ ") and source in said and said.count("\n") == 1
