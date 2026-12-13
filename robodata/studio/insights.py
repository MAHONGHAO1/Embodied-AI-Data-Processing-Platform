"""Layer-4 dataset-level distribution insights (100% local, deterministic, pure NumPy).

Computes three dataset-wide health signals directly from RAM-cached session arrays
(zero extra disk I/O, sub-30ms even on 1,000-episode sessions):
  1. Task & episode duration balance (imbalance ratio + length CV).
  2. Per-channel action/state coverage histograms (12-bin sparkbars, q01/q99 tail
     squeeze warnings, and zero-variance channel detection).
  3. Trajectory similarity & near-duplicate cluster detection (resampled normalized
     curve RMS distance + cosine similarity).
"""

from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from .dataset_toxicity import (
    build_toxicity_alerts,
    compute_action_conflicts,
    compute_diversity_selection,
    compute_workspace_coverage,
)
from .outcome_triage import compute_task_outcome_triage
from .signal_remedies import apply_all_signal_remedies


_MAX_SAMPLED_ROWS = 48_000
_MAX_CHANNELS = 16
_HIST_BINS = 12
_SIGNATURE_POINTS = 16
_MAX_PAIRWISE_EPISODES = 500


def _effective_slice(
    mat: np.ndarray | None,
    trim: list[int] | tuple[int, int] | None,
) -> np.ndarray | None:
    if mat is None or not isinstance(mat, np.ndarray) or mat.size == 0:
        return None
    if mat.ndim == 1:
        mat = mat[:, None]
    n = mat.shape[0]
    if n == 0:
        return None
    if trim and len(trim) == 2:
        start = max(0, min(n - 1, int(trim[0])))
        end = max(start, min(n - 1, int(trim[1])))
        sub = mat[start : end + 1]
    else:
        sub = mat
    return sub if sub.shape[0] > 0 else None


def _compute_task_and_duration_balance(
    active_eps: list[dict[str, Any]],
    trims: dict[str, Any],
    task_overrides: dict[str, str],
    fps: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    task_counts: dict[str, dict[str, int]] = {}
    durations: list[float] = []
    safe_fps = max(1e-3, float(fps or 30.0))

    for ep in active_eps:
        key = str(ep["episode_index"])
        task = (task_overrides.get(key) or ep.get("task") or "(未命名任务)").strip() or "(未命名任务)"
        row_count = int(ep.get("row_count") or 0)
        trim = trims.get(key)
        if trim and len(trim) == 2 and row_count > 0:
            s = max(0, min(row_count - 1, int(trim[0])))
            e = max(s, min(row_count - 1, int(trim[1])))
            eff_frames = e - s + 1
        else:
            eff_frames = row_count

        bucket = task_counts.setdefault(task, {"episodes": 0, "frames": 0})
        bucket["episodes"] += 1
        bucket["frames"] += eff_frames
        durations.append(eff_frames / safe_fps)

    total_eps = max(1, len(active_eps))
    ranked = sorted(
        (
            {
                "task": name,
                "episodes": stats["episodes"],
                "frames": stats["frames"],
                "pct": round(100.0 * stats["episodes"] / total_eps, 1),
            }
            for name, stats in task_counts.items()
        ),
        key=lambda item: (-item["episodes"], -item["frames"], item["task"]),
    )

    unique_tasks = len(ranked)
    if unique_tasks >= 2:
        counts = [item["episodes"] for item in ranked]
        imbalance_ratio = round(max(counts) / max(1, min(counts)), 2)
        imbalance_flagged = imbalance_ratio >= 3.0
    else:
        imbalance_ratio = 1.0
        imbalance_flagged = False

    # Cap displayed rows cleanly while keeping full totals accurate
    if len(ranked) > 12:
        top = ranked[:11]
        rest = ranked[11:]
        top.append(
            {
                "task": f"其他 {len(rest)} 个任务",
                "episodes": sum(r["episodes"] for r in rest),
                "frames": sum(r["frames"] for r in rest),
                "pct": round(sum(r["pct"] for r in rest), 1),
            }
        )
        displayed_tasks = top
    else:
        displayed_tasks = ranked

    if durations:
        dur_arr = np.asarray(durations, dtype=np.float64)
        mean_d = float(np.mean(dur_arr))
        std_d = float(np.std(dur_arr))
        duration_stats = {
            "min_s": round(float(np.min(dur_arr)), 2),
            "p50_s": round(float(np.median(dur_arr)), 2),
            "p95_s": round(float(np.percentile(dur_arr, 95)), 2),
            "max_s": round(float(np.max(dur_arr)), 2),
            "cv": round(std_d / mean_d, 3) if mean_d > 1e-6 else 0.0,
        }
    else:
        duration_stats = {"min_s": 0.0, "p50_s": 0.0, "p95_s": 0.0, "max_s": 0.0, "cv": 0.0}

    task_balance = {
        "unique_tasks": unique_tasks,
        "imbalance_ratio": imbalance_ratio,
        "imbalance_flagged": imbalance_flagged,
        "tasks": displayed_tasks,
    }
    return task_balance, duration_stats


def _effective_repaired_mats(
    cached: dict[str, Any],
    repairs: list[dict[str, Any]] | None,
    lag_shift: int = 0,
    smooth_config: dict[str, Any] | None = None,
    feature_names: list[str] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    s_raw = cached.get("state")
    a_raw = cached.get("action")
    if repairs or lag_shift or smooth_config:
        s_fix, a_fix, _ = apply_all_signal_remedies(
            s_raw, a_raw,
            spike_repairs=repairs, lag_shift=lag_shift,
            smooth_config=smooth_config, feature_names=feature_names,
        )
        return s_fix, a_fix
    return s_raw, a_raw


def _compute_channel_coverage(
    active_eps: list[dict[str, Any]],
    eff_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
    feature_names: list[str],
) -> dict[str, Any]:
    chunks: list[np.ndarray] = []
    source_field = "action"

    # Prefer action vectors; fall back to observation.state if action is absent
    for candidate_field in ("action", "state"):
        found: list[np.ndarray] = []
        for ep in active_eps:
            idx = int(ep["episode_index"])
            pair = eff_mats.get(idx)
            if not pair:
                continue
            s_mat, a_mat = pair
            raw_mat = a_mat if candidate_field == "action" else s_mat
            mat = _effective_slice(raw_mat, trims.get(str(idx)))
            if mat is not None and mat.shape[1] > 0:
                found.append(mat)
        if found:
            chunks = found
            source_field = candidate_field
            break

    if not chunks:
        return {"source_field": source_field, "total_samples": 0, "constant_channels": 0, "squeezed_channels": 0, "channels": []}

    # Uniformly subsample per episode if total frames exceed _MAX_SAMPLED_ROWS
    total_rows = sum(c.shape[0] for c in chunks)
    min_dim = min(c.shape[1] for c in chunks)
    n_channels = min(_MAX_CHANNELS, min_dim)

    if total_rows > _MAX_SAMPLED_ROWS:
        stride = max(1, math.ceil(total_rows / _MAX_SAMPLED_ROWS))
        stacked = np.vstack([c[::stride, :n_channels] for c in chunks]).astype(np.float64, copy=False)
    else:
        stacked = np.vstack([c[:, :n_channels] for c in chunks]).astype(np.float64, copy=False)

    channels: list[dict[str, Any]] = []
    constant_count = 0
    squeezed_count = 0

    for c in range(n_channels):
        col = stacked[:, c]
        col = col[np.isfinite(col)]
        name = feature_names[c] if c < len(feature_names) else f"ch_{c}"
        if col.size == 0:
            constant_count += 1
            channels.append({
                "index": c, "name": name, "min": 0.0, "q01": 0.0, "q50": 0.0, "q99": 0.0,
                "max": 0.0, "std": 0.0, "tail_outlier_ratio": 0.0,
                "is_constant": True, "outlier_squeezed": False, "bins": [0] * _HIST_BINS,
            })
            continue

        c_min = float(np.min(col))
        c_max = float(np.max(col))
        c_std = float(np.std(col))
        q01, q50, q99 = [float(x) for x in np.percentile(col, [1, 50, 99])]
        span = c_max - c_min
        is_constant = c_std < 1e-6 or span < 1e-6

        if is_constant:
            constant_count += 1
            tail_ratio = 0.0
            outlier_squeezed = False
            bins_norm = [0] * _HIST_BINS
            bins_norm[_HIST_BINS // 2] = 100
        else:
            core_span = max(0.0, q99 - q01)
            tail_ratio = max(0.0, min(1.0, 1.0 - core_span / span))
            outlier_squeezed = tail_ratio >= 0.35 and col.size >= 30
            if outlier_squeezed:
                squeezed_count += 1
            hist, _ = np.histogram(col, bins=_HIST_BINS, range=(c_min, c_max))
            peak = int(hist.max()) if hist.size else 0
            bins_norm = [int(round(100.0 * int(v) / peak)) if peak > 0 else 0 for v in hist]

        channels.append({
            "index": c, "name": name, "min": round(c_min, 4), "q01": round(q01, 4),
            "q50": round(q50, 4), "q99": round(q99, 4), "max": round(c_max, 4),
            "std": round(c_std, 4), "tail_outlier_ratio": round(tail_ratio, 3),
            "is_constant": is_constant, "outlier_squeezed": outlier_squeezed, "bins": bins_norm,
        })

    return {
        "source_field": source_field, "total_samples": int(stacked.shape[0]),
        "constant_channels": constant_count, "squeezed_channels": squeezed_count, "channels": channels,
    }


def _collect_duplicate_curves(
    candidates: list[dict[str, Any]],
    eff_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
) -> tuple[list[int], list[int], list[np.ndarray]]:
    ep_indices: list[int] = []
    lengths: list[int] = []
    raw_curves: list[np.ndarray] = []
    for ep in candidates:
        idx = int(ep["episode_index"])
        pair = eff_mats.get(idx)
        if not pair:
            continue
        trim = trims.get(str(idx))
        s_mat, a_mat = pair
        action = _effective_slice(a_mat, trim)
        state = _effective_slice(s_mat, trim)
        mat = action if (action is not None and action.shape[0] >= 4 and action.shape[1] > 0) else state
        if mat is None or mat.shape[0] < 4 or mat.shape[1] == 0 or not np.isfinite(mat).all():
            continue
        n_rows = mat.shape[0]
        sample_idx = np.linspace(0, n_rows - 1, _SIGNATURE_POINTS).round().astype(int)
        ep_indices.append(idx)
        lengths.append(n_rows)
        raw_curves.append(mat[sample_idx, : min(_MAX_CHANNELS, mat.shape[1])].astype(np.float64, copy=False))
    return ep_indices, lengths, raw_curves


def _cluster_duplicate_pairs(
    m: int,
    lengths: list[int],
    rms_mat: np.ndarray,
    cos_mat: np.ndarray,
) -> tuple[dict[int, list[int]], dict[tuple[int, int], tuple[str, float]]]:
    parent = list(range(m))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    pair_records: dict[tuple[int, int], tuple[str, float]] = {}
    cand_i, cand_j = np.nonzero(np.triu((rms_mat < 0.14) & (cos_mat > 0.985), k=1))
    for i, j in zip(cand_i.tolist(), cand_j.tolist()):
        len_ratio = min(lengths[i], lengths[j]) / max(1, max(lengths[i], lengths[j]))
        rms, cos = float(rms_mat[i, j]), float(cos_mat[i, j])
        if rms < 0.03 and cos > 0.998 and len_ratio >= 0.95:
            union(i, j)
            pair_records[(i, j)] = ("exact_duplicate", rms)
        elif rms < 0.14 and cos > 0.985 and len_ratio >= 0.85:
            union(i, j)
            pair_records[(i, j)] = ("near_duplicate", rms)

    groups: dict[int, list[int]] = {}
    for i in range(m):
        groups.setdefault(find(i), []).append(i)
    return groups, pair_records


def _summarize_duplicate_groups(
    groups: dict[int, list[int]],
    ep_indices: list[int],
    pair_records: dict[tuple[int, int], tuple[str, float]],
    rms_mat: np.ndarray,
) -> tuple[list[dict[str, Any]], int, int, list[int]]:
    clusters: list[dict[str, Any]] = []
    exact_clusters = 0
    near_clusters = 0
    redundant: list[int] = []
    node_to_root: dict[int, int] = {}
    for root_id, members in groups.items():
        if len(members) >= 2:
            for idx_m in members:
                node_to_root[idx_m] = root_id
    records_by_root: dict[int, list[tuple[str, float]]] = {}
    for (a, _b), rec in pair_records.items():
        root_id = node_to_root.get(a)
        if root_id is not None:
            records_by_root.setdefault(root_id, []).append(rec)

    for root_id, members in groups.items():
        if len(members) < 2:
            continue
        recs = records_by_root.get(root_id) or []
        sub_rms = rms_mat[np.ix_(members, members)]
        tri = sub_rms[np.triu_indices(len(members), k=1)]
        mean_rms = float(tri.mean()) if tri.size > 0 else 0.0
        has_near = any(r[0] != "exact_duplicate" for r in recs) or (
            len(recs) < int(tri.size) and bool((tri >= 0.03).any())
        )
        kind = "near_duplicate" if has_near else "exact_duplicate"
        if kind == "exact_duplicate":
            exact_clusters += 1
        else:
            near_clusters += 1
        ep_ids = sorted(ep_indices[idx] for idx in members)
        redundant.extend(ep_ids[1:])
        sim_pct = round(max(0.0, min(100.0, 100.0 * math.exp(-mean_rms * 1.5))), 1)
        clusters.append({
            "cluster_id": len(clusters) + 1,
            "kind": kind,
            "episodes": ep_ids,
            "similarity_pct": sim_pct,
            "mean_rms_dist": round(mean_rms, 4),
        })
    clusters.sort(key=lambda c: (0 if c["kind"] == "exact_duplicate" else 1, -len(c["episodes"]), c["mean_rms_dist"]))
    for rank, item in enumerate(clusters, start=1):
        item["cluster_id"] = rank
    return clusters, exact_clusters, near_clusters, redundant


def _compute_duplicate_clusters(
    active_eps: list[dict[str, Any]],
    eff_mats: dict[int, tuple[np.ndarray | None, np.ndarray | None]],
    trims: dict[str, Any],
) -> dict[str, Any]:
    """Detect exact & near-duplicate trajectories via resampled normalized curve signatures."""
    ep_indices, lengths, raw_curves = _collect_duplicate_curves(
        active_eps[:_MAX_PAIRWISE_EPISODES], eff_mats, trims
    )
    m = len(raw_curves)
    capped = len(active_eps) > _MAX_PAIRWISE_EPISODES
    if m < 2:
        return {
            "checked_episodes": m,
            "capped": capped,
            "exact_cluster_count": 0,
            "near_cluster_count": 0,
            "duplicate_episode_count": 0,
            "redundant_episode_indices": [],
            "clusters": [],
        }

    common_d = min(c.shape[1] for c in raw_curves)
    curves = np.stack([c[:, :common_d] for c in raw_curves], axis=0)
    flat_all = curves.reshape(-1, common_d)
    ch_mean, ch_std = np.mean(flat_all, axis=0), np.std(flat_all, axis=0)
    active_mask = ch_std > 1e-6
    if not active_mask.any():
        return {
            "checked_episodes": m,
            "capped": capped,
            "exact_cluster_count": 1,
            "near_cluster_count": 0,
            "duplicate_episode_count": m - 1,
            "redundant_episode_indices": ep_indices[1:],
            "clusters": [{
                "cluster_id": 1,
                "kind": "exact_duplicate",
                "episodes": ep_indices,
                "similarity_pct": 100.0,
                "mean_rms_dist": 0.0,
            }],
        }

    normed = (curves[:, :, active_mask] - ch_mean[active_mask]) / ch_std[active_mask]
    sigs = normed.reshape(m, -1)
    sq_norms = np.sum(sigs * sigs, axis=1, keepdims=True)
    dist_sq = np.maximum(0.0, sq_norms + sq_norms.T - 2.0 * (sigs @ sigs.T))
    rms_mat = np.sqrt(dist_sq / max(1.0, float(sigs.shape[1])))
    norms = np.sqrt(np.maximum(1e-12, sq_norms))
    cos_mat = (sigs @ sigs.T) / (norms @ norms.T)

    groups, pair_records = _cluster_duplicate_pairs(m, lengths, rms_mat, cos_mat)
    clusters, exact_clusters, near_clusters, redundant = _summarize_duplicate_groups(
        groups, ep_indices, pair_records, rms_mat
    )
    return {
        "checked_episodes": m,
        "capped": capped,
        "exact_cluster_count": exact_clusters,
        "near_cluster_count": near_clusters,
        "duplicate_episode_count": len(redundant),
        "redundant_episode_indices": sorted(set(redundant)),
        "clusters": clusters[:20],
    }


def compute_dataset_insights(
    episodes: list[dict[str, Any]],
    episodes_cache: dict[int, dict[str, Any]],
    recipe: dict[str, Any],
    feature_names: list[str],
    fps: float,
) -> dict[str, Any]:
    """Compute Layer-4 dataset distribution insights over currently kept episodes."""
    t0 = time.perf_counter()
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}

    active_eps = [ep for ep in episodes if decisions.get(str(ep["episode_index"])) != "drop"]

    task_balance, duration_stats = _compute_task_and_duration_balance(
        active_eps, trims, task_overrides, fps
    )
    spike_repairs = recipe.get("spike_repairs") or {}
    lag_shifts = recipe.get("lag_shifts") or {}
    smooth_configs = recipe.get("smooth_configs") or {}
    eff_mats = {
        int(ep["episode_index"]): _effective_repaired_mats(
            episodes_cache[int(ep["episode_index"])],
            spike_repairs.get(str(ep["episode_index"])),
            int(lag_shifts.get(str(ep["episode_index"])) or 0),
            smooth_configs.get(str(ep["episode_index"])),
            feature_names,
        )
        for ep in active_eps
        if int(ep["episode_index"]) in episodes_cache
    }
    channel_coverage = _compute_channel_coverage(
        active_eps, eff_mats, trims, feature_names
    )
    duplicate_clusters = _compute_duplicate_clusters(
        active_eps, eff_mats, trims
    )
    outcome_triage = compute_task_outcome_triage(
        active_eps,
        episodes_cache,
        trims,
        spike_repairs,
        task_overrides,
        feature_names,
        fps,
        lag_shifts=lag_shifts,
        smooth_configs=smooth_configs,
    )
    has_cameras = any(
        bool(c.get("camera_paths") or c.get("frame_providers"))
        for c in episodes_cache.values()
        if isinstance(c, dict)
    )
    action_conflicts = compute_action_conflicts(
        active_eps, eff_mats, trims, task_overrides, feature_names, has_cameras=has_cameras
    )
    workspace_coverage = compute_workspace_coverage(active_eps, eff_mats, trims, feature_names)
    diversity_selection = compute_diversity_selection(active_eps, duplicate_clusters)

    alerts: list[dict[str, Any]] = []
    penalty = 0.0

    if outcome_triage["suspected_failure_count"] > 0:
        fail_cnt = outcome_triage["suspected_failure_count"]
        penalty += min(25.0, 6.0 + (fail_cnt / max(1, len(active_eps))) * 35.0)
        alerts.append({
            "kind": "suspected_task_failures", "severity": "warning",
            "title": f"第 3 层成败初筛发现 {fail_cnt} 条疑似未完成/抓空轨迹",
            "detail": "轨迹格式正常但存在早停、未闭合夹爪、尾段重抓或落点严重偏离，建议点击编号人工抽查",
            "episodes": outcome_triage["suspected_episode_indices"][:24],
        })

    if duplicate_clusters["duplicate_episode_count"] > 0:
        dup_cnt = duplicate_clusters["duplicate_episode_count"]
        penalty += min(35.0, 12.0 + (dup_cnt / max(1, len(active_eps))) * 45.0)
        kind_label = "完全重复轨迹" if (duplicate_clusters["exact_cluster_count"] > 0 and duplicate_clusters["near_cluster_count"] == 0) else "高度相似/重复轨迹"
        alerts.append({
            "kind": "duplicate_trajectories", "severity": "warning",
            "title": f"发现 {len(duplicate_clusters['clusters'])} 组{kind_label}（可去重 {dup_cnt} 条）",
            "detail": "多条轨迹动作曲线几乎一致，建议复核是否重复采集或复制入库",
            "episodes": duplicate_clusters["redundant_episode_indices"][:24],
        })

    if task_balance["imbalance_flagged"]:
        penalty += min(22.0, 8.0 + math.log2(max(1.0, task_balance["imbalance_ratio"])) * 4.5)
        alerts.append({
            "kind": "task_imbalance", "severity": "warning",
            "title": f"多任务分布偏科（最多/最少任务条数比 {task_balance['imbalance_ratio']}×）",
            "detail": "少数任务占比过低可能导致多任务策略欠拟合，建议补采或按任务加权采样",
            "episodes": [],
        })

    if channel_coverage["constant_channels"] > 0:
        penalty += min(20.0, channel_coverage["constant_channels"] * 6.0)
        const_names = [c["name"] for c in channel_coverage["channels"] if c["is_constant"]]
        alerts.append({
            "kind": "constant_channels", "severity": "warning",
            "title": f"{channel_coverage['constant_channels']} 个通道恒定零方差（{', '.join(const_names[:3])}）",
            "detail": "训练归一化时零方差通道易引发除零或 NaN，建议核查是否为未启用关节",
            "episodes": [],
        })

    if channel_coverage["squeezed_channels"] > 0:
        penalty += min(15.0, channel_coverage["squeezed_channels"] * 4.0)
        sq_names = [c["name"] for c in channel_coverage["channels"] if c["outlier_squeezed"]]
        alerts.append({
            "kind": "outlier_squeezed", "severity": "warning",
            "title": f"{channel_coverage['squeezed_channels']} 个通道存在长尾离群挤压（{', '.join(sq_names[:3])}）",
            "detail": "极少数离群点拉宽了 min/max 区间，建议使用 q01/q99 归一化或复核异常帧",
            "episodes": [],
        })

    tox_alerts, tox_penalty = build_toxicity_alerts(action_conflicts, workspace_coverage)
    alerts.extend(tox_alerts)
    penalty += tox_penalty

    diversity_score = int(round(max(0.0, min(100.0, 100.0 - penalty)))) if active_eps else 0
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "active_episodes": len(active_eps),
        "total_episodes": len(episodes),
        "diversity_score": diversity_score,
        "status": "good" if not alerts else "warn",
        "elapsed_ms": elapsed_ms,
        "alerts": alerts,
        "task_balance": task_balance,
        "duration_stats": duration_stats,
        "channel_coverage": channel_coverage,
        "duplicate_clusters": duplicate_clusters,
        "outcome_triage": outcome_triage,
        "action_conflicts": action_conflicts,
        "workspace_coverage": workspace_coverage,
        "diversity_selection": diversity_selection,
    }
