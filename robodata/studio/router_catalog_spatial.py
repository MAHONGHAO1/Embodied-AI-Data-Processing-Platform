"""FastAPI sub-router for v1.9.0: 3D Trajectory Viewer, Depth Pseudo-Color LUT, and Asset Catalog & Lineage."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import threading
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..errors import explain_error
from .asset_catalog import delete_catalog_asset, list_catalog, scan_catalog_root, update_catalog_tags
from .calibration_sync import build_camera_frustums_3d, load_calibration_json
from .engine import get_studio_manager
from .fs import is_remote_browse_allowed
from .signal_remedies import apply_all_signal_remedies
from .spatial_viz import apply_depth_colormap_jpeg, extract_episode_trajectory_3d

router_catalog_spatial = APIRouter(prefix="/api/studio", tags=["studio-catalog-spatial"])

_COLORMAP_CACHE_LOCK = threading.Lock()
_COLORMAP_CACHE: OrderedDict[tuple[str, int, str, int, str], bytes] = OrderedDict()
_COLORMAP_CACHE_MAX = 64
_COLORMAP_CONCURRENCY = threading.BoundedSemaphore(4)


def _require_catalog_access() -> None:
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止访问或修改服务端本地资产库（可通过 --allow-remote-browse 开启）")


class CatalogScanRequest(BaseModel):
    root_path: str
    max_depth: int = Field(default=3, ge=0, le=6)
    max_entries: int = Field(default=200, ge=1, le=500)


class CatalogTagsRequest(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=64)


@router_catalog_spatial.get("/sessions/{session_id}/episodes/{episode_index}/trajectory3d")
def get_episode_trajectory_3d(
    session_id: str,
    episode_index: int,
    source: Literal["state", "action"] = "state",
    dims: str | None = Query(default=None, description="Comma-separated 3 channel indices, e.g. 0,1,2"),
    max_points: int = Query(default=500, ge=32, le=1500),
):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with session._lock:
        ep_data = session.episodes_cache.get(episode_index)
        ep_sum = session.episodes.get(episode_index)
        if ep_data is None or ep_sum is None:
            raise HTTPException(status_code=404, detail=f"找不到轨迹 #{episode_index}")
        state = ep_data.get("state")
        action = ep_data.get("action")
        repairs = (session.recipe.get("spike_repairs") or {}).get(str(episode_index))
        ep_lag = int((session.recipe.get("lag_shifts") or {}).get(str(episode_index)) or 0)
        ep_smooth = (session.recipe.get("smooth_configs") or {}).get(str(episode_index))
        trim = (session.recipe.get("trims") or {}).get(str(episode_index))
        raw_spikes = list((ep_sum.get("metrics") or {}).get("spike_frames") or [])
        feat_names = list(session.feature_names or [])

    if state is not None and action is not None and (repairs or ep_lag or ep_smooth):
        state, action, _ = apply_all_signal_remedies(
            state, action,
            spike_repairs=repairs, lag_shift=ep_lag, smooth_config=ep_smooth, feature_names=feat_names,
        )
        repaired_frames = {int(r["frame"]) for r in (repairs or []) if isinstance(r, dict) and r.get("frame") is not None}
        raw_spikes = [f for f in raw_spikes if int(f) not in repaired_frames]

    t_in = 0
    if isinstance(trim, list) and len(trim) == 2:
        n_rows = int(state.shape[0]) if state is not None and state.ndim == 2 else (int(action.shape[0]) if action is not None and action.ndim == 2 else 0)
        if n_rows > 0:
            t_in = max(0, min(n_rows - 1, int(trim[0])))
            t_out = max(t_in, min(n_rows - 1, int(trim[1])))
            if state is not None and state.ndim == 2 and state.shape[0] > t_out:
                state = state[t_in : t_out + 1]
            if action is not None and action.ndim == 2 and action.shape[0] > t_out:
                action = action[t_in : t_out + 1]
            raw_spikes = [int(f) - t_in for f in raw_spikes if t_in <= int(f) <= t_out]

    parsed_dims: list[int] | None = None
    if dims and dims.strip():
        try:
            parsed_dims = [int(x.strip()) for x in dims.split(",") if x.strip()]
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="dims 必须是逗号分隔的 3 个整数，例如 0,1,2") from exc

    try:
        res = extract_episode_trajectory_3d(
            state,
            action,
            feature_names=feat_names,
            spike_frames=raw_spikes,
            dims=parsed_dims,
            source=source,
            max_points=max_points,
        )
        if t_in > 0:
            res["frame_indices"] = [int(i) + t_in for i in res["frame_indices"]]
            res["jump_frames"] = [int(i) + t_in for i in res["jump_frames"]]
        cal_dict = load_calibration_json(session.root_path)
        res["camera_frustums"] = build_camera_frustums_3d(cal_dict)
        res["calibration_summary"] = session.calibration_sync_summary()
        res["episode_sync_audit"] = session.episode_sync_audit(episode_index)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _render_colormap_cached(
    session_id: str,
    episode_index: int,
    camera: str,
    frame: int,
    colormap: str,
) -> bytes:
    manager = get_studio_manager()
    session = manager.get_session(session_id)
    with session._lock:
        ep = session.episodes.get(episode_index)
        if ep is None:
            raise KeyError(f"找不到轨迹 #{episode_index}")
        max_f = max(0, int(ep.get("row_count") or 1) - 1)
    clamped_frame = max(0, min(max_f, int(frame)))
    cache_key = (session_id, episode_index, camera, clamped_frame, colormap)
    with _COLORMAP_CACHE_LOCK:
        hit = _COLORMAP_CACHE.get(cache_key)
        if hit is not None:
            _COLORMAP_CACHE.move_to_end(cache_key)
            return hit

    with _COLORMAP_CONCURRENCY:
        fetcher = manager.get_frame_jpeg if session.media_kind == "frames" else manager.get_video_frame_jpeg
        raw_jpeg = fetcher(session_id, episode_index, camera, clamped_frame)
        out_jpeg = apply_depth_colormap_jpeg(raw_jpeg, colormap)

    with _COLORMAP_CACHE_LOCK:
        _COLORMAP_CACHE[cache_key] = out_jpeg
        _COLORMAP_CACHE.move_to_end(cache_key)
        while len(_COLORMAP_CACHE) > _COLORMAP_CACHE_MAX:
            _COLORMAP_CACHE.popitem(last=False)
    return out_jpeg


@router_catalog_spatial.get("/sessions/{session_id}/episodes/{episode_index}/frame-colormap")
async def get_colormap_frame(
    session_id: str,
    episode_index: int,
    camera: str = Query(...),
    frame: int = Query(default=0, ge=0),
    colormap: Literal["none", "turbo", "inferno"] = "turbo",
):
    try:
        out_jpeg = await asyncio.to_thread(_render_colormap_cached, session_id, episode_index, camera, frame, colormap)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc
    return Response(content=out_jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=30"})


@router_catalog_spatial.post("/catalog/scan")
async def scan_catalog_endpoint(request: CatalogScanRequest):
    _require_catalog_access()
    try:
        return await asyncio.to_thread(
            scan_catalog_root,
            request.root_path,
            max_depth=request.max_depth,
            max_entries=request.max_entries,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except (ValueError, PermissionError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_catalog_spatial.get("/catalog")
def list_catalog_endpoint(
    q: str = "",
    fmt: str = "",
    kind: str = "",
    tag: str = "",
):
    _require_catalog_access()
    return list_catalog(query=q, fmt=fmt, kind=kind, tag=tag)


@router_catalog_spatial.patch("/catalog/{asset_id}/tags")
def update_catalog_tags_endpoint(asset_id: str, request: CatalogTagsRequest):
    _require_catalog_access()
    try:
        return update_catalog_tags(asset_id, request.tags)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router_catalog_spatial.delete("/catalog/{asset_id}")
def delete_catalog_asset_endpoint(asset_id: str):
    _require_catalog_access()
    try:
        return delete_catalog_asset(asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
