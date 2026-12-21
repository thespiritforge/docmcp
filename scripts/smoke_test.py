"""End-to-end check of a running docmcp server.

Connects over MCP Streamable HTTP, lists the tools and the corpora, searches,
reads the first result in full. Exits 0 when every step succeeds.

    python scripts/smoke_test.py --url http://localhost:8080/mcp --token local-dev-token --query "virtual key"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

EXPECTED_TOOLS = {"list", "search", "read"}


async def run(url: str, token: str | None, query: str) -> int:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with Client(StreamableHttpTransport(url, headers=headers)) as client:
        tools = {tool.name for tool in await client.list_tools()}
        if tools != EXPECTED_TOOLS:
            print(f"FAIL tools: expected {sorted(EXPECTED_TOOLS)}, got {sorted(tools)}")
            return 1
        print(f"ok   tools: {sorted(tools)}")

        corpora = (await client.call_tool("list", {})).structured_content["corpora"]
        if not corpora:
            print("FAIL list: no corpus indexed")
            return 1
        for corpus in corpora:
            print(f"ok   corpus {corpus['corpus']}: {corpus['documents']} documents, status {corpus['status']}")

        found = (await client.call_tool("search", {"query": query, "limit": 3})).structured_content
        if not found["results"]:
            print(f"FAIL search: no result for {query!r}")
            return 1
        top = found["results"][0]
        print(f"ok   search ({found['mode']}): top result {top['corpus']}:{top['path']}")

        doc = (await client.call_tool("read", {"corpus": top["corpus"], "path": top["path"]})).structured_content
        if not doc["content"].strip():
            print("FAIL read: empty document")
            return 1
        print(f"ok   read: {len(doc['content'])} characters, revision {str(doc['revision'])[:12]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("DOCMCP_URL", "http://localhost:8080/mcp"))
    parser.add_argument("--token", default=os.environ.get("DOCMCP_TOKEN"))
    parser.add_argument("--query", default="virtual key")
    args = parser.parse_args()
    try:
        return asyncio.run(run(args.url, args.token, args.query))
    except Exception as exc:  # noqa: BLE001 - a smoke test reports any failure as one line
        print(f"FAIL {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
