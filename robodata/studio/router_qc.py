"""Dedicated FastAPI router for v2.2 embodied QC endpoints (robot profiles & deep visual scan)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .curation import compute_before_after_summary
from .desktop_launcher import create_desktop_shortcut
from .desktop_window import get_desktop_lifecycle, require_loopback_desktop_control
from .engine import get_studio_manager
from .fs import is_remote_browse_allowed
from .metrics import compute_quality_score
from .robot_profiles import list_robot_profiles
from .session import _sort_episodes_bad_first
from .settings import load_settings
from .visual_qc import run_deep_visual_audit_episode

router_qc = APIRouter(prefix="/api/studio", tags=["studio-qc"])


class DeepVisualScanRequest(BaseModel):
    sample_fps: float = Field(default=2.0, ge=0.5, le=4.0)


class RecipeImportRequest(BaseModel):
    recipe: dict[str, Any]


class DesktopHeartbeatRequest(BaseModel):
    client_id: str = Field(default="default", max_length=80)
    event: Literal["ping", "closing"] = "ping"


class DesktopShutdownRequest(BaseModel):
    confirm: bool = True
    force: bool = False


@router_qc.post("/desktop/heartbeat")
def desktop_heartbeat_endpoint(payload: DesktopHeartbeatRequest, request: Request) -> dict[str, Any]:
    try:
        require_loopback_desktop_control(
            origin=request.headers.get("origin"),
            client_host=request.client.host if request.client else None,
            sec_fetch_site=request.headers.get("sec-fetch-site"),
            referer=request.headers.get("referer"),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return get_desktop_lifecycle().record_heartbeat(payload.client_id, payload.event)


@router_qc.post("/desktop/shutdown")
def desktop_shutdown_endpoint(payload: DesktopShutdownRequest, request: Request) -> dict[str, Any]:
    try:
        require_loopback_desktop_control(
            origin=request.headers.get("origin"),
            client_host=request.client.host if request.client else None,
            sec_fetch_site=request.headers.get("sec-fetch-site"),
            referer=request.headers.get("referer"),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not payload.confirm:
        return {"ok": False, "shutting_down": False}
    lifecycle = get_desktop_lifecycle()
    if lifecycle.has_active_background_work() and not payload.force:
        raise HTTPException(
            status_code=409,
            detail="当前有导出、合并或批量任务正在运行，强制退出会中断写入并留下不完整文件",
        )
    return lifecycle.trigger_shutdown()


@router_qc.post("/sessions/{session_id}/recipe/save-sidecar")
async def save_recipe_sidecar_endpoint(session_id: str) -> dict[str, Any]:
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止写入服务端数据目录")
    try:
        return await asyncio.to_thread(get_studio_manager().save_session_sidecar, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router_qc.post("/sessions/{session_id}/recipe/import")
async def import_session_recipe_endpoint(session_id: str, request: RecipeImportRequest) -> dict[str, Any]:
    from .router import _scrub_session_paths

    try:
        res = await asyncio.to_thread(get_studio_manager().import_session_recipe, session_id, request.recipe)
        return _scrub_session_paths(res)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router_qc.post("/desktop-shortcut")
async def create_desktop_shortcut_endpoint(request: Request) -> dict[str, Any]:
    try:
        require_loopback_desktop_control(
            origin=request.headers.get("origin"),
            client_host=request.client.host if request.client else None,
            sec_fetch_site=request.headers.get("sec-fetch-site"),
            referer=request.headers.get("referer"),
        )
        raw_port = os.getenv("ROBODATA_WEB_PORT", "8765").strip() or "8765"
        try:
            port = int(raw_port)
        except ValueError:
            port = 8765
        return await asyncio.to_thread(create_desktop_shortcut, port=port, require_local_desktop=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router_qc.get("/robot-profiles")
def get_robot_profiles() -> dict[str, Any]:
    """List built-in physical robot profiles for joint-limit and velocity envelope QC."""
    return {"profiles": list_robot_profiles()}


@router_qc.post("/sessions/{session_id}/episodes/{episode_index}/deep-visual-scan")
async def deep_visual_scan_episode(
    session_id: str,
    episode_index: int,
    request: DeepVisualScanRequest | None = None,
) -> dict[str, Any]:
    """Run an on-demand 1-2 fps dense visual audit on one episode and merge findings."""
    sample_fps = float(request.sample_fps) if request is not None else 2.0
    try:
        session = get_studio_manager().get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with session._lock:
        if episode_index not in session.episodes or episode_index not in session.episodes_cache:
            raise HTTPException(status_code=404, detail=f"未找到轨迹 #{episode_index}")
        ep = session.episodes[episode_index]
        cached = session.episodes_cache[episode_index]
        cameras = list(session.cameras)
        media_kind = session.media_kind
        cam_paths = dict(cached.get("camera_paths") or {})
        cam_segments = dict(cached.get("camera_segments") or {})
        frame_providers = dict(cached.get("frame_providers") or {})
        expected_frames = int(ep.get("row_count") or 0)
        fps = float(session.fps or 30.0)

    inspect_profile = str(load_settings(sync_env=False).get("inspect_profile") or "balanced")
    audit = await asyncio.to_thread(
        run_deep_visual_audit_episode,
        cameras=cameras,
        media_kind=media_kind,
        cam_paths=cam_paths,
        cam_segments=cam_segments,
        frame_providers=frame_providers,
        expected_frames=expected_frames,
        fps=fps,
        sample_fps=sample_fps,
        profile=inspect_profile,
    )

    with session._lock:
        ep = session.episodes[episode_index]
        base_issues = [item for item in ep["issues"] if not str(item.get("rule", "")).startswith("visual_")]
        merged_issues = base_issues + list(audit["issues"])
        metrics = {
            **ep["metrics"],
            "visual_blur_frames": audit["blur_frames"],
            "visual_exposure_frames": audit["exposure_frames"],
            "visual_occlusion_frames": audit["occlusion_frames"],
            "visual_sharpness_median": audit["sharpness_median"],
            "deep_visual_scanned": True,
        }
        score, grade = compute_quality_score(merged_issues, metrics)
        ep["issues"] = merged_issues
        ep["metrics"] = metrics
        ep["score"] = score
        ep["grade"] = grade
        session._insights_cache = None
        ep_payload = dict(ep)
        ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
        summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)

    session.broadcast("episode_update", {
        "episode": ep_payload,
        "completed": session.deep_scan_completed,
        "total": session.deep_scan_total,
    })

    return {
        "episode": ep_payload,
        "summary": summary,
        "audit": audit,
    }
