---
owns: how an application calls a model through the gateway.
open-when: writing or debugging code that calls a model.
---

# Call a model

The gateway exposes an OpenAI-compatible API. An application sends its virtual key in the `Authorization: Bearer` header. To get a key, see [Request a virtual key](request-key.md).

## Errors

| Status | Meaning | Action |
| --- | --- | --- |
| `401` | The key is missing or unknown. | Check the header and the key. |
| `403` | The key is not granted this model. | Ask for the model in the `AI-RUN` queue. |
| `429` | The rate limit of the key is reached. | Retry with backoff. |

A call that cannot be traced is refused: the gateway answers `503` when the audit store is unavailable.
