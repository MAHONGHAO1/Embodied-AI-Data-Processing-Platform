"""FastAPI sub-router for v2.0.0: Pluggable VLM Assistant (Test, Visual Triage, Auto-Segment, Semantic Search)."""

from __future__ import annotations

import asyncio
import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..errors import explain_error
from .engine import get_studio_manager
from .fs import is_remote_browse_allowed
from .logging_utils import get_studio_logger
from .metrics import effective_episode_score_and_grade
from .vlm_engine import (
    semantic_search_episodes,
    test_vlm_connection,
    vlm_auto_segment_episode,
    vlm_runtime_config,
    vlm_triage_episode,
)

router_v20 = APIRouter(prefix="/api/studio", tags=["studio-v20"])
logger = get_studio_logger(__name__)
_VLM_CONCURRENCY = threading.BoundedSemaphore(4)


class VlmEpisodeRequest(BaseModel):
    episode_index: int = Field(ge=0)
    camera: str | None = None


class VlmSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=240)
    limit: int = Field(default=20, ge=1, le=100)


def _sample_episode_keyframes(session_id: str, episode_index: int, camera: str | None) -> tuple[list[bytes], list[int]]:
    manager = get_studio_manager()
    session = manager.get_session(session_id)
    with session._lock:
        ep = session.episodes.get(episode_index)
        if ep is None:
            raise KeyError(f"找不到轨迹 #{episode_index}")
        n = int(ep.get("row_count") or 0)
        trim = (session.recipe.get("trims") or {}).get(str(episode_index))
        cam = camera if (camera and camera in session.cameras) else (session.cameras[0] if session.cameras else None)
    if not cam or n <= 0:
        return [], []
    lo, hi = 0, n - 1
    if isinstance(trim, list) and len(trim) == 2:
        lo = max(0, min(n - 1, int(trim[0])))
        hi = max(lo, min(n - 1, int(trim[1])))
    span = hi - lo + 1
    if span <= 4:
        indices = list(range(lo, hi + 1))
    else:
        indices = sorted({lo, lo + span // 3, lo + (2 * span) // 3, hi})
    fetcher = manager.get_frame_jpeg if session.media_kind == "frames" else manager.get_video_frame_jpeg
    frames: list[bytes] = []
    valid_indices: list[int] = []
    for fi in indices:
        try:
            frames.append(fetcher(session_id, episode_index, cam, fi))
            valid_indices.append(fi)
        except Exception as exc:
            logger.debug("VLM frame sample skipped (ep=%s cam=%s frame=%s): %s", episode_index, cam, fi, exc)
            continue
    return frames, valid_indices


@router_v20.post("/vlm/test")
async def test_vlm_endpoint():
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止触发服务端对外 VLM 探测")
    try:
        return await asyncio.to_thread(test_vlm_connection)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_v20.post("/sessions/{session_id}/vlm/triage")
async def vlm_triage_endpoint(session_id: str, request: VlmEpisodeRequest):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    vlm_ready = vlm_runtime_config()[0]
    if vlm_ready and not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止触发服务端对外 VLM 推理")

    with session._lock:
        ep_sum = session.episodes.get(request.episode_index)
        if ep_sum is None:
            raise HTTPException(status_code=404, detail=f"找不到轨迹 #{request.episode_index}")
        eff_score, eff_grade = effective_episode_score_and_grade(ep_sum, session.recipe)
        ep_copy = {**dict(ep_sum), "score": eff_score, "grade": eff_grade}
        task = str((session.recipe.get("task_overrides") or {}).get(str(request.episode_index)) or ep_sum.get("task") or "robot demonstration")

    def _run():
        with _VLM_CONCURRENCY:
            # Skip video decoding entirely when VLM is disabled / offline heuristic mode
            frames, indices = _sample_episode_keyframes(session_id, request.episode_index, request.camera) if vlm_ready else ([], [])
            fb_reason = "未能解码视频关键帧，已自动降级为离线运动学复核" if (vlm_ready and not frames) else None
            res = vlm_triage_episode(ep_summary=ep_copy, task=task, frame_jpegs=frames, frame_indices=indices, fallback_reason=fb_reason)
            return {"episode_index": request.episode_index, "sampled_frames": indices, **res}

    try:
        return await asyncio.to_thread(_run)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_v20.post("/sessions/{session_id}/vlm/auto-segment")
async def vlm_auto_segment_endpoint(session_id: str, request: VlmEpisodeRequest):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    vlm_ready = vlm_runtime_config()[0]
    if vlm_ready and not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止触发服务端对外 VLM 推理")

    with session._lock:
        ep_sum = session.episodes.get(request.episode_index)
        ep_data = session.episodes_cache.get(request.episode_index)
        if ep_sum is None or ep_data is None:
            raise HTTPException(status_code=404, detail=f"找不到轨迹 #{request.episode_index}")
        n_frames = int(ep_sum.get("row_count") or 0)
        state = ep_data.get("state")
        action = ep_data.get("action")
        task = str((session.recipe.get("task_overrides") or {}).get(str(request.episode_index)) or ep_sum.get("task") or "robot demonstration")

    def _run():
        with _VLM_CONCURRENCY:
            frames, indices = _sample_episode_keyframes(session_id, request.episode_index, request.camera) if vlm_ready else ([], [])
            fb_reason = "未能解码视频关键帧，已自动降级为离线运动学分段" if (vlm_ready and not frames) else None
            res = vlm_auto_segment_episode(
                state=state, action=action, n_frames=n_frames, base_task=task,
                frame_jpegs=frames, frame_indices=indices, fallback_reason=fb_reason,
            )
            return {"episode_index": request.episode_index, "sampled_frames": indices, **res}

    try:
        return await asyncio.to_thread(_run)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_v20.post("/sessions/{session_id}/vlm/search")
def vlm_search_endpoint(session_id: str, request: VlmSearchRequest):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with session._lock:
        eps = [dict(ep) for ep in session.episodes.values()]
        recipe = dict(session.recipe)
    try:
        return semantic_search_episodes(query=request.query, episodes=eps, recipe=recipe, limit=request.limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
