"""What a server author writes: the capability choices and the solver.

The SDK derives everything else in the capability from the problem definition package, and does every
check, measurement and status decision around the solver.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

Hardness = Literal["hard", "soft"]
Termination = Literal["completed", "time_limit", "search_limit", "cancelled", "search_exhausted"]
JobSupport = Literal["forbidden", "optional", "required"]

NO_SOLVE_PARAMETERS: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "maxProperties": 0,
}


MIB = 1024 * 1024


def default_stop_margin_ms(time_limit_ms: int) -> float:
    """The margin before the time limit at which `SolveTask.should_stop()` turns true and `time_left_s()` reaches
    0: a tenth of the limit, at least 100 ms, at most 2 s, and never more than half the limit. Solvers treat their
    own time limit as a target, not a wall: CP-SAT and HiGHS were seen to overrun it by 3 to 130 ms (presolve and
    worker shutdown come on top), and later still on a machine whose CPU many searches share; a search MUST NOT run
    longer than `budget.timeLimitMs` (solve.mdx, "Time budget")."""
    return min(time_limit_ms / 2, 2000.0, max(100.0, time_limit_ms / 10))


@dataclass(frozen=True)
class BindingLimits:
    """The largest request and response, in bytes, on one network binding (capability.mdx, "Size limits"). The
    specification's floor is 128 KiB for a request and 1 MiB for a response; the defaults are 16 MiB each, enough
    for a `routing.vehicles` request of about 1,000 visits."""

    max_request_bytes: int = 16 * MIB
    max_response_bytes: int = 16 * MIB

    def declared(self) -> dict[str, int]:
        return {"maxRequestBytes": self.max_request_bytes, "maxResponseBytes": self.max_response_bytes}


@dataclass(frozen=True)
class ConstraintOffer:
    """One of the definition's constraints that the server offers (capability.mdx, "Constraint declaration")."""

    id: str
    hardness: tuple[Hardness, ...] = ("hard",)
    weighted: bool = True
    """Whether the client chooses a soft instance's weight. When False, the only weight accepted is 1."""
    multiple_instances: bool = False


@dataclass(frozen=True)
class Offer:
    """The server operator's choices, which reach clients only through the capability."""

    server_info: dict[str, str]
    """The server software, `{name, version}`."""
    solver_info: dict[str, str]
    """The solver, `{name, version}`, as each result's provenance names it."""
    objectives: list[str]
    """IDs of the definition's objectives the server optimizes when selected."""
    constraints: list[ConstraintOffer]
    suggested_selection: dict[str, Any]
    """A complete selection, `{objectives, constraints}`, in the form a request takes."""
    limitations: list[str]
    """What the server does not do or guarantee. The SDK adds what it knows itself, such as job limits."""
    budget: dict[str, int] = field(default_factory=dict)
    """`BudgetBounds`: `{minTimeLimitMs?, maxTimeLimitMs?}`. A limit outside them is rejected, never adjusted."""
    solve_parameters_schema: dict[str, Any] = field(default_factory=lambda: dict(NO_SOLVE_PARAMETERS))
    """A standalone JSON Schema for `solveParameters`, which `{}` satisfies. Defaults are filled in from its
    top-level `default`s; a fixed setting that can change the plan, such as a seed, is declared with `const`."""
    repeatable: bool = False
    """Whether the same solve request, sent again, gets the same solution whenever the search ends before its time
    limit (capability.mdx, "Solve parameters"). False unless the author knows the solver repeats its runs."""
    require_objective: bool = False
    """True when the method needs at least one objective (`minItems: 1` in the selection schema)."""
    conflict_sets: bool = False
    """True when the solver may prove infeasibility with a conflict set (`Proposal.certificate` of kind
    `conflict_set`): the capability then lists `conflict_set` in `certificateKinds`. Without it, a conflict set the
    solver gives is left out and its claim reported as the solver's own (capability.mdx, "Certificate kinds")."""
    lexicographic: bool = False
    """True when the solver takes ranked selections, combined with Core's `lexicographic` form: the capability then
    lists it in `combinedObjectiveForms` beside the weighted sum, and the selection schema takes ranks and
    resolutions. Only for a definition assembled from a lock, which offers both forms; without it, a ranked selection
    is refused with UNSUPPORTED_SELECTION at its first rank (capability.mdx, "Combined objective forms")."""
    job_support: JobSupport = "forbidden"
    job_ttl_s: int = 900
    """How long a finished job and its outcome are kept, in seconds from when it is done (`jobs.retentionSeconds`)."""
    max_unfinished_jobs: int = 4
    job_workers: int = 1
    http_limits: BindingLimits = field(default_factory=BindingLimits)
    """The size limits declared, and enforced, when the server is served over HTTP."""
    mcp_limits: BindingLimits = field(default_factory=BindingLimits)
    """The size limits declared, and enforced, when the server is served over MCP."""
    stop_margin_ms: Callable[[int], float] = default_stop_margin_ms
    """Given a request's time limit in milliseconds, how many milliseconds before it `SolveTask.should_stop()` turns
    true: room for the solver to stop and hand back its plan. `lambda limit: 0` turns the margin off."""


@dataclass
class SolveTask:
    """One valid solve request, as the solver sees it.

    **The time limit** bounds the search only: checking the request, building the model and evaluating the plan come
    on top (solve.mdx, "Time budget"). The clock starts when the solver is called; a solver that builds its model
    first calls `start_search()` when the search begins, and the limit then counts from there. A solver that
    measures its plan after the search calls `end_search()` first, so the measuring is not counted as search.
    """

    input: dict[str, Any]
    """The request's input, without vendor data but for the keys a selected vendor part of the definition reads."""
    objectives: list[dict[str, Any]]
    """The applied objectives: `{id, weight, parameters}`, every default filled in, and in a ranked selection, combined
    `lexicographic`, each one's `rank` and `resolution` (solve.mdx, "Ranked objectives")."""
    constraints: list[dict[str, Any]]
    """The applied constraint instances: `{id, instanceId, hardness, weight, parameters}`, and in a ranked selection
    each soft instance's `rank`."""
    solve_parameters: dict[str, Any]
    """The solve parameters, the server's defaults filled in."""
    time_limit_ms: int
    deadline: float
    """`time.monotonic()` at which the time limit ends: `started` plus the limit. The search must have stopped by
    then; `should_stop()` turns true `stop_margin_s` earlier, so that a solver stopping on it ends in time."""
    stop_requested: Callable[[], bool] = lambda: False
    """True once the client asked to cancel the job this solve runs in."""
    started: float = field(default_factory=time.monotonic)
    """`time.monotonic()` when the search started: the instant the time limit counts from."""
    observers: tuple[Any, ...] = ()
    """The extensions' `SearchObserver`s that follow this search (`ocp_sdk.extensions`); empty when none asked."""
    stop_margin_s: float = 0.0
    """How long before `deadline` `should_stop()` turns true and `time_left_s()` reaches 0 (the offer's
    `stop_margin_ms`; by default `default_stop_margin_ms`)."""
    measurer: Callable[[dict[str, Any]], dict[str, Any]] | None = field(default=None, repr=False)
    """Set by the server: what `measure` calls."""
    ended: float | None = None
    """`time.monotonic()` when the search ended: set by `end_search()`, or by the server when the solver returns."""
    _search_marked: bool = field(default=False, repr=False)

    @property
    def observed(self) -> bool:
        """Whether anything follows the search: a solver may skip building plans for `report_plan` when not."""
        return bool(self.observers)

    def start_search(self) -> None:
        """Mark the start of the search, after the model is built: the time limit counts from now (solve.mdx, "Time
        budget": building the model comes on top of the search). Only the first call counts; a solver that never
        calls it has its search counted from the moment it was called."""
        if self._search_marked or self.ended is not None:
            return
        self._search_marked = True
        self.started = time.monotonic()
        self.deadline = self.started + self.time_limit_ms / 1000
        for observer in self.observers:
            observer.search_started(self.started)

    def end_search(self) -> None:
        """Mark the end of the search, before work that is not search, such as measuring the plan with `measure`.
        Only the first call counts; without it, the search ends when the solver returns."""
        if self.ended is not None:
            return
        self.ended = time.monotonic()
        for observer in self.observers:
            observer.search_ended(self.ended)

    def measure(self, solution: dict[str, Any]) -> dict[str, Any]:
        """The reference Evaluator's measurement of `solution` for this request's input and applied selection, as a
        result's would be: `{valid, feasible, combinedObjective, metrics, constraints, issues}`. `combinedObjective`
        is the number an `optimal` claim's `objective` and `bound` are compared with, so a solver need not compute
        it itself; it is None for a plan that breaks a rule or the solution schema. Measuring takes time: call it
        after `end_search()`."""
        if self.measurer is None:
            raise RuntimeError("this task was not made by a Server, so it has no evaluator to measure with")
        return self.measurer(solution)

    def report_plan(self, solution: dict[str, Any], bound: float | list[float] | None = None) -> None:
        """Tell the observers that the search found a plan, in the definition's solution form, that improves on the
        ones before it, with the best bound proved so far if the solver has one. Call it from the solver's
        improving-solution callback; it only records the plan and the time, and returns at once."""
        at = time.monotonic()
        for observer in self.observers:
            observer.plan_found(solution, bound, at)

    def report_bound(self, bound: float | list[float]) -> None:
        """Tell the observers that the solver proved a better bound on the combined objective."""
        at = time.monotonic()
        for observer in self.observers:
            observer.bound_found(bound, at)

    def time_left_s(self) -> float:
        """Seconds the search may still run, the stop margin held back: pass it to a solver's own time limit."""
        return max(0.0, self.deadline - self.stop_margin_s - time.monotonic())

    def should_stop(self) -> bool:
        """Whether the search must stop now: the time limit, less the stop margin, is reached, or a cancellation was
        asked for."""
        return self.stop_requested() or time.monotonic() >= self.deadline - self.stop_margin_s


@dataclass
class Proposal:
    """What a solver proposes. It never states feasibility: the SDK measures the plan with the problem
    definition's reference evaluator and decides the status from that.

    A solver may claim `optimal` or `infeasible` only on its solver's own report; the SDK reports the claim
    only when the termination allows it and the evaluation does not contradict it.
    """

    solution: dict[str, Any] | None
    termination: Termination
    claim: Literal["optimal", "infeasible"] | None = None
    objective: float | list[float] | None = None
    """For an `optimal` claim: the solver's objective, in the definition's combined objective, which is minimized (a
    solver that maximizes gives it negated). Under `lexicographic`, a list, one item per rank; the result's proof
    carries the reference evaluator's list, which a solver's own rounding may differ from at a bucket's edge."""
    bound: float | list[float] | None = None
    """The best bound the solver proved on the combined objective, if it proved one: a lower bound, never above the
    plan's value (solve.mdx, "Statuses and proofs"). Under `lexicographic`, a list that may stop early."""
    relative_gap_tolerance: float = 0.0
    absolute_gap_tolerance: float = 0.0
    certificate: dict[str, Any] | None = None
    """For a claim: a certificate a named checker can check, in place of the solver's word (solve.mdx, "Statuses and
    proofs"), as `{"kind", "checker": {"id", "version", "digest"}, "data"}`: kind `conflict_set` for `infeasible`, with
    `data` `{"instances": [hard instance IDs of the applied selection], "minimal"}`, or a kind under its author's
    prefix, `{vendor-prefix}/{name}`, carried by an extension the server has (`ServerExtension.certificate_kinds`).
    The SDK cannot check it, so it reports it as it reports a claim: only when the termination allows it and the
    evaluation does not contradict it. A certificate of a kind the capability does not list (`certificateKinds`) is
    left out, and the claim reported as the solver's own, `solver_reported` (solve.mdx, "Statuses and proofs")."""
    notes: list[str] = field(default_factory=list)
    """Limitations of this one run, added to the result's provenance; an empty one is left out."""


Solver = Callable[[SolveTask], Proposal]
