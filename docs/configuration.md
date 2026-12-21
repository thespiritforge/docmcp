# Configuration

docmcp reads one YAML file. [`docmcp.example.yaml`](../docmcp.example.yaml) is a commented example. An unknown key, a missing required key or an invalid value stops the start-up with a message that names the key. `docmcp check-config` runs the same validation.

Secrets are never written in the file. Keys that end with `_env` hold the name of an environment variable; the secret is the value of that variable.

## Top level

| Key | Default | Meaning |
| --- | --- | --- |
| `data_dir` | `data` | Folder of the SQLite index (`docmcp.db`) |
| `listen.host` | `0.0.0.0` | Listening address |
| `listen.port` | `8080` | Listening port |
| `auth_token_env` | none | Variable that holds the bearer token required on `/mcp`. Without it the endpoint is open. If set and the variable is empty, the server does not start. |
| `allowed_origins` | none | Browser origins accepted besides same-origin requests. Requests without an `Origin` header are always accepted. |
| `max_request_body_size` | `1048576` | Maximum size of an HTTP request body, in bytes |
| `proxy.http`, `proxy.https` | none | HTTP proxy used by the sources that have `proxy: true` |
| `ca_bundle` | none | CA bundle file used to verify TLS on outgoing calls |
| `max_file_bytes` | `1048576` | A source file larger than this is skipped and logged |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `search` | see below | Search settings |
| `embeddings` | see below | Semantic search settings |
| `sources` | empty | The corpora to serve |

Proxy variables of the environment (`HTTPS_PROXY`, ...) are ignored: only the `proxy` section routes calls through a proxy.

## `search`

| Key | Default | Meaning |
| --- | --- | --- |
| `default_limit` | `10` | Results returned when the caller gives no `limit` |
| `max_limit` | `50` | Upper bound of `limit` |
| `snippet_tokens` | `24` | Length of the snippet, in words (1 to 64) |
| `curated_boost` | `1.2` | Factor applied to the lexical score of `curated` documents |

## `embeddings`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Turns semantic search on |
| `base_url` | none | OpenAI-compatible API root, for example `https://litellm.example.lu/v1`. Required when enabled. |
| `api_key_env` | none | Variable that holds the API key |
| `model` | `qwen3-embedding` | Embedding model name on the gateway |
| `batch_size` | `16` | Documents per embedding call |
| `timeout` | `30` | Timeout of an indexing call, in seconds |
| `query_timeout` | `5` | Timeout of a query-time call, in seconds. Past it, the search answers with lexical results. |
| `max_input_chars` | `8000` | Characters of a document sent to the model |
| `query_prefix` | Qwen3 instruction | Text put before the query. Documents get no prefix. |
| `rerank_enabled` | `false` | Sends the top results to `/rerank` |
| `rerank_model` | `qwen3-reranker` | Reranker model name |
| `rerank_top_k` | `30` | Results sent to the reranker |

## `sources`

Common keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `name` | required | Corpus name seen by the agents. Lowercase letters, digits, `.`, `_`, `-`. Unique. |
| `type` | required | `azure-devops`, `github`, `confluence` or `local` |
| `description` | from the corpus | Overrides the description shown by `list`. By default: the `Subject` section of `MANIFEST.md`, else the first paragraph of `README.md`. |
| `schedule` | none | Cron expression, in server local time. Without it the source is synced at start-up only. |
| `trust` | `curated` (`converted` for Confluence) | `curated` or `converted` |
| `proxy` | `true` | Use the global proxy for this source |
| `auth.type` | `none` | `none`, `bearer` (`token_env`) or `basic` (`username_env` optional, `password_env`) |
| `ca_bundle` | global | CA bundle for this source |
| `tls_verify` | `true` | `false` disables TLS verification for this source |
| `paths` | `["doc/"]` (all pages for Confluence) | Folders to index. `["/"]` indexes the whole repository. |
| `exclude` | `["doc/README.md"]` | Files or folders left out. `tmp/` is always left out. |

### `azure-devops`

| Key | Default | Meaning |
| --- | --- | --- |
| `base_url` | required | Organization or collection URL: `https://dev.azure.com/org` or `https://tfs.example.lu/tfs/DefaultCollection` |
| `project` | required | Team project |
| `repo` | required | Git repository name |
| `ref` | `main` | Branch; `refs/heads/main` is accepted |
| `api_version` | `7.0` | REST API version. Azure DevOps Server 2022 accepts `7.0`; older servers need a lower value. |
| `web_url` | derived | Base of the links returned by `read` |

Authentication with a personal access token: `auth: {type: basic, password_env: ADO_PAT}`. The token needs read access to code.

### `github`

| Key | Default | Meaning |
| --- | --- | --- |
| `slug` | required | `owner/repository` |
| `ref` | `main` | Branch, tag or commit |
| `base_url` | `https://api.github.com` | API root; `https://<host>/api/v3` for GitHub Enterprise Server |
| `web_url` | `https://github.com/<slug>` | Base of the links returned by `read` |

A public repository needs no `auth`. Unauthenticated calls to `api.github.com` are rate limited per IP address: behind a shared proxy, set a token.

### `confluence`

| Key | Default | Meaning |
| --- | --- | --- |
| `base_url` | required | Confluence URL, with its context path if it has one |
| `space` | required | Space key |
| `page_id` | required | Id of the root page |
| `depth` | `-1` | Levels of descendants: `0` is the root page only, `-1` is no limit |

Authentication with a personal access token: `auth: {type: bearer, token_env: CONFLUENCE_PAT}`.

### `local`

| Key | Default | Meaning |
| --- | --- | --- |
| `path` | required | Folder on disk; `~` is expanded |
