"""Table integrity rule validators and teleoperation soft-metric detectors for Studio metrics."""

from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np

from .channel_semantics import fast_percentile_single, fast_percentiles_pair
from .spike_repair import _detect_signal_spikes

AddIssueFn = Callable[..., None]
TsAtFn = Callable[[int | None], float | None]


def _to_2d_float_matrix(raw_column: list[Any] | np.ndarray) -> tuple[np.ndarray | None, list[int], list[int]]:
    """Convert a sequence of vectors into a (T, D) float64 matrix.

    Returns (matrix_or_none, bad_shape_rows, non_finite_rows).
    """
    n = len(raw_column)
    if n == 0:
        return None, [], []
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


def _detect_head_tail_idle(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
    *,
    sensitivity: str = "normal",
) -> dict[str, Any]:
    """Identify leading & trailing idle dead-zones and suggest safe [trim_in, trim_out]."""
    empty_res = {
        "idle_head_frames": 0,
        "idle_tail_frames": 0,
        "idle_ratio": 0.0,
        "suggested_trim_in": None,
        "suggested_trim_out": None,
        "flagged": False,
    }
    mats = [m for m in (state, action) if m is not None and m.shape[0] >= 10 and np.isfinite(m).all()]
    if not mats:
        return empty_res

    n = min(m.shape[0] for m in mats)
    step_norm = np.zeros(n - 1, dtype=np.float64)
    any_motion = False
    for m in mats:
        sub = m[:n]
        span = sub.max(axis=0) - sub.min(axis=0)
        active_dims = span > 1e-4
        if not active_dims.any():
            continue
        any_motion = True
        p5, p95 = fast_percentiles_pair(sub[:, active_dims], 5.0, 95.0)
        robust_span = np.maximum(p95 - p5, span[active_dims] * 0.25)
        robust_span = np.maximum(robust_span, 1e-4)
        sub_act = sub[:, active_dims]
        rel_step = np.abs(sub_act[1:] - sub_act[:-1]) / robust_span
        step_norm = np.maximum(step_norm, rel_step.max(axis=1))

    if not any_motion:
        return empty_res

    sens = str(sensitivity or "normal").strip().lower()
    if sens == "sensitive":
        moving_threshold, ratio_thresh, min_flag_frames = 0.014, 0.08, 10
        min_idle_frames = max(6, int(round(fps * 0.3)))
    elif sens == "conservative":
        moving_threshold, ratio_thresh, min_flag_frames = 0.004, 0.22, 22
        min_idle_frames = max(12, int(round(fps * 0.8)))
    else:
        moving_threshold, ratio_thresh, min_flag_frames = 0.008, 0.14, 14
        min_idle_frames = max(8, int(round(fps * 0.5)))

    active = step_norm > moving_threshold
    if not active.any():
        return empty_res

    active_idx = np.flatnonzero(active)
    first_move = next(
        (int(idx) for idx in active_idx if int(active[idx : min(len(active), idx + 4)].sum()) >= 2),
        int(active_idx[0]),
    )
    last_move = next(
        (int(idx) + 1 for idx in active_idx[::-1] if int(active[max(0, idx - 3) : idx + 1].sum()) >= 2),
        int(active_idx[-1]) + 1,
    )

    idle_head = max(0, first_move)
    idle_tail = max(0, (n - 1) - last_move)
    total_idle = idle_head + idle_tail
    idle_ratio = float(total_idle) / float(n)

    cushion = min(3, max(1, int(round(fps * 0.1))))
    trim_in = max(0, idle_head - cushion) if idle_head >= max(4, cushion + 2) else 0
    trim_out = min(n - 1, (n - 1) - max(0, idle_tail - cushion)) if idle_tail >= max(4, cushion + 2) else n - 1
    has_trim = (trim_in > 0 or trim_out < n - 1) and (trim_out - trim_in + 1) >= max(8, int(n * 0.2))
    flagged = has_trim and (idle_ratio >= ratio_thresh or total_idle >= max(min_idle_frames, min_flag_frames))

    return {
        "idle_head_frames": int(idle_head),
        "idle_tail_frames": int(idle_tail),
        "idle_ratio": round(idle_ratio, 4),
        "suggested_trim_in": int(trim_in) if has_trim else None,
        "suggested_trim_out": int(trim_out) if has_trim else None,
        "flagged": bool(flagged),
    }


def _detect_action_jerk(
    action: np.ndarray | None,
    state: np.ndarray | None,
    *,
    profile: str = "balanced",
) -> dict[str, Any]:
    """Measure sustained high-frequency teleoperation tremor / sawtooth jerk."""
    mat = action if (action is not None and np.isfinite(action).all()) else state
    if mat is None or mat.shape[0] < 12 or not np.isfinite(mat).all():
        return {"jerk_index": 0.0, "reversal_rate": 0.0, "peak_frames": [], "flagged": False}

    p5, p95_col = fast_percentiles_pair(mat, 5.0, 95.0)
    span = p95_col - p5
    active_dims = span > 1e-3
    if not active_dims.any():
        return {"jerk_index": 0.0, "reversal_rate": 0.0, "peak_frames": [], "flagged": False}

    norm_mat = mat[:, active_dims] / np.maximum(span[active_dims], 1e-4)
    vel = norm_mat[1:] - norm_mat[:-1]
    accel = vel[1:] - vel[:-1]
    jerk = accel[1:] - accel[:-1]

    significant_vel = np.abs(vel) > 0.015
    sign_flip = (vel[:-1] * vel[1:] < 0) & significant_vel[:-1] & significant_vel[1:]
    reversal_rate = float(sign_flip.mean(axis=0).max())

    frame_jerk = np.linalg.norm(jerk, axis=1) / math.sqrt(norm_mat.shape[1])
    p95 = float(fast_percentile_single(frame_jerk, 95.0))
    clipped_rms = float(np.sqrt(np.mean(np.minimum(frame_jerk, p95) ** 2)))

    jerk_index = round(clipped_rms * 10.0, 3)
    prof = str(profile or "balanced").strip().lower()
    if prof == "strict":
        flagged = reversal_rate >= 0.16 and clipped_rms >= 0.09
    elif prof == "relaxed":
        flagged = reversal_rate >= 0.30 and clipped_rms >= 0.16
    else:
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


def _pick_gripper_dims(mat: np.ndarray, feature_names: list[str] | None) -> tuple[list[int], bool]:
    dims: list[int] = []
    explicit_named = False
    if feature_names:
        for idx, name in enumerate(feature_names):
            if idx < mat.shape[1] and any(tok in str(name).lower() for tok in ("gripper", "hand", "jaw", "finger", "claw")):
                dims.append(idx)
                explicit_named = True
    if not dims:
        last = mat[:, -1]
        lo, hi = float(np.min(last)), float(np.max(last))
        span = hi - lo
        if span > 0.05:
            norm = (last - lo) / span
            if float(((norm <= 0.25) | (norm >= 0.75)).mean()) >= 0.55:
                dims.append(mat.shape[1] - 1)
    return dims, explicit_named


def _count_hysteresis_transitions(sig: np.ndarray, min_span: float, window_frames: int) -> tuple[int, int, list[int]]:
    lo, hi = float(np.min(sig)), float(np.max(sig))
    span = hi - lo
    if span <= min_span:
        return 0, 0, []
    norm = (sig - lo) / span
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
    return len(transitions), w_max, w_slice[:10]


def _detect_gripper_chatter(
    action: np.ndarray | None,
    state: np.ndarray | None,
    feature_names: list[str] | None,
    fps: float,
    *,
    profile: str = "balanced",
) -> dict[str, Any]:
    """Detect rapid open/close hesitation oscillations on gripper channels."""
    mat = action if (action is not None and np.isfinite(action).all()) else state
    if mat is None or mat.shape[0] < 16 or not np.isfinite(mat).all():
        return {"reversals": 0, "window_max_reversals": 0, "chatter_frames": [], "flagged": False}

    dims_to_check, explicit_named = _pick_gripper_dims(mat, feature_names)
    if not dims_to_check:
        return {"reversals": 0, "window_max_reversals": 0, "chatter_frames": [], "flagged": False}

    window_frames = max(12, int(round(fps * 2.0)))
    min_span = 0.02 if explicit_named else 0.05
    best_total, best_window, best_frames = 0, 0, []

    for dim in dims_to_check:
        total, w_max, w_slice = _count_hysteresis_transitions(mat[:, dim], min_span, window_frames)
        if total > best_total:
            best_total, best_window, best_frames = total, w_max, w_slice

    duration_s = max(1.0, mat.shape[0] / max(float(fps), 1.0))
    reversal_rate_per_s = best_total / duration_s
    prof = str(profile or "balanced").strip().lower()
    if prof == "strict":
        flagged = best_window >= 3 or (best_total >= 5 and reversal_rate_per_s >= 0.35)
    elif prof == "relaxed":
        flagged = best_window >= 6 or (best_total >= 9 and reversal_rate_per_s >= 0.60)
    else:
        flagged = best_window >= 4 or (best_total >= 7 and reversal_rate_per_s >= 0.45)
    return {
        "reversals": int(best_total),
        "window_max_reversals": int(best_window),
        "chatter_frames": best_frames if flagged else [],
        "flagged": bool(flagged),
    }


def _validate_timestamps(
    ts_arr: np.ndarray | None,
    row_count: int,
    fps: float,
    add_issue: AddIssueFn,
    ts_at: TsAtFn,
) -> float:
    duration_s = float(row_count / max(fps, 1.0))
    if ts_arr is None:
        return duration_s
    bad_ts = np.flatnonzero(~np.isfinite(ts_arr))
    if bad_ts.size > 0:
        add_issue("numeric_finite", f"时间戳在第 {int(bad_ts[0])} 帧存在 NaN/Inf", frame_index=int(bad_ts[0]))
        return duration_s
    if row_count < 2:
        return duration_s

    with np.errstate(over="ignore", invalid="ignore"):
        dt = np.diff(ts_arr)
    non_mono = np.flatnonzero(dt <= 0)
    if non_mono.size > 0:
        r = int(non_mono[0] + 1)
        add_issue(
            "timestamp_monotonic",
            f"时间戳在第 {r} 帧出现倒退或重复（共 {int(non_mono.size)} 处）",
            frame_index=r,
            timestamp=ts_at(r),
            evidence={"count": int(non_mono.size)},
        )
        return duration_s

    with np.errstate(over="ignore", invalid="ignore"):
        raw_dur = float(ts_arr[-1] - ts_arr[0])
    if math.isfinite(raw_dur) and raw_dur >= 0:
        duration_s = raw_dur
    expected_dt = 1.0 / max(fps, 1.0)
    ref_dt = expected_dt if expected_dt > 0 else float(np.median(dt))
    if ref_dt > 0 and math.isfinite(ref_dt):
        bad_gap = np.flatnonzero(~np.isfinite(dt) | (dt > ref_dt * 2.5) | (dt < ref_dt * 0.25))
        if bad_gap.size > 0:
            r = int(bad_gap[0] + 1)
            gap_v = float(dt[bad_gap[0]])
            gap_str = f"{gap_v:.4f}s" if math.isfinite(gap_v) else str(gap_v)
            max_dt_v = float(np.nanmax(dt))
            add_issue(
                "timestamp_interval",
                f"采样时间间隔异常（第 {r} 帧间隔 {gap_str}，共 {int(bad_gap.size)} 处）",
                frame_index=r,
                timestamp=ts_at(r),
                evidence={
                    "count": int(bad_gap.size),
                    "max_dt": round(max_dt_v, 4) if math.isfinite(max_dt_v) else str(max_dt_v),
                },
            )
    return duration_s


def _validate_vector_columns(
    columns: dict[str, Any],
    add_issue: AddIssueFn,
    ts_at: TsAtFn,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    state_mat: np.ndarray | None = None
    action_mat: np.ndarray | None = None
    for col_name in ("observation.state", "action"):
        if col_name not in columns:
            continue
        mat, bad_shape, non_finite = _to_2d_float_matrix(columns[col_name])
        if bad_shape:
            r = bad_shape[0]
            add_issue(
                "vector_shape",
                f"{col_name} 在第 {r} 帧维度不一致或为空",
                frame_index=r,
                timestamp=ts_at(r),
                evidence={"column": col_name, "count": len(bad_shape)},
            )
        if non_finite:
            r = non_finite[0]
            add_issue(
                "numeric_finite",
                f"{col_name} 在第 {r} 帧含 NaN/Inf（共 {len(non_finite)} 帧）",
                frame_index=r,
                timestamp=ts_at(r),
                evidence={"column": col_name, "count": len(non_finite)},
            )
        if col_name == "observation.state":
            state_mat = mat
        else:
            action_mat = mat
    return state_mat, action_mat


def _validate_motion_and_spikes(
    state_mat: np.ndarray | None,
    action_mat: np.ndarray | None,
    max_step_delta: float,
    add_issue: AddIssueFn,
    ts_at: TsAtFn,
    *,
    feature_names: list[str] | None = None,
) -> tuple[bool, list[int]]:
    has_motion = False
    spike_frames: list[int] = []
    for col_name, mat in (("observation.state", state_mat), ("action", action_mat)):
        if mat is None or not np.isfinite(mat).all():
            continue
        if mat.shape[0] >= 5:
            max_span = float((mat.max(axis=0) - mat.min(axis=0)).max())
            if max_span <= 1e-6:
                add_issue(
                    "signal_non_static",
                    f"{col_name} 整条轨迹完全死锁静止（最大变化量 {max_span:.2e}）",
                    frame_index=0,
                    timestamp=ts_at(0),
                    evidence={"column": col_name, "max_span": max_span},
                )
            else:
                has_motion = True
        spikes = _detect_signal_spikes(mat, max_step_delta=max_step_delta, feature_names=feature_names)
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
    return has_motion, spike_frames
