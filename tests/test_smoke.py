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


def test_server_module_builds_nothing_at_import() -> None:
    """Importing the module must not construct a server.

    Building reads settings and opens three HTTP clients. Doing that at import
    time makes every importer — a test, a doc tool, an IDE — pay the cost and
    leak the clients, and turns a malformed ``.env`` into an ImportError rather
    than a clean startup failure.
    """
    server = importlib.import_module("osm_mcp.server")
    assert not hasattr(server, "mcp"), "the server must be built by the caller, not at import"
    assert callable(server.build_server)


def test_server_builds_with_expected_name_and_version() -> None:
    """The server must advertise its own version, not FastMCP's.

    FastMCP falls back to its library version when none is given, which would
    contradict the version declared in server.json and pyproject.
    """
    import osm_mcp

    server = importlib.import_module("osm_mcp.server")
    built = server.build_server()
    assert built.name == "osm-mcp"
    assert built.version == osm_mcp.__version__


def test_ping_tool_registered() -> None:
    server = importlib.import_module("osm_mcp.server")
    tools = asyncio.run(server.build_server().list_tools())
    assert any(getattr(t, "name", None) == "ping" for t in tools)


def test_ping_tool_executes() -> None:
    server = importlib.import_module("osm_mcp.server")
    result = asyncio.run(server.build_server().call_tool("ping", {}))
    assert result.structured_content == {"status": "ok"}
    assert result.is_error is False
