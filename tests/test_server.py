import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from docmcp.server import build_http_app, build_server


@pytest.fixture
def mcp(synced):
    cfg, _, library, _ = synced
    return build_server(cfg, library)


async def test_tools_listed_read_only(mcp):
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    assert set(tools) == {"list", "search", "read"}
    assert all(t.annotations.read_only_hint for t in tools.values())


async def test_search_then_read(mcp):
    async with Client(mcp) as client:
        found = await client.call_tool("search", {"query": "virtual key use case", "limit": 3})
        top = found.structured_content["results"][0]
        doc = await client.call_tool("read", {"corpus": top["corpus"], "path": top["path"]})
    assert doc.structured_content["content"].startswith("# Request a key")


async def test_list_tool(mcp):
    async with Client(mcp) as client:
        corpora = (await client.call_tool("list", {})).structured_content["corpora"]
        one = (await client.call_tool("list", {"corpus": "platform-doc"})).structured_content
    assert {c["corpus"] for c in corpora} == {"platform-doc", "python-guide"}
    assert one["themes"]


async def test_errors_reach_the_agent(mcp):
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="Known corpora"):
            await client.call_tool("read", {"corpus": "nope", "path": "x.md"})


INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


async def _post(app, headers):
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://docmcp.apps.example") as client:
            health = await client.get("/healthz")
            ready = await client.get("/readyz")
            resp = await client.post("/mcp", json=INIT, headers=headers)
    return health, ready, resp


async def test_http_bearer_auth(synced, monkeypatch):
    cfg, _, library, _ = synced
    monkeypatch.setenv("DOCMCP_TOKEN", "s3cret")
    cfg.auth_token_env = "DOCMCP_TOKEN"
    app = build_http_app(cfg, build_server(cfg, library))
    health, ready, denied = await _post(app, HEADERS)
    assert health.status_code == 200 and ready.text == "ready"
    assert denied.status_code == 401
    _, _, ok = await _post(app, {**HEADERS, "Authorization": "Bearer s3cret"})
    assert ok.status_code == 200
    assert ok.json()["result"]["serverInfo"]["name"] == "docmcp"


async def test_http_without_auth_and_foreign_origin(synced):
    cfg, _, library, _ = synced
    cfg.allowed_origins = ["https://allowed.example"]
    app = build_http_app(cfg, build_server(cfg, library))
    _, _, ok = await _post(app, HEADERS)
    assert ok.status_code == 200
    _, _, forbidden = await _post(app, {**HEADERS, "Origin": "https://evil.example"})
    assert forbidden.status_code == 403


async def test_readyz_follows_is_ready(synced):
    cfg, _, library, _ = synced
    state = {"ready": False}
    app = build_http_app(cfg, build_server(cfg, library, lambda: state["ready"]))
    _, not_ready, _ = await _post(app, HEADERS)
    assert not_ready.status_code == 503
    state["ready"] = True
    _, ready, _ = await _post(app, HEADERS)
    assert ready.status_code == 200
