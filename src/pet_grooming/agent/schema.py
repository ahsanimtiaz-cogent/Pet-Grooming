"""Convert MCP tool JSON-Schemas into Gemini ``FunctionDeclaration``s.

Gemini accepts only a subset of JSON Schema. This sanitises the schema FastMCP
generates (from the Python tool signatures) by:
  * mapping JSON types to ``genai.types.Type``;
  * collapsing ``anyOf``/``oneOf`` (e.g. ``float | str``) to a single concrete
    type, preferring the non-null/non-string variant;
  * dropping unsupported keys (``title``, ``default``, ``$defs``, ``additionalProperties``);
  * omitting ``parameters`` entirely for no-arg tools (an empty object is rejected).
"""
from __future__ import annotations

from typing import Any

from google.genai import types

_TYPE_MAP = {
    "string": types.Type.STRING,
    "number": types.Type.NUMBER,
    "integer": types.Type.INTEGER,
    "boolean": types.Type.BOOLEAN,
    "array": types.Type.ARRAY,
    "object": types.Type.OBJECT,
}


def _pick_variant(variants: list[dict]) -> dict:
    # Prefer a concrete, non-null, non-string type; fall back to the first.
    for v in variants:
        t = v.get("type")
        if t and t not in ("null", "string"):
            return v
    for v in variants:
        if v.get("type") and v.get("type") != "null":
            return v
    return variants[0] if variants else {"type": "string"}


def _to_schema(node: dict[str, Any]) -> types.Schema:
    if "anyOf" in node or "oneOf" in node:
        chosen = _pick_variant(node.get("anyOf") or node.get("oneOf") or [])
        node = {**chosen, "description": node.get("description", chosen.get("description", ""))}

    jtype = node.get("type", "string")
    if isinstance(jtype, list):
        jtype = next((t for t in jtype if t != "null"), "string")
    gtype = _TYPE_MAP.get(jtype, types.Type.STRING)

    schema = types.Schema(type=gtype)
    if node.get("description"):
        schema.description = node["description"]
    if node.get("enum"):
        schema.enum = [str(e) for e in node["enum"]]

    if gtype == types.Type.OBJECT:
        props = {k: _to_schema(v) for k, v in (node.get("properties") or {}).items()}
        if props:
            schema.properties = props
        if node.get("required"):
            schema.required = list(node["required"])
    elif gtype == types.Type.ARRAY:
        schema.items = _to_schema(node.get("items") or {"type": "string"})

    return schema


def mcp_tool_to_declaration(tool) -> types.FunctionDeclaration:
    """Build a Gemini FunctionDeclaration from an MCP Tool object."""
    input_schema = getattr(tool, "inputSchema", None) or {}
    properties = input_schema.get("properties") or {}
    parameters = _to_schema(input_schema) if properties else None
    return types.FunctionDeclaration(
        name=tool.name,
        description=(tool.description or "").strip(),
        parameters=parameters,
    )


def mcp_tools_to_gemini_tool(tools) -> types.Tool:
    """Wrap a list of MCP tools into a single Gemini ``Tool``."""
    return types.Tool(function_declarations=[mcp_tool_to_declaration(t) for t in tools])
