# Contributing to the OCP Python SDK

Use [issues](https://github.com/optimizationcontextprotocol/python-sdk/issues) for bugs and
feature requests. Include the SDK version, protocol date, Python version and a small example with
synthetic data. For sensitive reports, follow the [security policy](SECURITY.md).

## Local checks

From the repository root, with Python 3.12 or newer and uv installed, run

```sh
uv sync --locked --all-extras
uv run --locked pytest
uv run --locked ruff check
uv run --locked ruff format --check
```

The SDK includes the protocol schemas and example packages. Two additional checks use a
matching specification checkout and skip when it is absent. To enable them, install the
specification's Node dependencies there and set `OCP_SPEC_DIR` to that checkout's absolute path.

## Propose a change

1. Start a branch from `main`. Explain changes to wire compatibility before changing behavior.
2. Keep protocol checks in the shared server and client. Keep transport behavior in the bindings.
3. Add a test that exercises the change. For a protocol rule, link the relevant section of the
   [specification preview](https://preview.optimizationcontextprotocol.io/specification/draft).
4. Sign off commits with `git commit -s` and describe how you tested the change in your pull request.

The [design notes](DESIGN.md) explain how the SDK separates solver behavior from protocol checks.
The [repository guide](AGENTS.md) lists generated files. To refresh those files from a matching
specification checkout, maintainers use `uv run python scripts/sync_spec.py "$OCP_SPEC_DIR"`.
Review the generated diff and run the tests again.

## Publishing a release

The [publish workflow](https://github.com/optimizationcontextprotocol/python-sdk/actions/workflows/publish.yml)
runs manually on `main`. Enter the exact version from `pyproject.toml`. Leave the publish option
unchecked for a rehearsal. It builds the source archive and wheel, checks their metadata, and
tests the installed CLI in a clean environment.

For a release, wait for CI to pass on the same commit, then run the workflow with publishing
enabled. Only the upload job can request a short-lived identity token. PyPI must trust
`optimizationcontextprotocol/python-sdk`, workflow `publish.yml`, environment `pypi`.
Verify the files on PyPI against the workflow summary and test a fresh installation.
