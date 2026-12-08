"""Non-destructive curation recipe persistence, Before/After summary, stats.json recomputation,
subtask segmentation, and LeRobot v3.0 export.

Zero-source-mutation guarantee:
  - Recipes live under ~/.cache/robodata/studio_recipes/<session_id>.json
  - The user's source dataset directory is opened strictly read-only.
  - Export writes a fresh, self-contained LeRobot v3.0 dataset to a separate target path,
    recomputes clean meta/stats.json (with q01/q99 & zero-variance channel checks),
    and verifies exported video timestamps against FrameTimestampError tolerances.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import time
from typing import Any, Callable

import av
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import uuid

from ..config import APP_VERSION, RULE_VERSION, runtime_home
from .metrics import apply_spike_repairs_to_matrices, are_episode_spikes_resolved
from .fs import normalize_user_path


def recipe_path_for(session_id: str, cache_root: Path | None = None) -> Path:
    root = (cache_root or (runtime_home() / "studio_recipes")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{session_id}.json"


def normalize_segments(raw_segments: Any, n_frames: int, default_task: str = "robot demonstration") -> list[dict[str, Any]]:
    """Sanitize & sort non-overlapping [start, end, task] subtask segments within [0, n_frames - 1]."""
    if not isinstance(raw_segments, list) or n_frames <= 0:
        return []
    cleaned: list[dict[str, Any]] = []
    for seg in raw_segments:
        if not isinstance(seg, dict):
            continue
        try:
            s = max(0, min(n_frames - 1, int(seg.get("start", 0))))
            e = max(s, min(n_frames - 1, int(seg.get("end", n_frames - 1))))
        except (TypeError, ValueError):
            continue
        task = str(seg.get("task") or "").strip() or default_task
        cleaned.append({"start": s, "end": e, "task": task})
    cleaned.sort(key=lambda item: (item["start"], item["end"]))
    # Enforce strictly non-overlapping boundaries by clamping next start > prev end
    dedup: list[dict[str, Any]] = []
    for seg in cleaned:
        if dedup and seg["start"] <= dedup[-1]["end"]:
            seg["start"] = dedup[-1]["end"] + 1
            if seg["start"] > seg["end"]:
                continue
        dedup.append(seg)
    return dedup


def normalize_spike_repairs(raw_repairs: Any, n_frames: int) -> list[dict[str, Any]]:
    """Validate, deduplicate, and enforce strict single-frame isolation for spike repair entries."""
    if not isinstance(raw_repairs, list) or n_frames < 3:
        return []
    per_col_dim: dict[tuple[str, int], set[int]] = {}
    for item in raw_repairs:
        if not isinstance(item, dict):
            continue
        col = str(item.get("column") or "")
        if col not in {"observation.state", "action"}:
            continue
        raw_frame = item.get("frame", -1)
        if isinstance(raw_frame, bool):
            continue
        try:
            frame = int(raw_frame)
        except (TypeError, ValueError):
            continue
        if frame <= 0 or frame >= n_frames - 1:
            continue
        raw_dims = item.get("dims")
        if not isinstance(raw_dims, list):
            continue
        for raw_d in raw_dims:
            if isinstance(raw_d, bool):
                continue
            if isinstance(raw_d, (int, np.integer)) and int(raw_d) >= 0:
                per_col_dim.setdefault((col, int(raw_d)), set()).add(frame)

    # Reject adjacent frames on the same (column, dim) so interpolation never reads another spike neighbor
    merged: dict[tuple[str, int], set[int]] = {}
    for (col, dim), frames in per_col_dim.items():
        for frame in frames:
            if (frame - 1) in frames or (frame + 1) in frames:
                continue
            merged.setdefault((col, frame), set()).add(dim)

    return [
        {"column": col, "frame": frame, "dims": sorted(dims)}
        for (col, frame), dims in sorted(merged.items(), key=lambda kv: (kv[0][1], kv[0][0]))
    ]


def load_recipe(session_id: str, source_root: Path, cache_root: Path | None = None) -> dict[str, Any]:
    path = recipe_path_for(session_id, cache_root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw_overrides = data.get("task_overrides") or {}
                task_overrides = {
                    str(k): str(v).strip()
                    for k, v in raw_overrides.items()
                    if isinstance(v, str) and v.strip()
                }
                raw_segments = data.get("segments") or {}
                segments: dict[str, list[dict[str, Any]]] = {}
                for k, segs in raw_segments.items():
                    if isinstance(segs, list) and segs:
                        valid = []
                        for item in segs:
                            if isinstance(item, dict) and "start" in item and "end" in item:
                                valid.append({
                                    "start": int(item["start"]),
                                    "end": int(item["end"]),
                                    "task": str(item.get("task") or "").strip() or "robot demonstration",
                                })
                        if valid:
                            segments[str(k)] = valid
                raw_repairs = data.get("spike_repairs") or {}
                spike_repairs: dict[str, list[dict[str, Any]]] = {}
                if isinstance(raw_repairs, dict):
                    for k, reps in raw_repairs.items():
                        if isinstance(reps, list) and reps:
                            clean_reps = normalize_spike_repairs(reps, 10**9)
                            if clean_reps:
                                spike_repairs[str(k)] = clean_reps
                return {
                    "schema_version": 2,
                    "session_id": session_id,
                    "source_root": str(source_root),
                    "updated_at": data.get("updated_at"),
                    "decisions": {
                        str(k): str(v)
                        for k, v in (data.get("decisions") or {}).items()
                        if v in {"keep", "drop", "unreviewed"}
                    },
                    "trims": {
                        str(k): [int(v[0]), int(v[1])]
                        for k, v in (data.get("trims") or {}).items()
                        if isinstance(v, list) and len(v) == 2
                    },
                    "task_overrides": task_overrides,
                    "segments": segments,
                    "spike_repairs": spike_repairs,
                }
        except (OSError, ValueError, TypeError):
            pass
    return {
        "schema_version": 2,
        "session_id": session_id,
        "source_root": str(source_root),
        "updated_at": None,
        "decisions": {},
        "trims": {},
        "task_overrides": {},
        "segments": {},
        "spike_repairs": {},
    }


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


def save_recipe(recipe: dict[str, Any], cache_root: Path | None = None) -> Path:
    path = recipe_path_for(recipe["session_id"], cache_root)
    payload = {
        **recipe,
        "schema_version": 2,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    # Unique temp filename prevents Windows PermissionError on concurrent writes
    tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


def compute_before_after_summary(
    episodes: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    repo_or_path: str,
    min_frames_warn: int = 16,
) -> dict[str, Any]:
    """Compute real-time Before/After cleaning summary card and lerobot-edit-dataset command."""
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}
    segments_map = recipe.get("segments") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}

    total_eps = len(episodes)
    total_frames_before = sum(int(ep.get("row_count", 0)) for ep in episodes)
    scores_before = [int(ep.get("score", 100)) for ep in episodes]
    avg_score_before = round(sum(scores_before) / max(1, len(scores_before)), 1)

    kept_eps = 0
    exported_episodes_split = 0
    dropped_indices: list[int] = []
    trimmed_episodes = 0
    trimmed_frames = 0
    repaired_spike_episodes = 0
    repaired_spike_count = 0
    relabeled_episodes = 0
    segmented_episodes = 0
    subtask_segments_total = 0
    short_episodes_count = 0
    short_episode_indices: list[int] = []
    total_frames_after = 0
    scores_after: list[int] = []
    hard_errors_before = sum(1 for ep in episodes if ep.get("grade") == "error")
    hard_errors_after = 0

    for ep in episodes:
        ep_idx = int(ep["episode_index"])
        key = str(ep_idx)
        decision = decisions.get(key, "unreviewed")
        n_frames = int(ep.get("row_count", 0))
        if decision == "drop":
            dropped_indices.append(ep_idx)
            continue
        kept_eps += 1
        ep_score = int(ep.get("score", 100))
        if key in task_overrides and task_overrides[key]:
            relabeled_episodes += 1

        segs = normalize_segments(segments_map.get(key), n_frames, str(ep.get("task") or "robot demonstration"))
        trim = trims.get(key)
        if segs and trim and n_frames > 0:
            # Intersect subtask segments with active trim window so UI preview & export always agree
            t_in = max(0, min(n_frames - 1, int(trim[0])))
            t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            clamped = []
            for s in segs:
                ns, ne = max(s["start"], t_in), min(s["end"], t_out)
                if ns <= ne:
                    clamped.append({"start": ns, "end": ne, "task": s["task"]})
            segs = clamped
        if segs:
            segmented_episodes += 1
            subtask_segments_total += len(segs)
            exported_episodes_split += len(segs)
            kept_len = sum(s["end"] - s["start"] + 1 for s in segs)
            cut = max(0, n_frames - kept_len)
            if cut > 0:
                trimmed_episodes += 1
                trimmed_frames += cut
            if any((s["end"] - s["start"] + 1) < min_frames_warn for s in segs):
                short_episodes_count += 1
                short_episode_indices.append(ep_idx)
            total_frames_after += kept_len
        else:
            exported_episodes_split += 1
            if trim and n_frames > 0:
                t_in = max(0, min(n_frames - 1, int(trim[0])))
                t_out = max(t_in, min(n_frames - 1, int(trim[1])))
                kept_len = t_out - t_in + 1
                cut = max(0, n_frames - kept_len)
                if cut > 0:
                    trimmed_episodes += 1
                    trimmed_frames += cut
                    if ep.get("metrics", {}).get("head_tail_idle_flagged"):
                        ep_score = min(100, ep_score + min(18, int(round((cut / max(1, n_frames)) * 40))))
                if kept_len < min_frames_warn:
                    short_episodes_count += 1
                    short_episode_indices.append(ep_idx)
                total_frames_after += kept_len
            else:
                if n_frames < min_frames_warn:
                    short_episodes_count += 1
                    short_episode_indices.append(ep_idx)
                total_frames_after += n_frames

        ep_repairs = spike_repairs_map.get(key) or []
        if ep_repairs and n_frames > 0:
            if segs:
                active_repairs = [
                    r for r in ep_repairs
                    if isinstance(r, dict) and any(s["start"] <= int(r.get("frame", -1)) <= s["end"] for s in segs)
                ]
            elif trim:
                t_in_r = max(0, min(n_frames - 1, int(trim[0])))
                t_out_r = max(t_in_r, min(n_frames - 1, int(trim[1])))
                active_repairs = [
                    r for r in ep_repairs
                    if isinstance(r, dict) and t_in_r <= int(r.get("frame", -1)) <= t_out_r
                ]
            else:
                active_repairs = ep_repairs
        else:
            active_repairs = []

        spikes_resolved = are_episode_spikes_resolved(ep, ep_repairs)
        if active_repairs:
            repaired_spike_episodes += 1
            repaired_spike_count += len(active_repairs)
        if spikes_resolved:
            hard_rules = {
                str(it.get("rule"))
                for it in (ep.get("issues") or [])
                if it.get("severity") == "error"
            }
            if "signal_step_spike" in hard_rules:
                bonus = 35 if len(hard_rules) == 1 else 15
                ep_score = min(100, ep_score + bonus)

        scores_after.append(ep_score)
        if ep.get("grade") == "error":
            if spikes_resolved:
                other_hard = any(
                    it.get("severity") == "error" and it.get("rule") != "signal_step_spike"
                    for it in (ep.get("issues") or [])
                )
                if other_hard:
                    hard_errors_after += 1
            else:
                hard_errors_after += 1

    avg_score_after = round(sum(scores_after) / max(1, len(scores_after)), 1) if scores_after else 0.0
    removed_frames = max(0, total_frames_before - total_frames_after)
    frame_savings_pct = round((removed_frames / total_frames_before) * 100.0, 1) if total_frames_before > 0 else 0.0

    dropped_sorted = sorted(dropped_indices)
    if dropped_sorted:
        ep_arg = json.dumps(dropped_sorted)
        cli_command = (
            f'lerobot-edit-dataset --repo_id "{repo_or_path}" '
            f'--operation.type delete_episodes '
            f'--operation.episode_indices "{ep_arg}"'
        )
    else:
        cli_command = f'# 当前未标记整条剔除的轨迹（已裁剪 {trimmed_episodes} 条轨迹，重标 {relabeled_episodes} 条，切分 {segmented_episodes} 条，请使用 RoboData 导出新 LeRobot v3.0 目录）'

    return {
        "episodes_before": total_eps,
        "episodes_after": kept_eps,
        "exported_episodes_split": exported_episodes_split,
        "dropped_count": len(dropped_sorted),
        "dropped_indices": dropped_sorted,
        "trimmed_episodes": trimmed_episodes,
        "trimmed_frames": trimmed_frames,
        "repaired_spike_episodes": repaired_spike_episodes,
        "repaired_spike_count": repaired_spike_count,
        "relabeled_episodes": relabeled_episodes,
        "segmented_episodes": segmented_episodes,
        "subtask_segments_total": subtask_segments_total,
        "short_episodes_count": short_episodes_count,
        "short_episode_indices": short_episode_indices[:20],
        "frames_before": total_frames_before,
        "frames_after": total_frames_after,
        "removed_frames": removed_frames,
        "frame_savings_pct": frame_savings_pct,
        "avg_score_before": avg_score_before,
        "avg_score_after": avg_score_after,
        "score_delta": round(avg_score_after - avg_score_before, 1),
        "hard_errors_before": hard_errors_before,
        "hard_errors_after": hard_errors_after,
        "lerobot_edit_command": cli_command,
    }


def _safe_float_list(arr: np.ndarray) -> list[float]:
    return [round(float(v), 6) if math.isfinite(float(v)) else 0.0 for v in np.asarray(arr).reshape(-1)]


def _compute_vector_stats(mat: np.ndarray) -> tuple[dict[str, Any], list[int]]:
    """Compute LeRobot v3.0 / OpenPI stats (min/max/mean/std/q01/q99/count) + zero-variance dims."""
    if mat.size == 0 or mat.ndim != 2 or mat.shape[1] == 0:
        return {"min": [], "max": [], "mean": [], "std": [], "q01": [], "q99": [], "count": [0]}, []
    arr = mat.astype(np.float64, copy=False)
    finite_mask = np.isfinite(arr)
    # Replace non-finite values with NaN so nan* reducers ignore them safely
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


def export_clean_lerobot_v3(
    session_meta: dict[str, Any],
    episodes_data: dict[int, dict[str, Any]],
    episodes_summary: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    output_dir: Path,
    mode: str = "logical",
    subtask_mode: str = "split_episodes",
    min_frames: int = 1,
    skip_short: bool = False,
    val_ratio: float = 0.0,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Export curated, relabeled, trimmed & segmented dataset into clean LeRobot v3.0.

    Modes:
      - "logical"  (default, ~0.2s): hardlinks source MP4 files & tightens v3.0
                   [from_timestamp, to_timestamp) windows + rewrites clean Parquet.
      - "physical" (compact): physically re-encodes kept/trimmed frames into compact
                   H.264 MP4 files with exact integer PTS.
    Subtask modes:
      - "split_episodes"   (default): each subtask segment becomes its own independent Episode.
      - "dense_task_index" (long-horizon VLA): keeps continuous episode with per-frame task_index.
    """
    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("子任务导出模式必须是 split_episodes 或 dense_task_index")
    if val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集比例 val_ratio 必须在 [0.0, 0.5) 之间")
    min_frames = max(1, int(min_frames))

    source_root = normalize_user_path(session_meta["root_path"])
    target = normalize_user_path(output_dir)
    if target == source_root or target.is_relative_to(source_root) or source_root.is_relative_to(target):
        raise ValueError("导出目标目录不能与原始数据目录重合或嵌套，以确保原始数据 100% 只读安全")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"导出目标路径已存在且为普通文件，请指定目录路径：{target}")
        if any(target.iterdir()):
            raise ValueError(f"导出目录非空，请指定一个新的空目录：{target}")

    started = time.perf_counter()
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}
    segments_map = recipe.get("segments") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}
    info = session_meta["info"]
    fps = float(session_meta["fps"])
    cameras: list[str] = list(session_meta["cameras"])
    media_kind: str = str(session_meta.get("media_kind") or "video")
    effective_mode = "physical" if media_kind == "frames" else mode

    # Build export plan: list of (old_ep_idx, t_in, t_out, frame_tasks_list, ep_summary)
    # where frame_tasks_list has length (t_out - t_in + 1) giving the task text for each exported frame.
    ordered_eps = sorted(episodes_summary, key=lambda item: int(item["episode_index"]))
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]] = []
    skipped_short: list[str] = []
    too_short_errors: list[str] = []

    for ep in ordered_eps:
        ep_idx = int(ep["episode_index"])
        key = str(ep_idx)
        if decisions.get(key) == "drop":
            continue
        n_frames = int(ep["row_count"])
        if n_frames <= 0:
            continue
        base_task = str(task_overrides.get(key) or ep.get("task") or "robot demonstration").strip() or "robot demonstration"
        segs = normalize_segments(segments_map.get(key), n_frames, base_task)
        trim = trims.get(key)
        if segs and trim and n_frames > 0:
            t_in_c = max(0, min(n_frames - 1, int(trim[0])))
            t_out_c = max(t_in_c, min(n_frames - 1, int(trim[1])))
            clamped = []
            for s in segs:
                ns, ne = max(s["start"], t_in_c), min(s["end"], t_out_c)
                if ns <= ne:
                    clamped.append({"start": ns, "end": ne, "task": s["task"]})
            segs = clamped

        if segs and subtask_mode == "split_episodes":
            for seg_i, seg in enumerate(segs):
                seg_len = seg["end"] - seg["start"] + 1
                if seg_len < min_frames:
                    label = f"轨迹 #{ep_idx} 第 {seg_i + 1} 段（{seg_len} 帧 < {min_frames}）"
                    if skip_short:
                        skipped_short.append(label)
                        continue
                    too_short_errors.append(label)
                    continue
                kept_plan.append((ep_idx, seg["start"], seg["end"], [seg["task"]] * seg_len, ep))
        elif segs and subtask_mode == "dense_task_index":
            # Span from first segment start to last segment end; fill any deleted internal gap
            # with the preceding segment's task (never injecting phantom unsplit base_task)
            t_in = segs[0]["start"]
            t_out = segs[-1]["end"]
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                if skip_short:
                    skipped_short.append(label)
                    continue
                too_short_errors.append(label)
                continue
            frame_tasks = [segs[0]["task"]] * seg_len
            prev_task = segs[0]["task"]
            prev_end = t_in - 1
            for seg in segs:
                if seg["start"] > prev_end + 1:
                    for gf in range(prev_end + 1, seg["start"]):
                        frame_tasks[gf - t_in] = prev_task
                for f in range(seg["start"], seg["end"] + 1):
                    frame_tasks[f - t_in] = seg["task"]
                prev_task = seg["task"]
                prev_end = seg["end"]
            kept_plan.append((ep_idx, t_in, t_out, frame_tasks, ep))
        else:
            trim = trims.get(key)
            if trim:
                t_in = max(0, min(n_frames - 1, int(trim[0])))
                t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            else:
                t_in, t_out = 0, n_frames - 1
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                if skip_short:
                    skipped_short.append(label)
                    continue
                too_short_errors.append(label)
                continue
            kept_plan.append((ep_idx, t_in, t_out, [base_task] * seg_len, ep))

    if too_short_errors:
        preview = "、".join(too_short_errors[:5])
        raise ValueError(
            f"检测到 {len(too_short_errors)} 条保留轨迹/子任务短于最短长度保护（min_frames={min_frames}）：{preview}。"
            "请放宽裁剪范围、降低 min_frames，或勾选「自动跳过过短片段」后再导出。"
        )

    if not kept_plan:
        raise ValueError("没有保留任何有效轨迹，无法导出空数据集")

    # Pre-validate dimensions & media existence BEFORE creating any directory on disk!
    expected_state_dim: int | None = None
    expected_action_dim: int | None = None
    # Pass 1: validate state/action schema consistency across all kept episodes first
    for old_ep_idx, _t_in, _t_out, _ft, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        s_mat = cached["state"]
        a_mat = cached["action"]
        s_dim = int(s_mat.shape[1]) if s_mat.ndim == 2 else 0
        a_dim = int(a_mat.shape[1]) if a_mat.ndim == 2 else 0
        if expected_state_dim is None:
            expected_state_dim, expected_action_dim = s_dim, a_dim
        elif s_dim != expected_state_dim or a_dim != expected_action_dim:
            raise ValueError(
                f"保留轨迹 #{old_ep_idx} 的状态/动作维度 ({s_dim}/{a_dim}) 与首条保留轨迹 ({expected_state_dim}/{expected_action_dim}) 不一致，请先剔除异常轨迹再导出"
            )
    # Pass 2: validate camera files / lazy-frame coverage before writing any files to disk
    for old_ep_idx, _t_in, _t_out, _ft, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        if media_kind == "frames":
            providers = cached.get("frame_providers") or {}
            for cam in cameras:
                prov = providers.get(cam)
                if prov is None or int(prov.frame_count) <= _t_out:
                    avail = int(prov.frame_count) if prov is not None else 0
                    raise ValueError(
                        f"轨迹 #{old_ep_idx} 相机 {cam} 可用帧数（{avail}）不足以覆盖导出终点帧 {_t_out}，请裁剪或剔除后再导出"
                    )
        else:
            cam_paths = cached.get("camera_paths") or {}
            for cam in cameras:
                vpath = Path(cam_paths[cam]).resolve() if cam in cam_paths else None
                if vpath is None or not vpath.is_file():
                    raise ValueError(
                        f"轨迹 #{old_ep_idx} 缺少相机 {cam} 的视频文件，请先剔除该坏片再导出"
                    )

    created_target = not target.exists()
    all_ep_idx: list[int] = []
    all_frame_idx: list[int] = []
    all_index: list[int] = []
    all_ts: list[float] = []
    all_task_idx: list[int] = []
    all_state: list[list[float]] = []
    all_action: list[list[float]] = []

    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    new_episode_rows: list[dict[str, Any]] = []
    link_modes: set[str] = set()

    logical_cam_map: dict[str, dict[Path, int]] = {cam: {} for cam in cameras}
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}

    export_fps = float(max(1, int(round(fps)))) if effective_mode == "physical" else fps
    global_frame = 0
    total_steps = len(kept_plan)
    export_failed = False

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in cameras:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        if effective_mode == "physical":
            for cam in cameras:
                feat = (info.get("features") or {}).get(cam) or {}
                shape = feat.get("shape") or [240, 320, 3]
                h = int(shape[0]) if len(shape) >= 2 else 240
                w = int(shape[1]) if len(shape) >= 2 else 320
                first_ep_meta = episodes_data[kept_plan[0][0]]
                cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
                if cam_info.get("width") and cam_info.get("height"):
                    w, h = int(cam_info["width"]), int(cam_info["height"])
                w = max(2, w - (w % 2))
                h = max(2, h - (h % 2))
                phys_dims[cam] = (w, h)
                out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                container = av.open(str(out_mp4), mode="w")
                stream = container.add_stream("h264", rate=int(export_fps))
                stream.width = w
                stream.height = h
                stream.pix_fmt = "yuv420p"
                stream.options = {"preset": "fast", "crf": "23", "g": str(int(export_fps))}
                phys_containers[cam] = container
                phys_streams[cam] = stream

        for new_ep_idx, (old_ep_idx, t_in, t_out, frame_tasks, _ep_summary) in enumerate(kept_plan):
            if progress_cb:
                progress_cb({
                    "stage": "exporting",
                    "completed": new_ep_idx,
                    "total": total_steps,
                    "episode_index": old_ep_idx,
                })
            cached = episodes_data[old_ep_idx]
            ep_repairs = spike_repairs_map.get(str(old_ep_idx))
            state_mat, action_mat, _ = apply_spike_repairs_to_matrices(
                cached["state"],
                cached["action"],
                ep_repairs,
            )
            ts_arr: np.ndarray = cached["timestamps"]

            seg_len = t_out - t_in + 1
            from_index = global_frame
            ep_unique_tasks: list[str] = []

            raw_base = ts_arr[t_in] if len(ts_arr) > t_in else None
            base_ts = _finite_float_or(raw_base, t_in / max(fps, 1.0))
            for local_f in range(seg_len):
                src_f = t_in + local_f
                task_text = frame_tasks[local_f]
                if task_text not in task_to_idx:
                    task_to_idx[task_text] = len(tasks_list)
                    tasks_list.append(task_text)
                if task_text not in ep_unique_tasks:
                    ep_unique_tasks.append(task_text)
                t_idx = task_to_idx[task_text]

                if effective_mode == "physical":
                    rel_ts = round(local_f / export_fps, 6)
                else:
                    cur_ts = _finite_float_or(ts_arr[src_f] if len(ts_arr) > src_f else None, base_ts + local_f / max(fps, 1.0))
                    rel_ts = round(cur_ts - base_ts, 6)
                    if not math.isfinite(rel_ts):
                        rel_ts = round(local_f / max(fps, 1.0), 6)
                all_ep_idx.append(new_ep_idx)
                all_frame_idx.append(local_f)
                all_index.append(global_frame + local_f)
                all_ts.append(rel_ts)
                all_task_idx.append(t_idx)
                all_state.append(state_mat[src_f].astype(np.float32).tolist())
                all_action.append(action_mat[src_f].astype(np.float32).tolist())

            ep_row: dict[str, Any] = {
                "episode_index": new_ep_idx,
                "tasks": ep_unique_tasks,
                "length": seg_len,
                "dataset_from_index": from_index,
                "dataset_to_index": from_index + seg_len,
                "data/chunk_index": 0,
                "data/file_index": 0,
            }

            if media_kind == "frames":
                frame_providers = cached.get("frame_providers") or {}
                new_from = round(global_frame / export_fps, 6)
                new_to = round((global_frame + seg_len) / export_fps, 6)
                for cam in cameras:
                    provider = frame_providers.get(cam)
                    if provider is None:
                        raise RuntimeError(f"轨迹 {old_ep_idx} 缺少相机 {cam} 的帧数据源")
                    w, h = phys_dims[cam]
                    for local_f in range(seg_len):
                        rgb = provider.get_rgb(t_in + local_f)
                        out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                        if out_frame.width != w or out_frame.height != h:
                            out_frame = out_frame.reformat(width=w, height=h, format="yuv420p")
                        out_frame.pts = global_frame + local_f
                        for pkt in phys_streams[cam].encode(out_frame):
                            phys_containers[cam].mux(pkt)
                    ep_row[f"videos/{cam}/chunk_index"] = 0
                    ep_row[f"videos/{cam}/file_index"] = 0
                    ep_row[f"videos/{cam}/from_timestamp"] = new_from
                    ep_row[f"videos/{cam}/to_timestamp"] = new_to
            else:
                cam_paths: dict[str, Path] = cached["camera_paths"]
                cam_segments: dict[str, dict[str, float | None]] = cached["camera_segments"]

                if effective_mode == "logical":
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        file_map = logical_cam_map[cam]
                        if src_mp4 not in file_map:
                            file_idx = len(file_map)
                            file_map[src_mp4] = file_idx
                            dst_mp4 = target / "videos" / cam / "chunk-000" / f"file-{file_idx:03d}.mp4"
                            link_modes.add(_link_or_copy(src_mp4, dst_mp4))
                        else:
                            file_idx = file_map[src_mp4]
                        seg = cam_segments.get(cam) or {}
                        old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
                        new_from = round(old_from + (t_in / max(fps, 1.0)), 6)
                        new_to = round(old_from + ((t_out + 1) / max(fps, 1.0)), 6)
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = file_idx
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to
                else:
                    new_from = round(global_frame / export_fps, 6)
                    new_to = round((global_frame + seg_len) / export_fps, 6)
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        seg = cam_segments.get(cam) or {}
                        old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
                        raw_old_to = seg.get("to_timestamp")
                        old_to = _finite_float_or(raw_old_to, -1.0)
                        w, h = phys_dims[cam]
                        written = _encode_trimmed_video_segment(
                            src_mp4,
                            container=phys_containers[cam],
                            out_stream=phys_streams[cam],
                            fps=fps,
                            src_from_ts=old_from,
                            src_to_ts=old_to if old_to > old_from else None,
                            trim_in=t_in,
                            trim_out=t_out,
                            global_frame_offset=global_frame,
                            target_width=w,
                            target_height=h,
                        )
                        if written != seg_len:
                            raise RuntimeError(
                                f"物理裁剪编码相机 {cam}（轨迹 {old_ep_idx}）帧数不匹配：期望 {seg_len} 帧，实际 {written} 帧"
                            )
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = 0
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to

            new_episode_rows.append(ep_row)
            global_frame += seg_len

        if effective_mode == "physical":
            for cam in cameras:
                for pkt in phys_streams[cam].encode():
                    phys_containers[cam].mux(pkt)
            for container in phys_containers.values():
                container.close()
            phys_containers.clear()

        # Write clean Parquet files (official LeRobot v3.0 index-based meta/tasks.parquet!)
        data_table = pa.table({
            "episode_index": pa.array(all_ep_idx, type=pa.int64()),
            "frame_index": pa.array(all_frame_idx, type=pa.int64()),
            "index": pa.array(all_index, type=pa.int64()),
            "timestamp": pa.array(all_ts, type=pa.float32()),
            "task_index": pa.array(all_task_idx, type=pa.int64()),
            "observation.state": pa.array(all_state, type=pa.list_(pa.float32())),
            "action": pa.array(all_action, type=pa.list_(pa.float32())),
        })
        pq.write_table(data_table, target / "data" / "chunk-000" / "file-000.parquet")
        pq.write_table(
            pa.Table.from_pylist(new_episode_rows),
            target / "meta" / "episodes" / "chunk-000" / "file-000.parquet",
        )
        write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", tasks_list)

        # Build clean v3.0 meta/info.json with real codec & dimensions (never hardcoded h264 for AV1!)
        state_dim = len(all_state[0]) if all_state else 0
        action_dim = len(all_action[0]) if all_action else 0
        src_features = info.get("features") or {}
        first_ep_meta = episodes_data[kept_plan[0][0]]
        new_features: dict[str, Any] = {
            "observation.state": {
                "dtype": "float32",
                "shape": [state_dim],
                **({"names": src_features["observation.state"]["names"]}
                   if isinstance(src_features.get("observation.state"), dict) and src_features["observation.state"].get("names")
                   else {}),
            },
            "action": {
                "dtype": "float32",
                "shape": [action_dim],
                **({"names": src_features["action"]["names"]}
                   if isinstance(src_features.get("action"), dict) and src_features["action"].get("names")
                   else {}),
            },
            "timestamp": {"dtype": "float32", "shape": [1]},
            "frame_index": {"dtype": "int64", "shape": [1]},
            "episode_index": {"dtype": "int64", "shape": [1]},
            "index": {"dtype": "int64", "shape": [1]},
            "task_index": {"dtype": "int64", "shape": [1]},
        }
        for cam in cameras:
            src_cam_feat = src_features.get(cam) or {}
            cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
            if effective_mode == "physical" and cam in phys_dims:
                w, h = phys_dims[cam]
                shape = [h, w, 3]
                codec_name = "h264"
            else:
                src_shape = src_cam_feat.get("shape")
                if isinstance(src_shape, list) and len(src_shape) >= 2:
                    shape = list(src_shape)
                elif cam_info.get("width") and cam_info.get("height"):
                    shape = [int(cam_info["height"]), int(cam_info["width"]), 3]
                else:
                    shape = [240, 320, 3]
                vinfo = src_cam_feat.get("video_info") or src_cam_feat.get("info") or {}
                codec_name = str(cam_info.get("codec") or vinfo.get("video.codec") or "h264")
            new_features[cam] = {
                "dtype": "video",
                "shape": shape,
                "names": ["height", "width", "channels"],
                "info": {
                    "video.fps": export_fps,
                    "video.codec": codec_name,
                    "video.height": int(shape[0]),
                    "video.width": int(shape[1]),
                    "video.pix_fmt": "yuv420p",
                    "video.is_depth_map": False,
                    "has_audio": False,
                },
            }

        splits = compute_splits_dict(len(new_episode_rows), val_ratio)
        new_info: dict[str, Any] = {
            "codebase_version": "v3.0",
            "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
            "total_episodes": len(new_episode_rows),
            "total_frames": global_frame,
            "total_tasks": len(tasks_list),
            "chunks_size": 1000,
            "fps": export_fps,
            "splits": splits,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "features": new_features,
        }
        if cameras:
            new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
        (target / "meta" / "info.json").write_text(
            json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        # Recompute exact LeRobot v3.0 / OpenPI meta/stats.json + zero-variance warnings
        stats_payload, stats_warnings = compute_lerobot_stats(
            target_root=target,
            cameras=cameras,
            all_state=all_state,
            all_action=all_action,
            all_ts=all_ts,
            all_frame_idx=all_frame_idx,
            all_ep_idx=all_ep_idx,
            all_index=all_index,
            all_task_idx=all_task_idx,
            state_names=_extract_channel_names(src_features, "observation.state"),
            action_names=_extract_channel_names(src_features, "action"),
        )
        (target / "meta" / "stats.json").write_text(
            json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        # Post-export FrameTimestampError self-verification
        ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
    except Exception:
        export_failed = True
        raise
    finally:
        for container in phys_containers.values():
            try:
                container.close()
            except Exception:
                pass
        if export_failed:
            if created_target and target.exists():
                shutil.rmtree(target, ignore_errors=True)
            elif target.is_dir():
                for child in ("meta", "data", "videos", "QUALITY_REPORT.json", "QUALITY_REPORT.md"):
                    p = target / child
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    elif p.exists():
                        p.unlink(missing_ok=True)

    summary = compute_before_after_summary(episodes_summary, recipe, repo_or_path=str(source_root))
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    report_payload = {
        "generator": f"robodata-studio {APP_VERSION} (rules {RULE_VERSION})",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "export_mode": effective_mode,
        "subtask_mode": subtask_mode,
        "min_frames": min_frames,
        "skipped_short": skipped_short,
        "splits": splits,
        "video_link_modes": sorted(link_modes),
        "elapsed_ms": elapsed_ms,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "before_after": summary,
        "recipe": recipe,
    }
    (target / "QUALITY_REPORT.json").write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_lines = [
        "# RoboData Studio 清洗导出报告",
        "",
        f"- **导出模式**：`{effective_mode}` / 子任务模式 `{subtask_mode}`（耗时 `{elapsed_ms} ms`）",
        f"- **轨迹数量**：`{summary['episodes_before']}` → **`{len(new_episode_rows)}`**（剔除 `{summary['dropped_count']}` 条坏片，跳过过短 `{len(skipped_short)}` 条）",
        f"- **总帧数**：`{summary['frames_before']}` → **`{global_frame}`**（裁剪 `{summary['trimmed_episodes']}` 条轨迹，净省 `{summary['removed_frames']}` 帧 / `{summary['frame_savings_pct']}%`；线性插值修复 `{summary['repaired_spike_count']}` 处孤立单帧飞点）",
        f"- **任务指令**：重标 `{summary['relabeled_episodes']}` 条 · 切分子任务 `{summary['segmented_episodes']}` 条（输出 `{len(tasks_list)}` 个任务指令）",
        f"- **数据集切分**：`{json.dumps(splits, ensure_ascii=False)}`",
        f"- **meta/stats.json 重算**：已生成（含 `q01/q99`；零方差预警 `{len(stats_warnings)}` 项）",
        f"- **视频时间戳容差自检**：`{'PASS' if ts_verify['ok'] else 'WARN'}`（校验 `{ts_verify['checked_segments']}` 段，最大漂移 `{ts_verify['max_duration_drift_s']} s`）",
        "",
    ]
    (target / "QUALITY_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")

    if progress_cb:
        progress_cb({"stage": "done", "completed": total_steps, "total": total_steps})

    return {
        "output_dir": str(target),
        "mode": effective_mode,
        "subtask_mode": subtask_mode,
        "elapsed_ms": elapsed_ms,
        "episodes_exported": len(new_episode_rows),
        "frames_exported": global_frame,
        "tasks_exported": len(tasks_list),
        "splits": splits,
        "skipped_short": skipped_short,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "video_link_modes": sorted(link_modes),
        "cross_device_copy": "copy" in link_modes,
        "repaired_spike_episodes": summary["repaired_spike_episodes"],
        "repaired_spike_count": summary["repaired_spike_count"],
        "summary": summary,
    }
