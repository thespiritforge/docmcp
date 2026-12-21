import pytest

from docmcp.search import NotFound


def test_skeleton_indexing(synced):
    _, store, library, _ = synced
    paths = [r["path"] for r in store.documents("platform-doc")]
    assert "doc/README.md" not in paths  # generated index excluded
    assert not any(p.startswith("tmp/") for p in paths)
    assert "doc/gateway/request-key.md" in paths


def test_list_corpora_uses_manifest_and_readme(synced):
    corpora = {c["corpus"]: c for c in synced[2].list_corpora()["corpora"]}
    assert corpora["platform-doc"]["description"].startswith("The AI platform")
    assert corpora["python-guide"]["description"] == "Shared Python practices of the bank."
    assert corpora["platform-doc"]["documents"] == 4
    assert corpora["platform-doc"]["status"] == "ok"


def test_list_corpus_themes(synced):
    out = synced[2].list_corpus("platform-doc")
    themes = {t["theme"]: t["documents"] for t in out["themes"]}
    assert set(themes) == {"(root)", "gateway"}
    doc = next(d for d in themes["gateway"] if d["path"].endswith("request-key.md"))
    assert doc["owns"].startswith("how a team requests")
    assert doc["size_chars"] > 0
    only = synced[2].list_corpus("platform-doc", theme="gateway")
    assert [t["theme"] for t in only["themes"]] == ["gateway"]


def test_search_ranks_frontmatter(synced):
    out = synced[2].search("virtual key use case")
    assert out["mode"] == "lexical"
    assert out["results"][0]["path"] == "doc/gateway/request-key.md"
    assert out["results"][0]["open_when"] == "before calling a model for a new use case."


def test_search_french_without_accents(synced):
    out = synced[2].search("deploiement modele production")
    assert out["results"][0]["path"] == "doc/gateway/deploiement.md"


def test_search_filters_and_operators(synced):
    library = synced[2]
    out = library.search("logger", corpus=["python-guide"])
    assert [r["corpus"] for r in out["results"]] == ["python-guide"]
    assert library.search('key" OR NEAR(* -', limit=2)["results"]  # FTS syntax is matched literally
    with pytest.raises(NotFound):
        library.search("key", corpus=["nope"])
    with pytest.raises(ValueError):
        library.search("  ?! ")


def test_non_skeleton_fallbacks(synced):
    doc = synced[2].read("python-guide", "guide/logging.md")
    assert doc["owns"] == "Use the bank logger for every application log."
    assert doc["frontmatter_ok"] is False
    assert doc["title"] == "Logging guide"


def test_read_full_document(synced):
    doc = synced[2].read("platform-doc", "/doc/gateway/request-key.md")
    assert doc["content"].startswith("# Request a key")
    assert "AI-RUN" in doc["content"]
    assert doc["revision"] and doc["frontmatter_ok"]


def test_read_suggests_close_paths(synced):
    with pytest.raises(NotFound, match="request-key.md"):
        synced[2].read("platform-doc", "doc/gateway/request-keys.md")


def test_resync_unchanged_then_changed(synced, corpus_dir):
    cfg, store, library, syncer = synced
    src = cfg.source("platform-doc")
    assert syncer.sync(src).status == "unchanged"
    (corpus_dir / "doc/gateway/new.md").write_text("---\nowns: x.\nopen-when: y.\n---\n# New\n", encoding="utf-8")
    assert syncer.sync(src).status == "updated"
    assert store.corpus("platform-doc")["doc_count"] == 5


def test_failed_sync_keeps_previous_index(synced, corpus_dir):
    import shutil

    cfg, store, library, syncer = synced
    shutil.rmtree(corpus_dir)
    result = syncer.sync(cfg.source("platform-doc"), force=True)
    assert result.status == "error"
    info = store.corpus("platform-doc")
    assert info["status"] == "error" and info["doc_count"] == 4
    assert library.search("virtual key")["results"]


def test_removed_source_is_forgotten(synced):
    cfg, store, _, _ = synced
    from docmcp.sync import Syncer

    cfg.sources = [s for s in cfg.sources if s.name != "python-guide"]
    Syncer(cfg, store).register_all()
    assert store.corpus("python-guide") is None
    assert all(c == "platform-doc" for c, _ in store.paths())


def test_scheduler_initial_sync_then_stop(cfg):
    from docmcp.store import Store
    from docmcp.sync import Scheduler, Syncer

    cfg.sources[0].schedule = "0 0 1 1 *"
    store = Store(cfg.db_path)
    syncer = Syncer(cfg, store)
    syncer.register_all()
    scheduler = Scheduler(syncer)
    assert not scheduler.initial_done.is_set()
    scheduler.start()
    assert scheduler.initial_done.wait(timeout=10)
    scheduler.stop()
    scheduler.join(timeout=2)
    assert not scheduler.is_alive()
    assert store.corpus("platform-doc")["doc_count"] == 4
    assert store.corpus("python-guide")["synced_at"]
