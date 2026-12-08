"""LeRobot v3.0 / OpenPI stats.json computation, video timestamp verification, and segment encoding helpers."""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
from typing import Any

import av
import numpy as np
import pandas as pd


def _finite_float_or(value: Any, default: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        v = float(value)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def write_lerobot_v3_tasks_parquet(target_path: Path, tasks_list: list[str]) -> None:
    """Write official LeRobot v3.0 meta/tasks.parquet (task strings as DataFrame index, `task_index` column)."""
    safe_tasks = tasks_list if tasks_list else ["robot demonstration"]
    df = pd.DataFrame(
        {"task_index": np.arange(len(safe_tasks), dtype=np.int64)},
        index=pd.Index(safe_tasks, dtype="object"),
    )
    df.to_parquet(target_path)


def _safe_float_list(arr: np.ndarray) -> list[float]:
    return [round(float(v), 6) if math.isfinite(float(v)) else 0.0 for v in np.asarray(arr).reshape(-1)]


def _compute_vector_stats(mat: np.ndarray) -> tuple[dict[str, Any], list[int]]:
    """Compute LeRobot v3.0 / OpenPI stats (min/max/mean/std/q01/q99/count) + zero-variance dims."""
    if mat.size == 0 or mat.ndim != 2 or mat.shape[1] == 0:
        return {"min": [], "max": [], "mean": [], "std": [], "q01": [], "q99": [], "count": [0]}, []
    arr = mat.astype(np.float64, copy=False)
    finite_mask = np.isfinite(arr)
    clean = np.where(finite_mask, arr, np.nan)
    n_rows = int(arr.shape[0])
    with np.errstate(all="ignore"):
        mins = np.nanmin(clean, axis=0)
        maxs = np.nanmax(clean, axis=0)
        means = np.nanmean(clean, axis=0)
        stds = np.nanstd(clean, axis=0)
        q01 = np.nanpercentile(clean, 1, axis=0)
        q99 = np.nanpercentile(clean, 99, axis=0)
    zero_var_dims = [
        int(i) for i in range(arr.shape[1])
        if (not math.isfinite(float(stds[i]))) or float(stds[i]) < 1e-6
    ]
    return {
        "min": _safe_float_list(mins),
        "max": _safe_float_list(maxs),
        "mean": _safe_float_list(means),
        "std": _safe_float_list(stds),
        "q01": _safe_float_list(q01),
        "q99": _safe_float_list(q99),
        "count": [n_rows],
    }, zero_var_dims


def _compute_scalar_stats(values: list[float] | list[int]) -> dict[str, Any]:
    if not values:
        return {"min": [0.0], "max": [0.0], "mean": [0.0], "std": [0.0], "q01": [0.0], "q99": [0.0], "count": [0]}
    arr = np.asarray(values, dtype=np.float64)
    finite = arr[np.isfinite(arr)]
    if finite.size == 0:
        return {"min": [0.0], "max": [0.0], "mean": [0.0], "std": [0.0], "q01": [0.0], "q99": [0.0], "count": [0]}
    return {
        "min": [round(float(np.min(finite)), 6)],
        "max": [round(float(np.max(finite)), 6)],
        "mean": [round(float(np.mean(finite)), 6)],
        "std": [round(float(np.std(finite)), 6)],
        "q01": [round(float(np.percentile(finite, 1)), 6)],
        "q99": [round(float(np.percentile(finite, 99)), 6)],
        "count": [int(finite.size)],
    }


def _sample_video_rgb_stats(video_paths: list[Path], max_frames_total: int = 48) -> dict[str, Any]:
    """Compute LeRobot v3.0 (3, 1, 1) RGB stats in [0, 1] via fast sparse sampling across exported MP4s."""
    unique_paths = [p for p in dict.fromkeys(video_paths) if p.is_file()]
    if not unique_paths:
        return {
            "min": [[[0.0]], [[0.0]], [[0.0]]],
            "max": [[[1.0]], [[1.0]], [[1.0]]],
            "mean": [[[0.5]], [[0.5]], [[0.5]]],
            "std": [[[0.25]], [[0.25]], [[0.25]]],
            "count": [0],
        }
    per_file = max(2, max_frames_total // max(1, len(unique_paths)))
    c_min = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    c_max = np.array([0.0, 0.0, 0.0], dtype=np.float64)
    c_sum = np.zeros(3, dtype=np.float64)
    c_sq_sum = np.zeros(3, dtype=np.float64)
    sampled = 0

    for vp in unique_paths[:16]:
        try:
            with av.open(str(vp)) as container:
                stream = container.streams.video[0]
                total_f = int(stream.frames or 0)
                stride = max(1, total_f // per_file) if total_f > per_file else 1
                taken = 0
                for idx, frame in enumerate(container.decode(stream)):
                    if idx % stride != 0:
                        continue
                    arr = frame.to_ndarray(format="rgb24").astype(np.float64) / 255.0
                    c_min = np.minimum(c_min, arr.min(axis=(0, 1)))
                    c_max = np.maximum(c_max, arr.max(axis=(0, 1)))
                    c_sum += arr.mean(axis=(0, 1))
                    c_sq_sum += (arr * arr).mean(axis=(0, 1))
                    sampled += 1
                    taken += 1
                    if taken >= per_file or sampled >= max_frames_total:
                        break
        except Exception:
            continue
        if sampled >= max_frames_total:
            break

    if sampled == 0:
        return {
            "min": [[[0.0]], [[0.0]], [[0.0]]],
            "max": [[[1.0]], [[1.0]], [[1.0]]],
            "mean": [[[0.5]], [[0.5]], [[0.5]]],
            "std": [[[0.25]], [[0.25]], [[0.25]]],
            "count": [0],
        }
    mean = c_sum / sampled
    var = np.maximum(0.0, (c_sq_sum / sampled) - (mean * mean))
    std = np.sqrt(var)

    def _nest(v: np.ndarray) -> list[list[list[float]]]:
        return [[[round(float(x), 6)]] for x in v]

    return {
        "min": _nest(c_min),
        "max": _nest(c_max),
        "mean": _nest(mean),
        "std": _nest(std),
        "count": [sampled],
    }


def compute_lerobot_stats(
    *,
    target_root: Path,
    cameras: list[str],
    all_state: list[list[float]],
    all_action: list[list[float]],
    all_ts: list[float],
    all_frame_idx: list[int],
    all_ep_idx: list[int],
    all_index: list[int],
    all_task_idx: list[int],
    state_names: list[str] | None = None,
    action_names: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute complete LeRobot v3.0 / OpenPI meta/stats.json plus zero-variance NaN warnings."""
    state_mat = np.asarray(all_state, dtype=np.float32) if all_state else np.zeros((0, 0), dtype=np.float32)
    action_mat = np.asarray(all_action, dtype=np.float32) if all_action else np.zeros((0, 0), dtype=np.float32)

    state_stats, state_zero = _compute_vector_stats(state_mat)
    action_stats, action_zero = _compute_vector_stats(action_mat)

    warnings: list[dict[str, Any]] = []
    if state_zero:
        labels = [
            state_names[i] if (state_names and i < len(state_names)) else f"state[{i}]"
            for i in state_zero
        ]
        warnings.append({
            "kind": "zero_variance_state",
            "field": "observation.state",
            "channels": labels,
            "message": f"observation.state 存在 {len(labels)} 个零方差常量通道（{', '.join(labels[:6])}），使用均值方差归一化训练可能触发 NaN",
        })
    if action_zero:
        labels = [
            action_names[i] if (action_names and i < len(action_names)) else f"action[{i}]"
            for i in action_zero
        ]
        warnings.append({
            "kind": "zero_variance_action",
            "field": "action",
            "channels": labels,
            "message": f"action 存在 {len(labels)} 个零方差常量通道（{', '.join(labels[:6])}），使用均值方差归一化训练可能触发 NaN",
        })

    stats: dict[str, Any] = {
        "observation.state": state_stats,
        "action": action_stats,
        "timestamp": _compute_scalar_stats(all_ts),
        "frame_index": _compute_scalar_stats(all_frame_idx),
        "episode_index": _compute_scalar_stats(all_ep_idx),
        "index": _compute_scalar_stats(all_index),
        "task_index": _compute_scalar_stats(all_task_idx),
    }

    for cam in cameras:
        cam_dir = target_root / "videos" / cam / "chunk-000"
        mp4s = sorted(cam_dir.glob("file-*.mp4")) if cam_dir.is_dir() else []
        stats[cam] = _sample_video_rgb_stats(mp4s)

    return stats, warnings


def verify_exported_timestamps(
    target_root: Path,
    episode_rows: list[dict[str, Any]],
    cameras: list[str],
    fps: float,
) -> dict[str, Any]:
    """Post-export self-check guarding against LeRobot FrameTimestampError (#3177 / #5576)."""
    if not cameras or not episode_rows:
        return {"ok": True, "checked_segments": 0, "max_duration_drift_s": 0.0, "issues": []}

    mp4_duration_cache: dict[Path, float] = {}
    issues: list[str] = []
    checked = 0
    max_drift = 0.0
    tol = max(1e-3, 0.55 / max(fps, 1.0))

    for row in episode_rows:
        ep_idx = int(row["episode_index"])
        length = int(row["length"])
        expected_dur = length / max(fps, 1.0)
        for cam in cameras:
            c_idx = int(row.get(f"videos/{cam}/chunk_index", 0))
            f_idx = int(row.get(f"videos/{cam}/file_index", 0))
            t_from = float(row.get(f"videos/{cam}/from_timestamp", 0.0))
            t_to = float(row.get(f"videos/{cam}/to_timestamp", 0.0))
            mp4 = target_root / "videos" / cam / f"chunk-{c_idx:03d}" / f"file-{f_idx:03d}.mp4"
            if mp4 not in mp4_duration_cache:
                dur = 0.0
                if mp4.is_file():
                    with av.open(str(mp4)) as container:
                        stream = container.streams.video[0]
                        if stream.duration and stream.time_base:
                            dur = float(stream.duration * stream.time_base)
                        elif container.duration:
                            dur = float(container.duration) / 1_000_000.0
                        elif stream.frames:
                            dur = float(stream.frames) / max(fps, 1.0)
                mp4_duration_cache[mp4] = dur
            file_dur = mp4_duration_cache[mp4]
            checked += 1
            if not (math.isfinite(t_from) and math.isfinite(t_to)):
                issues.append(f"ep#{ep_idx} {cam}: 非有限时间戳 [{t_from}, {t_to}]")
                continue
            win_dur = t_to - t_from
            drift = abs(win_dur - expected_dur)
            max_drift = max(max_drift, drift)
            if t_from < -1e-6 or t_to <= t_from:
                issues.append(f"ep#{ep_idx} {cam}: 无效时间窗 [{t_from}, {t_to}]")
            elif file_dur > 0 and t_to > file_dur + max(0.15, 2.0 / max(fps, 1.0)):
                issues.append(f"ep#{ep_idx} {cam}: to_timestamp={t_to:.3f}s 超出视频时长 {file_dur:.3f}s")
            elif drift > tol:
                issues.append(f"ep#{ep_idx} {cam}: 窗长 {win_dur:.4f}s 与帧长 {expected_dur:.4f}s 漂移 {drift:.4f}s")

    return {
        "ok": len(issues) == 0,
        "checked_segments": checked,
        "max_duration_drift_s": round(max_drift, 6),
        "issues": issues[:10],
    }


def _link_or_copy(src: Path, dst: Path) -> str:
    """Create a zero-copy hardlink when possible; fall back to copy2 across filesystems."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
        return "hardlink"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


def _encode_trimmed_video_segment(
    src_path: Path,
    *,
    container: av.container.OutputContainer,
    out_stream: av.video.stream.VideoStream,
    fps: float,
    src_from_ts: float,
    src_to_ts: float | None,
    trim_in: int,
    trim_out: int,
    global_frame_offset: int,
    target_width: int,
    target_height: int,
) -> int:
    """Decode [trim_in..trim_out] frames from src_path and mux into physical output MP4."""
    needed_count = trim_out - trim_in + 1
    written = 0
    with av.open(str(src_path)) as in_container:
        in_stream = in_container.streams.video[0]
        tb = float(in_stream.time_base) if in_stream.time_base else (1.0 / max(fps, 1.0))
        seg_start = src_from_ts
        seg_end = src_to_ts
        target_seek_ts = max(0.0, seg_start + (trim_in / max(fps, 1.0)) - (2.0 / max(fps, 1.0)))
        if target_seek_ts > 0.2:
            try:
                in_container.seek(int(target_seek_ts / tb), stream=in_stream, backward=True, any_frame=False)
            except av.error.FFmpegError:
                in_container.seek(0, stream=in_stream)

        eps_tol = 1e-4
        win_start_ts = seg_start + (trim_in / max(fps, 1.0))
        for frame in in_container.decode(in_stream):
            if frame.pts is None or frame.time_base is None:
                continue
            pts_s = float(frame.pts * frame.time_base)
            if pts_s < win_start_ts - (0.45 / max(fps, 1.0)):
                continue
            if seg_end is not None and pts_s >= seg_end - eps_tol:
                break
            if written >= needed_count:
                break
            rgb = frame.to_ndarray(format="rgb24")
            out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            if out_frame.width != target_width or out_frame.height != target_height:
                out_frame = out_frame.reformat(width=target_width, height=target_height, format="yuv420p")
            out_frame.pts = global_frame_offset + written
            for pkt in out_stream.encode(out_frame):
                container.mux(pkt)
            written += 1
    return written


def _extract_channel_names(features: dict[str, Any], key: str) -> list[str]:
    feat = features.get(key)
    if not isinstance(feat, dict):
        return []
    names = feat.get("names")
    if isinstance(names, list):
        return [str(n) for n in names]
    if isinstance(names, dict):
        for val in names.values():
            if isinstance(val, list):
                return [str(n) for n in val]
    return []


def compute_splits_dict(total_episodes: int, val_ratio: float) -> dict[str, str]:
    if total_episodes <= 0:
        return {"train": "0:0"}
    if val_ratio <= 0.0 or total_episodes < 2:
        return {"train": f"0:{total_episodes}"}
    val_count = max(1, int(round(total_episodes * val_ratio)))
    if val_count >= total_episodes:
        val_count = total_episodes - 1
    train_count = total_episodes - val_count
    return {"train": f"0:{train_count}", "val": f"{train_count}:{total_episodes}"}
