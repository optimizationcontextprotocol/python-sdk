# OCP Python SDK

Build optimization servers and call them from Python using the **Optimization Context Protocol (OCP)**.
A server advertises which objectives and constraints it supports. A client selects them, submits a
problem, and can check the returned plan against its own copy of the problem definition.

This SDK targets **OCP `2026-12-31`** and requires **Python 3.12 or newer**. The protocol date
identifies the message format. The Python package has its own version, listed in the
[changelog](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/CHANGELOG.md).
The distribution name is `ocp-sdk` and the Python import is `ocp_sdk`.

[Quickstart](#quickstart) · [Install](#install-in-your-own-project) · [SDK reference](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md) · [Protocol preview](https://preview.optimizationcontextprotocol.io/specification/draft) · [Contributing](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/CONTRIBUTING.md)

## Quickstart

Try a small bin-packing problem with a local server and a client. You need Python 3.12 or newer.
The package includes the example's solver, definition and test cases, so there is nothing to clone
and no registry or external service to reach.

### 1. Install the SDK

```sh
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install ocp-sdk
```

### 2. Create and check the example

```sh
ocp-definition init packing-demo
ocp-definition check packing-demo/com.example/bin-packing/0.1.0
```

The first command writes a starter project into `packing-demo/`. The check runs the definition's
cases before you start the server. The `0.1.0` in the path is the example definition's own version.

### 3. Start the HTTP server

```sh
python packing-demo/server.py --http 8765
```

Leave this terminal open. The server listens on `127.0.0.1`. If port 8765 is taken, choose another
here and in the next step.

### 4. Solve and verify a plan

In a second terminal, change to the same folder, activate the environment again and run the client.

```sh
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python packing-demo/client.py http://127.0.0.1:8765 packing-demo/bin-packing
```

Look for `feasible 43.0` and `every number confirmed`. One item weighs 12 and each bin holds 10.
The client makes packing every item a **soft constraint**, so the solver can leave that item out
and pay a penalty. The three bins contribute 3 to the score. The unpacked item contributes
4 × 10 = 40. The client recomputes the score and violations with the reference evaluator.

Try changing the item weights or the selection in `packing-demo/client.py` and running the
client again. When finished, stop the HTTP server with Ctrl+C in the first terminal.

### Use MCP

MCP needs the optional `mcp` extra. This starts the same example as a local process and calls it
over stdio.

```sh
pip install "ocp-sdk[mcp]"
ocp-call --mcp "python packing-demo/server.py" capability
```

## Install in your own project

The base package on [PyPI](https://pypi.org/project/ocp-sdk/) has the client, the server, the
commands and the HTTP binding. The `mcp` extra adds MCP over stdio and Streamable HTTP.

```sh
pip install ocp-sdk
pip install "ocp-sdk[mcp]"
```

For a reproducible deployment, pin a version from the
[changelog](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/CHANGELOG.md).
To install from source, run `pip install ".[mcp]"` in a clone of this repository.

## Build your own integration

| I want to… | Start here |
| --- | --- |
| Connect a solver | [Write a server](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md#write-a-server) and [read the routing example](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/examples/routing_vehicles/server.py) |
| Choose objectives and constraints | [Call a server](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md#call-a-server) |
| Check a plan independently | [Verify a result](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md#check-a-result-yourself) |
| Create or reuse a problem definition | [Use the CLI](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md#commands) |
| Add optional behavior | [Extension hooks](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/docs/reference.md#extensions) |

A problem definition can include executable Python. Use trusted packages and verify their
digests. The built-in HTTP server listens on loopback. Provide authentication, TLS and access
controls before exposing it beyond your machine. See [security guidance](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/SECURITY.md).

## Project

Read the [design](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/DESIGN.md), [specification feedback](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/SPEC_FEEDBACK.md) and
[contributing guide](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/CONTRIBUTING.md). Code and specifications are licensed under Apache-2.0.
Other documentation is licensed under CC BY 4.0. See [LICENSE](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/LICENSE), [NOTICE](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/NOTICE)
and [credits](https://github.com/optimizationcontextprotocol/python-sdk/blob/main/AUTHORS.md).
