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
from .metrics import effective_episode_score_and_grade, episode_min_stream_frames
from .signal_remedies import normalize_lag_shifts, normalize_smooth_configs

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
    "sanitize_recipe_dict",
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


def sanitize_recipe_dict(
    raw_data: dict[str, Any],
    *,
    session_id: str,
    source_root: Path,
    episode_rows: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Single source-of-truth validator and bounds clamper for stored, sidecar, or imported recipes."""
    data = raw_data["recipe"] if isinstance(raw_data.get("recipe"), dict) else raw_data
    valid_eps = set(episode_rows.keys()) if episode_rows is not None else None

    def _ep_allowed(k_str: str) -> tuple[bool, int]:
        if not k_str.lstrip("-").isdigit():
            return False, 0
        ep_i = int(k_str)
        if valid_eps is not None and ep_i not in valid_eps:
            return False, ep_i
        n_rows = int(episode_rows[ep_i]) if (episode_rows is not None and ep_i in episode_rows) else 10**9
        return True, max(1, n_rows)

    decisions: dict[str, str] = {}
    for k, v in (data.get("decisions") or {}).items():
        ks = str(k)
        ok, _ = _ep_allowed(ks)
        if ok and v in {"keep", "drop"}:
            decisions[ks] = str(v)

    trims: dict[str, list[int]] = {}
    for k, v in (data.get("trims") or {}).items():
        ks = str(k)
        ok, n_rows = _ep_allowed(ks)
        if ok and isinstance(v, list) and len(v) == 2:
            try:
                s = max(0, min(n_rows - 1, int(v[0])))
                e = max(s, min(n_rows - 1, int(v[1])))
                trims[ks] = [s, e]
            except (TypeError, ValueError):
                continue

    task_overrides: dict[str, str] = {}
    for k, v in (data.get("task_overrides") or {}).items():
        ks = str(k)
        ok, _ = _ep_allowed(ks)
        if ok and isinstance(v, str) and v.strip():
            task_overrides[ks] = v.strip()[:240]

    segments: dict[str, list[dict[str, Any]]] = {}
    for k, segs in (data.get("segments") or {}).items():
        ks = str(k)
        ok, n_rows = _ep_allowed(ks)
        if ok and isinstance(segs, list) and segs:
            norm_s = normalize_segments(segs, n_rows)
            if norm_s:
                segments[ks] = norm_s

    spike_repairs: dict[str, list[dict[str, Any]]] = {}
    raw_repairs = data.get("spike_repairs")
    if isinstance(raw_repairs, dict):
        for k, reps in raw_repairs.items():
            ks = str(k)
            ok, n_rows = _ep_allowed(ks)
            if ok and isinstance(reps, list) and reps:
                clean_r = normalize_spike_repairs(reps, n_rows)
                if clean_r:
                    spike_repairs[ks] = clean_r

    raw_lags = normalize_lag_shifts(data.get("lag_shifts"))
    lag_shifts = {k: v for k, v in raw_lags.items() if _ep_allowed(k)[0]}
    raw_smooth = normalize_smooth_configs(data.get("smooth_configs"))
    smooth_configs = {k: v for k, v in raw_smooth.items() if _ep_allowed(k)[0]}

    return {
        "schema_version": 3,
        "session_id": session_id,
        "source_root": str(source_root),
        "updated_at": str(data.get("updated_at")) if data.get("updated_at") else None,
        "decisions": decisions,
        "trims": trims,
        "task_overrides": task_overrides,
        "segments": segments,
        "spike_repairs": spike_repairs,
        "lag_shifts": lag_shifts,
        "smooth_configs": smooth_configs,
    }


def load_recipe(session_id: str, source_root: Path, cache_root: Path | None = None) -> dict[str, Any]:
    path = recipe_path_for(session_id, cache_root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return sanitize_recipe_dict(data, session_id=session_id, source_root=source_root)
        except (OSError, ValueError, TypeError):
            pass
    return sanitize_recipe_dict({}, session_id=session_id, source_root=source_root)


def save_recipe(recipe: dict[str, Any], cache_root: Path | None = None) -> Path:
    path = recipe_path_for(recipe["session_id"], cache_root)
    now_iso = datetime.now(timezone.utc).isoformat()
    recipe["schema_version"] = 3
    recipe["updated_at"] = now_iso
    payload = {**recipe}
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


def _summarize_kept_episode(
    ep: dict[str, Any],
    key: str,
    *,
    recipe: dict[str, Any],
    min_frames_warn: int,
) -> dict[str, Any]:
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}
    segments_map = recipe.get("segments") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}
    lag_shifts_map = recipe.get("lag_shifts") or {}
    smooth_configs_map = recipe.get("smooth_configs") or {}
    n_frames = int(ep.get("row_count", 0))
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
    else:
        split_count = 1
        if trim and n_frames > 0:
            t_in = max(0, min(n_frames - 1, int(trim[0])))
            t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            kept_len = t_out - t_in + 1
            cut = max(0, n_frames - kept_len)
            if cut > 0:
                trimmed_ep, trimmed_frames = 1, cut
            is_short = kept_len < min_frames_warn
            eff_out = t_out
        else:
            kept_len = n_frames
            is_short = n_frames < min_frames_warn
            eff_out = max(0, n_frames - 1)

    min_sf = episode_min_stream_frames(ep)
    ep_repairs = spike_repairs_map.get(key) or []
    active_repairs = _resolve_active_repairs(ep_repairs, segs, trim, n_frames)
    lag_aligned = bool(int(lag_shifts_map.get(key) or 0) != 0)
    smoothed = bool(smooth_configs_map.get(key))
    ep_score, eff_grade = effective_episode_score_and_grade(ep, recipe)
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
        "has_hard_error": int(eff_grade == "error"),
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
            recipe=recipe,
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
