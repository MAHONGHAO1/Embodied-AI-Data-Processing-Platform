"""Official MCP server package for RoboData Workbench (lazy imports for fast CLI startup)."""

from __future__ import annotations

import argparse
from typing import Any


def create_mcp_server(*args: Any, **kwargs: Any) -> Any:
    """Create a FastMCP instance bound to RoboData Workbench's zero-copy Studio engine."""
    from .server import create_mcp_server as _create

    return _create(*args, **kwargs)


def run_mcp_server() -> int:
    """Run the RoboData Workbench MCP server over stdio."""
    from .server import run_mcp_server as _run

    return _run()


def cmd_mcp(args: argparse.Namespace) -> int:
    """CLI handler for `robodata mcp`."""
    from .server import cmd_mcp as _cmd

    return _cmd(args)


__all__ = ["cmd_mcp", "create_mcp_server", "run_mcp_server"]
