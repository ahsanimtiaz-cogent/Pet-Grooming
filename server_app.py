"""Top-level launcher for the MCP server.

Exists so tools that import the server *by file path* (MCP Inspector, `mcp dev`)
can load it without tripping over package-relative imports. The real server lives
in ``pet_grooming.mcp_server.server``; this just re-exports it via an absolute
import (the package is installed, so this works when loaded by path).

    npx @modelcontextprotocol/inspector ./.venv/bin/python server_app.py
    ./.venv/bin/python server_app.py        # plain stdio
"""
from pet_grooming.mcp_server.server import mcp

if __name__ == "__main__":
    mcp.run()
