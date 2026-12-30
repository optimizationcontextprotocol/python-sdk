"""Solve jobs: one job for each solve ID, however many requests arrive at once and whichever version they are for, and
each kept as long after it is done as the capability says (server/jobs.mdx; server/capability.mdx, "Job support")."""

from __future__ import annotations

import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from conftest import FEASIBLE, PACKAGE, ROOT, example, message

from ocp_sdk import PROTOCOL_VERSION, DefinitionPackage, Proposal, Server, Servers
from ocp_sdk.extensions import ServerExtension
from ocp_sdk.testing import request_message

RETENTION_S = 1


def solve_request(**changes):
    return message("SolveRequest", FEASIBLE) | changes


def get(server, job_id):
    return server.handle(
        "get_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetJobRequest", "jobId": job_id}
    )


def moment(job, name):
    return datetime.fromisoformat(job[name])


class Meeting(ServerExtension):
    """Holds each request's preparation, as fetching a document by reference does, until `parties` requests are in
    it: all have then looked for the job and found none."""

    id, version = "com.example/meeting", "1.0.0"

    def __init__(self, parties: int) -> None:
        self.barrier = threading.Barrier(parties)

    def prepare_request(self, server, message):
        self.barrier.wait(20)
        return message


def at_once(requests):
    """The answers to job requests that arrive together, and how many solves ran."""
    solves = []

    def solver(task):
        solves.append(task)
        return Proposal(None, "completed")

    server = Server(example.PACKAGE, replace(example.OFFER, max_unfinished_jobs=8), solver, [Meeting(len(requests))])
    with ThreadPoolExecutor(len(requests)) as pool:
        answers = list(pool.map(lambda r: server.handle("start_solve_job", r), requests))
    for job_id in {a["jobId"] for a in answers if a["kind"] == "SolveJob"}:
        while get(server, job_id)["state"] != "done":
            time.sleep(0.01)
    return answers, len(solves)


def test_the_same_request_sent_at_once_is_one_job_and_one_solve():
    answers, solves = at_once([solve_request(solveId="same")] * 4)
    assert [a["kind"] for a in answers] == ["SolveJob"] * 4
    assert len({a["jobId"] for a in answers}) == 1 and solves == 1


def test_different_requests_under_one_solve_id_sent_at_once_start_one_job():
    answers, solves = at_once([solve_request(solveId="shared", budget={"timeLimitMs": 1000 + n}) for n in range(4)])
    kinds = Counter(a["kind"] if a["kind"] == "SolveJob" else a["error"]["code"] for a in answers)
    assert kinds == {"SolveJob": 1, "SOLVE_ID_CONFLICT": 3} and solves == 1


def test_a_job_is_kept_its_retention_after_it_is_done():
    """The solve takes longer than the retention, so a job kept from its creation would be gone once it is done."""

    def solver(task):
        time.sleep(1.5 * RETENTION_S)
        return Proposal(None, "completed")

    server = Server(example.PACKAGE, replace(example.OFFER, job_ttl_s=RETENTION_S), solver)
    job = server.handle("start_solve_job", solve_request(solveId="kept"))
    expiries = []
    while job["state"] != "done":
        # Until it is done, a job is kept at least the retention from now.
        assert moment(job, "expiresAt") > datetime.now(UTC)
        expiries.append(moment(job, "expiresAt"))
        time.sleep(0.05)
        job = get(server, job["jobId"])
        assert job["kind"] == "SolveJob", job
    expiries.append(moment(job, "expiresAt"))
    assert expiries == sorted(expiries)  # never moved earlier (jobs.mdx, "Keeping jobs")
    done = moment(job, "updatedAt")
    assert expiries[-1] >= done + timedelta(seconds=RETENTION_S)
    time.sleep(0.6 * RETENTION_S)
    assert get(server, job["jobId"]) == job  # still kept, and a done job does not change
    time.sleep(max(0.0, (expiries[-1] - datetime.now(UTC)).total_seconds()) + 0.05)
    assert get(server, job["jobId"])["error"]["code"] == "NOT_FOUND"


def test_a_solve_id_names_one_request_across_the_served_versions():
    older = DefinitionPackage(ROOT / "tests" / "data" / "routing.vehicles" / "0.2.0")
    servers = Servers(
        [
            Server(PACKAGE, example.OFFER, example.solve),
            Server(older, replace(example.OFFER, lexicographic=False), example.solve),
        ]
    )
    case = next(c for c in older.cases() if c["name"] == "feasible-plan")
    for first, second in (("0.3.0", "0.2.0"), ("0.2.0", "0.3.0")):
        requests = {
            "0.3.0": solve_request(solveId=f"first-{first}"),
            "0.2.0": request_message(older, "SolveRequest", case["request"], "") | {"solveId": f"first-{first}"},
        }
        job = servers.handle("start_solve_job", requests[first])
        assert job["kind"] == "SolveJob"
        assert servers.handle("start_solve_job", requests[second])["error"]["code"] == "SOLVE_ID_CONFLICT"
        assert servers.handle("start_solve_job", requests[first])["jobId"] == job["jobId"]
