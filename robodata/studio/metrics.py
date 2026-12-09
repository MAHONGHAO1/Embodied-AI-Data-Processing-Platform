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

import math
from typing import Any

import numpy as np

from ..quality import RULE_LABELS, json_safe
from .spike_repair import (
    _detect_signal_spikes,
    apply_spike_repairs_to_matrices,
    are_episode_spikes_resolved,
    detect_all_spike_targets,
    detect_repairable_spikes,
    effective_episode_score_and_grade,
    episode_min_stream_frames,
    is_episode_tail_mismatch_resolved,
)
from .video_probe import (
    _cached_packet_pts,
    _cached_video_header,
    inspect_video_deep_fast,
    inspect_video_header_fast,
)

__all__ = [
    "REQUIRED_TABLE_COLUMNS",
    "STUDIO_RULE_LABELS",
    "_cached_packet_pts",
    "_cached_video_header",
    "_detect_action_jerk",
    "_detect_gripper_chatter",
    "_detect_head_tail_idle",
    "_detect_signal_spikes",
    "analyze_episode_table",
    "apply_spike_repairs_to_matrices",
    "are_episode_spikes_resolved",
    "compute_quality_score",
    "detect_all_spike_targets",
    "detect_repairable_spikes",
    "effective_episode_score_and_grade",
    "episode_min_stream_frames",
    "inspect_video_deep_fast",
    "inspect_video_header_fast",
    "is_episode_tail_mismatch_resolved",
]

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


def _detect_head_tail_idle(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
    *,
    sensitivity: str = "normal",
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

    # A frame transition is "moving" if relative step exceeds sensitivity threshold
    sens = str(sensitivity or "normal").strip().lower()
    if sens == "sensitive":
        moving_threshold, ratio_thresh, min_flag_frames = 0.014, 0.08, 10
    elif sens == "conservative":
        moving_threshold, ratio_thresh, min_flag_frames = 0.004, 0.22, 22
    else:
        moving_threshold, ratio_thresh, min_flag_frames = 0.008, 0.14, 14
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

    if sens == "sensitive":
        min_idle_frames = max(6, int(round(fps * 0.3)))
    elif sens == "conservative":
        min_idle_frames = max(12, int(round(fps * 0.8)))
    else:
        min_idle_frames = max(8, int(round(fps * 0.5)))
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
    prof = str(profile or "balanced").strip().lower()
    if prof == "strict":
        flagged = best_window >= 3 or (best_total >= 5 and reversal_rate_per_s >= 0.35)
    elif prof == "relaxed":
        flagged = best_window >= 6 or (best_total >= 9 and reversal_rate_per_s >= 0.60)
    else:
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
    inspect_profile: str | None = None,
    idle_trim_sensitivity: str | None = None,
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

    if idle_trim_sensitivity is None or inspect_profile is None:
        from .settings import load_settings
        _cfg = load_settings(sync_env=False)
        _idle_sens = str(idle_trim_sensitivity or _cfg.get("idle_trim_sensitivity") or "normal")
        _inspect_prof = str(inspect_profile or _cfg.get("inspect_profile") or "balanced")
    else:
        _idle_sens = str(idle_trim_sensitivity)
        _inspect_prof = str(inspect_profile)

    # 11. NEW Soft Metric #1: head_tail_idle
    idle = _detect_head_tail_idle(state_mat, action_mat, fps, sensitivity=_idle_sens)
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
    jerk = _detect_action_jerk(action_mat, state_mat, profile=_inspect_prof)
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
    chatter = _detect_gripper_chatter(action_mat, state_mat, feature_names, fps, profile=_inspect_prof)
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
