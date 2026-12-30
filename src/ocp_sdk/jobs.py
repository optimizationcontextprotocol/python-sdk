"""Solve jobs kept in memory (solve.mdx, "Solve jobs").

A job runs one valid `SolveRequest` in a worker thread and is kept, with its request and outcome, until
`expiresAt`, the declared `retentionSeconds` after it is done. Job IDs are random UUIDs: the bindings this SDK serves
(loopback HTTP, MCP over stdio) do not identify callers, so anyone holding a job ID can read and cancel the job, and
the capability says so.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .schema import PROTOCOL_VERSION
from .wire import equal


def _now() -> datetime:
    return datetime.now(UTC)


def _rfc3339(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class _Job:
    job_id: str
    request: dict[str, Any]
    store: JobStore
    """The store that runs it, whose limits it counts for: stores may keep their jobs together (`JobStore.join`)."""
    created: datetime
    updated: datetime
    expires: datetime
    state: str = "queued"
    cancel: threading.Event = field(default_factory=threading.Event)
    outcome: dict[str, Any] | None = None

    def keep(self) -> None:
        """Move `expires` to the retention from now, never earlier (jobs.mdx, "Keeping jobs"). Called each time an
        unfinished job is reported and once when it is done: the retention counts from done (capability.mdx, "Job
        support"), and a job that is not done yet is kept at least that long from now, so `expiresAt` is true in every
        state."""
        self.expires = max(self.expires, _now() + self.store.ttl)

    def message(self) -> dict[str, Any]:
        if self.state != "done":
            self.keep()
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "SolveJob",
            "jobId": self.job_id,
            "solveId": self.request["solveId"],
            "state": self.state,
            "cancelRequested": self.cancel.is_set(),
            "createdAt": _rfc3339(self.created),
            "updatedAt": _rfc3339(self.updated),
            "expiresAt": _rfc3339(self.expires),
            "outcome": self.outcome,
        }


class JobFailure(Exception):
    """A job call that cannot be answered; carries the error code and message."""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code, self.retryable = code, retryable


class JobStore:
    """In-memory jobs: each kept `ttl_s` seconds after it is done; at most `max_unfinished` not done."""

    def __init__(self, ttl_s: int, max_unfinished: int, workers: int) -> None:
        self.ttl = timedelta(seconds=ttl_s)
        self.max_unfinished = max_unfinished
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ocp-job")

    def join(self, other: JobStore) -> None:
        """Keep this store's jobs together with `other`'s, so that both see every solve ID; each keeps its own limits
        and workers. For the versions one server serves (`ocp_sdk.server.Servers`), before it answers calls."""
        other._jobs.update(self._jobs)
        self._jobs, self._lock = other._jobs, other._lock

    def policy(self) -> dict[str, Any]:
        """The capability's `jobs` (capability.mdx, "Job support"): callers are not identified, so anyone holding a
        job ID can read it; jobs are kept in memory, so a restart ends them."""
        return {
            "access": "anyone_with_job_id",
            "retentionSeconds": int(self.ttl.total_seconds()),
            "maxUnfinishedPerCaller": self.max_unfinished,
            "keptAcrossRestart": False,
        }

    def _purge(self) -> None:
        now = _now()
        for job_id in [j for j, job in self._jobs.items() if job.expires <= now and job.state == "done"]:
            del self._jobs[job_id]

    def find(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """The job that already runs this solve ID, or None. A different solve request under the same solve ID is a
        `SOLVE_ID_CONFLICT` (jobs.mdx, "Repeated job requests"); requests of other operations under it, such as an
        evaluation of the job's solution, are about the same solve and never conflict (basic/index.mdx, "Solve IDs")."""
        with self._lock:
            return self._find(request)

    def _find(self, request: dict[str, Any]) -> dict[str, Any] | None:
        self._purge()
        for job in self._jobs.values():
            if job.request["solveId"] == request["solveId"]:
                if not equal(job.request, request):
                    raise JobFailure("SOLVE_ID_CONFLICT", "The solve ID was already used for a different solve request")
                return job.message()
        return None

    def start(self, request: dict[str, Any], run: Callable[[Callable[[], bool]], dict[str, Any]]) -> dict[str, Any]:
        """Create a job for a valid request and run `run(stop_requested)` in a worker thread. The solve ID is looked up
        again under the same lock, since another request under it may have created its job while this one was checked:
        one job for each solve ID, however many requests arrive at once (jobs.mdx, "Repeated job requests")."""
        with self._lock:
            existing = self._find(request)
            if existing is not None:
                return existing
            if sum(job.store is self and job.state != "done" for job in self._jobs.values()) >= self.max_unfinished:
                raise JobFailure("LIMIT_EXCEEDED", "This server has as many unfinished jobs as it accepts", True)
            created = _now()
            job = _Job(str(uuid.uuid4()), request, self, created, updated=created, expires=created + self.ttl)
            self._jobs[job.job_id] = job
            answer = job.message()
        self._pool.submit(self._run, job, run)
        return answer

    def _run(self, job: _Job, run: Callable[[Callable[[], bool]], dict[str, Any]]) -> None:
        with self._lock:
            job.state, job.updated = "running", _now()
        outcome = run(job.cancel.is_set)
        with self._lock:
            job.state, job.outcome, job.updated = "done", outcome, _now()
            job.keep()

    def _job(self, job_id: str) -> _Job:
        self._purge()
        job = self._jobs.get(job_id)
        if job is None:
            raise JobFailure("NOT_FOUND", "This server has no such job")
        return job

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            return self._job(job_id).message()

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Ask the job's solve to stop. Cancelling a done job changes nothing."""
        with self._lock:
            job = self._job(job_id)
            if job.state != "done" and not job.cancel.is_set():
                job.cancel.set()
                job.updated = _now()
            return job.message()
