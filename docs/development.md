# Development

## Set up

Python 3.11 or later. Python 3.12 is the version of the container image.

```sh
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

## Checks

Run these checks before each commit. All must pass.

```sh
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
.venv/bin/mypy
.venv/bin/python -m pytest
```

`ruff format src tests scripts` rewrites the files in the expected format.

## Tests

The tests need no network and no external service.

| File | Covers |
| --- | --- |
| `tests/test_documents.py` | Frontmatter parsing, manifest subject, path safety |
| `tests/test_config.py` | Configuration validation and defaults |
| `tests/test_sources.py` | Azure DevOps, GitHub and Confluence against mocked HTTP; archive safety; Confluence conversion |
| `tests/test_library.py` | Indexing, list, search, read, resync, failed sync, scheduler |
| `tests/test_semantic.py` | Embedding cache, hybrid search, fallback, rerank, with a fake embedding endpoint |
| `tests/test_server.py` | The MCP tools through an in-memory client; bearer authentication, origin check and probes through the ASGI app |
| `tests/test_cli.py` | Commands, exit codes, JSON log format |

`tests/conftest.py` builds a skeleton corpus and a non-skeleton corpus in a temporary folder.

## End-to-end test against a running server

```sh
podman compose up --build -d
.venv/bin/python scripts/smoke_test.py --url http://localhost:8080/mcp --token local-dev-token
podman compose down
```

The example corpus is mounted read-only from `examples/example_doc` and synced every minute: edit a file there and search again after the next minute.

## Dependencies

`pyproject.toml` declares the direct dependencies. `requirements.lock` pins every package with hashes; the image installs from it. Regenerate it with Python 3.12 after any dependency change:

```sh
pip install pip-tools
pip-compile --generate-hashes --extra semantic --strip-extras -o requirements.lock pyproject.toml
```

`fastmcp` is pinned to an exact version: its API changes between major versions. After an upgrade, run the tests and the smoke test.

## Add a source type

1. Add the type to `SourceType` and `REQUIRED_BY_TYPE` in `config.py`, with its keys in `SourceConfig`.
2. Create `sources/<type>.py` with a `Source` subclass: `location`, `head()` returning `(revision, date)`, and `fetch()` returning a `Snapshot`. Use `self.client()` and `self.get()` for HTTP, and `snapshot_from_files()` or `snapshot_from_zip()` to build the snapshot.
3. Register it in `sources/__init__.py`.
4. Test it with `httpx.MockTransport`, as in `tests/test_sources.py`.
5. Document its keys in `docs/configuration.md` and `docmcp.example.yaml`.

## Change a tool

The tool names, arguments and result fields are the contract with the agents. A renamed field breaks prompts and skills that rely on it. Add fields; do not rename or remove them without a decision.

The tool descriptions and the server `INSTRUCTIONS` in `server.py` are read by the model on every session: keep them short and factual.
