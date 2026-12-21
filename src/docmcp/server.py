"""MCP server: three read-only tools (list, search, read) over Streamable HTTP or stdio."""

from __future__ import annotations

import hmac
import logging
import time
from collections.abc import Callable
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from pydantic import Field
from starlette.middleware import Middleware as ASGIMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from . import __version__
from .config import Config
from .search import Library, NotFound

log = logging.getLogger("docmcp.calls")

INSTRUCTIONS = """\
This server gives access to the documentation of the organization: corpora of
documents owned by teams (organization, processes, platforms, guidelines).

How to use it:
1. `search` with the words of the question. Results give each document's
   `owns` (what it covers) and `open_when` (when to open it).
2. `read` the most relevant documents in full before relying on them. Never
   answer from a search snippet alone.
3. Cite the corpus and path of every document you used.
`list` without argument describes the corpora; with a corpus it lists its
themes and documents. Documents with trust `converted` were converted
automatically from another tool: prefer `curated` documents when both answer.
If the documentation does not answer, say so instead of guessing.
"""

READ_ONLY = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}


class CallLogMiddleware(Middleware):
    """One structured log line per tool call: tool, arguments, outcome, duration."""

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        params = context.message
        started = time.monotonic()
        outcome = "ok"
        try:
            return await call_next(context)
        except Exception as exc:
            outcome = f"error: {exc}"[:300]
            raise
        finally:
            log.info(
                "tool call",
                extra={
                    "tool": params.name,
                    "arguments": params.arguments or {},
                    "outcome": outcome,
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                },
            )


def build_server(cfg: Config, library: Library, is_ready: Callable[[], bool] | None = None) -> FastMCP:
    """Build the MCP server. `is_ready` backs /readyz; by default, one indexed corpus is enough."""
    ready = is_ready or library.store.ready
    mcp = FastMCP(
        name="docmcp",
        instructions=INSTRUCTIONS,
        version=__version__,
        middleware=[CallLogMiddleware()],
        mask_error_details=True,
    )

    @mcp.tool(name="list", title="List corpora and documents", annotations=READ_ONLY)
    def list_documents(
        corpus: Annotated[
            str | None, Field(description="Corpus name. Omit it to get the list of corpora with their description.")
        ] = None,
        theme: Annotated[
            str | None, Field(description="Only this theme (folder) and its sub-themes, for example `network/dns`.")
        ] = None,
    ) -> dict[str, Any]:
        """Without argument: the corpora and what each one documents. With a corpus: its themes and,
        for each document, its path, title, owns, open_when and size in characters."""
        try:
            if not corpus:
                return library.list_corpora()
            return library.list_corpus(corpus, theme or "")
        except NotFound as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(name="search", title="Search the documentation", annotations=READ_ONLY)
    def search(
        query: Annotated[str, Field(description="Words of the question, in the language of the documents.")],
        corpus: Annotated[
            list[str] | None, Field(description="Limit the search to these corpora. Omit to search all corpora.")
        ] = None,
        type: Annotated[
            str | None, Field(description="Only documents whose frontmatter `type` has this value.")
        ] = None,
        limit: Annotated[int, Field(description="Maximum number of results.", ge=1, le=50)] = 10,
    ) -> dict[str, Any]:
        """Ranked search over every corpus, on the frontmatter (owns, open_when), the title and the text.
        Returns, for each document, its corpus, path, frontmatter and a snippet. Read a document with
        `read` before relying on it."""
        try:
            return library.search(query, corpus, type, limit)
        except (NotFound, ValueError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(name="read", title="Read a document", annotations=READ_ONLY)
    def read(
        corpus: Annotated[str, Field(description="Corpus name, as returned by search or list.")],
        path: Annotated[str, Field(description="Document path, as returned by search or list.")],
    ) -> dict[str, Any]:
        """The full document, never truncated nor summarized, with its frontmatter, its source URL and the
        revision (commit) and date it was read from."""
        try:
            return library.read(corpus, path)
        except NotFound as exc:
            raise ToolError(str(exc)) from exc

    @mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
    async def healthz(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    @mcp.custom_route("/readyz", methods=["GET"], include_in_schema=False)
    async def readyz(_: Request) -> PlainTextResponse:
        if ready():
            return PlainTextResponse("ready")
        return PlainTextResponse("initial sync not finished or no corpus indexed", status_code=503)

    return mcp


class BearerAuthMiddleware:
    """Require `Authorization: Bearer <token>` on every path but the probes."""

    OPEN_PATHS = ("/healthz", "/readyz")

    def __init__(self, app, token: str):
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") in self.OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        header = ""
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                header = value.decode("latin-1")
                break
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), self.token):
            response = JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_http_app(cfg: Config, mcp: FastMCP):
    middleware = []
    token = cfg.auth_token()
    if token:
        middleware.append(ASGIMiddleware(BearerAuthMiddleware, token=token))
    return mcp.http_app(
        path="/mcp",
        middleware=middleware,
        stateless_http=True,
        json_response=True,
        host_origin_protection="auto",
        allowed_origins=cfg.allowed_origins,
        max_request_body_size=cfg.max_request_body_size,
    )
