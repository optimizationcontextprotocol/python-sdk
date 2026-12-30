"""The hooks an extension plugs into (`ocp_sdk.extensions`), with a toy extension: each hook is called where the
module says, and a request that requires an extension the server was not given is rejected."""

from __future__ import annotations

import dataclasses
import time

import pytest
from conftest import FEASIBLE, ROOT, example, message

from ocp_sdk import Client, DefinitionPackage, InProcessTransport, OcpFailure, ResponseMismatch, Server, Servers
from ocp_sdk.extensions import ClientExtension, Refused, SearchObserver, ServerExtension, entry_of, with_extension
from ocp_sdk.server import response_too_large

ID, VERSION = "com.example/tagged", "1.0.0"


class Tagged(ServerExtension):
    """Replaces the input by the one its entry names, and tags every result it finishes."""

    id, version = ID, VERSION

    def __init__(self, inputs: dict[str, dict]) -> None:
        self.inputs = inputs

    def capability_value(self, server):
        return {"names": sorted(self.inputs)}

    def limitations(self, server):
        return ["Tagged inputs only"]

    def check_entry(self, server, message, key):
        if message["extensions"][key]["value"].get("name") not in self.inputs:
            path = "/extensions/com.example~1tagged/value/name"
            issue = {"code": "INVALID_REQUEST", "path": path, "message": "unknown"}
            raise Refused("INVALID_REQUEST", "Unknown name", [issue])

    def prepare_request(self, server, message):
        found = entry_of(message, ID)
        return message | {"input": self.inputs[found["value"]["name"]]} if found else message

    def finish_result(self, server, request, result):
        if entry_of(request, ID) is None:
            return result
        return with_extension(result, ID, VERSION, {"tag": True})

    def answer_too_large_hint(self, server):
        return "Ask for a smaller answer."


class Checks(ClientExtension):
    def check_response(self, operation, request, response):
        wanted = entry_of(request, ID) is not None
        return [] if not wanted or entry_of(response, ID) else ["the result is not tagged"]

    def resolve(self, value):
        return {"resolved": value} if value == "named" else value


def tagged(request: dict, name: str = "plan") -> dict:
    return with_extension(request | {"input": {}}, ID, VERSION, {"name": name}, required=True)


def setup():
    request = message("SolveRequest", FEASIBLE)
    server = example.make_server((Tagged({"plan": request["input"]}),))
    return server, Client(InProcessTransport(server), extensions=[Checks()]), request


def test_the_capability_lists_the_extension_and_its_limitations():
    _, client, _ = setup()
    capability = client.get_capability()
    assert capability["extensions"] == {ID: {"version": VERSION, "required": False, "value": {"names": ["plan"]}}}
    assert "Tagged inputs only" in capability["limitations"]
    assert "extensions" not in Client(InProcessTransport(example.make_server())).get_capability()


def test_prepare_and_finish_run_around_every_operation_that_reads_input():
    _, client, request = setup()
    solved = client.solve(tagged(request))
    assert solved["status"] == "feasible" and solved["extensions"][ID]["value"] == {"tag": True}
    assert client.validate(tagged(message("ValidateRequest", FEASIBLE)))["valid"] is True
    assert "extensions" not in client.solve(request)


def test_a_refusal_is_a_failure_with_the_solve_id():
    _, client, request = setup()
    with pytest.raises(OcpFailure) as raised:
        client.solve(tagged(request, "missing"))
    assert raised.value.code == "INVALID_REQUEST" and raised.value.message["solveId"] == request["solveId"]


def test_a_required_extension_the_server_lacks_or_of_another_version_is_unsupported():
    supporting, _, request = setup()
    other = tagged(request)
    other["extensions"][ID]["version"] = "2.0.0"
    for server, sent in ((example.make_server(), tagged(request)), (supporting, other)):
        # A client does not send an extension the capability does not list, unless a test of the server asks it to.
        target = Client(InProcessTransport(server), check_capability=False)
        with pytest.raises(OcpFailure) as raised:
            target.solve(sent)
        assert raised.value.code == "UNSUPPORTED_EXTENSION"


def test_client_extensions_check_responses_and_resolve_values():
    server, client, request = setup()

    class Untagging:
        def call(self, operation, sent):
            answer = server.handle(operation, sent)
            if operation == "get_capability":
                return answer
            return {k: v for k, v in answer.items() if k != "extensions"}

    with pytest.raises(ResponseMismatch):
        Client(Untagging(), extensions=[Checks()]).solve(tagged(request))
    assert client.resolve("named") == {"resolved": "named"} and client.resolve(3) == 3


def test_the_answer_too_large_failure_carries_the_hints():
    server, _, _ = setup()
    answer = response_too_large(server, "http", 10, 5, "s")
    assert answer["error"]["message"].endswith("Ask for a smaller answer.")


def test_an_extension_given_twice_is_refused():
    with pytest.raises(ValueError):
        example.make_server((Tagged({}), Tagged({})))


def test_two_extensions_whose_operations_would_share_a_name_are_refused():
    """basic/extensions.mdx, "Extension operations": `{name}` is the part after the slash, in paths and tool names."""

    class Other(ServerExtension):
        id, version = "org.example/tagged", "1.0.0"

    with pytest.raises(ValueError, match="com.example/tagged and org.example/tagged"):
        example.make_server((Tagged({}), Other()))
    older = DefinitionPackage(ROOT / "tests" / "data" / "routing.vehicles" / "0.2.0")
    old = Server(older, dataclasses.replace(example.OFFER, lexicographic=False), example.solve, [Other()])
    with pytest.raises(ValueError, match="same name"):
        Servers([example.make_server((Tagged({}),)), old])


class Recorder(ServerExtension):
    """Follows every solve whose request lists it, and adds what it saw to the result."""

    id, version = "com.example/recorder", "1.0.0"

    def observe_search(self, server, request):
        return Recording() if entry_of(request, self.id) else None


class Recording(SearchObserver):
    def __init__(self):
        self.events = []

    def search_started(self, at):
        self.events.append(("started", at))

    def plan_found(self, solution, bound, at):
        self.events.append(("plan", at, solution, bound))

    def bound_found(self, bound, at):
        self.events.append(("bound", at, bound))

    def search_ended(self, at):
        self.events.append(("ended", at))

    def finish_result(self, result, measure):
        plans = [measure(e[2]) for e in self.events if e[0] == "plan"]
        value = {
            "order": [e[0] for e in self.events],
            "times": [e[1] for e in self.events],
            "objectives": [p["combinedObjective"] for p in plans],
            "feasible": [p["feasible"] for p in plans],
            "bounds": [e[3] if e[0] == "plan" else e[2] for e in self.events if e[0] in ("plan", "bound")],
        }
        return with_extension(result, Recorder.id, "1.0.0", value)


def reporting(task):
    """The example's solver, reporting a plan that leaves every visit out, a bound, then its own plan."""
    proposal = example.solve(task)
    task.report_plan({"routes": []}, None)
    task.report_bound(0)
    if proposal.solution is not None:
        task.report_plan(proposal.solution, 0)
    return proposal


def test_a_search_observer_follows_the_solve_and_measures_the_plans_after_it():
    request = message("SolveRequest", FEASIBLE)
    server = Server(example.PACKAGE, example.OFFER, reporting, [Recorder()])
    solved = Client(InProcessTransport(server)).solve(with_extension(request, Recorder.id, "1.0.0", {}))
    value = solved["extensions"][Recorder.id]["value"]
    assert value["order"] == ["started", "plan", "bound", "plan", "ended"]
    assert value["times"] == sorted(value["times"])
    assert value["objectives"][-1] == solved["combinedObjective"] and value["feasible"][-1] is True
    assert value["bounds"] == [None, 0, 0]
    # Not asked: no observer, and the solver's reports go nowhere.
    assert "extensions" not in Client(InProcessTransport(server)).solve(request)


def test_a_task_without_observers_is_not_observed_and_ignores_reports():
    from ocp_sdk import SolveTask

    task = SolveTask(input={}, objectives=[], constraints=[], solve_parameters={}, time_limit_ms=1, deadline=0.0)
    assert not task.observed
    task.report_plan({}, None)
    task.report_bound(1.0)


def marking(task):
    """Builds its model first (sleeps), then marks its search; ends it before measuring its plan."""
    time.sleep(0.03)
    task.start_search()
    proposal = example.solve(task)
    task.end_search()
    task.measure(proposal.solution)
    return proposal


def test_a_solver_that_marks_its_search_moves_the_observers_clock():
    request = message("SolveRequest", FEASIBLE)
    server = Server(example.PACKAGE, example.OFFER, marking, [Recorder()])
    solved = Client(InProcessTransport(server)).solve(with_extension(request, Recorder.id, "1.0.0", {}))
    value = solved["extensions"][Recorder.id]["value"]
    # Called again when the search starts after the model is built; ended once, before the measuring.
    assert value["order"] == ["started", "started", "ended"]
    assert value["times"][1] - value["times"][0] >= 0.03
