"""Fast PyAV video container header inspection and packet-only Stage-2 deep verification."""

from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
from typing import Any

import av
import numpy as np

from ..quality import RULE_LABELS
from .visual_qc import downsample_gray_64x36, evaluate_visual_sequence

_VIDEO_RULE_LABELS: dict[str, str] = {
    **RULE_LABELS,
    "camera_blackout_or_freeze": "相机黑屏或画面冻结",
}


@lru_cache(maxsize=2048)
def _cached_video_header(path_str: str, mtime_ns: int, size: int) -> dict[str, Any]:
    """Read MP4 stream header in < 1 ms without SHA-256 or decoding pixels."""
    del mtime_ns, size
    with av.open(path_str) as container:
        if not container.streams.video:
            raise ValueError("视频文件不包含视频轨")
        stream = container.streams.video[0]
        fps = float(stream.average_rate) if stream.average_rate else None
        duration_s = float(stream.duration * stream.time_base) if (stream.duration and stream.time_base) else None
        if duration_s is None and container.duration:
            duration_s = float(container.duration) / float(av.time_base)
        return {
            "width": int(stream.codec_context.width or 0),
            "height": int(stream.codec_context.height or 0),
            "codec": stream.codec_context.codec.canonical_name if stream.codec_context.codec else "unknown",
            "fps": round(fps, 3) if fps else None,
            "stream_frames": int(stream.frames or 0),
            "duration_s": round(duration_s, 3) if duration_s else None,
        }


def inspect_video_header_fast(path: Path) -> dict[str, Any]:
    resolved = Path(path).resolve()
    stat = resolved.stat()
    return dict(_cached_video_header(str(resolved), stat.st_mtime_ns, stat.st_size))


@lru_cache(maxsize=512)
def _cached_packet_pts(path_str: str, mtime_ns: int, size: int) -> tuple[float, ...]:
    """Extract sorted presentation timestamps via demux ONLY (no pixel decoding!)."""
    del mtime_ns, size
    pts_list: list[float] = []
    with av.open(path_str) as container:
        if not container.streams.video:
            raise ValueError("视频文件不包含视频轨")
        stream = container.streams.video[0]
        tb = float(stream.time_base) if stream.time_base else 0.0
        for packet in container.demux(stream):
            if packet.dts is None and packet.pts is None:
                continue
            pts_val = packet.pts if packet.pts is not None else packet.dts
            if pts_val is not None:
                ts = float(pts_val) * tb
                if math.isfinite(ts):
                    pts_list.append(ts)
    pts_list.sort()
    return tuple(pts_list)


def _video_decode_issue(
    camera_name: str,
    message: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "rule": "video_decode",
        "label": _VIDEO_RULE_LABELS["video_decode"],
        "severity": "error",
        "message": message,
        "frame_index": 0,
        "timestamp": 0.0,
        "evidence": evidence or {"camera": camera_name},
    }


def _sample_video_keyframes(
    resolved: Path,
    seg_pts: list[float],
    *,
    segment_start: float,
    fps: float,
    sample_count: int,
) -> list[tuple[int, float, np.ndarray]]:
    n_samples = min(sample_count, len(seg_pts))
    if n_samples < 2:
        return []
    indices = np.linspace(0, len(seg_pts) - 1, n_samples, dtype=int).tolist()
    sampled: list[tuple[int, float, np.ndarray]] = []
    try:
        with av.open(str(resolved)) as container:
            stream = container.streams.video[0]
            tb = float(stream.time_base) if stream.time_base else (1.0 / max(fps, 1.0))
            for idx in indices:
                target_ts = seg_pts[idx]
                seek_pts = int(max(0.0, target_ts) / tb)
                try:
                    container.seek(seek_pts, stream=stream, backward=True, any_frame=False)
                except av.error.FFmpegError:
                    container.seek(0, stream=stream)
                got = None
                for frame in container.decode(stream):
                    f_ts = float(frame.pts * stream.time_base) if (frame.pts is not None and stream.time_base) else target_ts
                    got = frame
                    if f_ts >= target_ts - (0.6 / max(fps, 1.0)):
                        break
                if got is not None:
                    gray_hi = got.reformat(width=320, height=180, format="gray").to_ndarray()
                    sampled.append((idx, target_ts - segment_start, gray_hi.astype(np.float32)))
    except Exception:
        return []
    return sampled


def _detect_video_freeze_runs(
    sampled: list[tuple[int, float, np.ndarray]],
    *,
    camera_name: str,
    fps: float,
    state_matrix: np.ndarray | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    state_span = None
    if state_matrix is not None and state_matrix.ndim == 2 and state_matrix.shape[0] >= 2 and np.isfinite(state_matrix).all():
        state_span = np.maximum(np.ptp(state_matrix, axis=0), 1e-4)

    moving_intervals = 0
    static_while_moving: list[tuple[int, int]] = []
    for i in range(1, len(sampled)):
        f_prev, f_curr = sampled[i - 1][0], sampled[i][0]
        interval_moved = True
        if state_span is not None and state_matrix is not None and f_curr < state_matrix.shape[0] and f_prev < state_matrix.shape[0]:
            seg = state_matrix[f_prev : f_curr + 1]
            rel_move = float((np.ptp(seg, axis=0) / state_span).max()) if seg.shape[0] >= 2 else 0.0
            interval_moved = rel_move > 0.04
        if not interval_moved:
            continue
        moving_intervals += 1
        mad = float(np.mean(np.abs(sampled[i][2] - sampled[i - 1][2])))
        if mad < 0.8:
            static_while_moving.append((f_prev, f_curr))

    if moving_intervals < 2 or len(static_while_moving) < max(2, int(math.ceil(moving_intervals * 0.5))):
        return [], []
    start_f = static_while_moving[0][0]
    end_f = static_while_moving[-1][1]
    freeze_runs = [{"camera": camera_name, "start_frame": start_f, "end_frame": end_f}]
    issue = {
        "rule": "camera_blackout_or_freeze",
        "label": _VIDEO_RULE_LABELS["camera_blackout_or_freeze"],
        "severity": "warning",
        "message": f"相机 {camera_name} 疑似画面冻结/卡死（机械臂运动期间第 {start_f}–{end_f} 帧画面几乎完全静止）",
        "frame_index": start_f,
        "timestamp": round(float(start_f / max(fps, 1.0)), 4),
        "evidence": {"camera": camera_name, "kind": "freeze", "start_frame": start_f, "end_frame": end_f},
    }
    return [issue], freeze_runs


def inspect_video_deep_fast(
    path: Path,
    *,
    camera_name: str,
    expected_frames: int,
    fps: float,
    segment_start: float = 0.0,
    segment_end: float | None = None,
    has_robot_motion: bool = True,
    state_matrix: np.ndarray | None = None,
    sample_count: int = 12,
    inspect_profile: str = "balanced",
) -> dict[str, Any]:
    """Stage-2 fast video verification: packet-only PTS count + 12-keyframe blackout/freeze/visual QC."""
    resolved = Path(path).resolve()
    issues: list[dict[str, Any]] = []
    blackout_frames: list[int] = []
    freeze_runs: list[dict[str, Any]] = []
    blur_frames: list[int] = []
    exposure_frames: list[int] = []
    occlusion_frames: list[int] = []
    sharpness_median: float | None = None

    if not resolved.is_file():
        issues.append(_video_decode_issue(
            camera_name,
            f"相机 {camera_name} 视频文件缺失：{resolved.name}",
            {"camera": camera_name, "missing": resolved.name},
        ))
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    try:
        stat = resolved.stat()
        all_pts = _cached_packet_pts(str(resolved), stat.st_mtime_ns, stat.st_size)
    except Exception as exc:
        issues.append(_video_decode_issue(camera_name, f"相机 {camera_name} 容器解析失败：{exc}"))
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    if segment_end is not None:
        seg_pts = [t for t in all_pts if t >= segment_start - 1e-4 and t < segment_end - 1e-4]
    else:
        seg_pts = list(all_pts)

    frame_count = len(seg_pts)
    if frame_count == 0:
        issues.append(_video_decode_issue(camera_name, f"相机 {camera_name} 在本轨迹时间段内没有可读取帧"))
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    if expected_frames > 0 and (
        frame_count < expected_frames
        or (frame_count - expected_frames) > max(2, int(expected_frames * 0.03))
    ):
        issues.append({
            "rule": "video_frame_count",
            "label": _VIDEO_RULE_LABELS["video_frame_count"],
            "severity": "error",
            "message": f"相机 {camera_name} 视频帧数 ({frame_count}) 与表格帧数 ({expected_frames}) 不一致",
            "frame_index": min(frame_count, expected_frames) - 1,
            "timestamp": round(float(seg_pts[-1] - segment_start), 4),
            "evidence": {"camera": camera_name, "video_frames": frame_count, "table_frames": expected_frames},
        })

    sampled = _sample_video_keyframes(
        resolved, seg_pts, segment_start=segment_start, fps=fps, sample_count=sample_count,
    )
    if sampled:
        sampled_small = [(idx, rel_ts, downsample_gray_64x36(gray)) for idx, rel_ts, gray in sampled]
        blackout_frames = [
            int(idx) for idx, _rel_ts, gray in sampled_small
            if float(gray.mean()) < 6.0 and float(gray.std()) < 3.0
        ]
        if blackout_frames:
            first_b = blackout_frames[0]
            issues.append({
                "rule": "camera_blackout_or_freeze",
                "label": _VIDEO_RULE_LABELS["camera_blackout_or_freeze"],
                "severity": "warning",
                "message": f"相机 {camera_name} 检测到黑屏/遮挡画面（抽检命中 {len(blackout_frames)}/{len(sampled_small)} 帧，首个在第 {first_b} 帧）",
                "frame_index": first_b,
                "timestamp": round(float(first_b / max(fps, 1.0)), 4),
                "evidence": {"camera": camera_name, "kind": "blackout", "frames": blackout_frames},
            })
        elif has_robot_motion and len(sampled_small) >= 4:
            freeze_issues, freeze_runs = _detect_video_freeze_runs(
                sampled_small, camera_name=camera_name, fps=fps, state_matrix=state_matrix,
            )
            issues.extend(freeze_issues)

        vis_res = evaluate_visual_sequence(
            [(int(idx), gray) for idx, _rel_ts, gray in sampled],
            camera_name=camera_name,
            fps=fps,
            profile=inspect_profile,
        )
        issues.extend(vis_res["issues"])
        blur_frames = vis_res["blur_frames"]
        exposure_frames = vis_res["exposure_frames"]
        occlusion_frames = vis_res["occlusion_frames"]
        sharpness_median = vis_res["sharpness_median"]

    return {
        "issues": issues,
        "blackout_frames": blackout_frames,
        "freeze_runs": freeze_runs,
        "blur_frames": blur_frames,
        "exposure_frames": exposure_frames,
        "occlusion_frames": occlusion_frames,
        "sharpness_median": sharpness_median,
        "frame_count": frame_count,
    }
