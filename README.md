# OCP Python SDK

Build optimization servers and call them from Python using the **Optimization Context Protocol (OCP)**.
A server advertises which objectives and constraints it supports. A client selects them, submits a
problem, and can check the returned plan against its own copy of the problem definition.

This SDK targets **OCP `2026-12-31`** and requires **Python 3.12 or newer**. The protocol date
identifies the message format. The Python package has its own version, `0.1.0`.
Install from source while the first package release is in preparation.

[Quickstart](#quickstart) · [SDK reference](docs/reference.md) · [Protocol preview](https://preview.optimizationcontextprotocol.io/specification/draft) · [Contributing](CONTRIBUTING.md)

## Quickstart

Try a small bin-packing problem with a local server and a client. You need Git and
[uv](https://docs.astral.sh/uv/getting-started/installation/). The example includes the solver,
definition and test cases. It needs no registry or external service.

### 1. Create and check the example

```sh
git clone https://github.com/optimizationcontextprotocol/python-sdk.git
cd python-sdk
uv sync --locked --all-extras
uv run --locked ocp-definition init packing-demo
uv run --locked ocp-definition check packing-demo/com.example/bin-packing/0.1.0
```

The first command after setup writes a starter project into `packing-demo/`.
The check runs the definition's cases before you start the server.

### 2. Start the HTTP server

```sh
uv run --locked python packing-demo/server.py --http 8765
```

Leave this terminal open. The server listens on `127.0.0.1`.

### 3. Solve and verify a plan

In a second terminal, change to the cloned `python-sdk` directory and run the client.

```sh
uv run --locked python packing-demo/client.py http://127.0.0.1:8765 packing-demo/bin-packing
```

Look for `feasible 43.0` and `every number confirmed`. One item weighs 12 and each bin holds 10.
The client makes packing every item a **soft constraint**, so the solver can leave that item out
and pay a penalty. The three bins contribute 3 to the score. The unpacked item contributes
4 × 10 = 40. The client recomputes the score and violations with the reference evaluator.

To inspect the same example over MCP, launch it as a local stdio process.

```sh
uv run --locked ocp-call --mcp "python packing-demo/server.py" capability
```

Try changing the item weights or the selection in `packing-demo/client.py` and running the
client again. When finished, stop the HTTP server with Ctrl+C in the first terminal.

## Install in your own project

With an active Python environment, install the SDK from the repository. Choose one command.

```sh
# Python client, server, CLI and HTTP binding
python -m pip install "ocp-sdk @ git+https://github.com/optimizationcontextprotocol/python-sdk.git"

# Include MCP over stdio and Streamable HTTP
python -m pip install "ocp-sdk[mcp] @ git+https://github.com/optimizationcontextprotocol/python-sdk.git"
```

These commands follow the default branch. For reproducible deployments, append `@<commit>`
to the Git URL using a reviewed commit. The Python import is `ocp_sdk`.

## Build your own integration

| I want to… | Start here |
| --- | --- |
| Connect a solver | [Write a server](docs/reference.md#write-a-server) and [read the routing example](examples/routing_vehicles/server.py) |
| Choose objectives and constraints | [Call a server](docs/reference.md#call-a-server) |
| Check a plan independently | [Verify a result](docs/reference.md#check-a-result-yourself) |
| Create or reuse a problem definition | [Use the CLI](docs/reference.md#commands) |
| Add optional behavior | [Extension hooks](docs/reference.md#extensions) |

A problem definition can include executable Python. Use trusted packages and verify their
digests. The built-in HTTP server listens on loopback. Provide authentication, TLS and access
controls before exposing it beyond your machine. See [security guidance](SECURITY.md).

## Project

Read the [design](DESIGN.md), [specification feedback](SPEC_FEEDBACK.md) and
[contributing guide](CONTRIBUTING.md). Code and specifications are licensed under Apache-2.0.
Other documentation is licensed under CC BY 4.0. See [LICENSE](LICENSE), [NOTICE](NOTICE)
and [credits](AUTHORS.md).
