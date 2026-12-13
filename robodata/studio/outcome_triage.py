"""Layer-3 task outcome & suspected manipulation failure triage (100% local, deterministic NumPy).

Bridges the gap between Layer-1/2 signal integrity and human semantic verification:
identifies episodes that are structurally valid (30 FPS video, monotonic timestamps, finite joints)
yet exhibit strong kinematic signatures of an incomplete or failed manipulation attempt:
  1. `aborted_short`: Premature cutoff (< 38% of peer median duration for the same task).
  2. `missed_grasp`: Gripper never actuates in a task where >= 65% of peer episodes grasp.
  3. `tail_frantic_retry`: Multiple rapid gripper re-grasps in the final 25% (object slip/drop).
  4. `terminal_pose_outlier`: Ends far outside a tight peer consensus goal configuration (> 4 MAD).

Strictly non-destructive: never auto-drops episodes; surfaces ranked candidates for 2-second human review.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .channel_semantics import fast_percentiles_pair
from .signal_remedies import apply_all_signal_remedies


_GRIPPER_TOKENS = ("gripper", "finger", "jaw", "claw", "hand", "pinch")

_REASON_LABELS: dict[str, tuple[str, str]] = {
    "aborted_short": ("时长异常短促（疑似中途放弃重录）", "Aborted early (<38% of task median duration)"),
    "missed_grasp": ("全程未触发夹爪开合（疑似抓空/未交互）", "No gripper actuation (likely missed grasp)"),
    "tail_frantic_retry": ("尾段夹爪反复重抓（疑似滑落补救）", "Tail gripper re-grasp oscillation (likely object slip)"),
    "terminal_pose_outlier": ("终点姿态显著偏离同任务落点", "Terminal pose far from task goal consensus"),
}


def detect_gripper_channel_indices(feature_names: list[str], n_dims: int) -> list[int]:
    """Identify single-arm or bimanual gripper channel indices from feature names or standard DoF."""
    if n_dims <= 0:
        return []
    named = [
        i
        for i, name in enumerate(feature_names[:n_dims])
        if any(tok in str(name).lower() for tok in _GRIPPER_TOKENS)
    ]
    if named:
        return named
    if n_dims in (14, 16):
        return [n_dims // 2 - 1, n_dims - 1]
    if n_dims in (6, 7, 8):
        return [n_dims - 1]
    return []


def _slice_effective_matrices(
    cached: dict[str, Any] | None,
    trim: list[int] | tuple[int, int] | None,
    repairs: list[dict[str, Any]] | None,
    lag_shift: int = 0,
    smooth_config: dict[str, Any] | None = None,
    feature_names: list[str] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    if not cached:
        return None, None
    s_raw = cached.get("state")
    a_raw = cached.get("action")
    if not isinstance(s_raw, np.ndarray) or s_raw.size == 0:
        return None, None
    s_mat = s_raw[:, None] if s_raw.ndim == 1 else s_raw
    a_mat = (a_raw[:, None] if a_raw.ndim == 1 else a_raw) if isinstance(a_raw, np.ndarray) and a_raw.size > 0 else s_mat
    if repairs or lag_shift or smooth_config:
        s_fix, a_fix, _ = apply_all_signal_remedies(
            s_mat,
            a_mat,
            spike_repairs=repairs,
            lag_shift=lag_shift,
            smooth_config=smooth_config,
            feature_names=feature_names,
        )
        s_mat = s_fix if s_fix is not None else s_mat
        a_mat = a_fix if a_fix is not None else a_mat
    n = int(s_mat.shape[0])
    if trim and len(trim) == 2 and n > 0:
        t0 = max(0, min(n - 1, int(trim[0])))
        t1 = max(t0, min(n - 1, int(trim[1])))
        return s_mat[t0 : t1 + 1], a_mat[t0 : t1 + 1]
    return s_mat, a_mat


def _count_significant_reversals(sig_1d: np.ndarray, min_step_amp: float) -> int:
    """Count open<->close direction reversals with amplitude >= min_step_amp."""
    if sig_1d.size < 4 or min_step_amp <= 1e-6:
        return 0
    pivots = [float(sig_1d[0])]
    direction = 0  # +1 rising, -1 falling
    reversals = 0
    for val_raw in sig_1d[1:]:
        val = float(val_raw)
        diff = val - pivots[-1]
        if direction == 0:
            if abs(diff) >= min_step_amp:
                direction = 1 if diff > 0 else -1
                pivots.append(val)
        elif direction == 1:
            if val > pivots[-1]:
                pivots[-1] = val
            elif pivots[-1] - val >= min_step_amp:
                direction = -1
                reversals += 1
                pivots.append(val)
        else:
            if val < pivots[-1]:
                pivots[-1] = val
            elif val - pivots[-1] >= min_step_amp:
                direction = 1
                reversals += 1
                pivots.append(val)
    return reversals


def _build_episode_kinematic_record(
    ep: dict[str, Any],
    episodes_cache: dict[int, dict[str, Any]],
    trims: dict[str, Any],
    spike_repairs: dict[str, Any],
    task_overrides: dict[str, str],
    feature_names: list[str],
    safe_fps: float,
    lag_shifts: dict[str, Any] | None = None,
    smooth_configs: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    ep_idx = int(ep["episode_index"])
    key = str(ep_idx)
    task = (task_overrides.get(key) or ep.get("task") or "default").strip() or "default"
    s_mat, a_mat = _slice_effective_matrices(
        episodes_cache.get(ep_idx),
        trims.get(key),
        spike_repairs.get(key),
        lag_shift=int((lag_shifts or {}).get(key) or 0),
        smooth_config=(smooth_configs or {}).get(key),
        feature_names=feature_names,
    )
    if s_mat is None or not np.isfinite(s_mat).all() or s_mat.shape[0] < 2:
        n_f = int(ep.get("row_count") or 0)
        return task, {
            "episode_index": ep_idx,
            "task": task,
            "n_frames": n_f,
            "duration_s": n_f / safe_fps,
            "valid_kinematics": False,
        }

    n_f, s_dim = int(s_mat.shape[0]), int(s_mat.shape[1])
    grip_ptp = 0.0
    grip_series: list[np.ndarray] = []
    s64 = s_mat.astype(np.float64, copy=False)
    a64 = a_mat.astype(np.float64, copy=False) if (a_mat is not None and a_mat.shape == s_mat.shape) else None
    for gc in detect_gripper_channel_indices(feature_names, s_dim):
        col = s64[:, gc]
        p2, p98 = fast_percentiles_pair(col, 2.0, 98.0)
        ptp = float(p98 - p2)
        if ptp > grip_ptp:
            grip_ptp = ptp
        grip_series.append(col)
        if a64 is not None:
            acol = a64[:, gc]
            ap2, ap98 = fast_percentiles_pair(acol, 2.0, 98.0)
            aptp = float(ap98 - ap2)
            if aptp > grip_ptp:
                grip_ptp = aptp
                grip_series[-1] = acol

    diffs = s64[1:] - s64[:-1]
    path_len = float(np.sum(np.linalg.norm(diffs, axis=1)))
    terminal_pose = s64[-min(3, n_f) :].mean(axis=0)
    return task, {
        "episode_index": ep_idx,
        "task": task,
        "n_frames": n_f,
        "duration_s": n_f / safe_fps,
        "valid_kinematics": True,
        "s_dim": s_dim,
        "grip_ptp": grip_ptp,
        "grip_series": grip_series,
        "path_len": path_len,
        "terminal_pose": terminal_pose,
    }


def _compute_terminal_consensus(valid_group: list[dict[str, Any]]) -> dict[str, Any]:
    """Local k-NN terminal-pose consensus supporting multi-modal (e.g. multi-bin) tasks."""
    n = len(valid_group)
    if n < 4 or len({r["s_dim"] for r in valid_group}) != 1:
        return {"tight": False, "term_dists": {}, "med_dist": 0.0, "mad_dist": 0.0, "med_path": 0.0}
    term_mat = np.vstack([r["terminal_pose"] for r in valid_group])
    # Cap reference pool for O(n) memory on huge cohorts while preserving exact distances on <= 512 eps
    if n <= 512:
        ref_mat = term_mat
        same_pool = True
    else:
        step = max(1, n // 512)
        ref_mat = term_mat[::step]
        same_pool = False
    k = min(3, ref_mat.shape[0] - (1 if same_pool else 0))
    mu = term_mat.mean(axis=0, keepdims=True)
    term_c = term_mat - mu
    ref_c = term_c if same_pool else (ref_mat - mu)
    sq_t = np.sum(term_c * term_c, axis=1, keepdims=True)
    sq_r = np.sum(ref_c * ref_c, axis=1, keepdims=True).T
    dist_mat = np.sqrt(np.maximum(0.0, sq_t + sq_r - 2.0 * (term_c @ ref_c.T)))
    if same_pool:
        np.fill_diagonal(dist_mat, np.inf)
    nearest_mat = np.partition(dist_mat, k - 1, axis=1)[:, :k]
    dists_arr = np.median(nearest_mat, axis=1)

    med_dist = float(np.median(dists_arr))
    mad_dist = float(np.median(np.abs(dists_arr - med_dist)))
    med_path = float(np.median([r["path_len"] for r in valid_group]))
    tight = med_path > 0.15 and (med_dist / med_path) < 0.32
    term_dists = (
        {r["episode_index"]: float(d_val) for r, d_val in zip(valid_group, dists_arr.tolist())}
        if tight
        else {}
    )
    return {
        "tight": tight,
        "term_dists": term_dists,
        "med_dist": med_dist,
        "mad_dist": mad_dist,
        "med_path": med_path,
    }


def _evaluate_episode_triage(
    rec: dict[str, Any],
    *,
    cohort_n: int,
    med_dur: float,
    prehensile_task: bool,
    med_grip_ptp: float,
    consensus: dict[str, Any],
) -> tuple[list[str], float]:
    reasons: list[str] = []
    conf = 0.0

    if cohort_n >= 3 and med_dur >= 2.2 and rec["duration_s"] < min(2.8, med_dur * 0.38):
        reasons.append("aborted_short")
        conf = max(conf, 0.88)

    if not rec.get("valid_kinematics"):
        return reasons, conf

    if prehensile_task and rec["grip_ptp"] < med_grip_ptp * 0.20:
        reasons.append("missed_grasp")
        conf = max(conf, 0.86)

    amp_ref = max(0.10, med_grip_ptp * 0.32) if med_grip_ptp > 0.05 else 0.18
    if rec["n_frames"] >= 24 and rec["grip_series"]:
        tail_start = int(rec["n_frames"] * 0.72)
        max_tail_rev = max(_count_significant_reversals(gs[tail_start:], amp_ref) for gs in rec["grip_series"])
        if max_tail_rev >= 3:
            reasons.append("tail_frantic_retry")
            conf = max(conf, 0.78)

    if consensus["tight"] and rec["episode_index"] in consensus["term_dists"]:
        d_ep = consensus["term_dists"][rec["episode_index"]]
        thresh = max(
            consensus["med_dist"] + 4.5 * max(consensus["mad_dist"], 1e-3),
            consensus["med_dist"] * 2.8,
            consensus["med_path"] * 0.38,
        )
        if d_ep > thresh:
            reasons.append("terminal_pose_outlier")
            conf = max(conf, 0.76)

    return reasons, conf


def compute_task_outcome_triage(
    active_eps: list[dict[str, Any]],
    episodes_cache: dict[int, dict[str, Any]],
    trims: dict[str, Any],
    spike_repairs: dict[str, Any],
    task_overrides: dict[str, str],
    feature_names: list[str],
    fps: float,
    *,
    lag_shifts: dict[str, Any] | None = None,
    smooth_configs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute Layer-3 task completion / suspected failure triage across active episodes."""
    safe_fps = max(1.0, float(fps or 30.0))
    if not active_eps:
        return {
            "evaluated_episodes": 0,
            "confident_completion_count": 0,
            "suspected_failure_count": 0,
            "completion_rate_pct": 100.0,
            "suspected_episode_indices": [],
            "reason_counts": {},
            "flagged_episodes": [],
        }

    records_by_task: dict[str, list[dict[str, Any]]] = {}
    for ep in active_eps:
        task, rec = _build_episode_kinematic_record(
            ep,
            episodes_cache,
            trims,
            spike_repairs,
            task_overrides,
            feature_names,
            safe_fps,
            lag_shifts=lag_shifts,
            smooth_configs=smooth_configs,
        )
        records_by_task.setdefault(task, []).append(rec)

    flagged: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {}

    for task, group in records_by_task.items():
        cohort_n = len(group)
        durs = np.asarray([r["duration_s"] for r in group], dtype=np.float64)
        med_dur = float(np.median(durs)) if cohort_n > 0 else 0.0
        valid_group = [r for r in group if r.get("valid_kinematics")]
        grip_ptps = np.asarray([r["grip_ptp"] for r in valid_group], dtype=np.float64) if valid_group else np.zeros(0)
        med_grip_ptp = float(np.median(grip_ptps)) if grip_ptps.size > 0 else 0.0
        prehensile_task = (
            len(valid_group) >= 3
            and med_grip_ptp >= 0.08
            and float(np.mean(grip_ptps >= med_grip_ptp * 0.45)) >= 0.65
        )
        consensus = _compute_terminal_consensus(valid_group)

        for rec in group:
            reasons, conf = _evaluate_episode_triage(
                rec,
                cohort_n=cohort_n,
                med_dur=med_dur,
                prehensile_task=prehensile_task,
                med_grip_ptp=med_grip_ptp,
                consensus=consensus,
            )
            if not reasons:
                continue
            if len(reasons) >= 2:
                conf = min(0.96, conf + 0.07)
            for rk in reasons:
                reason_counts[rk] = reason_counts.get(rk, 0) + 1
            flagged.append({
                "episode_index": rec["episode_index"],
                "task": task,
                "confidence": round(conf, 2),
                "reasons": reasons,
                "summary_zh": "；".join(_REASON_LABELS[rk][0] for rk in reasons),
                "summary_en": "; ".join(_REASON_LABELS[rk][1] for rk in reasons),
            })

    flagged.sort(key=lambda x: (-x["confidence"], x["episode_index"]))
    total_eval = len(active_eps)
    fail_cnt = len(flagged)
    comp_cnt = max(0, total_eval - fail_cnt)
    return {
        "evaluated_episodes": total_eval,
        "confident_completion_count": comp_cnt,
        "suspected_failure_count": fail_cnt,
        "completion_rate_pct": round(100.0 * comp_cnt / max(1, total_eval), 1),
        "suspected_episode_indices": [f["episode_index"] for f in flagged],
        "reason_counts": reason_counts,
        "flagged_episodes": flagged[:30],
    }
