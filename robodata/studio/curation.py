"""Non-destructive curation recipe persistence, Before/After summary, and export re-exports."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import uuid

import numpy as np

from ..config import runtime_home
from .exporter import export_clean_lerobot_v3
from .lerobot_stats import (
    _compute_scalar_stats,
    _compute_vector_stats,
    _encode_trimmed_video_segment,
    _extract_channel_names,
    _finite_float_or,
    _link_or_copy,
    _safe_float_list,
    _sample_video_rgb_stats,
    compute_lerobot_stats,
    compute_splits_dict,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .metrics import are_episode_spikes_resolved, episode_min_stream_frames, is_episode_tail_mismatch_resolved
from .signal_remedies import normalize_lag_shifts, normalize_smooth_configs
from .spike_repair import idle_trim_score_recovery

__all__ = [
    "_compute_scalar_stats",
    "_compute_vector_stats",
    "_encode_trimmed_video_segment",
    "_extract_channel_names",
    "_finite_float_or",
    "_link_or_copy",
    "_safe_float_list",
    "_sample_video_rgb_stats",
    "compute_before_after_summary",
    "compute_lerobot_stats",
    "compute_splits_dict",
    "export_clean_lerobot_v3",
    "load_recipe",
    "normalize_segments",
    "normalize_spike_repairs",
    "recipe_path_for",
    "save_recipe",
    "verify_exported_timestamps",
    "write_lerobot_v3_tasks_parquet",
]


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
                    "schema_version": 3,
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
                    "lag_shifts": normalize_lag_shifts(data.get("lag_shifts")),
                    "smooth_configs": normalize_smooth_configs(data.get("smooth_configs")),
                }
        except (OSError, ValueError, TypeError):
            pass
    return {
        "schema_version": 3,
        "session_id": session_id,
        "source_root": str(source_root),
        "updated_at": None,
        "decisions": {},
        "trims": {},
        "task_overrides": {},
        "segments": {},
        "spike_repairs": {},
        "lag_shifts": {},
        "smooth_configs": {},
    }


def save_recipe(recipe: dict[str, Any], cache_root: Path | None = None) -> Path:
    path = recipe_path_for(recipe["session_id"], cache_root)
    payload = {
        **recipe,
        "schema_version": 3,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


def _clamp_segments_to_trim(
    segs: list[dict[str, Any]],
    trim: list[int] | None,
    n_frames: int,
) -> list[dict[str, Any]]:
    if not (segs and trim and n_frames > 0):
        return segs
    t_in = max(0, min(n_frames - 1, int(trim[0])))
    t_out = max(t_in, min(n_frames - 1, int(trim[1])))
    clamped = []
    for s in segs:
        ns, ne = max(s["start"], t_in), min(s["end"], t_out)
        if ns <= ne:
            clamped.append({"start": ns, "end": ne, "task": s["task"]})
    return clamped


def _resolve_active_repairs(
    ep_repairs: list[dict[str, Any]],
    segs: list[dict[str, Any]],
    trim: list[int] | None,
    n_frames: int,
) -> list[dict[str, Any]]:
    if not (ep_repairs and n_frames > 0):
        return []
    if segs:
        return [
            r for r in ep_repairs
            if isinstance(r, dict) and any(s["start"] <= int(r.get("frame", -1)) <= s["end"] for s in segs)
        ]
    if trim:
        t_in_r = max(0, min(n_frames - 1, int(trim[0])))
        t_out_r = max(t_in_r, min(n_frames - 1, int(trim[1])))
        return [
            r for r in ep_repairs
            if isinstance(r, dict) and t_in_r <= int(r.get("frame", -1)) <= t_out_r
        ]
    return ep_repairs


def _apply_hard_error_resolution(
    ep: dict[str, Any],
    ep_score: int,
    spikes_resolved: bool,
    tail_resolved: bool,
) -> tuple[int, bool]:
    remaining_hard = {
        str(it.get("rule"))
        for it in (ep.get("issues") or [])
        if it.get("severity") == "error"
    }
    if spikes_resolved and "signal_step_spike" in remaining_hard:
        ep_score = min(100, ep_score + (35 if len(remaining_hard) == 1 else 15))
        remaining_hard.discard("signal_step_spike")
    if tail_resolved and "video_frame_count" in remaining_hard:
        ep_score = min(100, ep_score + (35 if len(remaining_hard) == 1 else 15))
        remaining_hard.discard("video_frame_count")
    return ep_score, bool(ep.get("grade") == "error" and remaining_hard)


def _summarize_kept_episode(
    ep: dict[str, Any],
    key: str,
    *,
    trims: dict[str, Any],
    task_overrides: dict[str, Any],
    segments_map: dict[str, Any],
    spike_repairs_map: dict[str, Any],
    lag_shifts_map: dict[str, Any],
    smooth_configs_map: dict[str, Any],
    min_frames_warn: int,
) -> dict[str, Any]:
    n_frames = int(ep.get("row_count", 0))
    ep_score = int(ep.get("score", 100))
    relabeled = bool(key in task_overrides and task_overrides[key])
    trim = trims.get(key)
    raw_segs = normalize_segments(segments_map.get(key), n_frames, str(ep.get("task") or "robot demonstration"))
    segs = _clamp_segments_to_trim(raw_segs, trim, n_frames)

    trimmed_ep = 0
    trimmed_frames = 0
    is_short = False
    if segs:
        split_count = len(segs)
        kept_len = sum(s["end"] - s["start"] + 1 for s in segs)
        cut = max(0, n_frames - kept_len)
        if cut > 0:
            trimmed_ep, trimmed_frames = 1, cut
        is_short = any((s["end"] - s["start"] + 1) < min_frames_warn for s in segs)
        eff_out = max(s["end"] for s in segs)
        eff_trim: list[int] | None = [min(s["start"] for s in segs), eff_out]
    else:
        split_count = 1
        if trim and n_frames > 0:
            t_in = max(0, min(n_frames - 1, int(trim[0])))
            t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            kept_len = t_out - t_in + 1
            cut = max(0, n_frames - kept_len)
            if cut > 0:
                trimmed_ep, trimmed_frames = 1, cut
                if ep.get("metrics", {}).get("head_tail_idle_flagged"):
                    ep_score = min(100, ep_score + idle_trim_score_recovery(ep.get("metrics") or {}, cut, n_frames))
            is_short = kept_len < min_frames_warn
            eff_out, eff_trim = t_out, [t_in, t_out]
        else:
            kept_len = n_frames
            is_short = n_frames < min_frames_warn
            eff_out, eff_trim = max(0, n_frames - 1), None

    min_sf = episode_min_stream_frames(ep)
    ep_repairs = spike_repairs_map.get(key) or []
    active_repairs = _resolve_active_repairs(ep_repairs, segs, trim, n_frames)
    lag_aligned = bool(int(lag_shifts_map.get(key) or 0) != 0)
    smoothed = bool(smooth_configs_map.get(key))
    if lag_aligned and ep.get("metrics", {}).get("lag_flagged"):
        ep_score = min(100, ep_score + 12)
    if smoothed and ep.get("metrics", {}).get("high_action_jerk_flagged"):
        ep_score = min(100, ep_score + 12)
    ep_score, has_hard_error = _apply_hard_error_resolution(
        ep,
        ep_score,
        are_episode_spikes_resolved(ep, ep_repairs),
        is_episode_tail_mismatch_resolved(ep, eff_trim),
    )
    return {
        "relabeled": int(relabeled),
        "segmented": int(bool(segs)),
        "subtask_segments": len(segs),
        "split_count": split_count,
        "trimmed_ep": trimmed_ep,
        "trimmed_frames": trimmed_frames,
        "is_short": is_short,
        "kept_len": kept_len,
        "tail_unaligned": int(min_sf is not None and eff_out >= min_sf),
        "repaired_ep": int(bool(active_repairs)),
        "repaired_count": len(active_repairs),
        "lag_aligned": int(lag_aligned),
        "smoothed": int(smoothed),
        "ep_score": ep_score,
        "has_hard_error": int(has_hard_error),
    }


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
    lag_shifts_map = recipe.get("lag_shifts") or {}
    smooth_configs_map = recipe.get("smooth_configs") or {}

    total_eps = len(episodes)
    total_frames_before = sum(int(ep.get("row_count", 0)) for ep in episodes)
    scores_before = [int(ep.get("score", 100)) for ep in episodes]
    avg_score_before = round(sum(scores_before) / max(1, len(scores_before)), 1)
    hard_errors_before = sum(1 for ep in episodes if ep.get("grade") == "error")

    kept_eps = exported_episodes_split = trimmed_episodes = trimmed_frames = 0
    repaired_spike_episodes = repaired_spike_count = tail_mismatch_unaligned = 0
    lag_aligned_episodes = smoothed_episodes = 0
    relabeled_episodes = segmented_episodes = subtask_segments_total = 0
    short_episodes_count = total_frames_after = hard_errors_after = 0
    dropped_indices: list[int] = []
    short_episode_indices: list[int] = []
    scores_after: list[int] = []

    for ep in episodes:
        ep_idx = int(ep["episode_index"])
        key = str(ep_idx)
        if decisions.get(key, "unreviewed") == "drop":
            dropped_indices.append(ep_idx)
            continue
        kept_eps += 1
        st = _summarize_kept_episode(
            ep,
            key,
            trims=trims,
            task_overrides=task_overrides,
            segments_map=segments_map,
            spike_repairs_map=spike_repairs_map,
            lag_shifts_map=lag_shifts_map,
            smooth_configs_map=smooth_configs_map,
            min_frames_warn=min_frames_warn,
        )
        relabeled_episodes += st["relabeled"]
        segmented_episodes += st["segmented"]
        subtask_segments_total += st["subtask_segments"]
        exported_episodes_split += st["split_count"]
        trimmed_episodes += st["trimmed_ep"]
        trimmed_frames += st["trimmed_frames"]
        if st["is_short"]:
            short_episodes_count += 1
            short_episode_indices.append(ep_idx)
        total_frames_after += st["kept_len"]
        tail_mismatch_unaligned += st["tail_unaligned"]
        repaired_spike_episodes += st["repaired_ep"]
        repaired_spike_count += st["repaired_count"]
        lag_aligned_episodes += st["lag_aligned"]
        smoothed_episodes += st["smoothed"]
        scores_after.append(st["ep_score"])
        hard_errors_after += st["has_hard_error"]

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
        "lag_aligned_episodes": lag_aligned_episodes,
        "smoothed_episodes": smoothed_episodes,
        "tail_mismatch_unaligned": tail_mismatch_unaligned,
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
