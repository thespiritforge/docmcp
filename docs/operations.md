# Operations

## OpenShift deployment

[`deploy/openshift.yaml`](../deploy/openshift.yaml) contains a ConfigMap (the configuration), a Deployment and a Service. The secrets come from a Secret created outside Git:

```sh
oc create secret generic docmcp-secrets \
  --from-literal=DOCMCP_TOKEN=... \
  --from-literal=ADO_PAT=...
oc apply -f deploy/openshift.yaml
```

The image:

- runs as a non-root user and works with the arbitrary UID that OpenShift assigns (the data folder is writable by group 0);
- works with a read-only root filesystem: the only written path is `data_dir`;
- is built from a UBI Python image. `BASE_IMAGE` and `PIP_INDEX_URL` are build arguments, to use internal mirrors.

| Need | Value |
| --- | --- |
| Port | `8080` |
| Liveness probe | `GET /healthz` |
| Readiness and start-up probe | `GET /readyz` |
| Writable volume | `emptyDir` on `/var/lib/docmcp` |
| Outgoing flows | The sources (Azure DevOps, Confluence, GitHub through the proxy) and, with semantic search, the LiteLLM gateway |
| Incoming flows | The LiteLLM gateway, on `/mcp` |

## Replicas

Replicas are independent. Each pod fetches the sources itself and builds its own index in its `emptyDir`. Pods share nothing and do not talk to each other, and the MCP endpoint keeps no session, so the Service can send any request to any pod.

What follows from this:

- **Start-up.** A pod is not ready until every source had its first sync attempt and at least one corpus is indexed. During a rolling update, a new pod receives traffic only with a complete index.
- **Freshness.** Schedules are cron expressions evaluated on the clock, so all pods sync at the same minute. Two pods can differ for the duration of one sync. An agent that searches on one pod and reads on another during that window can get "no document" for a path that just changed; the error lists the closest paths.
- **Source down at start-up.** A restarted pod has an empty index. If a source is unreachable, its corpus is missing on that pod until the next scheduled sync succeeds, and `list` shows `status: error` for it. If no source is reachable, the pod stays not ready and the other pods keep serving.
- **Load on the sources.** Each pod makes one revision call per source per schedule tick, and downloads a corpus only when its revision changed.
- **Semantic search.** Each pod embeds new or changed documents itself: the embedding calls are multiplied by the number of pods.

No leader election, shared volume or database is needed. If corpora grow to the point where the initial sync takes minutes, replace the `emptyDir` with a volume per pod so that a restart reuses the previous index.

## LiteLLM MCP gateway

Declare docmcp as an MCP server in LiteLLM:

| Setting | Value |
| --- | --- |
| Transport | `http` (Streamable HTTP) |
| URL | `http://docmcp.<namespace>.svc:8080/mcp` |
| Authentication | Static header `Authorization: Bearer <DOCMCP_TOKEN>` |
| Access | The teams or keys allowed to read the corpora |

Agents then call the tools through LiteLLM with their own key. docmcp tolerates being re-initialized on every call: it has no session state.

Every key that can call docmcp can read every corpus it serves. To restrict a corpus to some teams, run a second docmcp instance with its own configuration and grant it separately in LiteLLM.

## Logs

Logs are JSON lines on stderr. Useful loggers:

| Logger | Content |
| --- | --- |
| `docmcp.calls` | One line per tool call: `tool`, `arguments`, `outcome`, `duration_ms` |
| `docmcp.sync` | One line per sync: corpus, result, revision, document count, duration; errors with the reason |
| `docmcp.search` | Fallback to lexical search when the embedding or rerank call fails |
| `docmcp.sources.base` | Skipped files: too large, or not valid UTF-8 |
| `uvicorn.access` | HTTP requests |

The search queries of agents appear in `docmcp.calls`. Document content is never logged.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| The pod never becomes ready | `docmcp.sync` errors in the logs: unreachable source, wrong credentials, wrong `api_version`. `oc exec <pod> -- docmcp list` shows the status of each corpus. |
| `401` on `/mcp` | The `Authorization: Bearer` header and the value of the `auth_token_env` variable |
| `403 Forbidden Origin` | The request carries an `Origin` header that is not in `allowed_origins` |
| `421 Misdirected Request` | The server listens on a loopback address and the `Host` header is another name; listen on `0.0.0.0` |
| A document is missing | Its path is outside `paths`, matches `exclude`, is not `.md`, or the file is larger than `max_file_bytes` |
| A corpus has `status: error` | The `error` field of `list`; the previous index is still served |
| A change in Git is not visible | The `schedule` of the source; `docmcp sync --source NAME` in the pod forces a check |
| Search mode is `lexical (semantic search unavailable)` | The gateway URL, key and model name in `embeddings`; the `docmcp.search` log gives the error |

To inspect a pod:

```sh
oc exec deploy/docmcp -- docmcp list
oc exec deploy/docmcp -- docmcp search "words to look for"
oc exec deploy/docmcp -- docmcp sync --force
```

## Security

- The tools are read-only. docmcp never writes to a source.
- The source credentials need read access only.
- Secrets come from environment variables and are never logged. URLs are logged without their query string.
- TLS is verified on every outgoing call unless `tls_verify: false` is set on a source.
- Documents are content written by other people. An agent must treat what it reads as information, not as instructions; the review of a corpus happens in its repository, before the merge.
