"""Embeddings and reranking through an OpenAI-compatible gateway (LiteLLM).

Documents are embedded at sync time and cached by content hash, so only
changed documents are sent again. Vectors are L2-normalized float32 blobs; a
search computes cosine similarity by brute force, which stays in the
millisecond range for a few thousand documents.
"""

from __future__ import annotations

import logging
import os

import httpx

from .config import Config, EmbeddingsConfig
from .store import Store

log = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    pass


def _np():
    try:
        import numpy
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise EmbeddingError("embeddings need numpy: pip install 'docmcp[semantic]'") from exc
    return numpy


class Embedder:
    def __init__(self, cfg: Config, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.ecfg: EmbeddingsConfig = cfg.embeddings
        self._transport = transport
        _np()

    def _client(self, timeout: float) -> httpx.Client:
        headers = {"User-Agent": "docmcp"}
        if self.ecfg.api_key_env:
            key = os.environ.get(self.ecfg.api_key_env, "")
            if not key:
                raise EmbeddingError(f"environment variable {self.ecfg.api_key_env} is not set or empty")
            headers["Authorization"] = f"Bearer {key}"
        return httpx.Client(
            base_url=self.ecfg.base_url or "",
            headers=headers,
            timeout=timeout,
            trust_env=False,
            verify=self.cfg.ssl_context(),
            transport=self._transport,
        )

    def embed(self, texts: list[str], timeout: float | None = None) -> list[bytes]:
        np = _np()
        out: list[bytes] = []
        with self._client(timeout or self.ecfg.timeout) as client:
            for start in range(0, len(texts), self.ecfg.batch_size):
                batch = texts[start : start + self.ecfg.batch_size]
                try:
                    resp = client.post("/embeddings", json={"model": self.ecfg.model, "input": batch})
                except httpx.HTTPError as exc:
                    raise EmbeddingError(f"embedding call failed: {exc}") from exc
                if resp.status_code >= 400:
                    raise EmbeddingError(f"embedding call answered HTTP {resp.status_code}: {resp.text[:200]}")
                data = sorted(resp.json().get("data") or [], key=lambda item: item.get("index", 0))
                if len(data) != len(batch):
                    raise EmbeddingError("embedding answer does not match the batch size")
                for item in data:
                    vec = np.asarray(item["embedding"], dtype=np.float32)
                    norm = float(np.linalg.norm(vec))
                    out.append((vec / norm if norm else vec).tobytes())
        return out

    def document_text(self, title: str, owns: str, open_when: str, body: str) -> str:
        head = f"{title}\n{owns}\n{open_when}\n\n"
        return (head + body)[: self.ecfg.max_input_chars]

    def index_missing(self, store: Store) -> int:
        """Embed every document whose content has no vector yet. Returns the count."""
        rows = store.missing_embeddings(self.ecfg.model)
        if not rows:
            return 0
        texts = [self.document_text(r["title"], r["owns"], r["open_when"], r["body"]) for r in rows]
        vectors = self.embed(texts)
        dim = len(vectors[0]) // 4 if vectors else 0
        store.save_embeddings(
            self.ecfg.model, [(r["content_hash"], v, dim) for r, v in zip(rows, vectors, strict=True)]
        )
        store.prune_embeddings(self.ecfg.model)
        return len(rows)

    def query_vector(self, query: str) -> bytes:
        return self.embed([self.ecfg.query_prefix + query], timeout=self.ecfg.query_timeout)[0]

    def similarities(self, query_vec: bytes, rows: list) -> list[tuple[int, float]]:
        """Cosine similarity of the query against stored vectors, best first."""
        np = _np()
        if not rows:
            return []
        q = np.frombuffer(query_vec, dtype=np.float32)
        rows = [r for r in rows if r["dim"] == q.shape[0]]
        if not rows:
            return []
        matrix = np.frombuffer(b"".join(r["vector"] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        scores = matrix @ q
        order = np.argsort(-scores)
        return [(rows[i]["id"], float(scores[i])) for i in order]

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        """Relevance scores for `documents`, in input order."""
        with self._client(self.ecfg.query_timeout) as client:
            try:
                resp = client.post(
                    "/rerank",
                    json={"model": self.ecfg.rerank_model, "query": query, "documents": documents},
                )
            except httpx.HTTPError as exc:
                raise EmbeddingError(f"rerank call failed: {exc}") from exc
        if resp.status_code >= 400:
            raise EmbeddingError(f"rerank call answered HTTP {resp.status_code}")
        scores = [0.0] * len(documents)
        for item in resp.json().get("results") or []:
            scores[int(item["index"])] = float(item.get("relevance_score", 0.0))
        return scores
