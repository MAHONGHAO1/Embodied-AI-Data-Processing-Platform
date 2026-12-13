"""Stage-2 background video/frame deep scan runner and PyAV single-frame JPEG fallback decoder."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

import av
import numpy as np
from PIL import Image

from .curation import compute_before_after_summary
from .formats import inspect_frame_provider_deep
from .logging_utils import get_studio_logger
from .metrics import compute_quality_score, inspect_video_deep_fast
from .session import StudioSession, _sort_episodes_bad_first
from .settings import load_settings

logger = get_studio_logger(__name__)

_SCAN_POOL = ThreadPoolExecutor(
    max_workers=min(8, max(2, os.cpu_count() or 4)),
    thread_name_prefix="robodata-studio-scan",
)


def decode_video_frame_jpeg(
    video_path: Path,
    *,
    fps: float,
    seg_start: float,
    seg_end: float | None,
    rel_t: float,
) -> bytes:
    """Decode a single MP4 frame near `seg_start + rel_t` via PyAV and encode to JPEG."""
    resolved = Path(video_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"视频文件不存在：{resolved.name}")

    target_ts = seg_start + rel_t
    if seg_end is not None and math.isfinite(seg_end):
        target_ts = min(target_ts, max(seg_start, seg_end - 0.5 / max(fps, 1.0)))

    chosen_rgb: np.ndarray | None = None
    try:
        with av.open(str(resolved)) as container:
            stream = container.streams.video[0]
            tb = float(stream.time_base) if stream.time_base else (1.0 / max(fps, 1.0))
            seek_s = max(0.0, target_ts - 1.5 / max(fps, 1.0))
            if seek_s > 0.1:
                try:
                    container.seek(int(seek_s / tb), stream=stream, backward=True, any_frame=False)
                except av.error.FFmpegError:
                    container.seek(0, stream=stream)
            for frame in container.decode(stream):
                chosen_rgb = frame.to_ndarray(format="rgb24")
                if frame.pts is not None and frame.time_base is not None:
                    pts_s = float(frame.pts * frame.time_base)
                    if pts_s >= target_ts - (0.35 / max(fps, 1.0)):
                        break
    except av.error.FFmpegError as exc:
        raise ValueError(f"PyAV 解码视频帧失败（文件可能损坏或编码异常）：{resolved.name}") from exc

    if chosen_rgb is None:
        raise ValueError(f"视频中未解码出有效画面：{resolved.name}")

    buf = io.BytesIO()
    Image.fromarray(chosen_rgb).save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def _merge_stage2_episode_result(
    session: StudioSession,
    ep_idx: int,
    result: dict[str, Any],
) -> tuple[dict[str, Any], int, int]:
    """Merge one Stage-2 video/frame scan result into the in-memory session under lock."""
    with session._lock:
        ep = session.episodes[ep_idx]
        keep_deep_visual = bool(ep["metrics"].get("deep_visual_scanned"))
        if keep_deep_visual:
            base_issues = [
                item
                for item in ep["issues"]
                if not item["rule"].startswith("video_") and item["rule"] != "camera_blackout_or_freeze"
            ]
            incoming_issues = [
                item for item in result["video_issues"] if not str(item.get("rule", "")).startswith("visual_")
            ]
            visual_metrics: dict[str, Any] = {}
        else:
            base_issues = [
                item
                for item in ep["issues"]
                if not item["rule"].startswith(("video_", "visual_")) and item["rule"] != "camera_blackout_or_freeze"
            ]
            incoming_issues = list(result["video_issues"])
            visual_metrics = {
                "visual_blur_frames": result.get("blur_frames") or [],
                "visual_exposure_frames": result.get("exposure_frames") or [],
                "visual_occlusion_frames": result.get("occlusion_frames") or [],
                "visual_sharpness_median": result.get("sharpness_median"),
            }
        merged_issues = base_issues + incoming_issues
        min_cam_f = result.get("min_cam_frames")
        n_rows = int(ep.get("row_count") or 0)
        has_vfc = any(it.get("rule") == "video_frame_count" for it in merged_issues)
        extra_min: dict[str, Any] = {}
        if (
            isinstance(min_cam_f, int)
            and 1 <= min_cam_f < n_rows
            and (session.media_kind == "frames" or has_vfc)
        ):
            extra_min["min_stream_frames"] = min_cam_f
        metrics = {
            **ep["metrics"],
            "camera_blackout_frames": result["blackout_frames"],
            "camera_freeze_runs": result["freeze_runs"],
            **visual_metrics,
            **extra_min,
        }
        score, grade = compute_quality_score(merged_issues, metrics)
        ep["issues"] = merged_issues
        ep["metrics"] = metrics
        ep["score"] = score
        ep["grade"] = grade
        ep["deep_scanned"] = True
        session.deep_scan_completed += 1
        session._insights_cache = None
        return dict(ep), session.deep_scan_completed, session.deep_scan_total


def _compute_sse_batch_stride(total_episodes: int) -> int:
    """Bound Stage-2 intermediate SSE broadcasts to at most 40 flushes regardless of dataset scale."""
    return max(1, (max(1, int(total_episodes)) + 39) // 40)


def start_stage2_scan(session: StudioSession, indices: list[int]) -> None:
    """Run Stage-2 fast video demux PTS + 8-keyframe blackout/freeze scan in background pool."""
    t_start = time.perf_counter()
    inspect_profile = str(load_settings(sync_env=False).get("inspect_profile") or "balanced")

    def scan_one(ep_idx: int) -> tuple[int, dict[str, Any]]:
        if session._cancelled:
            return ep_idx, {}
        with session._lock:
            cached = session.episodes_cache[ep_idx]
            ep = session.episodes[ep_idx]
            expected_frames = int(ep["row_count"])
            has_motion = bool(cached["has_motion"])
            state_mat = cached["state"]
            media_kind = session.media_kind
            cam_paths = dict(cached.get("camera_paths") or {})
            cam_segments = dict(cached.get("camera_segments") or {})
            frame_providers = dict(cached.get("frame_providers") or {})

        new_video_issues: list[dict[str, Any]] = []
        all_blackout: list[int] = []
        all_freeze: list[dict[str, Any]] = []
        all_blur: list[int] = []
        all_exposure: list[int] = []
        all_occlusion: list[int] = []
        sharpness_vals: list[float] = []
        cam_frame_counts: list[int] = []

        for cam in session.cameras:
            if session._cancelled:
                break
            if media_kind == "frames":
                provider = frame_providers.get(cam)
                if provider is None:
                    continue
                res = inspect_frame_provider_deep(
                    provider,
                    camera_name=cam,
                    expected_frames=expected_frames,
                    fps=session.fps,
                    has_robot_motion=has_motion,
                    state_matrix=state_mat,
                    sample_count=12,
                    inspect_profile=inspect_profile,
                )
            else:
                seg = cam_segments.get(cam) or {}
                res = inspect_video_deep_fast(
                    cam_paths[cam],
                    camera_name=cam,
                    expected_frames=expected_frames,
                    fps=session.fps,
                    segment_start=float(seg.get("from_timestamp") or 0.0),
                    segment_end=float(seg["to_timestamp"]) if seg.get("to_timestamp") is not None else None,
                    has_robot_motion=has_motion,
                    state_matrix=state_mat,
                    sample_count=12,
                    inspect_profile=inspect_profile,
                )
            fc = int(res.get("frame_count") or 0)
            if fc > 0:
                cam_frame_counts.append(fc)
            new_video_issues.extend(res["issues"])
            all_blackout.extend(res["blackout_frames"])
            all_freeze.extend(res["freeze_runs"])
            all_blur.extend(res.get("blur_frames") or [])
            all_exposure.extend(res.get("exposure_frames") or [])
            all_occlusion.extend(res.get("occlusion_frames") or [])
            if res.get("sharpness_median") is not None:
                sharpness_vals.append(float(res["sharpness_median"]))

        return ep_idx, {
            "video_issues": new_video_issues,
            "blackout_frames": sorted(set(all_blackout)),
            "freeze_runs": all_freeze,
            "blur_frames": sorted(set(all_blur)),
            "exposure_frames": sorted(set(all_exposure)),
            "occlusion_frames": sorted(set(all_occlusion)),
            "sharpness_median": round(float(np.median(sharpness_vals)), 2) if sharpness_vals else None,
            "min_cam_frames": min(cam_frame_counts) if cam_frame_counts else None,
        }

    def coordinator() -> None:
        fut_list = [_SCAN_POOL.submit(scan_one, ep_idx) for ep_idx in indices]
        batch_stride = _compute_sse_batch_stride(session.deep_scan_total or len(indices))
        pending_batch: list[dict[str, Any]] = []
        latest_completed = 0
        latest_total = session.deep_scan_total or len(indices)

        def _flush_pending() -> None:
            if not pending_batch or session._cancelled:
                return
            batch_copy = list(pending_batch)
            pending_batch.clear()
            session.broadcast("episode_update", {
                "episode": batch_copy[-1],
                "episodes": batch_copy,
                "completed": latest_completed,
                "total": latest_total,
            })

        for fut in as_completed(fut_list):
            if session._cancelled:
                for pending_fut in fut_list:
                    pending_fut.cancel()
                break
            try:
                ep_idx, result = fut.result()
            except Exception as scan_exc:
                logger.warning("Stage-2 deep scan worker error: %s", scan_exc)
                with session._lock:
                    session.deep_scan_completed += 1
                    latest_completed = session.deep_scan_completed
                continue
            if session._cancelled or not result:
                continue
            ep_payload, latest_completed, latest_total = _merge_stage2_episode_result(session, ep_idx, result)
            pending_batch.append(ep_payload)
            if len(pending_batch) >= batch_stride:
                _flush_pending()

        _flush_pending()
        if session._cancelled:
            return
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
        with session._lock:
            session.deep_scan_ms = elapsed_ms
            session._insights_cache = None
            ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
            summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
            done_count = session.deep_scan_completed
            tot_count = session.deep_scan_total
            session.broadcast("scan_complete", {
                "elapsed_ms": elapsed_ms,
                "completed": done_count,
                "total": tot_count,
                "episodes": ep_list,
                "summary": summary,
            })
            session.deep_scan_status = "completed"

    threading.Thread(target=coordinator, name=f"studio-sse-{session.session_id[:6]}", daemon=True).start()
