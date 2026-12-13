"""Dataset-level embodied training toxicity diagnostics (100% local, deterministic pure NumPy).

Computes three dataset-wide signals that single-episode validators cannot see:
  1. State-action multi-modal conflict detection (same physical state -> opposing actions
     across episodes within the same task, which causes BC/ACT averaging failures).
  2. 2D workspace coverage & density heatmap (8x8 occupancy grid, spatial entropy, and
     hotspot over-concentration detection via explicit EEF XY or SVD-PCA projection).
  3. Diversity-guided deduplication selection (retains the highest-quality representative
     per duplicate cluster rather than naively dropping higher episode IDs).
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

from .channel_semantics import classify_channels

_EEF_X_RE = re.compile(r"(?:^|[._/\-])(?:ee|eef|tcp|pos|xyz)?[._\-]?x$", re.IGNORECASE)
_EEF_Y_RE = re.compile(r"(?:^|[._/\-])(?:ee|eef|tcp|pos|xyz)?[._\-]?y$", re.IGNORECASE)
_MAX_ANCHORS_PER_TASK = 1_200
_MAX_SAMPLES_PER_EP = 24
_GRID_SIZE = 8


def _slice_mat(mat: np.ndarray | None, trim: list[int] | tuple[int, int] | None) -> np.ndarray | None:
    if mat is None or not isinstance(mat, np.ndarray) or mat.size == 0:
        return None
    arr = mat[:, None] if mat.ndim == 1 else mat
    n = int(arr.shape[0])
    if n == 0:
        return None
    if trim and len(trim) == 2:
        s = max(0, min(n - 1, int(trim[0])))
        e = max(s, min(n - 1, int(trim[1])))
        arr = arr[s : e + 1]
    return arr if arr.shape[0] > 0 else None


def _active_continuous_dims(stacked: np.ndarray, feature_names: list[str] | None) -> list[int]:
    if stacked.ndim != 2 or stacked.shape[0] < 4 or stacked.shape[1] == 0:
        return []
    sem = classify_channels(stacked, feature_names)
    skip = set(sem.get("discrete_dims") or ()) | set(sem.get("quat_dims") or ())
    stds = np.std(stacked, axis=0)
    return [d for d in range(stacked.shape[1]) if d not in skip and float(stds[d]) > 1e-5]


def _episode_motion_vectors(s: np.ndarray, a: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """Compute true multi-step motion intent vectors (immune to static servo holding offset)."""
    n = int(s.shape[0])
    h = min(3, max(1, n - 1))
    s64 = s.astype(np.float64, copy=False)
    ds = s64[h:] - s64[:-h]
    if a is not None and a.shape == s.shape and np.isfinite(a).all():
        a64 = a.astype(np.float64, copy=False)
        s_span = np.maximum(np.ptp(s64, axis=0), 1e-4)
        is_pos = float(np.median(np.median(np.abs(a64 - s64), axis=0) / s_span)) < 0.45
        if is_pos:
            da = a64[h:] - a64[:-h]
            step_vec = 0.5 * (da + ds)
        else:
            # Rolling sum of delta actions over h steps
            csum = np.vstack([np.zeros((1, a64.shape[1]), dtype=np.float64), np.cumsum(a64, axis=0)])
            step_vec = csum[h : n] - csum[: n - h]
    else:
        step_vec = ds
    return s64[:-h], step_vec


def _collect_task_anchors(
    group_eps: list[dict[str, Any]],
    effective_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
    feature_names: list[str] | None,
    *,
    has_cameras: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    per_ep_pairs: list[tuple[int, np.ndarray, np.ndarray]] = []
    for ep in group_eps:
        idx = int(ep["episode_index"])
        s_raw, a_raw = effective_mats.get(idx, (None, None))
        trim = trims.get(str(idx))
        s = _slice_mat(s_raw, trim)
        if s is None or s.shape[0] < 6 or not np.isfinite(s).all():
            continue
        a = _slice_mat(a_raw, trim)
        s_base, step_vec = _episode_motion_vectors(s, a)
        if s_base.shape[0] >= 3:
            per_ep_pairs.append((idx, s_base, step_vec))

    if len(per_ep_pairs) < 2:
        return None
    common_d = min(item[1].shape[1] for item in per_ep_pairs)
    if common_d <= 0:
        return None

    per_ep_cap = max(4, min(_MAX_SAMPLES_PER_EP, _MAX_ANCHORS_PER_TASK // len(per_ep_pairs)))
    states_list: list[np.ndarray] = []
    steps_list: list[np.ndarray] = []
    ep_ids: list[int] = []
    frame_ids: list[int] = []
    phases: list[float] = []

    for idx, s_mat, st_mat in per_ep_pairs:
        n = s_mat.shape[0]
        pick = np.unique(np.linspace(0, n - 1, min(per_ep_cap, n)).round().astype(int))
        states_list.append(s_mat[pick, :common_d])
        steps_list.append(st_mat[pick, :common_d])
        ep_ids.extend([idx] * pick.size)
        frame_ids.extend(pick.tolist())
        phases.extend((pick / max(1.0, float(n - 1))).tolist())

    all_s = np.vstack(states_list)
    all_v = np.vstack(steps_list)
    vel_dims = _active_continuous_dims(all_s, feature_names)
    if not vel_dims:
        return None

    # Include all non-constant state channels (including gripper open/close state) for state matching
    state_dims = [d for d in range(all_s.shape[1]) if float(np.std(all_s[:, d])) > 1e-5] or vel_dims
    s_sel = all_s[:, state_dims]
    v_sel = all_v[:, vel_dims]
    s_std = np.maximum(np.std(s_sel, axis=0), 1e-4)
    v_rms = np.maximum(np.sqrt(np.mean(v_sel * v_sel, axis=0)), 1e-4)
    s_norm = (s_sel - np.mean(s_sel, axis=0)) / s_std
    v_norm = v_sel / v_rms
    v_mag = np.linalg.norm(v_norm, axis=1) / math.sqrt(len(vel_dims))
    phase_np = np.asarray(phases, dtype=np.float64)
    # Vision policies observe target object placement in camera images when departing a shared reset/home pose
    moving = (v_mag >= 0.38) & ((phase_np >= 0.12) if has_cameras else (phase_np >= 0.0))
    moving_idx = np.flatnonzero(moving)
    if moving_idx.size < 4:
        return None
    if moving_idx.size > _MAX_ANCHORS_PER_TASK:
        pick_m = np.unique(np.linspace(0, moving_idx.size - 1, _MAX_ANCHORS_PER_TASK).round().astype(int))
        moving_idx = moving_idx[pick_m]

    v_sub = v_norm[moving_idx]
    v_unit = v_sub / np.maximum(np.linalg.norm(v_sub, axis=1, keepdims=True), 1e-8)
    return (
        s_norm[moving_idx],
        v_unit,
        np.asarray(ep_ids, dtype=np.int64)[moving_idx],
        np.asarray(frame_ids, dtype=np.int64)[moving_idx],
        phase_np[moving_idx],
    )


def compute_action_conflicts(
    active_eps: list[dict[str, Any]],
    effective_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
    task_overrides: dict[str, str],
    feature_names: list[str] | None = None,
    *,
    has_cameras: bool = False,
) -> dict[str, Any]:
    """Detect cross-episode state-action multi-modal conflicts within each task cohort."""
    by_task: dict[str, list[dict[str, Any]]] = {}
    for ep in active_eps:
        key = str(ep["episode_index"])
        task = (task_overrides.get(key) or ep.get("task") or "default").strip() or "default"
        by_task.setdefault(task, []).append(ep)

    total_anchors = 0
    total_conflict_anchors = 0
    best_by_pair: dict[tuple[int, int], dict[str, Any]] = {}

    for task, group in by_task.items():
        if len(group) < 2:
            continue
        collected = _collect_task_anchors(group, effective_mats, trims, feature_names, has_cameras=has_cameras)
        if collected is None:
            continue
        s_norm, v_unit, ep_ids, frame_ids, phase_arr = collected
        m, d_state = s_norm.shape
        total_anchors += m
        state_eps = 0.16 * math.sqrt(max(1, d_state))

        sq = np.sum(s_norm * s_norm, axis=1, keepdims=True)
        dist_sq = np.maximum(0.0, sq + sq.T - 2.0 * (s_norm @ s_norm.T))
        cos_mat = v_unit @ v_unit.T
        diff_ep = ep_ids[:, None] != ep_ids[None, :]
        same_phase = np.abs(phase_arr[:, None] - phase_arr[None, :]) <= 0.15
        pre_mask = diff_ep & same_phase & (dist_sq <= state_eps * state_eps) & (cos_mat <= -0.55)
        if not bool(pre_mask.any()):
            continue

        cand_i, cand_j = np.nonzero(np.triu(pre_mask, k=1))
        if cand_i.size == 0:
            continue
        joint_ok = np.max(np.abs(s_norm[cand_i] - s_norm[cand_j]), axis=1) <= 0.30
        if not bool(joint_ok.any()):
            continue
        rows_i = cand_i[joint_ok]
        cols_j = cand_j[joint_ok]
        involved_anchors = np.unique(np.concatenate((rows_i, cols_j)))
        total_conflict_anchors += int(involved_anchors.size)
        for i, j in zip(rows_i.tolist(), cols_j.tolist()):
            ea, eb = int(ep_ids[i]), int(ep_ids[j])
            fa, fb = int(frame_ids[i]), int(frame_ids[j])
            if ea > eb:
                ea, eb, fa, fb = eb, ea, fb, fa
            cval = float(cos_mat[i, j])
            sdist = float(math.sqrt(dist_sq[i, j] / max(1, d_state)))
            prev = best_by_pair.get((ea, eb))
            if prev is None or cval < prev["cosine_sim"]:
                best_by_pair[(ea, eb)] = {
                    "episode_a": ea,
                    "frame_a": fa,
                    "episode_b": eb,
                    "frame_b": fb,
                    "task": task,
                    "cosine_sim": round(cval, 3),
                    "state_dist": round(sdist, 3),
                }

    ranked = sorted(best_by_pair.values(), key=lambda x: (x["cosine_sim"], x["state_dist"]))
    ep_set = sorted({ep_i for item in ranked for ep_i in (item["episode_a"], item["episode_b"])})
    conflict_rate_pct = round(100.0 * total_conflict_anchors / max(1, total_anchors), 2) if total_anchors else 0.0

    return {
        "checked_anchors": total_anchors,
        "conflict_pair_count": len(ranked),
        "conflict_episode_count": len(ep_set),
        "conflict_rate_pct": conflict_rate_pct,
        "conflict_episode_indices": ep_set[:24],
        "top_conflicts": ranked[:12],
        "flagged": len(ranked) >= 1 and conflict_rate_pct >= 2.0,
    }


def _pick_2d_projection(
    points: np.ndarray,
    dims: list[int],
    feature_names: list[str] | None,
) -> tuple[np.ndarray, str, list[str]]:
    names = [str(x) for x in (feature_names or [])]
    x_idx = next((d for d in dims if d < len(names) and _EEF_X_RE.search(names[d])), None)
    y_idx = next((d for d in dims if d < len(names) and _EEF_Y_RE.search(names[d]) and d != x_idx), None)
    if x_idx is not None and y_idx is not None:
        return points[:, [x_idx, y_idx]], "eef_xy", [names[x_idx], names[y_idx]]

    sub = points[:, dims]
    if sub.shape[1] == 1:
        xy = np.column_stack([sub[:, 0], np.zeros(sub.shape[0], dtype=np.float64)])
        lbl = names[dims[0]] if dims[0] < len(names) else f"ch_{dims[0]}"
        return xy, "pca_2d", [lbl, "PC2"]

    centered = sub - np.mean(sub, axis=0, keepdims=True)
    stds = np.maximum(np.std(centered, axis=0, keepdims=True), 1e-4)
    normed = centered / stds
    _, _, vt = np.linalg.svd(normed, full_matrices=False)
    proj = normed @ vt[:2].T
    return proj, "pca_2d", ["PC1", "PC2"]


def compute_workspace_coverage(
    active_eps: list[dict[str, Any]],
    effective_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Compute an 8x8 2D workspace coverage heatmap, spatial entropy, and hotspot concentration."""
    empty = {
        "projection_mode": "pca_2d",
        "axis_labels": ["PC1", "PC2"],
        "grid_size": _GRID_SIZE,
        "grid": [[0] * _GRID_SIZE for _ in range(_GRID_SIZE)],
        "grid_max": 0,
        "occupied_cells": 0,
        "grid_coverage_pct": 0.0,
        "spatial_entropy_score": 0,
        "top2_cell_concentration_pct": 0.0,
        "hotspot_flagged": False,
        "start_points": [],
        "end_points": [],
    }
    ep_mats: list[tuple[int, np.ndarray]] = []
    for ep in active_eps:
        idx = int(ep["episode_index"])
        s_raw, a_raw = effective_mats.get(idx, (None, None))
        s = _slice_mat(s_raw, trims.get(str(idx)))
        if s is None or s.shape[0] < 2 or not np.isfinite(s).all():
            s = _slice_mat(a_raw, trims.get(str(idx)))
        if s is not None and s.shape[0] >= 2 and np.isfinite(s).all():
            ep_mats.append((idx, s.astype(np.float64)))

    if len(ep_mats) < 1:
        return empty
    common_d = min(m.shape[1] for _, m in ep_mats)
    if common_d <= 0:
        return empty

    sampled_chunks: list[np.ndarray] = []
    start_rows: list[np.ndarray] = []
    end_rows: list[np.ndarray] = []
    for _, mat in ep_mats:
        sub = mat[:, :common_d]
        picks = np.linspace(0, sub.shape[0] - 1, min(8, sub.shape[0])).round().astype(int)
        sampled_chunks.append(sub[picks])
        start_rows.append(np.mean(sub[: min(3, sub.shape[0])], axis=0))
        end_rows.append(np.mean(sub[-min(3, sub.shape[0]) :], axis=0))

    n_samp = sum(c.shape[0] for c in sampled_chunks)
    n_eps = len(ep_mats)
    all_pts = np.vstack([*sampled_chunks, np.vstack(start_rows), np.vstack(end_rows)])
    dims = _active_continuous_dims(all_pts[:n_samp], feature_names)
    if not dims:
        return empty

    proj, mode, axis_labels = _pick_2d_projection(all_pts, dims, feature_names)
    lo = np.min(proj, axis=0)
    hi = np.max(proj, axis=0)
    span = np.maximum(hi - lo, 1e-6)
    u = np.clip((proj - lo) / span, 0.0, 1.0)

    u_traj = u[:n_samp]
    u_start = u[n_samp : n_samp + n_eps]
    u_end = u[n_samp + n_eps :]

    gx = np.minimum(_GRID_SIZE - 1, (u_traj[:, 0] * _GRID_SIZE).astype(int))
    gy = np.minimum(_GRID_SIZE - 1, (u_traj[:, 1] * _GRID_SIZE).astype(int))
    grid = np.zeros((_GRID_SIZE, _GRID_SIZE), dtype=np.int64)
    np.add.at(grid, (gy, gx), 1)

    flat = grid.ravel()
    total_pts = max(1, int(flat.sum()))
    occupied = int(np.count_nonzero(flat))
    probs = flat[flat > 0] / float(total_pts)
    entropy = float(-np.sum(probs * np.log(probs)))
    entropy_score = int(round(100.0 * entropy / math.log(_GRID_SIZE * _GRID_SIZE)))

    sorted_cells = np.sort(flat)[::-1]
    top2_pct = round(100.0 * float(sorted_cells[:2].sum()) / float(total_pts), 1)
    hotspot_flagged = len(ep_mats) >= 6 and (top2_pct >= 65.0 or occupied <= 4)

    cap = min(120, n_eps)
    step = max(1, n_eps // cap)
    return {
        "projection_mode": mode,
        "axis_labels": axis_labels,
        "grid_size": _GRID_SIZE,
        "grid": grid.tolist(),
        "grid_max": int(grid.max()),
        "occupied_cells": occupied,
        "grid_coverage_pct": round(100.0 * occupied / float(_GRID_SIZE * _GRID_SIZE), 1),
        "spatial_entropy_score": max(0, min(100, entropy_score)),
        "top2_cell_concentration_pct": top2_pct,
        "hotspot_flagged": hotspot_flagged,
        "start_points": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in u_start[::step][:cap]],
        "end_points": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in u_end[::step][:cap]],
    }


def compute_diversity_selection(
    active_eps: list[dict[str, Any]],
    duplicate_clusters: dict[str, Any],
) -> dict[str, Any]:
    """Choose the highest-quality representative per duplicate cluster for diversity-safe dedup."""
    score_by_ep = {int(ep["episode_index"]): int(ep.get("score", 100)) for ep in active_eps}
    keep_reps: list[int] = []
    drop_recs: list[int] = []
    cluster_plan: list[dict[str, Any]] = []

    for cluster in duplicate_clusters.get("clusters") or []:
        members = [int(i) for i in (cluster.get("episodes") or [])]
        if len(members) < 2:
            continue
        ranked = sorted(members, key=lambda ep_i: (-score_by_ep.get(ep_i, 0), ep_i))
        rep = ranked[0]
        drops = ranked[1:]
        keep_reps.append(rep)
        drop_recs.extend(drops)
        cluster_plan.append({
            "cluster_id": int(cluster.get("cluster_id", len(cluster_plan) + 1)),
            "keep_episode": rep,
            "drop_episodes": drops,
            "keep_score": score_by_ep.get(rep, 100),
        })

    return {
        "recommended_keep_indices": sorted(set(keep_reps)),
        "recommended_drop_indices": sorted(set(drop_recs)),
        "dedup_savings_count": len(set(drop_recs)),
        "cluster_plan": cluster_plan[:20],
    }


def build_toxicity_alerts(
    action_conflicts: dict[str, Any],
    workspace_coverage: dict[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    """Build concise dataset-level alerts and diversity score penalty for v2.2 toxicity signals."""
    alerts: list[dict[str, Any]] = []
    penalty = 0.0

    if action_conflicts.get("flagged"):
        n_pairs = int(action_conflicts["conflict_pair_count"])
        rate = float(action_conflicts["conflict_rate_pct"])
        penalty += min(20.0, 6.0 + rate * 0.6)
        alerts.append({
            "kind": "action_conflicts",
            "severity": "warning",
            "title": f"发现 {n_pairs} 组状态-动作多模态冲突（冲突率 {rate}%）",
            "detail": "同任务中相似物理状态下出现相反动作指令，可能导致 BC/ACT 策略取平均撞障，建议点击编号复核",
            "episodes": list(action_conflicts.get("conflict_episode_indices") or [])[:24],
        })

    if workspace_coverage.get("hotspot_flagged"):
        top2 = float(workspace_coverage["top2_cell_concentration_pct"])
        penalty += min(14.0, 6.0 + max(0.0, top2 - 60.0) * 0.2)
        alerts.append({
            "kind": "workspace_hotspot",
            "severity": "warning",
            "title": f"工作空间覆盖过度集中（前 2 格占比 {top2}%，覆盖率 {workspace_coverage['grid_coverage_pct']}%）",
            "detail": "采集轨迹高度扎堆在狭窄区域，模型面对位置偏移时泛化能力可能较弱",
            "episodes": [],
        })

    return alerts, penalty
