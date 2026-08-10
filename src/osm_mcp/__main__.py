"""Entry point: run the Open MCP Data Server over stdio (v1 transport).

Invoke via ``python -m osm_mcp`` or the ``osm-mcp``
console script.
"""

from __future__ import annotations

from osm_mcp.server import mcp


def main() -> None:
    """Run the FastMCP server on the stdio transport."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
