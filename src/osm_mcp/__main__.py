"""Entry point: run the Open MCP Data Server over stdio (v1 transport).

Invoke via ``python -m osm_mcp`` or the ``osm-mcp`` console script.

The server is built here rather than at import time: constructing it reads
settings and opens three HTTP clients, which should happen when the process is
actually being run, not as a side effect of importing the package.
"""

from __future__ import annotations

from osm_mcp.server import build_server


def main() -> None:
    """Run the FastMCP server on the stdio transport."""
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
