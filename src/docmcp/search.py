"""The list, search and read operations behind the MCP tools."""

from __future__ import annotations

import difflib
import logging
import re
from typing import Any

from .config import Config
from .embeddings import Embedder, EmbeddingError
from .store import Store

log = logging.getLogger(__name__)

RRF_K = 60
CANDIDATES = 50
WORD_RE = re.compile(r"\w+", re.UNICODE)


class NotFound(LookupError):
    pass


def fts_query(text: str) -> str:
    """Quote every word and join them with OR: operators typed by the caller stay literal."""
    words = WORD_RE.findall(text)
    return " OR ".join(f'"{w}"' for w in words)


def _doc_summary(row: Any) -> dict[str, Any]:
    out = {
        "corpus": row["corpus"],
        "path": row["path"],
        "title": row["title"],
        "owns": row["owns"],
        "open_when": row["open_when"],
        "size_chars": row["size_chars"],
        "trust": row["trust"],
    }
    if row["doc_type"]:
        out["type"] = row["doc_type"]
    return out


class Library:
    def __init__(self, cfg: Config, store: Store, embedder: Embedder | None = None):
        self.cfg = cfg
        self.store = store
        self.embedder = embedder

    # -- list -----------------------------------------------------------------
    def list_corpora(self) -> dict[str, Any]:
        corpora = []
        for row in self.store.corpora():
            item = {
                "corpus": row["name"],
                "description": row["description"] or "",
                "trust": row["trust"],
                "documents": row["doc_count"],
                "revision": row["revision"],
                "revision_date": row["revision_date"],
                "synced_at": row["synced_at"],
                "status": row["status"],
            }
            if row["error"]:
                item["error"] = row["error"]
            corpora.append(item)
        return {"corpora": corpora}

    def list_corpus(self, corpus: str, theme: str = "") -> dict[str, Any]:
        info = self.store.corpus(corpus)
        if info is None:
            raise NotFound(self._unknown_corpus(corpus))
        themes: dict[str, list[dict[str, Any]]] = {}
        for row in self.store.documents(corpus, theme):
            doc = _doc_summary(row)
            del doc["corpus"], doc["trust"]
            themes.setdefault(row["theme"], []).append(doc)
        return {
            "corpus": corpus,
            "description": info["description"] or "",
            "trust": info["trust"],
            "revision": info["revision"],
            "revision_date": info["revision_date"],
            "themes": [{"theme": name or "(root)", "documents": docs} for name, docs in sorted(themes.items())],
        }

    # -- search ---------------------------------------------------------------
    def search(
        self,
        query: str,
        corpus: str | list[str] | None = None,
        doc_type: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        scfg = self.cfg.search
        limit = max(1, min(limit or scfg.default_limit, scfg.max_limit))
        corpora = [corpus] if isinstance(corpus, str) else (list(corpus) if corpus else None)
        if corpora:
            unknown = [c for c in corpora if self.store.corpus(c) is None]
            if unknown:
                raise NotFound(self._unknown_corpus(unknown[0]))
        q = fts_query(query)
        if not q:
            raise ValueError("the query has no searchable word")
        lexical = self.store.lexical(q, corpora, doc_type or None, CANDIDATES, scfg.snippet_tokens)
        mode = "lexical"
        ranked: list[tuple[int, float]]
        # bm25() is lower-is-better; turn it into higher-is-better and favour curated content.
        lex_scores = {r["id"]: -r["score"] * (scfg.curated_boost if r["trust"] == "curated" else 1.0) for r in lexical}
        lex_order = sorted(lex_scores, key=lambda i: lex_scores[i], reverse=True)
        snippets = {r["id"]: r["snippet"] for r in lexical}
        ranked = [(i, lex_scores[i]) for i in lex_order]

        if self.embedder is not None:
            try:
                ranked = self._hybrid(query, lex_order, corpora, doc_type)
                mode = "hybrid"
            except EmbeddingError as exc:
                log.warning("semantic search unavailable, lexical results only: %s", exc)
                mode = "lexical (semantic search unavailable)"

        ranked = ranked[: max(limit, self.cfg.embeddings.rerank_top_k if mode == "hybrid" else limit)]
        rows = self.store.documents_by_ids([i for i, _ in ranked])
        if mode == "hybrid" and self.cfg.embeddings.rerank_enabled and self.embedder is not None:
            try:
                texts = [f"{rows[i]['title']}\n{rows[i]['owns']}\n{rows[i]['open_when']}" for i, _ in ranked]
                scores = self.embedder.rerank(query, texts)
                ranked = sorted(((i, s) for (i, _), s in zip(ranked, scores, strict=True)), key=lambda x: -x[1])
                mode = "hybrid + rerank"
            except EmbeddingError as exc:
                log.warning("rerank unavailable: %s", exc)
        results = []
        for doc_id, score in ranked[:limit]:
            row = rows[doc_id]
            item = _doc_summary(row)
            item["score"] = float(f"{score:.4g}")
            item["snippet"] = snippets.get(doc_id) or _head(row["head"])
            results.append(item)
        return {"query": query, "mode": mode, "results": results}

    def _hybrid(self, query: str, lex_order: list[int], corpora, doc_type) -> list[tuple[int, float]]:
        assert self.embedder is not None
        qvec = self.embedder.query_vector(query)
        sem = self.embedder.similarities(qvec, self.store.vectors(self.cfg.embeddings.model, corpora, doc_type))
        sem_order = [i for i, _ in sem[:CANDIDATES]]
        fused: dict[int, float] = {}
        for order in (lex_order, sem_order):
            for rank, doc_id in enumerate(order):
                fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (RRF_K + rank + 1)
        return sorted(fused.items(), key=lambda x: -x[1])

    # -- read -----------------------------------------------------------------
    def read(self, corpus: str, path: str) -> dict[str, Any]:
        info = self.store.corpus(corpus)
        if info is None:
            raise NotFound(self._unknown_corpus(corpus))
        path = path.strip().lstrip("/")
        row = self.store.document(corpus, path)
        if row is None:
            known = [p for _, p in self.store.paths(corpus)]
            close = difflib.get_close_matches(path, known, n=3, cutoff=0.4)
            hint = f" Close matches: {', '.join(close)}." if close else ""
            raise NotFound(f"no document {path!r} in corpus {corpus!r}.{hint} Use search or list to find a path.")
        out = _doc_summary(row)
        out.update(
            {
                "theme": row["theme"],
                "url": row["url"],
                "revision": info["revision"],
                "revision_date": info["revision_date"],
                "frontmatter_ok": bool(row["frontmatter_ok"]),
                "content": row["body"],
            }
        )
        return out

    def _unknown_corpus(self, corpus: str) -> str:
        names = [r["name"] for r in self.store.corpora()]
        return f"unknown corpus {corpus!r}. Known corpora: {', '.join(names) or 'none'}."


def _head(text: str | None) -> str:
    if not text:
        return ""
    text = " ".join(text.split())
    return text[:300] + ("…" if len(text) > 300 else "")
