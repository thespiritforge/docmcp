import json

import httpx
import numpy as np

from docmcp.embeddings import Embedder
from docmcp.search import Library
from docmcp.sync import Syncer

TOPICS = {"key": 0, "credential": 0, "access": 0, "deploy": 1, "production": 1, "logger": 2, "log": 2}


def fake_vector(text: str) -> list[float]:
    vec = np.zeros(4)
    for word, axis in TOPICS.items():
        if word in text.lower():
            vec[axis] += 1
    vec[3] = 0.01
    return vec.tolist()


def make_transport(state):
    def handler(request: httpx.Request) -> httpx.Response:
        if state.get("down"):
            return httpx.Response(503)
        body = json.loads(request.content)
        if request.url.path.endswith("/rerank"):
            results = [
                {"index": i, "relevance_score": 1.0 if "request" in doc.lower() else 0.1}
                for i, doc in enumerate(body["documents"])
            ]
            return httpx.Response(200, json={"results": results})
        state.setdefault("calls", []).append(len(body["input"]))
        data = [{"index": i, "embedding": fake_vector(t)} for i, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": data})

    return httpx.MockTransport(handler)


def setup(synced, state):
    cfg, store, _, _ = synced
    cfg.embeddings.enabled = True
    cfg.embeddings.base_url = "http://litellm.local/v1"
    cfg.embeddings.rerank_top_k = 10
    embedder = Embedder(cfg, transport=make_transport(state))
    return cfg, store, embedder


def test_hybrid_finds_synonym(synced):
    state = {}
    cfg, store, embedder = setup(synced, state)
    assert embedder.index_missing(store) == 6
    assert embedder.index_missing(store) == 0  # cached by content hash
    library = Library(cfg, store, embedder)
    out = library.search("credential")  # no lexical match for this word
    assert out["mode"] == "hybrid"
    top2 = {r["path"] for r in out["results"][:2]}
    assert "doc/gateway/request-key.md" in top2  # both key documents share the fake vector


def test_falls_back_to_lexical(synced):
    state = {}
    cfg, store, embedder = setup(synced, state)
    embedder.index_missing(store)
    state["down"] = True
    out = Library(cfg, store, embedder).search("virtual key")
    assert out["mode"].startswith("lexical")
    assert out["results"][0]["path"] == "doc/gateway/request-key.md"


def test_sync_embeds_only_changed_documents(synced, corpus_dir):
    state = {}
    cfg, store, embedder = setup(synced, state)
    embedder.index_missing(store)
    state["calls"].clear()
    (corpus_dir / "doc/gateway/new.md").write_text("---\nowns: x.\nopen-when: y.\n---\n# New\n", encoding="utf-8")
    Syncer(cfg, store, embedder).sync(cfg.source("platform-doc"))
    assert sum(state["calls"]) == 1


def test_rerank_reorders_top_results(synced):
    state = {}
    cfg, store, embedder = setup(synced, state)
    cfg.embeddings.rerank_enabled = True
    embedder.index_missing(store)
    out = Library(cfg, store, embedder).search("credential")
    assert out["mode"] == "hybrid + rerank"
    assert out["results"][0]["path"] == "doc/gateway/request-key.md"


def test_vectors_are_normalized(synced):
    cfg, store, embedder = setup(synced, {})
    vec = np.frombuffer(embedder.embed(["key deploy"])[0], dtype=np.float32)
    assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-5
