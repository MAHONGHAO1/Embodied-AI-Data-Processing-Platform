"""High-speed zero-copy Studio engine, teleoperation quality scoring, and curation export."""

from __future__ import annotations

from typing import Any

__all__ = ["StudioManager", "get_studio_manager", "studio_router"]


def __getattr__(name: str) -> Any:
    if name in ("StudioManager", "get_studio_manager"):
        from .engine import StudioManager, get_studio_manager

        return StudioManager if name == "StudioManager" else get_studio_manager
    if name == "studio_router":
        from .router import router as studio_router

        return studio_router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
