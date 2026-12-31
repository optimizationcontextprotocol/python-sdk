"""Direct solves must leave MCP capacity for capability and job operations."""

import asyncio
import threading
from contextlib import asynccontextmanager
from itertools import count

import anyio
import httpx2
from conftest import FEASIBLE, PACKAGE, example, message

from ocp_sdk import PROTOCOL_VERSION, Proposal, Server
from ocp_sdk.mcp_binding import build_mcp_http_app


@asynccontextmanager
async def tools(solve):
    """Exercise Streamable HTTP inside the test loop, with no network timing dependency."""
    app = build_mcp_http_app(Server(PACKAGE, example.OFFER, solve), 8000)
    transport = httpx2.ASGITransport(app=app)
    ids = count(1)

    async def call(tool, arguments):
        request = {
            "jsonrpc": "2.0",
            "id": next(ids),
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        response = await client.post("/mcp", json=request, headers={"Accept": "application/json, text/event-stream"})
        return response.json()["result"]["structuredContent"]

    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client,
    ):
        yield call


def test_mcp_control_calls_finish_while_direct_solves_are_busy():
    asyncio.run(exercise_busy_server())


async def exercise_busy_server():
    # This event loop belongs to the test. Saturate it with one solve, regardless of AnyIO's default.
    workers = anyio.to_thread.current_default_thread_limiter()
    workers.total_tokens = 1
    loop = asyncio.get_running_loop()
    job_running, solving, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    release = threading.Event()
    started = []

    def solve(task):
        if task.time_limit_ms == 30000:  # The background job gets a distinct budget.
            loop.call_soon_threadsafe(job_running.set)
            while not task.should_stop() and not release.wait(0.01):
                pass
            if task.stop_requested():
                loop.call_soon_threadsafe(cancelled.set)
                return Proposal(None, "cancelled")
        else:
            started.append(task)
            loop.call_soon_threadsafe(solving.set)
            release.wait(15)
        return Proposal(None, "completed")

    async with tools(solve) as call:
        pending = []
        try:
            async with asyncio.timeout(5):
                request = message("SolveRequest", FEASIBLE, "job") | {"budget": {"timeLimitMs": 30000}}
                job = await call("ocp_start_solve_job", request)
                await job_running.wait()
                pending.append(asyncio.create_task(call("ocp_solve", message("SolveRequest", FEASIBLE, "first"))))
                await solving.wait()
                pending.append(asyncio.create_task(call("ocp_solve", message("SolveRequest", FEASIBLE, "waiting"))))

                base = {"protocolVersion": PROTOCOL_VERSION}
                capability = await call("ocp_get_capability", base | {"kind": "GetCapabilityRequest"})
                assert capability["kind"] == "GetCapabilityResult"
                lookup = base | {"kind": "GetJobRequest", "jobId": job["jobId"]}
                assert (await call("ocp_get_solve_job", lookup))["state"] == "running"
                assert (await call("ocp_cancel_solve_job", lookup | {"kind": "CancelJobRequest"}))["cancelRequested"]
                await cancelled.wait()
                assert len(started) == 1 and not any(task.done() for task in pending)
                assert workers.total_tokens == 1
        finally:
            release.set()
            answers = await asyncio.gather(*pending)
        assert [answer["solveId"] for answer in answers] == ["first", "waiting"]
        assert len(started) == 2


def test_solver_failure_releases_capacity():
    def fail(task):
        raise RuntimeError("solver failure")

    async def run():
        anyio.to_thread.current_default_thread_limiter().total_tokens = 1
        async with tools(fail) as call, asyncio.timeout(5):
            for name in ("first", "second"):
                answer = await call("ocp_solve", message("SolveRequest", FEASIBLE, name))
                assert answer["error"]["code"] == "EXECUTION_ERROR"

    asyncio.run(run())
