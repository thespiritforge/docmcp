# AGENTS.md

docmcp is an MCP server, written in Python with FastMCP, that serves documentation corpora to AI agents through three read-only tools: `list`, `search`, `read`. Start with [README.md](README.md), then [docs/architecture.md](docs/architecture.md).

## Always

- Never invent a fact about the environment: a URL, a project name, a version. If information is missing, ask.
- Never write a secret value in a file, a test, a log or a commit. Configuration files name environment variables (`*_env` keys).
- Do not create a pull request. Commit on the current branch only when asked.
- Do not add a dependency without asking. Every new package has to pass the security scan before production.
- The operating system can be Windows, macOS or Linux. Use Python for scripts; do not add shell scripts.
- Code, comments, documentation and commit messages are in English.

## Commands

Set up once:

```text
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

On Windows the executables are in `.venv\Scripts\`.

Before every commit, all four must pass:

```text
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
.venv/bin/mypy
.venv/bin/python -m pytest
```

Run the server locally in a container and test it end to end:

```text
podman compose up --build -d
.venv/bin/python scripts/smoke_test.py --url http://localhost:8080/mcp --token local-dev-token
podman compose logs docmcp
podman compose down
```

Run it without a container:

```text
.venv/bin/docmcp --config examples/docmcp.dev.yaml serve
```

## Layout

| Path | Content |
| --- | --- |
| `src/docmcp/` | The package; one module per concern, listed in [docs/architecture.md](docs/architecture.md) |
| `src/docmcp/sources/` | One module per source type |
| `tests/` | Unit and integration tests, no network |
| `scripts/smoke_test.py` | End-to-end check of a running server |
| `examples/` | Example corpus and local configurations |
| `deploy/openshift.yaml` | OpenShift manifests |
| `docs/` | Configuration reference, architecture, operations, development |

## Rules for changes

1. Read the module and its tests before changing it.
2. Every behaviour change comes with a test. A bug fix starts with a test that fails.
3. Tests use no network: mock HTTP with `httpx.MockTransport`.
4. The tool names, arguments and result fields are a contract with the agents that use the server. Add fields; do not rename or remove one without an explicit decision.
5. The target is OpenShift with several independent replicas. Keep the server stateless: no session, no in-memory state shared between requests, no file written outside `data_dir`. The container runs with a read-only root filesystem and an arbitrary UID.
6. A failed sync must leave the previous index served.
7. After a dependency change, regenerate `requirements.lock` as [docs/development.md](docs/development.md) describes.
8. Update the documentation in the same change: `docs/configuration.md` for a configuration key, `docs/operations.md` for a deployment or log change, `README.md` for a command.
9. Do not weaken a check, skip a test or change the lint rules to make a change pass.

## Use the running server as an MCP server

With the local container running, an agent can connect to `http://localhost:8080/mcp` with the header `Authorization: Bearer local-dev-token`. The OpenCode configuration is in [README.md](README.md#connect-an-agent). The tools then appear as `docmcp_list`, `docmcp_search` and `docmcp_read`, or under the prefix the client applies.
