# docmcp

docmcp gives AI agents access to documentation over MCP. It fetches documentation corpora from their sources, indexes them in SQLite, and serves them through three read-only tools: `list`, `search` and `read`.

A corpus is one of:

- a Git repository created from the documentation skeleton: `MANIFEST.md`, a `doc/` folder, and a frontmatter with `owns` and `open-when` in every document;
- any other Git repository that holds markdown files;
- a Confluence Data Center page tree, converted to markdown;
- a local folder.

Git repositories come from Azure DevOps (Services or Server) or GitHub. Only the corpora listed in the configuration are served.

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list` | none | Every corpus: name, description, trust level, document count, revision, sync status |
| `list` | `corpus`, optional `theme` | The themes (folders) of the corpus and, for each document, its path, title, `owns`, `open_when` and size |
| `search` | `query`, optional `corpus` (list), `type`, `limit` | Ranked documents from all corpora: corpus, path, title, `owns`, `open_when`, trust, score, snippet |
| `read` | `corpus`, `path` | The whole document, never truncated, with its source URL, revision (commit) and revision date |

The server instructions tell the agent to search, read the relevant documents in full, and cite the corpus and path of what it used.

## Quick start with Podman

```sh
podman compose up --build -d
python scripts/smoke_test.py --url http://localhost:8080/mcp --token local-dev-token
```

This builds the image and serves the example corpus of [`examples/example_doc`](examples/example_doc) on `http://localhost:8080/mcp`. The smoke test lists the tools, searches, and reads a document. It needs the `fastmcp` package: run it from the virtual environment of the next section.

To build behind internal mirrors, set `BASE_IMAGE` and `PIP_INDEX_URL` in the environment before `podman compose up`. Without Compose:

```sh
podman build -t docmcp:local .
podman run --rm -p 127.0.0.1:8080:8080 -e DOCMCP_TOKEN=local-dev-token \
  -v ./examples/docmcp.local.yaml:/etc/docmcp/docmcp.yaml:ro,Z \
  -v ./examples/example_doc:/corpus/example_doc:ro,Z \
  docmcp:local
```

## Quick start with Python

Python 3.11 or later.

```sh
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp docmcp.example.yaml docmcp.yaml        # then edit the sources
export DOCMCP_TOKEN=local-dev-token ADO_PAT=...
.venv/bin/docmcp check-config
.venv/bin/docmcp sync
.venv/bin/docmcp search "request a key"
.venv/bin/docmcp serve
```

On Windows the executables are in `.venv\Scripts\`.

| Command | Effect |
| --- | --- |
| `docmcp serve [--transport http\|stdio] [--no-initial-sync]` | Run the server and the sync scheduler |
| `docmcp sync [--source NAME] [--force]` | Sync now; `--force` reindexes even if the revision did not change |
| `docmcp list [CORPUS] [--theme THEME]` | Same output as the `list` tool |
| `docmcp search QUERY [--corpus C] [--type T] [--limit N]` | Same output as the `search` tool |
| `docmcp read CORPUS PATH` | Print the document |
| `docmcp check-config` | Validate the configuration and exit |

The configuration file is found in this order: `--config`, `$DOCMCP_CONFIG`, `./docmcp.yaml`, `/etc/docmcp/docmcp.yaml`.

## Connect an agent

Through the LiteLLM MCP gateway: see [Operations](docs/operations.md#litellm-mcp-gateway).

Directly from OpenCode, for local tests, in `opencode.json`:

```json
{
  "mcp": {
    "docmcp": {
      "type": "remote",
      "url": "http://localhost:8080/mcp",
      "oauth": false,
      "headers": { "Authorization": "Bearer {env:DOCMCP_TOKEN}" }
    }
  }
}
```

Recent OpenCode versions nest the servers under `mcp.servers`; check the documentation of the installed version.

## Documentation

| Document | Content |
| --- | --- |
| [Configuration](docs/configuration.md) | Every key of `docmcp.yaml`, with defaults |
| [Architecture](docs/architecture.md) | Modules, indexing, ranking, semantic search |
| [Operations](docs/operations.md) | OpenShift deployment, replicas, LiteLLM gateway, logs, troubleshooting |
| [Development](docs/development.md) | Tests, lint, dependency lock, adding a source type |
| [AGENTS.md](AGENTS.md) | Rules for coding agents that maintain this repository |
