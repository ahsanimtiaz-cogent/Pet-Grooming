"""Drive the real ``GeminiAgent`` against fake-backed tools — no MCP subprocess,
no Sheets/Calendar network (only the Gemini API).

``DirectToolClient`` mimics ``agent.mcp_client.MCPToolClient`` (``list_tools`` /
``call_tool``) but dispatches straight to an in-process ``GroomingTools`` and
records every tool call, so DeepEval's ToolCorrectnessMetric can grade the trace.
"""
from __future__ import annotations

import inspect
from typing import Any

from pet_grooming.mcp_server.tools import GroomingTools


class DirectToolClient:
    def __init__(self, tools: GroomingTools):
        self._tools = tools
        self._specs: list | None = None
        self.calls: list[dict[str, Any]] = []

    async def list_tools(self):
        if self._specs is None:
            from pet_grooming.mcp_server import server  # lazy; just reads tool metadata

            self._specs = await server.mcp.list_tools()
        return self._specs

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        method = getattr(self._tools, name)
        accepted = set(inspect.signature(method).parameters)
        clean = {k: v for k, v in (arguments or {}).items() if k in accepted}
        self.calls.append({"name": name, "args": clean})
        return method(**clean)

    @property
    def tool_names(self) -> list[str]:
        return [c["name"] for c in self.calls]


async def run_conversation(agent, session, messages: list[str]) -> list[tuple[str, str]]:
    """Feed each user message to the agent; return [(user, assistant), ...]."""
    transcript: list[tuple[str, str]] = []
    for msg in messages:
        reply = await agent.handle(session, msg)
        transcript.append((msg, reply))
    return transcript


def transcript_text(transcript: list[tuple[str, str]]) -> str:
    lines = []
    for user, assistant in transcript:
        lines.append(f"Customer: {user}")
        lines.append(f"Assistant: {assistant}")
    return "\n".join(lines)
