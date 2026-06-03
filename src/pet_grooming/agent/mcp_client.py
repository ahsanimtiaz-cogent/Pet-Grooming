"""Thin async MCP client: spawns the grooming server over stdio and exposes
``list_tools`` / ``call_tool`` returning plain Python dicts.

Used by the Discord host. The same server is what MCP Inspector / Claude Desktop
connect to for the standalone demo.
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class MCPToolClient:
    def __init__(self, command: str | None = None, args: list[str] | None = None,
                 env: dict[str, str] | None = None):
        self.command = command or sys.executable
        self.args = args or ["-m", "pet_grooming.mcp_server.server"]
        self.env = env or dict(os.environ)
        self._stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None

    async def __aenter__(self) -> "MCPToolClient":
        self._stack = AsyncExitStack()
        params = StdioServerParameters(command=self.command, args=self.args, env=self.env)
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        if self._stack:
            await self._stack.aclose()
        self._stack = None
        self.session = None

    async def list_tools(self):
        assert self.session is not None, "client not connected"
        return (await self.session.list_tools()).tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert self.session is not None, "client not connected"
        result = await self.session.call_tool(name, arguments or {})
        # Prefer structured output; fall back to concatenated text parsed as JSON.
        structured = getattr(result, "structuredContent", None)
        if isinstance(structured, dict):
            # FastMCP wraps non-pydantic returns under "result"; unwrap if so.
            if set(structured.keys()) == {"result"} and isinstance(structured["result"], dict):
                return structured["result"]
            return structured
        texts = [getattr(c, "text", "") for c in (result.content or [])]
        joined = "\n".join(t for t in texts if t)
        try:
            return json.loads(joined)
        except (ValueError, json.JSONDecodeError):
            return {"ok": not getattr(result, "isError", False), "text": joined}
