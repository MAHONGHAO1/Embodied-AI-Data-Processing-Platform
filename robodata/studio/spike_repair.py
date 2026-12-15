"""Signal spike detection, lossless single-frame neighbor interpolation, and effective episode scoring."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .channel_semantics import (
    classify_channels,
    compute_semantic_diffs_and_bridge,
    interpolate_semantic_frame,
)


def _detect_signal_spikes(
    matrix: np.ndarray,
    max_step_delta: float = 0.0,
    feature_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect single-frame glitches and large step jumps across all channels (geometry-aware)."""
    n = matrix.shape[0]
    if n < 3:
        return []
    if not np.isfinite(matrix).all():
        return []

    semantics = classify_channels(matrix, feature_names)
    diffs, bridge = compute_semantic_diffs_and_bridge(matrix, semantics)  # (n-1, D), (n-2, D)
    findings: list[dict[str, Any]] = []

    # 1. Optional hard absolute step threshold
    if max_step_delta > 0:
        row_max = diffs.max(axis=1)
        exceed = np.flatnonzero(row_max > max_step_delta)
        for idx in exceed[:12]:
            dim = int(np.argmax(diffs[idx]))
            findings.append({
                "row_index": int(idx + 1),
                "dimension": dim,
                "delta": round(float(diffs[idx, dim]), 4),
                "kind": "absolute_step",
            })

    # 2. Adaptive isolated spike detection: exclude bilateral impulse candidates BEFORE estimating
    #    the baseline median step so short trajectories (e.g. 8 frames) aren't blinded by p95 inflation!
    if n >= 5:
        in_jump = diffs[:-1]   # (n-2, D): step into frame t
        out_jump = diffs[1:]   # (n-2, D): step out of frame t
        min_edge = np.minimum(in_jump, out_jump)
        bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
        if not bool(bilateral.any()):
            return findings
        edge_is_candidate = np.zeros_like(diffs, dtype=bool)
        edge_is_candidate[:-1] |= bilateral
        edge_is_candidate[1:] |= bilateral

        baseline = np.empty(matrix.shape[1], dtype=np.float64)
        for d in range(matrix.shape[1]):
            clean_edges = diffs[~edge_is_candidate[:, d], d]
            if clean_edges.size > 0:
                baseline[d] = float(np.median(clean_edges))
            else:
                baseline[d] = float(np.median(diffs[:, d]))

        scale = np.maximum(baseline, 1e-3)
        chan_span = np.ptp(matrix, axis=0)
        spike_mask = bilateral & (min_edge > np.maximum.reduce([scale * 15.0, np.full_like(scale, 2.5), chan_span * 0.08]))
        hit_rows = np.flatnonzero(spike_mask.any(axis=1))
        seen_rows = {f["row_index"] for f in findings}
        for r in hit_rows[:12]:
            row_idx = int(r + 1)
            if row_idx in seen_rows:
                continue
            dim = int(np.argmax(min_edge[r] / np.maximum(scale, 1e-6)))
            findings.append({
                "row_index": row_idx,
                "dimension": dim,
                "delta": round(float(max(in_jump[r, dim], out_jump[r, dim])), 4),
                "kind": "isolated_spike",
            })
            seen_rows.add(row_idx)

    return findings


def detect_all_spike_targets(
    state: np.ndarray | None,
    action: np.ndarray | None,
    *,
    max_step_delta: float = 0.0,
    feature_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return full (untruncated) list of detected spike (column, frame, dims) targets for exact resolution checks."""
    targets: list[dict[str, Any]] = []
    for col_name, mat in (("observation.state", state), ("action", action)):
        if mat is None or mat.ndim != 2 or mat.shape[0] < 3 or mat.shape[1] == 0:
            continue
        if not np.isfinite(mat).all():
            continue
        semantics = classify_channels(mat, feature_names)
        diffs, bridge = compute_semantic_diffs_and_bridge(mat, semantics)
        row_dims: dict[int, set[int]] = {}

        if max_step_delta > 0:
            exceed_r, exceed_d = np.nonzero(diffs > max_step_delta)
            for r, d in zip(exceed_r.tolist(), exceed_d.tolist()):
                row_dims.setdefault(int(r + 1), set()).add(int(d))

        if mat.shape[0] >= 5:
            in_jump = diffs[:-1]
            out_jump = diffs[1:]
            min_edge = np.minimum(in_jump, out_jump)
            bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
            if bool(bilateral.any()):
                edge_is_candidate = np.zeros_like(diffs, dtype=bool)
                edge_is_candidate[:-1] |= bilateral
                edge_is_candidate[1:] |= bilateral
                baseline = np.empty(mat.shape[1], dtype=np.float64)
                for d in range(mat.shape[1]):
                    clean_edges = diffs[~edge_is_candidate[:, d], d]
                    baseline[d] = float(np.median(clean_edges)) if clean_edges.size > 0 else float(np.median(diffs[:, d]))
                scale = np.maximum(baseline, 1e-3)
                chan_span = np.ptp(mat, axis=0)
                spike_mask = bilateral & (
                    min_edge > np.maximum.reduce([scale * 15.0, np.full_like(scale, 2.5), chan_span * 0.08])
                )
                hit_r, hit_d = np.nonzero(spike_mask)
                for r, d in zip(hit_r.tolist(), hit_d.tolist()):
                    row_dims.setdefault(int(r + 1), set()).add(int(d))

        for frame_idx, dims in sorted(row_dims.items()):
            targets.append({"column": col_name, "frame": frame_idx, "dims": sorted(dims)})
    return targets


def are_episode_spikes_resolved(
    ep: dict[str, Any],
    repairs: list[dict[str, Any]] | None,
) -> bool:
    """Strictly verify every detected (column, frame, dim) spike in `ep` is covered by `repairs`."""
    if not repairs:
        return False
    metrics = ep.get("metrics") or {}
    repaired_keys: set[tuple[str, int, int]] = set()
    repaired_frames: set[int] = set()
    for item in repairs:
        if not isinstance(item, dict):
            continue
        col = str(item.get("column") or "")
        try:
            frame = int(item.get("frame", -1))
        except (TypeError, ValueError):
            continue
        dims = item.get("dims")
        if frame < 1 or not isinstance(dims, list):
            continue
        repaired_frames.add(frame)
        for d in dims:
            if not isinstance(d, bool):
                try:
                    repaired_keys.add((col, frame, int(d)))
                except (TypeError, ValueError):
                    pass

    spike_targets = metrics.get("spike_targets")
    if isinstance(spike_targets, list) and spike_targets:
        required_keys: set[tuple[str, int, int]] = set()
        for tgt in spike_targets:
            if not isinstance(tgt, dict):
                continue
            col = str(tgt.get("column") or "")
            frame = int(tgt.get("frame", -1))
            for d in (tgt.get("dims") or []):
                required_keys.add((col, frame, int(d)))
        return bool(required_keys) and required_keys.issubset(repaired_keys)

    # Legacy fallback for older cached summaries without spike_targets
    ep_spike_frames = {int(f) for f in (metrics.get("spike_frames") or [])}
    return bool(ep_spike_frames) and ep_spike_frames.issubset(repaired_frames)


def episode_min_stream_frames(ep: dict[str, Any]) -> int | None:
    """Return shortest camera frame count when a camera stream is shorter than `row_count`."""
    n_frames = int(ep.get("row_count", 0))
    if n_frames <= 1:
        return None
    min_sf = (ep.get("metrics") or {}).get("min_stream_frames")
    if isinstance(min_sf, (int, float)) and not isinstance(min_sf, bool):
        val = int(min_sf)
        if 1 <= val < n_frames:
            return val
    candidates: list[int] = []
    for it in (ep.get("issues") or []):
        if it.get("rule") != "video_frame_count":
            continue
        ev = it.get("evidence") or {}
        raw = ev.get("image_frames") if ev.get("image_frames") is not None else ev.get("video_frames")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            val = int(raw)
            if 1 <= val < n_frames:
                candidates.append(val)
    return min(candidates) if candidates else None


def is_episode_tail_mismatch_resolved(
    ep: dict[str, Any],
    trim: list[int] | tuple[int, int] | None,
) -> bool:
    """Return True when active `trim` clamps `t_out` within every camera's available tail frames."""
    if not trim or len(trim) != 2:
        return False
    n_frames = int(ep.get("row_count", 0))
    if n_frames <= 1:
        return False
    min_sf = episode_min_stream_frames(ep)
    if min_sf is None:
        return False
    t_in = max(0, min(n_frames - 1, int(trim[0])))
    t_out = max(t_in, min(n_frames - 1, int(trim[1])))
    if t_out >= min_sf:
        return False
    # Ensure no video_frame_count issue had an excess stream (> row_count) rather than a tail shortfall
    for it in (ep.get("issues") or []):
        if it.get("rule") != "video_frame_count":
            continue
        ev = it.get("evidence") or {}
        raw = ev.get("image_frames") if ev.get("image_frames") is not None else ev.get("video_frames")
        if isinstance(raw, (int, float)) and int(raw) > n_frames:
            return False
    return True


def idle_trim_score_recovery(metrics: dict[str, Any], cut: int, n_frames: int) -> int:
    """Return the exact head/tail idle penalty recovered when `cut` frames are trimmed."""
    if cut <= 0 or n_frames <= 0 or not metrics.get("head_tail_idle_flagged"):
        return 0
    penalty = min(22.0, max(6.0, float(metrics.get("idle_ratio", 0.0)) * 45.0))
    sug_in, sug_out = metrics.get("suggested_trim_in"), metrics.get("suggested_trim_out")
    if sug_in is not None and sug_out is not None:
        sug_cut = max(1, n_frames - (int(sug_out) - int(sug_in) + 1))
        frac = min(1.0, cut / sug_cut)
    else:
        frac = 1.0
    return int(round(penalty * frac))


def _effective_kept_cut_and_trim(
    n_frames: int,
    trim: Any,
    raw_segs: Any,
) -> tuple[int, list[int] | None]:
    if n_frames <= 0:
        return 0, None
    t_bounds: tuple[int, int] | None = None
    if isinstance(trim, (list, tuple)) and len(trim) == 2:
        t_in = max(0, min(n_frames - 1, int(trim[0])))
        t_out = max(t_in, min(n_frames - 1, int(trim[1])))
        t_bounds = (t_in, t_out)
    if isinstance(raw_segs, list) and raw_segs:
        spans: list[tuple[int, int]] = []
        for seg in raw_segs:
            if not isinstance(seg, dict):
                continue
            try:
                s = max(0, min(n_frames - 1, int(seg.get("start", 0))))
                e = max(s, min(n_frames - 1, int(seg.get("end", n_frames - 1))))
            except (TypeError, ValueError):
                continue
            if t_bounds is not None:
                s, e = max(s, t_bounds[0]), min(e, t_bounds[1])
            if s <= e:
                spans.append((s, e))
        if spans:
            spans.sort()
            dedup: list[tuple[int, int]] = []
            for s, e in spans:
                if dedup and s <= dedup[-1][1]:
                    s = dedup[-1][1] + 1
                    if s > e:
                        continue
                dedup.append((s, e))
            if dedup:
                kept_len = sum(e - s + 1 for s, e in dedup)
                return max(0, n_frames - kept_len), [dedup[0][0], dedup[-1][1]]
    if t_bounds is not None:
        kept_len = t_bounds[1] - t_bounds[0] + 1
        return max(0, n_frames - kept_len), [t_bounds[0], t_bounds[1]]
    return 0, None


def effective_episode_score_and_grade(
    ep: dict[str, Any],
    recipe: dict[str, Any],
) -> tuple[int, str]:
    """Single source of truth for post-remedy (score, grade) across trims, segments, lag, smooth & spikes."""
    key = str(ep.get("episode_index"))
    ep_score = int(ep.get("score", 100))
    n_frames = int(ep.get("row_count", 0))
    metrics = ep.get("metrics") or {}
    trims = recipe.get("trims") or {}
    segments_map = recipe.get("segments") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}
    lag_shifts_map = recipe.get("lag_shifts") or {}
    smooth_configs_map = recipe.get("smooth_configs") or {}

    cut, eff_trim = _effective_kept_cut_and_trim(n_frames, trims.get(key), segments_map.get(key))
    if cut > 0 and metrics.get("head_tail_idle_flagged"):
        ep_score = min(100, ep_score + idle_trim_score_recovery(metrics, cut, n_frames))

    lag_aligned = int(lag_shifts_map.get(key) or 0) != 0
    if lag_aligned and metrics.get("lag_flagged"):
        lag_pen = int(round(min(16.0, 8.0 + abs(int(metrics.get("lag_frames") or 0)) * 2.0)))
        ep_score = min(100, ep_score + lag_pen)

    smooth_cfg = smooth_configs_map.get(key)
    smooth_resolved = bool(smooth_cfg) and (
        not isinstance(smooth_cfg, dict) or smooth_cfg.get("resolved") is not False
    )
    if smooth_resolved and metrics.get("high_action_jerk_flagged"):
        jerk_pen = int(round(min(25.0, max(10.0, float(metrics.get("jerk_index", 0.0)) * 6.0))))
        ep_score = min(100, ep_score + jerk_pen)

    spikes_resolved = are_episode_spikes_resolved(ep, spike_repairs_map.get(key))
    tail_resolved = is_episode_tail_mismatch_resolved(ep, eff_trim)
    hard_rules = {
        str(it.get("rule"))
        for it in (ep.get("issues") or [])
        if it.get("severity") == "error"
    }
    remaining_hard = set(hard_rules)
    if spikes_resolved and "signal_step_spike" in remaining_hard:
        bonus = 35 if len(remaining_hard) == 1 else 15
        ep_score = min(100, ep_score + bonus)
        remaining_hard.discard("signal_step_spike")
    if tail_resolved and "video_frame_count" in remaining_hard:
        bonus = 35 if len(remaining_hard) == 1 else 15
        ep_score = min(100, ep_score + bonus)
        remaining_hard.discard("video_frame_count")

    if remaining_hard:
        grade = "error"
    else:
        remaining_warn = any(
            it.get("severity") == "warning"
            and not (it.get("rule") == "head_tail_idle" and cut > 0)
            and not (it.get("rule") == "state_action_lag" and lag_aligned)
            and not (it.get("rule") == "high_action_jerk" and smooth_resolved)
            for it in (ep.get("issues") or [])
        )
        grade = "warn" if (remaining_warn or ep_score < 80) else "good"
    return ep_score, grade


def _collect_safe_repair_dims(
    mat: np.ndarray,
    spike_mask: np.ndarray,
    r: int,
    semantics: dict[str, Any],
) -> tuple[list[int], dict[str, Any]]:
    """Collect isolated single-frame dims safe to repair and attach non-linear geometry metadata."""
    inner_n = spike_mask.shape[0]
    row_hits = np.flatnonzero(spike_mask[r])
    if row_hits.size == 0:
        return [], {}
    discrete_dims: set[int] = semantics.get("discrete_dims") or set()
    safe_set: set[int] = set()
    for d in row_hits.tolist():
        prev_bad = bool(r > 0 and spike_mask[r - 1, d])
        next_bad = bool(r + 1 < inner_n and spike_mask[r + 1, d])
        if prev_bad or next_bad:
            continue
        if d in discrete_dims and abs(float(mat[r, d]) - float(mat[r + 2, d])) > 1e-4:
            continue
        safe_set.add(int(d))
    if not safe_set:
        return [], {}

    meta: dict[str, Any] = {}
    hit_quats = [list(g) for g in (semantics.get("quat_groups") or ()) if any(dim in safe_set for dim in g)]
    if hit_quats:
        for grp in hit_quats:
            safe_set.update(grp)
        meta["quat_groups"] = hit_quats
    hit_eulers = sorted(d for d in safe_set if d in (semantics.get("euler_dims") or set()))
    if hit_eulers:
        meta["euler_dims"] = hit_eulers
    hit_discrete = sorted(d for d in safe_set if d in discrete_dims)
    if hit_discrete:
        meta["discrete_dims"] = hit_discrete
    return sorted(safe_set), meta


def detect_repairable_spikes(
    state: np.ndarray | None,
    action: np.ndarray | None,
    *,
    max_step_delta: float = 0.0,
    feature_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect strictly isolated 1-frame impulse spikes safe for geometry-aware neighbor repair."""
    repairs: list[dict[str, Any]] = []
    for col_name, mat in (("observation.state", state), ("action", action)):
        if mat is None or mat.ndim != 2 or mat.shape[0] < 5 or mat.shape[1] == 0:
            continue
        if not np.isfinite(mat).all():
            continue
        semantics = classify_channels(mat, feature_names)
        diffs, bridge = compute_semantic_diffs_and_bridge(mat, semantics)
        in_jump = diffs[:-1]
        out_jump = diffs[1:]
        min_edge = np.minimum(in_jump, out_jump)
        bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
        if not bool(bilateral.any()):
            continue
        edge_is_candidate = np.zeros_like(diffs, dtype=bool)
        edge_is_candidate[:-1] |= bilateral
        edge_is_candidate[1:] |= bilateral

        baseline = np.empty(mat.shape[1], dtype=np.float64)
        for d in range(mat.shape[1]):
            clean_edges = diffs[~edge_is_candidate[:, d], d]
            baseline[d] = float(np.median(clean_edges)) if clean_edges.size > 0 else float(np.median(diffs[:, d]))
        scale = np.maximum(baseline, 1e-3)
        chan_span = np.ptp(mat, axis=0)
        spike_mask = bilateral & (
            min_edge > np.maximum.reduce([scale * 15.0, np.full_like(scale, 2.5), chan_span * 0.08])
        )
        if max_step_delta > 0:
            spike_mask |= bilateral & (min_edge > max_step_delta)

        for r in range(spike_mask.shape[0]):
            safe_dims, geom_meta = _collect_safe_repair_dims(mat, spike_mask, r, semantics)
            if safe_dims:
                max_d = max(float(max(in_jump[r, d], out_jump[r, d])) for d in safe_dims)
                entry: dict[str, Any] = {
                    "column": col_name,
                    "frame": int(r + 1),
                    "dims": safe_dims,
                    "max_delta": round(max_d, 4),
                }
                entry.update(geom_meta)
                repairs.append(entry)
    return repairs


def _merge_item_semantics(base: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    quat_groups = list(base.get("quat_groups") or [])
    existing_q = {tuple(g) for g in quat_groups}
    for raw_g in item.get("quat_groups") or []:
        if isinstance(raw_g, (list, tuple)) and len(raw_g) == 4:
            gt = tuple(int(x) for x in raw_g)
            if gt not in existing_q:
                quat_groups.append(gt)
                existing_q.add(gt)
    euler_dims = set(base.get("euler_dims") or set())
    for d in item.get("euler_dims") or []:
        euler_dims.add(int(d))
    discrete_dims = set(base.get("discrete_dims") or set())
    for d in item.get("discrete_dims") or []:
        discrete_dims.add(int(d))
    return {"quat_groups": quat_groups, "euler_dims": euler_dims, "discrete_dims": discrete_dims}


def apply_spike_repairs_to_matrices(
    state: np.ndarray,
    action: np.ndarray,
    repairs: list[dict[str, Any]] | None,
    *,
    feature_names: list[str] | None = None,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Return copies of (state, action) with isolated spike frames repaired using channel-aware geometry."""
    if not repairs:
        return state, action, 0
    new_state = np.array(state, copy=True)
    new_action = np.array(action, copy=True)
    state_sem = classify_channels(state, feature_names)
    action_sem = classify_channels(action, feature_names)
    repaired_frames: set[tuple[str, int]] = set()

    for item in repairs:
        if not isinstance(item, dict):
            continue
        col = str(item.get("column") or "")
        try:
            frame = int(item.get("frame", -1))
        except (TypeError, ValueError):
            continue
        dims = item.get("dims")
        if not isinstance(dims, list) or not dims:
            continue
        if col == "observation.state":
            orig, dst, base_sem = state, new_state, state_sem
        elif col == "action":
            orig, dst, base_sem = action, new_action, action_sem
        else:
            continue
        if orig.ndim != 2 or frame <= 0 or frame >= orig.shape[0] - 1:
            continue
        parsed_dims: list[int] = []
        for raw_d in dims:
            try:
                parsed_dims.append(int(raw_d))
            except (TypeError, ValueError):
                continue
        sem = _merge_item_semantics(base_sem, item)
        repaired_vals = interpolate_semantic_frame(orig, frame, parsed_dims, sem)
        if repaired_vals:
            for d, val in repaired_vals.items():
                if math.isfinite(val):
                    dst[frame, d] = np.float32(val)
            repaired_frames.add((col, frame))
    return new_state, new_action, len(repaired_frames)
