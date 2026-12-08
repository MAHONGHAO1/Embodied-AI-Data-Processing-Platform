"""Signal spike detection, lossless single-frame neighbor interpolation, and effective episode scoring."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def _detect_signal_spikes(matrix: np.ndarray, max_step_delta: float = 0.0) -> list[dict[str, Any]]:
    """Detect single-frame glitches and large step jumps across all channels (works on short episodes too)."""
    n = matrix.shape[0]
    if n < 3:
        return []
    if not np.isfinite(matrix).all():
        return []

    diffs = np.abs(np.diff(matrix, axis=0))  # (n-1, D)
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
        bridge = np.abs(matrix[2:] - matrix[:-2])  # distance between neighbors t-1 and t+1
        min_edge = np.minimum(in_jump, out_jump)
        bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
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
) -> list[dict[str, Any]]:
    """Return full (untruncated) list of detected spike (column, frame, dims) targets for exact resolution checks."""
    targets: list[dict[str, Any]] = []
    for col_name, mat in (("observation.state", state), ("action", action)):
        if mat is None or mat.ndim != 2 or mat.shape[0] < 3 or mat.shape[1] == 0:
            continue
        if not np.isfinite(mat).all():
            continue
        diffs = np.abs(np.diff(mat, axis=0))
        row_dims: dict[int, set[int]] = {}

        if max_step_delta > 0:
            exceed_r, exceed_d = np.nonzero(diffs > max_step_delta)
            for r, d in zip(exceed_r.tolist(), exceed_d.tolist()):
                row_dims.setdefault(int(r + 1), set()).add(int(d))

        if mat.shape[0] >= 5:
            in_jump = diffs[:-1]
            out_jump = diffs[1:]
            bridge = np.abs(mat[2:] - mat[:-2])
            min_edge = np.minimum(in_jump, out_jump)
            bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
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


def effective_episode_score_and_grade(
    ep: dict[str, Any],
    recipe: dict[str, Any],
) -> tuple[int, str]:
    """Compute effective (score, grade) for an episode after applying active trims & spike_repairs."""
    key = str(ep.get("episode_index"))
    ep_score = int(ep.get("score", 100))
    n_frames = int(ep.get("row_count", 0))
    trims = recipe.get("trims") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}

    trim = trims.get(key)
    if trim and len(trim) == 2 and n_frames > 0:
        t_in = max(0, min(n_frames - 1, int(trim[0])))
        t_out = max(t_in, min(n_frames - 1, int(trim[1])))
        cut = max(0, n_frames - (t_out - t_in + 1))
        if cut > 0 and (ep.get("metrics") or {}).get("head_tail_idle_flagged"):
            ep_score = min(100, ep_score + min(18, int(round((cut / max(1, n_frames)) * 40))))

    spikes_resolved = are_episode_spikes_resolved(ep, spike_repairs_map.get(key))
    tail_resolved = is_episode_tail_mismatch_resolved(ep, trim)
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
            and not (it.get("rule") == "head_tail_idle" and bool(trim))
            for it in (ep.get("issues") or [])
        )
        grade = "warn" if (remaining_warn or ep_score < 80) else "good"
    return ep_score, grade


def detect_repairable_spikes(
    state: np.ndarray | None,
    action: np.ndarray | None,
    *,
    max_step_delta: float = 0.0,
) -> list[dict[str, Any]]:
    """Detect strictly isolated 1-frame impulse spikes safe for linear neighbor interpolation."""
    repairs: list[dict[str, Any]] = []
    for col_name, mat in (("observation.state", state), ("action", action)):
        if mat is None or mat.ndim != 2 or mat.shape[0] < 5 or mat.shape[1] == 0:
            continue
        if not np.isfinite(mat).all():
            continue
        diffs = np.abs(np.diff(mat, axis=0))
        in_jump = diffs[:-1]
        out_jump = diffs[1:]
        bridge = np.abs(mat[2:] - mat[:-2])
        min_edge = np.minimum(in_jump, out_jump)
        bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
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

        inner_n = spike_mask.shape[0]
        for r in range(inner_n):
            row_hits = np.flatnonzero(spike_mask[r])
            if row_hits.size == 0:
                continue
            safe_dims: list[int] = []
            for d in row_hits:
                prev_bad = bool(r > 0 and spike_mask[r - 1, d])
                next_bad = bool(r + 1 < inner_n and spike_mask[r + 1, d])
                if not prev_bad and not next_bad:
                    safe_dims.append(int(d))
            if safe_dims:
                max_d = max(float(max(in_jump[r, d], out_jump[r, d])) for d in safe_dims)
                repairs.append({
                    "column": col_name,
                    "frame": int(r + 1),
                    "dims": safe_dims,
                    "max_delta": round(max_d, 4),
                })
    return repairs


def apply_spike_repairs_to_matrices(
    state: np.ndarray,
    action: np.ndarray,
    repairs: list[dict[str, Any]] | None,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Return copies of (state, action) with isolated spike frames replaced by neighbor midpoint."""
    if not repairs:
        return state, action, 0
    new_state = np.array(state, copy=True)
    new_action = np.array(action, copy=True)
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
            orig, dst = state, new_state
        elif col == "action":
            orig, dst = action, new_action
        else:
            continue
        if orig.ndim != 2 or frame <= 0 or frame >= orig.shape[0] - 1:
            continue
        applied_here = False
        for raw_d in dims:
            try:
                d = int(raw_d)
            except (TypeError, ValueError):
                continue
            if 0 <= d < orig.shape[1]:
                mid = 0.5 * (float(orig[frame - 1, d]) + float(orig[frame + 1, d]))
                if math.isfinite(mid):
                    dst[frame, d] = np.float32(mid)
                    applied_here = True
        if applied_here:
            repaired_frames.add((col, frame))
    return new_state, new_action, len(repaired_frames)
