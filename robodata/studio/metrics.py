"""Vectorized 17-rule embodied AI quality scoring and fast video header/deep inspection.

Stage 1 (sub-millisecond per episode):
  Pure-NumPy / PyArrow table integrity (10 rules) + 3 teleoperation soft metrics:
    - head_tail_idle   (auto-suggests [suggested_trim_in, suggested_trim_out])
    - high_action_jerk (sustained high-frequency jitter / hand tremor)
    - gripper_chatter  (rapid bistable gripper hesitation oscillations)

Stage 2 (background thread pool, streamed via SSE):
  Fast packet-only demux PTS check (no full pixel decode, no full-file SHA-256)
  + sparse 8-keyframe seek decode for camera_blackout_or_freeze detection.
"""

from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
from typing import Any

import av
import numpy as np

from ..quality import RULE_LABELS, json_safe

STUDIO_RULE_LABELS: dict[str, str] = {
    **RULE_LABELS,
    "head_tail_idle": "首尾静止死区",
    "high_action_jerk": "动作高频抖动 (Jerk)",
    "gripper_chatter": "夹爪反复犹豫抽搐",
    "camera_blackout_or_freeze": "相机黑屏或画面冻结",
}

REQUIRED_TABLE_COLUMNS = ("episode_index", "frame_index", "timestamp", "observation.state", "action")


def _to_2d_float_matrix(raw_column: list[Any] | np.ndarray) -> tuple[np.ndarray | None, list[int], list[int]]:
    """Convert a sequence of vectors into a (T, D) float64 matrix.

    Returns (matrix_or_none, bad_shape_rows, non_finite_rows).
    """
    n = len(raw_column)
    if n == 0:
        return None, [], []
    # Fast path: already a contiguous 2D numeric numpy array
    if isinstance(raw_column, np.ndarray) and raw_column.dtype != object:
        arr = raw_column.astype(np.float64, copy=False)
        if arr.ndim == 1:
            arr = arr[:, None]
        elif arr.ndim > 2:
            arr = arr.reshape(arr.shape[0], -1)
        finite_mask = np.isfinite(arr).all(axis=1)
        non_finite = np.flatnonzero(~finite_mask).tolist()
        return arr, [], non_finite

    bad_shape: list[int] = []
    non_finite: list[int] = []
    expected_dim: int | None = None
    rows: list[np.ndarray] = []

    for idx, item in enumerate(raw_column):
        try:
            vec = np.asarray(item, dtype=np.float64)
            if vec.ndim == 0:
                vec = vec.reshape(1)
            elif vec.ndim > 1:
                vec = vec.reshape(-1)
        except (TypeError, ValueError):
            bad_shape.append(idx)
            continue
        if vec.size == 0:
            bad_shape.append(idx)
            continue
        if expected_dim is None:
            expected_dim = int(vec.size)
        if int(vec.size) != expected_dim:
            bad_shape.append(idx)
            continue
        if not np.isfinite(vec).all():
            non_finite.append(idx)
        rows.append(vec)

    if not rows or bad_shape:
        return None, bad_shape, non_finite
    return np.vstack(rows), bad_shape, non_finite


def _empty_metrics() -> dict[str, Any]:
    """Always return complete zero-initialized metric keys even for 0-row episodes."""
    return {
        "idle_head_frames": 0,
        "idle_tail_frames": 0,
        "idle_ratio": 0.0,
        "suggested_trim_in": None,
        "suggested_trim_out": None,
        "head_tail_idle_flagged": False,
        "jerk_index": 0.0,
        "jerk_reversal_rate": 0.0,
        "jerk_peak_frames": [],
        "high_action_jerk_flagged": False,
        "gripper_reversals": 0,
        "gripper_window_reversals": 0,
        "gripper_chatter_flagged": False,
        "spike_frames": [],
        "camera_blackout_frames": [],
        "camera_freeze_runs": [],
    }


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
        # Bilateral impulse candidate: both sides are >= 2.5 AND >= 5.0x the bridge across t
        # (aligned with quality.py's proven 0-false-positive calibration across radian & degree arms!)
        bilateral = (min_edge >= 2.5) & (min_edge > np.maximum(bridge * 5.0, 1e-4))
        # Mask out candidate spike edges when computing per-channel baseline step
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
        # Also guard against normal large-span degree motion (require >= 15x baseline AND >= 0.08 * channel span)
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
    hard_rules = {
        str(it.get("rule"))
        for it in (ep.get("issues") or [])
        if it.get("severity") == "error"
    }
    remaining_hard = set(hard_rules)
    if spikes_resolved and "signal_step_spike" in hard_rules:
        bonus = 35 if len(hard_rules) == 1 else 15
        ep_score = min(100, ep_score + bonus)
        remaining_hard.discard("signal_step_spike")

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
    """Detect strictly isolated 1-frame impulse spikes safe for linear neighbor interpolation.

    Safety guarantees:
    - Never touches frame 0 or frame N-1 (no extrapolation).
    - Never touches consecutive multi-frame anomalies (requires both t-1 and t+1 clean on that dim).
    - Uses the exact same bilateral impulse calibration as `_detect_signal_spikes`.
    """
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


def _detect_head_tail_idle(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
) -> dict[str, Any]:
    """Identify leading & trailing idle dead-zones and suggest safe [trim_in, trim_out]."""
    mats = [m for m in (state, action) if m is not None and m.shape[0] >= 10 and np.isfinite(m).all()]
    if not mats:
        return {
            "idle_head_frames": 0,
            "idle_tail_frames": 0,
            "idle_ratio": 0.0,
            "suggested_trim_in": None,
            "suggested_trim_out": None,
            "flagged": False,
        }

    n = min(m.shape[0] for m in mats)
    # Normalized per-frame movement across available matrices
    step_norm = np.zeros(n - 1, dtype=np.float64)
    any_motion = False
    for m in mats:
        sub = m[:n]
        span = np.ptp(sub, axis=0)
        active_dims = span > 1e-4
        if not active_dims.any():
            continue
        any_motion = True
        robust_span = np.maximum(
            np.percentile(sub[:, active_dims], 95, axis=0) - np.percentile(sub[:, active_dims], 5, axis=0),
            span[active_dims] * 0.25,
        )
        robust_span = np.maximum(robust_span, 1e-4)
        rel_step = np.abs(np.diff(sub[:, active_dims], axis=0)) / robust_span
        step_norm = np.maximum(step_norm, rel_step.max(axis=1))

    if not any_motion:
        return {
            "idle_head_frames": 0,
            "idle_tail_frames": 0,
            "idle_ratio": 0.0,
            "suggested_trim_in": None,
            "suggested_trim_out": None,
            "flagged": False,
        }

    # A frame transition is "moving" if relative step > 0.008 of robust channel span
    moving_threshold = 0.008
    # Smooth with a 3-frame max window so single-frame micro-noise doesn't break a dead-zone
    active = step_norm > moving_threshold
    if not active.any():
        return {
            "idle_head_frames": 0,
            "idle_tail_frames": 0,
            "idle_ratio": 0.0,
            "suggested_trim_in": None,
            "suggested_trim_out": None,
            "flagged": False,
        }

    # Require at least 2 active steps in a 4-frame window to count as true motion start/end
    active_idx = np.flatnonzero(active)
    first_move = int(active_idx[0])
    for idx in active_idx:
        if int(active[idx : min(len(active), idx + 4)].sum()) >= 2:
            first_move = int(idx)
            break

    last_move = int(active_idx[-1]) + 1
    for idx in active_idx[::-1]:
        if int(active[max(0, idx - 3) : idx + 1].sum()) >= 2:
            last_move = int(idx) + 1
            break

    idle_head = max(0, first_move)
    idle_tail = max(0, (n - 1) - last_move)
    total_idle = idle_head + idle_tail
    idle_ratio = float(total_idle) / float(n)

    # Keep a small 2-frame cushion around motion start/end so onset isn't clipped
    cushion = min(3, max(1, int(round(fps * 0.1))))
    trim_in = max(0, idle_head - cushion) if idle_head >= max(4, cushion + 2) else 0
    trim_out = min(n - 1, (n - 1) - max(0, idle_tail - cushion)) if idle_tail >= max(4, cushion + 2) else n - 1

    min_idle_frames = max(8, int(round(fps * 0.5)))
    has_trim = (trim_in > 0 or trim_out < n - 1) and (trim_out - trim_in + 1) >= max(8, int(n * 0.2))
    flagged = has_trim and (idle_ratio >= 0.14 or total_idle >= max(min_idle_frames, 14))

    return {
        "idle_head_frames": int(idle_head),
        "idle_tail_frames": int(idle_tail),
        "idle_ratio": round(idle_ratio, 4),
        "suggested_trim_in": int(trim_in) if has_trim else None,
        "suggested_trim_out": int(trim_out) if has_trim else None,
        "flagged": bool(flagged),
    }


def _detect_action_jerk(action: np.ndarray | None, state: np.ndarray | None) -> dict[str, Any]:
    """Measure sustained high-frequency teleoperation tremor / sawtooth jerk."""
    mat = action if (action is not None and np.isfinite(action).all()) else state
    if mat is None or mat.shape[0] < 12 or not np.isfinite(mat).all():
        return {"jerk_index": 0.0, "reversal_rate": 0.0, "peak_frames": [], "flagged": False}

    span = np.percentile(mat, 95, axis=0) - np.percentile(mat, 5, axis=0)
    active_dims = span > 1e-3
    if not active_dims.any():
        return {"jerk_index": 0.0, "reversal_rate": 0.0, "peak_frames": [], "flagged": False}

    norm_mat = mat[:, active_dims] / np.maximum(span[active_dims], 1e-4)
    vel = np.diff(norm_mat, axis=0)       # (T-1, D)
    accel = np.diff(vel, axis=0)          # (T-2, D)
    jerk = np.diff(accel, axis=0)         # (T-3, D)

    # Filter out isolated 1-frame spikes using 90th percentile rather than max
    # Sustained tremor has HIGH median/RMS jerk AND high velocity sign-reversal rate!
    significant_vel = np.abs(vel) > 0.015
    sign_flip = (vel[:-1] * vel[1:] < 0) & significant_vel[:-1] & significant_vel[1:]
    per_dim_reversal = sign_flip.mean(axis=0)
    reversal_rate = float(per_dim_reversal.max())

    # Normalized jerk energy per frame (clipped at 95th percentile so 1 spike != tremor)
    frame_jerk = np.linalg.norm(jerk, axis=1) / math.sqrt(norm_mat.shape[1])
    p95 = float(np.percentile(frame_jerk, 95))
    clipped_rms = float(np.sqrt(np.mean(np.minimum(frame_jerk, p95) ** 2)))

    # Smooth trajectories have reversal_rate ~0.01-0.08 and clipped_rms ~0.005-0.06
    # Tremor/sawtooth trajectories have reversal_rate >= 0.25 and clipped_rms >= 0.14
    jerk_index = round(clipped_rms * 10.0, 3)
    flagged = reversal_rate >= 0.22 and clipped_rms >= 0.12

    peak_frames: list[int] = []
    if flagged:
        top_idx = np.argsort(frame_jerk)[-8:][::-1]
        peak_frames = sorted(int(i + 2) for i in top_idx)

    return {
        "jerk_index": jerk_index,
        "reversal_rate": round(reversal_rate, 4),
        "peak_frames": peak_frames,
        "flagged": bool(flagged),
    }


def _detect_gripper_chatter(
    action: np.ndarray | None,
    state: np.ndarray | None,
    feature_names: list[str] | None,
    fps: float,
) -> dict[str, Any]:
    """Detect rapid open/close hesitation oscillations on gripper channels."""
    mat = action if (action is not None and np.isfinite(action).all()) else state
    if mat is None or mat.shape[0] < 16 or not np.isfinite(mat).all():
        return {"reversals": 0, "window_max_reversals": 0, "chatter_frames": [], "flagged": False}

    dims_to_check: list[int] = []
    explicit_named = False
    if feature_names:
        for idx, name in enumerate(feature_names):
            if idx >= mat.shape[1]:
                continue
            low = str(name).lower()
            if any(token in low for token in ("gripper", "hand", "jaw", "finger", "claw")):
                dims_to_check.append(idx)
                explicit_named = True

    if not dims_to_check:
        # Per spec Assumption #4: check last dim ONLY if it is clearly bistable
        last = mat[:, -1]
        lo, hi = float(np.min(last)), float(np.max(last))
        span = hi - lo
        if span > 0.05:
            norm = (last - lo) / span
            near_poles = float(((norm <= 0.25) | (norm >= 0.75)).mean())
            if near_poles >= 0.55:
                dims_to_check.append(mat.shape[1] - 1)

    if not dims_to_check:
        return {"reversals": 0, "window_max_reversals": 0, "chatter_frames": [], "flagged": False}

    window_frames = max(12, int(round(fps * 2.0)))
    best_total = 0
    best_window = 0
    best_frames: list[int] = []

    for dim in dims_to_check:
        sig = mat[:, dim]
        lo, hi = float(np.min(sig)), float(np.max(sig))
        span = hi - lo
        if span <= (0.02 if explicit_named else 0.05):
            continue
        norm = (sig - lo) / span
        # Hysteresis state machine: low <= 0.30, high >= 0.70
        cur_state = 0
        transitions: list[int] = []
        for idx, val in enumerate(norm):
            if val <= 0.30:
                if cur_state == 1:
                    transitions.append(idx)
                cur_state = -1
            elif val >= 0.70:
                if cur_state == -1:
                    transitions.append(idx)
                cur_state = 1
        if len(transitions) > best_total:
            best_total = len(transitions)
            # Sliding 2-second window max transitions
            w_max = 0
            w_slice: list[int] = []
            left = 0
            for right, frame_r in enumerate(transitions):
                while frame_r - transitions[left] > window_frames:
                    left += 1
                count = right - left + 1
                if count > w_max:
                    w_max = count
                    w_slice = transitions[left : right + 1]
            best_window = w_max
            best_frames = w_slice[:10]

    duration_s = max(1.0, mat.shape[0] / max(float(fps), 1.0))
    reversal_rate_per_s = best_total / duration_s
    # Require either a genuine short-window burst (>=4 in 2s) OR high sustained reversal density
    # so long 60-120s multi-step pick-and-place episodes aren't falsely flagged as "chatter".
    flagged = best_window >= 4 or (best_total >= 7 and reversal_rate_per_s >= 0.45)
    return {
        "reversals": int(best_total),
        "window_max_reversals": int(best_window),
        "chatter_frames": best_frames if flagged else [],
        "flagged": bool(flagged),
    }


def compute_quality_score(
    issues: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> tuple[int, str]:
    """Compute a deterministic 0-100 quality score and grade ('error' | 'warn' | 'good')."""
    score = 100.0
    hard_rules = sorted({item["rule"] for item in issues if item.get("severity") == "error"})
    if hard_rules:
        score -= 35.0 + max(0, len(hard_rules) - 1) * 15.0

    # Soft teleoperation penalties
    if metrics.get("head_tail_idle_flagged"):
        score -= min(22.0, max(6.0, float(metrics.get("idle_ratio", 0.0)) * 45.0))
    if metrics.get("high_action_jerk_flagged"):
        jerk_idx = float(metrics.get("jerk_index", 0.0))
        score -= min(25.0, max(10.0, jerk_idx * 6.0))
    if metrics.get("gripper_chatter_flagged"):
        revs = int(metrics.get("gripper_reversals", 0))
        score -= min(18.0, 8.0 + revs * 1.5)
    if metrics.get("camera_blackout_frames"):
        score -= 28.0
    elif metrics.get("camera_freeze_runs"):
        score -= 22.0

    final_score = max(0, min(100, int(round(score))))
    if hard_rules:
        grade = "error"
    elif any(item.get("severity") == "warning" for item in issues) or final_score < 80:
        grade = "warn"
    else:
        grade = "good"
    return final_score, grade


def analyze_episode_table(
    episode_index: int,
    columns: dict[str, Any],
    *,
    fps: float = 30.0,
    feature_names: list[str] | None = None,
    max_step_delta: float = 0.0,
    expected_length: int | None = None,
) -> dict[str, Any]:
    """Run all 10 table integrity rules + 3 teleoperation soft metrics in milliseconds."""
    issues: list[dict[str, Any]] = []

    def add_issue(
        rule: str,
        message: str,
        *,
        severity: str = "error",
        frame_index: int | None = None,
        timestamp: float | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        issues.append({
            "rule": rule,
            "label": STUDIO_RULE_LABELS.get(rule, rule),
            "severity": severity,
            "message": message,
            "frame_index": frame_index,
            "timestamp": round(float(timestamp), 4) if timestamp is not None and math.isfinite(timestamp) else None,
            "evidence": json_safe(evidence or {}),
        })

    # 1. required_fields
    missing = [col for col in REQUIRED_TABLE_COLUMNS if col not in columns]
    if missing:
        add_issue("required_fields", f"缺少必需字段：{', '.join(missing)}", evidence={"missing": missing})

    # Determine row count
    row_count = 0
    for val in columns.values():
        try:
            row_count = len(val)
            break
        except TypeError:
            continue

    # 2. row_count (both empty & metadata length mismatch)
    if row_count <= 0:
        add_issue("row_count", "轨迹不包含任何采样帧")
        empty_m = _empty_metrics()
        score, grade = compute_quality_score(issues, empty_m)
        return {
            "episode_index": episode_index,
            "row_count": 0,
            "duration_s": 0.0,
            "score": score,
            "grade": grade,
            "issues": issues,
            "metrics": empty_m,
            "has_motion": False,
        }
    if expected_length is not None and row_count != int(expected_length):
        add_issue(
            "row_count",
            f"实际表格行数 ({row_count}) 与元数据声明长度 ({int(expected_length)}) 不一致",
            frame_index=max(0, row_count - 1),
            evidence={"actual_rows": row_count, "expected_length": int(expected_length)},
        )

    # Timestamps & frame_index arrays
    ts_arr: np.ndarray | None = None
    if "timestamp" in columns:
        try:
            ts_arr = np.asarray(columns["timestamp"], dtype=np.float64)
        except (TypeError, ValueError):
            add_issue("numeric_finite", "timestamp 列包含非数值项")
    fi_arr: np.ndarray | None = None
    if "frame_index" in columns:
        try:
            fi_arr = np.asarray(columns["frame_index"], dtype=np.float64)
        except (TypeError, ValueError):
            add_issue("frame_index", "frame_index 列包含非数值项")

    def ts_at(row: int | None) -> float | None:
        if row is None or ts_arr is None or row < 0 or row >= len(ts_arr):
            return None
        v = float(ts_arr[row])
        return v if math.isfinite(v) else None

    # 3. episode_identity
    if "episode_index" in columns:
        try:
            ep_arr = np.asarray(columns["episode_index"], dtype=np.float64)
            bad_ep = np.flatnonzero(~np.isfinite(ep_arr) | (ep_arr != episode_index))
            if bad_ep.size > 0:
                r = int(bad_ep[0])
                add_issue("episode_identity", f"第 {r} 帧的 episode_index 与当前轨迹编号 {episode_index} 不一致",
                          frame_index=r, timestamp=ts_at(r), evidence={"count": int(bad_ep.size)})
        except (TypeError, ValueError):
            add_issue("episode_identity", "episode_index 列格式无效")

    # 4. frame_index continuity
    if fi_arr is not None:
        expected = np.arange(row_count, dtype=np.float64)
        bad_fi = np.flatnonzero(~np.isfinite(fi_arr) | (fi_arr != expected))
        if bad_fi.size > 0:
            r = int(bad_fi[0])
            add_issue("frame_index", f"帧索引在第 {r} 帧处不连续（发现 {int(bad_fi.size)} 处异常）",
                      frame_index=r, timestamp=ts_at(r), evidence={"bad_count": int(bad_fi.size)})

    # 5. timestamp_monotonic & 6. timestamp_interval
    duration_s = float(row_count / max(fps, 1.0))
    if ts_arr is not None:
        bad_ts = np.flatnonzero(~np.isfinite(ts_arr))
        if bad_ts.size > 0:
            r = int(bad_ts[0])
            add_issue("numeric_finite", f"时间戳在第 {r} 帧存在 NaN/Inf", frame_index=r)
        elif row_count >= 2:
            dt = np.diff(ts_arr)
            non_mono = np.flatnonzero(dt <= 0)
            if non_mono.size > 0:
                r = int(non_mono[0] + 1)
                add_issue("timestamp_monotonic", f"时间戳在第 {r} 帧出现倒退或重复（共 {int(non_mono.size)} 处）",
                          frame_index=r, timestamp=ts_at(r), evidence={"count": int(non_mono.size)})
            else:
                raw_dur = float(ts_arr[-1] - ts_arr[0])
                if math.isfinite(raw_dur) and raw_dur >= 0:
                    duration_s = raw_dur
                expected_dt = 1.0 / max(fps, 1.0)
                med_dt = float(np.median(dt))
                ref_dt = expected_dt if expected_dt > 0 else med_dt
                if ref_dt > 0 and math.isfinite(ref_dt):
                    bad_gap = np.flatnonzero(~np.isfinite(dt) | (dt > ref_dt * 2.5) | (dt < ref_dt * 0.25))
                    if bad_gap.size > 0:
                        r = int(bad_gap[0] + 1)
                        gap_v = float(dt[bad_gap[0]])
                        gap_str = f"{gap_v:.4f}s" if math.isfinite(gap_v) else str(gap_v)
                        max_dt_v = float(np.nanmax(dt))
                        add_issue("timestamp_interval",
                                  f"采样时间间隔异常（第 {r} 帧间隔 {gap_str}，共 {int(bad_gap.size)} 处）",
                                  frame_index=r, timestamp=ts_at(r),
                                  evidence={"count": int(bad_gap.size),
                                            "max_dt": round(max_dt_v, 4) if math.isfinite(max_dt_v) else str(max_dt_v)})

    # 7. vector_shape & 8. numeric_finite on observation.state and action
    state_mat: np.ndarray | None = None
    action_mat: np.ndarray | None = None
    for col_name in ("observation.state", "action"):
        if col_name not in columns:
            continue
        mat, bad_shape, non_finite = _to_2d_float_matrix(columns[col_name])
        if bad_shape:
            r = bad_shape[0]
            add_issue("vector_shape", f"{col_name} 在第 {r} 帧维度不一致或为空",
                      frame_index=r, timestamp=ts_at(r), evidence={"column": col_name, "count": len(bad_shape)})
        if non_finite:
            r = non_finite[0]
            add_issue("numeric_finite", f"{col_name} 在第 {r} 帧含 NaN/Inf（共 {len(non_finite)} 帧）",
                      frame_index=r, timestamp=ts_at(r), evidence={"column": col_name, "count": len(non_finite)})
        if col_name == "observation.state":
            state_mat = mat
        else:
            action_mat = mat

    # 9. signal_non_static (frozen deadlock check)
    has_motion = False
    for col_name, mat in (("observation.state", state_mat), ("action", action_mat)):
        if mat is not None and mat.shape[0] >= 5 and np.isfinite(mat).all():
            max_span = float(np.ptp(mat, axis=0).max())
            if max_span <= 1e-6:
                add_issue("signal_non_static", f"{col_name} 整条轨迹完全死锁静止（最大变化量 {max_span:.2e}）",
                          frame_index=0, timestamp=ts_at(0), evidence={"column": col_name, "max_span": max_span})
            else:
                has_motion = True

    # 10. signal_step_spike (physical spikes) & strictly isolated repair candidates
    spike_frames: list[int] = []
    for col_name, mat in (("observation.state", state_mat), ("action", action_mat)):
        if mat is not None and np.isfinite(mat).all():
            spikes = _detect_signal_spikes(mat, max_step_delta=max_step_delta)
            for sp in spikes[:6]:
                r = sp["row_index"]
                spike_frames.append(r)
                add_issue(
                    "signal_step_spike",
                    f"{col_name}[{sp['dimension']}] 在第 {r} 帧发生单帧突变/毛刺（跳变 {sp['delta']}）",
                    severity="error",
                    frame_index=r,
                    timestamp=ts_at(r),
                    evidence={"column": col_name, **sp},
                )
    spike_targets = detect_all_spike_targets(state_mat, action_mat, max_step_delta=max_step_delta)
    repairable_spikes = detect_repairable_spikes(state_mat, action_mat, max_step_delta=max_step_delta)

    # 11. NEW Soft Metric #1: head_tail_idle
    idle = _detect_head_tail_idle(state_mat, action_mat, fps)
    if idle["flagged"]:
        add_issue(
            "head_tail_idle",
            f"首尾静止死区占比 {idle['idle_ratio'] * 100:.1f}%（头 {idle['idle_head_frames']} 帧 / 尾 {idle['idle_tail_frames']} 帧），"
            f"建议裁剪至 [{idle['suggested_trim_in']}, {idle['suggested_trim_out']}]",
            severity="warning",
            frame_index=idle["suggested_trim_in"] or 0,
            timestamp=ts_at(idle["suggested_trim_in"] or 0),
            evidence=idle,
        )

    # 12. NEW Soft Metric #2: high_action_jerk
    jerk = _detect_action_jerk(action_mat, state_mat)
    if jerk["flagged"]:
        first_peak = jerk["peak_frames"][0] if jerk["peak_frames"] else 0
        add_issue(
            "high_action_jerk",
            f"动作存在持续高频抖动/手抖（Jerk 指数 {jerk['jerk_index']}，反转率 {jerk['reversal_rate'] * 100:.0f}%）",
            severity="warning",
            frame_index=first_peak,
            timestamp=ts_at(first_peak),
            evidence=jerk,
        )

    # 13. NEW Soft Metric #3: gripper_chatter
    chatter = _detect_gripper_chatter(action_mat, state_mat, feature_names, fps)
    if chatter["flagged"]:
        first_chatter = chatter["chatter_frames"][0] if chatter["chatter_frames"] else 0
        add_issue(
            "gripper_chatter",
            f"夹爪短时间内反复开合犹豫（2秒窗内 {chatter['window_max_reversals']} 次，全段 {chatter['reversals']} 次）",
            severity="warning",
            frame_index=first_chatter,
            timestamp=ts_at(first_chatter),
            evidence=chatter,
        )

    metrics = {
        "idle_head_frames": idle["idle_head_frames"],
        "idle_tail_frames": idle["idle_tail_frames"],
        "idle_ratio": idle["idle_ratio"],
        "suggested_trim_in": idle["suggested_trim_in"],
        "suggested_trim_out": idle["suggested_trim_out"],
        "head_tail_idle_flagged": idle["flagged"],
        "jerk_index": jerk["jerk_index"],
        "jerk_reversal_rate": jerk["reversal_rate"],
        "jerk_peak_frames": jerk["peak_frames"],
        "high_action_jerk_flagged": jerk["flagged"],
        "gripper_reversals": chatter["reversals"],
        "gripper_window_reversals": chatter["window_max_reversals"],
        "gripper_chatter_flagged": chatter["flagged"],
        "spike_frames": sorted(set(spike_frames)),
        "spike_targets": spike_targets,
        "repairable_spikes": repairable_spikes,
        "repairable_spike_count": len(repairable_spikes),
        "camera_blackout_frames": [],
        "camera_freeze_runs": [],
    }
    score, grade = compute_quality_score(issues, metrics)
    return {
        "episode_index": episode_index,
        "row_count": int(row_count),
        "duration_s": round(duration_s, 3) if math.isfinite(duration_s) else 0.0,
        "score": score,
        "grade": grade,
        "issues": issues,
        "metrics": metrics,
        "has_motion": has_motion,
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
    sample_count: int = 8,
) -> dict[str, Any]:
    """Stage-2 fast video verification: packet-only PTS count + 8-keyframe blackout/freeze check."""
    resolved = Path(path).resolve()
    issues: list[dict[str, Any]] = []
    blackout_frames: list[int] = []
    freeze_runs: list[dict[str, Any]] = []

    if not resolved.is_file():
        issues.append({
            "rule": "video_decode",
            "label": STUDIO_RULE_LABELS["video_decode"],
            "severity": "error",
            "message": f"相机 {camera_name} 视频文件缺失：{resolved.name}",
            "frame_index": 0,
            "timestamp": 0.0,
            "evidence": {"camera": camera_name, "missing": resolved.name},
        })
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    try:
        stat = resolved.stat()
        all_pts = _cached_packet_pts(str(resolved), stat.st_mtime_ns, stat.st_size)
    except Exception as exc:
        issues.append({
            "rule": "video_decode",
            "label": STUDIO_RULE_LABELS["video_decode"],
            "severity": "error",
            "message": f"相机 {camera_name} 容器解析失败：{exc}",
            "frame_index": 0,
            "timestamp": 0.0,
            "evidence": {"camera": camera_name},
        })
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    if segment_end is not None:
        seg_pts = [t for t in all_pts if t >= segment_start - 1e-4 and t < segment_end - 1e-4]
    else:
        seg_pts = list(all_pts)

    frame_count = len(seg_pts)
    if frame_count == 0:
        issues.append({
            "rule": "video_decode",
            "label": STUDIO_RULE_LABELS["video_decode"],
            "severity": "error",
            "message": f"相机 {camera_name} 在本轨迹时间段内没有可读取帧",
            "frame_index": 0,
            "timestamp": 0.0,
            "evidence": {"camera": camera_name},
        })
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    if expected_frames > 0 and abs(frame_count - expected_frames) > max(2, int(expected_frames * 0.03)):
        issues.append({
            "rule": "video_frame_count",
            "label": STUDIO_RULE_LABELS["video_frame_count"],
            "severity": "error",
            "message": f"相机 {camera_name} 视频帧数 ({frame_count}) 与表格帧数 ({expected_frames}) 不一致",
            "frame_index": min(frame_count, expected_frames) - 1,
            "timestamp": round(float(seg_pts[-1] - segment_start), 4),
            "evidence": {"camera": camera_name, "video_frames": frame_count, "table_frames": expected_frames},
        })

    # Sparse 8-frame blackout & freeze sampling using fast seek + tiny 64x36 grayscale decode
    n_samples = min(sample_count, frame_count)
    if n_samples >= 2:
        indices = np.linspace(0, frame_count - 1, n_samples, dtype=int).tolist()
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
                        small = got.reformat(width=64, height=36, format="gray").to_ndarray()
                        sampled.append((idx, target_ts - segment_start, small.astype(np.float32)))
        except Exception:
            sampled = []

        # Analyze sampled frames for blackout and freeze
        for idx, rel_ts, gray in sampled:
            mean_val = float(gray.mean())
            std_val = float(gray.std())
            if mean_val < 6.0 and std_val < 3.0:
                blackout_frames.append(int(idx))

        if blackout_frames:
            first_b = blackout_frames[0]
            issues.append({
                "rule": "camera_blackout_or_freeze",
                "label": STUDIO_RULE_LABELS["camera_blackout_or_freeze"],
                "severity": "warning",
                "message": f"相机 {camera_name} 检测到黑屏/遮挡画面（抽检命中 {len(blackout_frames)}/{len(sampled)} 帧，首个在第 {first_b} 帧）",
                "frame_index": first_b,
                "timestamp": round(float(first_b / max(fps, 1.0)), 4),
                "evidence": {"camera": camera_name, "kind": "blackout", "frames": blackout_frames},
            })

        # Check consecutive sampled frames for frozen USB camera ONLY across intervals
        # where the robot joints actually moved (prevents false positives on idle segments!)
        if has_robot_motion and len(sampled) >= 4 and not blackout_frames:
            state_span = None
            if state_matrix is not None and state_matrix.ndim == 2 and state_matrix.shape[0] >= 2 and np.isfinite(state_matrix).all():
                state_span = np.maximum(np.ptp(state_matrix, axis=0), 1e-4)

            moving_intervals = 0
            static_while_moving: list[tuple[int, int]] = []
            for i in range(1, len(sampled)):
                f_prev, f_curr = sampled[i - 1][0], sampled[i][0]
                interval_moved = True
                if state_span is not None and f_curr < state_matrix.shape[0] and f_prev < state_matrix.shape[0]:
                    seg = state_matrix[f_prev : f_curr + 1]
                    rel_move = float((np.ptp(seg, axis=0) / state_span).max()) if seg.shape[0] >= 2 else 0.0
                    interval_moved = rel_move > 0.04
                if not interval_moved:
                    continue
                moving_intervals += 1
                mad = float(np.mean(np.abs(sampled[i][2] - sampled[i - 1][2])))
                if mad < 0.8:
                    static_while_moving.append((f_prev, f_curr))

            if moving_intervals >= 2 and len(static_while_moving) >= max(2, int(math.ceil(moving_intervals * 0.5))):
                start_f = static_while_moving[0][0]
                end_f = static_while_moving[-1][1]
                freeze_runs.append({"camera": camera_name, "start_frame": start_f, "end_frame": end_f})
                issues.append({
                    "rule": "camera_blackout_or_freeze",
                    "label": STUDIO_RULE_LABELS["camera_blackout_or_freeze"],
                    "severity": "warning",
                    "message": f"相机 {camera_name} 疑似画面冻结/卡死（机械臂运动期间第 {start_f}–{end_f} 帧画面几乎完全静止）",
                    "frame_index": start_f,
                    "timestamp": round(float(start_f / max(fps, 1.0)), 4),
                    "evidence": {"camera": camera_name, "kind": "freeze", "start_frame": start_f, "end_frame": end_f},
                })

    return {
        "issues": issues,
        "blackout_frames": blackout_frames,
        "freeze_runs": freeze_runs,
        "frame_count": frame_count,
    }
