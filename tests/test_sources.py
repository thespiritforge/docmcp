import httpx
import pytest

from docmcp.config import config_from_dict
from docmcp.sources import SourceError, make_source
from docmcp.sources.confluence import storage_to_markdown

from .conftest import DOCS, make_zip


def _cfg(tmp_path, source):
    return config_from_dict({"data_dir": str(tmp_path), "sources": [source]})


def test_azure_devops_head_and_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("ADO_PAT", "secret-pat")
    cfg = _cfg(
        tmp_path,
        {
            "name": "platform-doc",
            "type": "azure-devops",
            "base_url": "https://tfs.example.lu/tfs/Collection/",
            "project": "AI Platform",
            "repo": "platform_doc",
            "ref": "refs/heads/main",
            "auth": {"type": "basic", "password_env": "ADO_PAT"},
        },
    )
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["Authorization"].startswith("Basic ")
        assert "/AI%20Platform/_apis/git/repositories/platform_doc/" in str(request.url)
        if request.url.path.endswith("/commits"):
            assert request.url.params["searchCriteria.itemVersion.version"] == "main"
            return httpx.Response(
                200, json={"value": [{"commitId": "abc123", "committer": {"date": "2026-12-01T10:00:00Z"}}]}
            )
        assert request.url.params["versionDescriptor.version"] == "abc123"
        return httpx.Response(200, content=make_zip(DOCS))

    src = make_source(cfg, cfg.sources[0])
    src._transport = httpx.MockTransport(handler)
    rev, date = src.head()
    snap = src.fetch(rev, date)
    assert rev == "abc123" and date == "2026-12-01T10:00:00Z"
    assert snap.description.startswith("The AI platform")
    paths = [d.path for d in snap.documents]
    assert "doc/gateway/request-key.md" in paths and "doc/README.md" not in paths
    doc = next(d for d in snap.documents if d.path == "doc/gateway/request-key.md")
    assert (
        doc.url
        == "https://tfs.example.lu/tfs/Collection/AI Platform/_git/platform_doc?path=/doc/gateway/request-key.md&version=GBmain"
    )


def test_github_zipball_strips_top_dir(tmp_path):
    cfg = _cfg(tmp_path, {"name": "gh", "type": "github", "slug": "org/repo_doc"})

    def handler(request: httpx.Request) -> httpx.Response:
        if "/commits/" in request.url.path:
            return httpx.Response(200, json={"sha": "f00d", "commit": {"committer": {"date": "2026-12-02T08:00:00Z"}}})
        assert request.url.path == "/repos/org/repo_doc/zipball/f00d"
        return httpx.Response(200, content=make_zip(DOCS, top="org-repo_doc-f00d/"))

    src = make_source(cfg, cfg.sources[0])
    src._transport = httpx.MockTransport(handler)
    snap = src.fetch(*src.head())
    assert len(snap.documents) == 4
    assert snap.documents[0].url.startswith("https://github.com/org/repo_doc/blob/f00d/doc/")


def test_http_error_is_source_error(tmp_path):
    cfg = _cfg(tmp_path, {"name": "gh", "type": "github", "slug": "org/repo"})
    src = make_source(cfg, cfg.sources[0])
    src._transport = httpx.MockTransport(lambda r: httpx.Response(404))
    with pytest.raises(SourceError, match="HTTP 404"):
        src.head()


def test_zip_slip_and_size_limit(tmp_path):
    cfg = _cfg(tmp_path, {"name": "gh", "type": "github", "slug": "org/repo", "paths": ["/"], "exclude": []})
    cfg.max_file_bytes = 50
    files = {"../evil.md": "# evil", "big.md": "x" * 100, "ok.md": "# ok\n\nfine"}

    def handler(request):
        if "/commits/" in request.url.path:
            return httpx.Response(200, json={"sha": "1", "commit": {}})
        return httpx.Response(200, content=make_zip(files, top="top/"))

    src = make_source(cfg, cfg.sources[0])
    src._transport = httpx.MockTransport(handler)
    snap = src.fetch(*src.head())
    assert [d.path for d in snap.documents] == ["ok.md"]
    assert any("big.md" in s for s in snap.skipped)


def test_confluence_tree(tmp_path):
    cfg = _cfg(
        tmp_path,
        {
            "name": "wiki",
            "type": "confluence",
            "base_url": "https://wiki.example.lu",
            "space": "PEI",
            "page_id": "1",
            "depth": -1,
        },
    )
    pages = {
        "1": {
            "id": "1",
            "title": "Plateforme IA",
            "version": {"number": 3, "when": "2026-11-01T09:00:00Z"},
            "body": {"storage": {"value": "<p>Accueil de la plateforme.</p>"}},
            "ancestors": [],
        },
        "2": {
            "id": "2",
            "title": "Clés d'accès",
            "version": {"number": 1, "when": "2026-12-01T09:00:00Z"},
            "body": {"storage": {"value": "<p>Demander une clé au support.</p>"}},
            "ancestors": [{"id": "1"}],
        },
    }
    children = {"1": ["2"], "2": []}

    def handler(request):
        path = request.url.path
        if path.endswith("/child/page"):
            pid = path.split("/")[-3]
            return httpx.Response(200, json={"results": [pages[c] for c in children[pid]]})
        return httpx.Response(200, json=pages[path.split("/")[-1]])

    src = make_source(cfg, cfg.sources[0])
    src._transport = httpx.MockTransport(handler)
    rev, date = src.head()
    snap = src.fetch(rev, date)
    assert date == "2026-12-01T09:00:00Z"
    paths = sorted(d.path for d in snap.documents)
    assert paths == ["cles-d-acces-2.md", "plateforme-ia-1.md"]
    child = next(d for d in snap.documents if d.path.endswith("-2.md"))
    assert child.trust == "converted" and child.owns == "Demander une clé au support."
    assert child.url == "https://wiki.example.lu/pages/viewpage.action?pageId=2"


def test_storage_to_markdown_macros():
    storage = (
        "<h2>Usage</h2><p>Text with <strong>bold</strong>.</p>"
        '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">python</ac:parameter>'
        "<ac:plain-text-body><![CDATA[print('<hi>')]]></ac:plain-text-body></ac:structured-macro>"
        '<ac:structured-macro ac:name="warning"><ac:rich-text-body><p>Do not share keys.</p></ac:rich-text-body></ac:structured-macro>'
        '<p><ac:link><ri:page ri:content-title="Other page"/></ac:link></p>'
    )
    md = storage_to_markdown(storage)
    assert "## Usage" in md and "**bold**" in md
    assert "```python\nprint('<hi>')\n```" in md
    assert "> **Warning:**" in md and "> Do not share keys." in md
    assert "Other page" in md
