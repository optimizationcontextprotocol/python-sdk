"""Versions and vendor data: patch versions matched loosely, several versions served, vendor data never reaching
the solver (basic/versioning.mdx, "How a server matches a version"; problem-definitions.mdx, "Vendor data")."""

from __future__ import annotations

import copy
import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from conftest import PACKAGE, ROOT, example

from ocp_sdk import (
    PROTOCOL_VERSION,
    Client,
    DefinitionNotFound,
    DefinitionPackage,
    InProcessTransport,
    Server,
    Servers,
    definition_for,
)
from ocp_sdk.http_binding import HttpTransport, running
from ocp_sdk.offer import BindingLimits
from ocp_sdk.spec import assembler
from ocp_sdk.testing import close, issues_differ, request_message

SLOTTED = DefinitionPackage(ROOT / "tests" / "data" / "routing.vehicles" / "0.2.0")
FEASIBLE = next(c for c in SLOTTED.cases() if c["name"] == "feasible-plan")
SLOTTED_OFFER = dataclasses.replace(example.OFFER, lexicographic=False)
"""The example's offer without ranks: routing.vehicles 0.2.0 is written whole, with the weighted sum only."""


def evaluate_request(package: DefinitionPackage, version: str | None = None) -> dict[str, Any]:
    request = request_message(package, "EvaluateRequest", FEASIBLE["request"], "versions")
    if version is not None:
        request["problemDefinition"] = {"id": package.id, "version": version}
    return request


def patched(tmp_path: Path, version: str) -> DefinitionPackage:
    """routing.vehicles 0.3.0 republished as another version, built from its lock as every new version is
    (problem-definitions.mdx, "Versions published whole"), with a reworded title."""
    from ocp_sdk.canonical import sha256 as canonical_sha256

    folder = tmp_path / version
    shutil.copytree(PACKAGE.folder, folder)
    lock = json.loads((folder / "lock.json").read_text())
    lock["version"] = version
    lock["title"] += " (reworded)"
    (folder / "lock.json").write_text(json.dumps(lock, indent=2))
    definition = json.loads((folder / "definition.json").read_text())
    definition["version"], definition["title"] = version, lock["title"]
    definition["lock"]["digest"]["sha256"] = canonical_sha256(lock)
    (folder / "definition.json").write_text(json.dumps(definition, indent=2))
    return DefinitionPackage(folder)


def test_a_result_names_the_applied_version_and_its_digest():
    server = Server(SLOTTED, SLOTTED_OFFER, example.solve)
    answer = server.handle("evaluate", evaluate_request(SLOTTED))
    assert answer["problemDefinition"] == {
        "id": "routing.vehicles",
        "version": "0.2.0",
        "digest": {"sha256": SLOTTED.digest},
    }


def test_a_request_for_an_earlier_patch_is_answered_with_the_served_one(tmp_path):
    later = patched(tmp_path, "0.3.1")
    server = Server(later, example.OFFER, example.solve)
    answer = Client(InProcessTransport(server)).evaluate(evaluate_request(PACKAGE, "0.3.0"))
    assert answer["kind"] == "EvaluateResult" and answer["valid"]
    assert answer["problemDefinition"]["version"] == "0.3.1"
    assert answer["problemDefinition"]["digest"]["sha256"] == later.digest


def test_a_definition_written_whole_is_served_only_when_it_was_published_whole(tmp_path):
    # problem-definitions.mdx, "Versions published whole": 0.2.0 is listed; a new version written whole is not.
    Server(SLOTTED, SLOTTED_OFFER, example.solve)
    folder = tmp_path / "0.2.1"
    shutil.copytree(SLOTTED.folder, folder)
    definition = json.loads((folder / "definition.json").read_text())
    definition["version"] = "0.2.1"
    (folder / "definition.json").write_text(json.dumps(definition, indent=2))
    with pytest.raises(ValueError, match="not a version published whole before the first release"):
        Server(folder, SLOTTED_OFFER, example.solve)


def test_another_minor_version_is_a_version_mismatch():
    server = Server(SLOTTED, SLOTTED_OFFER, example.solve)
    answer = server.handle("evaluate", evaluate_request(SLOTTED, "0.3.0"))
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "VERSION_MISMATCH"
    answer = server.handle("evaluate", evaluate_request(SLOTTED, "0.1.1"))
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "VERSION_MISMATCH"


def test_a_protocol_mismatch_lists_the_supported_versions():
    server = Server(SLOTTED, SLOTTED_OFFER, example.solve)
    request = evaluate_request(SLOTTED) | {"protocolVersion": "2020-01-01"}
    answer = server.handle("evaluate", request)
    assert answer["error"]["code"] == "VERSION_MISMATCH"
    assert answer["error"]["supportedProtocolVersions"] == [PROTOCOL_VERSION]


def test_servers_list_every_version_and_describe_the_one_asked_for():
    both = Servers([Server(SLOTTED, SLOTTED_OFFER, example.solve), Server(PACKAGE, example.OFFER, example.solve)])
    client = Client(InProcessTransport(both))
    first = client.get_capability()
    assert [v["version"] for v in first["problemDefinitions"]] == ["0.2.0", "0.3.0"]
    assert first["problemDefinition"]["version"] == "0.2.0" and first["problemDefinition"]["lock"] is None
    other = client.get_capability({"id": "routing.vehicles", "version": "0.3.0"})
    assert other["problemDefinition"]["version"] == "0.3.0" and other["problemDefinition"]["lock"] == PACKAGE.lock
    assert other["problemDefinitions"] == first["problemDefinitions"]
    answer = client.evaluate(evaluate_request(PACKAGE, "0.3.0"))
    assert answer["problemDefinition"]["digest"]["sha256"] == PACKAGE.digest
    missing = both.handle(
        "get_capability",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "GetCapabilityRequest",
            "problemDefinition": {"id": "routing.vehicles", "version": "0.9.0"},
        },
    )
    assert missing["error"]["code"] == "VERSION_MISMATCH"


def test_a_client_asks_for_a_served_version_and_finds_its_own_copy():
    both = Servers([Server(SLOTTED, SLOTTED_OFFER, example.solve), Server(PACKAGE, example.OFFER, example.solve)])
    client = Client(InProcessTransport(both))
    first = client.get_capability()
    older = ("routing.vehicles", "0.3.0")
    # The described version needs no name; another listed one does, and finds its copy by the listed digest.
    assert definition_for(first, SLOTTED.folder).digest == SLOTTED.digest
    assert definition_for(first, PACKAGE.folder, definition=older).digest == PACKAGE.digest
    with pytest.raises(DefinitionNotFound, match="does not serve"):
        definition_for(first, PACKAGE.folder, definition=("routing.vehicles", "0.4.0"))
    # The suggested selection is the described version's: another version needs its own.
    with pytest.raises(ValueError, match="give a selection"):
        Client.solve_request(first, FEASIBLE["request"]["input"], definition=older)
    capability = client.get_capability({"id": "routing.vehicles", "version": "0.3.0"})
    request = Client.solve_request(capability, PACKAGE.cases()[0]["request"]["input"], definition=older)
    assert request["problemDefinition"] == {"id": "routing.vehicles", "version": "0.3.0"}
    selection = {k: capability["suggestedSelection"][k] for k in ("objectives", "constraints")}
    named = Client.solve_request(
        first, request["input"], selection, definition={"id": "routing.vehicles", "version": "0.3.0"}
    )
    assert named["problemDefinition"] == request["problemDefinition"]
    with pytest.raises(DefinitionNotFound):
        Client.solve_request(first, request["input"], selection, definition=("routing.vehicles", "9.0.0"))


def test_jobs_are_found_on_whichever_version_runs_them():
    both = Servers([Server(PACKAGE, example.OFFER, example.solve), Server(SLOTTED, SLOTTED_OFFER, example.solve)])
    request = request_message(SLOTTED, "SolveRequest", FEASIBLE["request"], "versions-job")
    job = both.handle("start_solve_job", request)
    assert job["kind"] == "SolveJob"
    again = both.handle(
        "get_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetJobRequest", "jobId": job["jobId"]}
    )
    assert again["kind"] == "SolveJob" and again["jobId"] == job["jobId"]


def test_http_names_a_version_in_the_query():
    both = Servers([Server(SLOTTED, SLOTTED_OFFER, example.solve), Server(PACKAGE, example.OFFER, example.solve)])
    with running(both) as url:
        other = Client(HttpTransport(url)).get_capability({"id": "routing.vehicles", "version": "0.3.0"})
    assert other["problemDefinition"]["version"] == "0.3.0"


def test_vendor_data_never_reaches_the_solver_and_changes_nothing():
    seen: list[dict[str, Any]] = []

    def solve(task):
        seen.append(copy.deepcopy(task.input))
        return example.solve(task)

    server = Server(SLOTTED, SLOTTED_OFFER, solve)
    plain = request_message(SLOTTED, "SolveRequest", FEASIBLE["request"], "plain")
    marked = copy.deepcopy(plain) | {"solveId": "marked"}
    marked["input"]["vendorData"] = {"com.example/note": "kept by the client"}
    marked["input"]["vehicles"][0]["vendorData"] = {"com.example/breaks": [{"after": 14400, "duration": 1800}]}
    first, second = server.handle("solve", plain), server.handle("solve", marked)
    assert second["kind"] == "SolveResult", second
    assert "vendorData" not in json.dumps(seen[1])
    assert seen[0] == seen[1]
    for key in ("status", "combinedObjective", "metrics", "constraints", "solution"):
        assert first[key] == second[key]


def test_selections_rules_supersede_what_an_earlier_evaluator_answers():
    # selection.mdx: under 2026-12-31 a repeated objective is DUPLICATE_ID at the second item, whatever 0.2.0's own
    # Evaluator answers about it (UNSUPPORTED_SELECTION); the server checks the rule before the definition's checks.
    server = Server(SLOTTED, SLOTTED_OFFER, example.solve)
    case = next(c for c in SLOTTED.cases() if c["expected"]["valid"])
    request = request_message(SLOTTED, "ValidateRequest", case["request"], case["name"])
    request["objectives"].append(copy.deepcopy(request["objectives"][0]))
    answer = server.handle("validate", request)
    assert [(i["code"], i["path"]) for i in answer["issues"]] == [("DUPLICATE_ID", "/objectives/1")]


def test_a_server_refuses_an_evaluator_that_does_not_hold_the_pinned_assembler():
    # problem-definitions.mdx, "Assembly": the lock pins the assembler the Evaluator runs.
    changed = DefinitionPackage(PACKAGE.folder)
    changed.lock = copy.deepcopy(PACKAGE.lock)
    changed.lock["assembler"]["digest"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not hold the assembler its lock pins"):
        Server(changed, example.OFFER, example.solve)


def test_the_capability_declares_no_vendor_data():
    server = Server(SLOTTED, SLOTTED_OFFER, example.solve)
    assert server.capability["vendorData"] == []


def test_the_assembled_version_answers_every_case_of_the_one_written_whole():
    # 0.3.0 is 0.2.0 written as a base and parts and assembled from its lock: its Evaluator gives every 0.2.0 case
    # that reaches the definition's checks the expected answer, compared as the definition check compares (numbers
    # within tolerance; issues by code, path and rule). A case whose request fails Validate's first step, its input
    # or its selection breaking a schema, is answered by that step, not by the definition (validate.mdx, "Rules").
    for case in SLOTTED.cases():
        expected = case["expected"]
        if assembler.schema_case(case):
            continue
        got = PACKAGE.evaluate(case["request"])
        assert issues_differ(expected["issues"], got["issues"]) is None, case["name"]
        numbers = ("valid", "combinedObjective", "metrics", "constraints")
        assert close({k: got[k] for k in numbers}, {k: expected[k] for k in numbers}, PACKAGE.tolerance()), case["name"]


def test_every_version_declares_the_limits_the_binding_enforces():
    """A request over the limit is not read, so the version it is for is unknown: the smallest limits hold for every
    version, and each capability declares them (capability.mdx, "Size limits")."""
    small, large = BindingLimits(200 * 1024, 4 * 2**20), BindingLimits(4 * 2**20, 2 * 2**20)
    servers = Servers(
        [
            Server(PACKAGE, dataclasses.replace(example.OFFER, http_limits=large, mcp_limits=small), example.solve),
            Server(SLOTTED, dataclasses.replace(SLOTTED_OFFER, http_limits=small, mcp_limits=large), example.solve),
        ]
    )
    for binding in ("http", "mcp"):
        assert servers.serve_on(binding) == BindingLimits(200 * 1024, 2 * 2**20)
    declared = {"maxRequestBytes": 200 * 1024, "maxResponseBytes": 2 * 2**20}
    for s in servers.servers:
        assert s.capability["sizeLimits"] == {"http": declared, "mcp": declared}
