# Architecture

docmcp is one Python process: an HTTP server for MCP calls and a background thread that keeps the index in sync with the sources. The index is one SQLite file.

```text
sources (Azure DevOps, GitHub, Confluence, folder)
        │  head(): current revision      fetch(): files at that revision
        ▼
   Syncer ── builds a Snapshot ──► Store (SQLite: corpora, documents, FTS5, embeddings)
        ▲                                   ▲
   Scheduler (cron thread)             Library (list, search, read)
                                            ▲
                               MCP server (FastMCP: tools, /healthz, /readyz)
```

## Modules

| Module | Role |
| --- | --- |
| `config.py` | Pydantic models of the YAML file, validation, secrets from the environment |
| `documents.py` | Frontmatter parsing, title and fallback extraction, path filters, the `Document` and `Snapshot` types |
| `sources/base.py` | HTTP client (proxy, TLS, auth), zip archive reading, snapshot building |
| `sources/azuredevops.py`, `github.py`, `confluence.py`, `local.py` | One class per source type: `head()` and `fetch()` |
| `store.py` | SQLite schema and queries; one transaction per corpus replacement |
| `sync.py` | `Syncer` (sync one source, keep the old index on failure) and `Scheduler` (cron thread) |
| `embeddings.py` | Embedding and rerank calls to the gateway, cosine similarity |
| `search.py` | `Library`: the list, search and read operations, ranking and fusion |
| `server.py` | FastMCP server: tool definitions, call logging, bearer authentication, probes |
| `cli.py` | Command line and JSON logging |

## Synchronization

1. `head()` asks the source for its revision: a commit SHA for Git, a hash of page ids and versions for Confluence, a hash of file contents for a folder.
2. If the revision equals the indexed one, the sync stops. `--force` skips this check.
3. `fetch()` downloads the files at that revision. Git sources download one zip archive of the commit.
4. Files are filtered by `paths` and `exclude`, decoded as UTF-8, and parsed into documents.
5. The corpus is replaced in one transaction: readers see the old corpus or the new one.
6. If any step fails, the transaction does not happen. The old corpus stays served, and its status becomes `error` with the message.

Archive member paths are normalized, and a path that leaves the archive root is dropped.

## Documents

A document is a markdown file. Its fields:

| Field | Source |
| --- | --- |
| `owns`, `open_when`, `type` | Frontmatter. Each line of the block is cut at its first colon. |
| `title` | First level-1 heading, else the file name |
| `theme` | Folder of the file, relative to the matching `paths` entry |
| `trust` | The trust level of its source |
| `frontmatter_ok` | True when the frontmatter is closed, has `owns` and `open-when`, and no unknown or duplicate field |

A document without a usable frontmatter is still indexed: `owns` takes the first paragraph of the body. Repositories that predate the skeleton and Confluence pages are served this way.

The corpus description is the `Subject` section of `MANIFEST.md`. If it is absent or still a `{{FILL:` placeholder, the first paragraph of `README.md` is used.

## Lexical search

The FTS5 table indexes `title`, `owns`, `open_when` and the body, one row per document. The BM25 weights are 3, 5, 4 and 1: a match in the frontmatter outranks a match in the text. The tokenizer is `unicode61 remove_diacritics 2`, without stemming, so accents are ignored in French and English.

The words of the query are quoted and joined with `OR`. FTS5 operators typed in a query are matched as plain words. The score of a `curated` document is multiplied by `search.curated_boost`.

The search returns documents, never fragments. The agent then reads a whole document with `read`.

## Semantic search

When `embeddings.enabled` is true:

- After each sync, documents without a vector are embedded: title, `owns`, `open_when`, then the body, cut at `max_input_chars`. Vectors are stored by content hash, so an unchanged document is never embedded twice. Vectors of deleted content are pruned.
- A search embeds the query with `query_prefix`, computes the cosine similarity against every vector in scope with numpy, and merges the lexical and semantic rankings by reciprocal rank fusion (constant 60).
- If the embedding call fails or times out, the search returns the lexical ranking and reports it in `mode`.
- With `rerank_enabled`, the first `rerank_top_k` fused results are rescored by the `/rerank` endpoint on their title and frontmatter.

Brute-force cosine is used because the corpus is small: a few thousand vectors are compared in milliseconds, and no vector extension is needed in SQLite.

## HTTP server

The MCP endpoint is `/mcp`, Streamable HTTP, stateless, with JSON responses. No session is created, so each request is independent and any replica can answer it. The tools are synchronous functions that FastMCP runs in worker threads; each call opens its own SQLite connection. SQLite runs in WAL mode: reads continue during a sync.
