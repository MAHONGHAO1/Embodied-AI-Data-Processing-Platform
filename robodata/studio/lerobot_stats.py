"""LeRobot v3.0 / OpenPI stats.json computation, video timestamp verification, and segment encoding helpers."""

from __future__ import annotations

from fractions import Fraction
import math
import os
from pathlib import Path
import shutil
from typing import Any

import av
import numpy as np
import pandas as pd

from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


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


def _compute_scalar_stats(values: list[float] | list[int] | np.ndarray) -> dict[str, Any]:
    if len(values) == 0:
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


class OnlineRgbStatsAccumulator:
    """Accumulate LeRobot v3.0 (3, 1, 1) RGB stats in [0, 1] online during encoding (<5ms total)."""

    def __init__(self, *, max_samples: int = 48, total_expected_frames: int = 0):
        self.max_samples = max(1, int(max_samples))
        self.stride = max(1, int(total_expected_frames) // self.max_samples) if total_expected_frames > self.max_samples else 1
        self._min = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        self._max = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        self._sum = np.zeros(3, dtype=np.float64)
        self._sq_sum = np.zeros(3, dtype=np.float64)
        self.sampled = 0

    def should_sample(self, frame_index: int) -> bool:
        return self.sampled < self.max_samples and (frame_index % self.stride == 0)

    def add_rgb(self, rgb: np.ndarray) -> None:
        if self.sampled >= self.max_samples:
            return
        arr = np.asarray(rgb, dtype=np.float64) / 255.0
        if arr.ndim != 3 or arr.shape[2] < 3:
            return
        if arr.shape[2] > 3:
            arr = arr[:, :, :3]
        self._min = np.minimum(self._min, arr.min(axis=(0, 1)))
        self._max = np.maximum(self._max, arr.max(axis=(0, 1)))
        self._sum += arr.mean(axis=(0, 1))
        self._sq_sum += (arr * arr).mean(axis=(0, 1))
        self.sampled += 1

    def finalize(self) -> dict[str, Any]:
        if self.sampled == 0:
            return {
                "min": [[[0.0]], [[0.0]], [[0.0]]],
                "max": [[[1.0]], [[1.0]], [[1.0]]],
                "mean": [[[0.5]], [[0.5]], [[0.5]]],
                "std": [[[0.25]], [[0.25]], [[0.25]]],
                "count": [0],
            }
        mean = self._sum / self.sampled
        var = np.maximum(0.0, (self._sq_sum / self.sampled) - (mean * mean))
        std = np.sqrt(var)

        def _nest(v: np.ndarray) -> list[list[list[float]]]:
            return [[[round(float(x), 6)]] for x in v]

        return {
            "min": _nest(self._min),
            "max": _nest(self._max),
            "mean": _nest(mean),
            "std": _nest(std),
            "count": [self.sampled],
        }


def _sample_video_rgb_stats(video_paths: list[Path], max_frames_total: int = 48) -> dict[str, Any]:
    """Compute LeRobot v3.0 (3, 1, 1) RGB stats in [0, 1] via keyframe-seek sparse sampling."""
    unique_paths = [p for p in dict.fromkeys(video_paths) if p.is_file()]
    acc = OnlineRgbStatsAccumulator(max_samples=max_frames_total, total_expected_frames=max_frames_total)
    if not unique_paths:
        return acc.finalize()
    per_file = max(2, max_frames_total // max(1, len(unique_paths)))

    for vp in unique_paths[:16]:
        try:
            with av.open(str(vp)) as container:
                if not container.streams.video:
                    continue
                stream = container.streams.video[0]
                total_f = int(stream.frames or 0)
                tb = float(stream.time_base) if stream.time_base else 0.0
                dur = 0.0
                if stream.duration and tb > 0:
                    dur = float(stream.duration) * tb
                elif container.duration:
                    dur = float(container.duration) / 1_000_000.0

                taken = 0
                use_seek = dur > 1.0 and tb > 0 and (total_f == 0 or total_f > per_file * 4)
                if use_seek:
                    seen_pts: set[int] = set()
                    for k in range(per_file):
                        if acc.sampled >= max_frames_total:
                            break
                        target_ts = (dur * k) / max(1, per_file)
                        try:
                            container.seek(int(target_ts / tb), stream=stream, backward=True, any_frame=False)
                        except av.error.FFmpegError:
                            break
                        for frame in container.decode(stream):
                            if frame.pts is not None and int(frame.pts) in seen_pts:
                                break
                            if frame.pts is not None:
                                seen_pts.add(int(frame.pts))
                            acc.add_rgb(frame.to_ndarray(format="rgb24"))
                            taken += 1
                            break

                # Fallback to sequential strided scan for very short videos or unseekable streams
                if taken == 0 and acc.sampled < max_frames_total:
                    try:
                        container.seek(0, stream=stream)
                    except av.error.FFmpegError:
                        pass
                    stride = max(1, total_f // per_file) if total_f > per_file else 1
                    for idx, frame in enumerate(container.decode(stream)):
                        if idx % stride != 0:
                            continue
                        acc.add_rgb(frame.to_ndarray(format="rgb24"))
                        taken += 1
                        if taken >= per_file or acc.sampled >= max_frames_total:
                            break
        except Exception as exc:
            logger.warning("Skipping unreadable video %s during stats sampling: %s", vp, exc)
            continue
        if acc.sampled >= max_frames_total:
            break

    return acc.finalize()


def compute_lerobot_stats(
    *,
    target_root: Path,
    cameras: list[str],
    all_state: list[list[float]] | np.ndarray,
    all_action: list[list[float]] | np.ndarray,
    all_ts: list[float] | np.ndarray,
    all_frame_idx: list[int] | np.ndarray,
    all_ep_idx: list[int] | np.ndarray,
    all_index: list[int] | np.ndarray,
    all_task_idx: list[int] | np.ndarray,
    state_names: list[str] | None = None,
    action_names: list[str] | None = None,
    precomputed_camera_stats: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute complete LeRobot v3.0 / OpenPI meta/stats.json plus zero-variance NaN warnings."""
    if isinstance(all_state, np.ndarray):
        state_mat = all_state.astype(np.float32, copy=False)
    else:
        state_mat = np.asarray(all_state, dtype=np.float32) if all_state else np.zeros((0, 0), dtype=np.float32)
    if isinstance(all_action, np.ndarray):
        action_mat = all_action.astype(np.float32, copy=False)
    else:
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

    precomputed = precomputed_camera_stats or {}
    for cam in cameras:
        if cam in precomputed:
            stats[cam] = precomputed[cam]
            continue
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
    stats_acc: OnlineRgbStatsAccumulator | None = None,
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

        out_tb = out_stream.codec_context.time_base or Fraction(1, max(1, int(round(fps))))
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
            out_frame = frame.reformat(width=target_width, height=target_height, format="yuv420p")
            out_frame.pict_type = 0
            out_frame.time_base = out_tb
            out_frame.pts = global_frame_offset + written
            if stats_acc is not None and stats_acc.should_sample(global_frame_offset + written):
                stats_acc.add_rgb(out_frame.to_ndarray(format="rgb24"))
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
