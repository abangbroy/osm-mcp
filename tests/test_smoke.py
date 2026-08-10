"""Smoke tests: package imports and the ping tool is registered."""

from __future__ import annotations

import asyncio
import importlib


def test_package_importable() -> None:
    pkg = importlib.import_module("osm_mcp")
    assert pkg.__version__ == "0.1.0"


def test_main_entrypoint_exists() -> None:
    main_mod = importlib.import_module("osm_mcp.__main__")
    assert callable(main_mod.main)


def test_server_has_fastmcp_instance() -> None:
    server = importlib.import_module("osm_mcp.server")
    assert server.mcp is not None
    assert getattr(server.mcp, "name", None) == "osm-mcp"


def test_ping_tool_registered() -> None:
    server = importlib.import_module("osm_mcp.server")
    tools = asyncio.run(server.mcp.list_tools())
    assert any(getattr(t, "name", None) == "ping" for t in tools)


def test_ping_tool_executes() -> None:
    server = importlib.import_module("osm_mcp.server")
    result = asyncio.run(server.mcp.call_tool("ping", {}))
    assert result.structured_content == {"status": "ok"}
    assert result.is_error is False
