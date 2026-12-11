"""Stage-1 LeRobot shard scanning and frame-native episode analysis helpers for StudioManager."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np
import pyarrow.parquet as pq

from ..dataset import episode_camera_paths, episode_paths
from .custom_rules import apply_custom_rules_to_episodes, calibrate_cohort_servo_lag
from .metrics import (
    STUDIO_RULE_LABELS,
    analyze_episode_table,
    compute_quality_score,
    inspect_video_header_fast,
)
from .session import (
    _arrow_vector_column_to_2d,
    _extract_task_text,
    _finite_float,
    _safe_int_indices,
    _to_episode_2d_float32,
)


def collect_lerobot_shard_plan(
    root: Path,
    metadata: dict[str, Any],
    all_indices: list[int],
    cameras: list[str],
    fps: float,
) -> tuple[
    dict[Path, list[int]],
    dict[int, dict[str, Path]],
    dict[int, dict[str, dict[str, float | None]]],
    dict[Path, dict[str, Any]],
]:
    """Group episodes by Parquet shard and cache fast PyAV video headers per unique video path."""
    info = metadata["info"]
    is_v3 = info.get("codebase_version") == "v3.0"
    shard_to_eps: dict[Path, list[int]] = {}
    ep_cam_paths: dict[int, dict[str, Path]] = {}
    ep_cam_segments: dict[int, dict[str, dict[str, float | None]]] = {}
    header_cache: dict[Path, dict[str, Any]] = {}

    for ep_idx in all_indices:
        data_path, _ = episode_paths(root, metadata, ep_idx)
        shard_to_eps.setdefault(data_path, []).append(ep_idx)
        cpaths = episode_camera_paths(root, metadata, ep_idx)
        ep_cam_paths[ep_idx] = cpaths
        entry = metadata["episodes"][ep_idx]
        segs: dict[str, dict[str, float | None]] = {}
        for cam in cameras:
            if is_v3:
                segs[cam] = {
                    "from_timestamp": _finite_float(entry.get(f"videos/{cam}/from_timestamp"), 0.0) or 0.0,
                    "to_timestamp": _finite_float(entry.get(f"videos/{cam}/to_timestamp"), None),
                }
            else:
                segs[cam] = {"from_timestamp": 0.0, "to_timestamp": None}
            vpath = cpaths[cam]
            if vpath not in header_cache:
                if vpath.is_file():
                    try:
                        header_cache[vpath] = {**inspect_video_header_fast(vpath), "missing": False}
                    except Exception:
                        header_cache[vpath] = {"width": 0, "height": 0, "fps": fps, "codec": "error", "missing": False}
                else:
                    header_cache[vpath] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
        ep_cam_segments[ep_idx] = segs
    return shard_to_eps, ep_cam_paths, ep_cam_segments, header_cache


def build_shard_slice_map(
    ep_col_np: np.ndarray | None,
    ep_list: list[int],
) -> dict[int, slice | np.ndarray]:
    """Compute O(N) per-episode row slices for one Parquet shard."""
    slice_map: dict[int, slice | np.ndarray] = {}
    if ep_col_np is None or len(ep_col_np) == 0:
        return slice_map
    ep_col_f = np.asarray(ep_col_np, dtype=np.float64)
    all_ep_finite = bool(np.isfinite(ep_col_f).all())
    if all_ep_finite and len(ep_list) == 1 and int(ep_col_f[0]) == ep_list[0] and int(ep_col_f[-1]) == ep_list[0]:
        slice_map[ep_list[0]] = slice(0, len(ep_col_f))
        return slice_map
    if not all_ep_finite:
        for eid in ep_list:
            slice_map[eid] = np.flatnonzero(ep_col_f == eid)
        return slice_map

    ep_col_int = ep_col_f.astype(np.int64)
    change_pts = np.flatnonzero(np.diff(ep_col_int) != 0) + 1
    starts = np.concatenate(([0], change_pts))
    ends = np.concatenate((change_pts, [len(ep_col_int)]))
    seen: dict[int, list[tuple[int, int]]] = {}
    for s_i, e_i in zip(starts.tolist(), ends.tolist()):
        seen.setdefault(int(ep_col_int[s_i]), []).append((s_i, e_i))
    for eid, spans in seen.items():
        if len(spans) == 1:
            slice_map[eid] = slice(spans[0][0], spans[0][1])
        else:
            slice_map[eid] = np.concatenate([np.arange(a, b) for a, b in spans])
    return slice_map


def _slice_any(data: Any, sel: slice | np.ndarray) -> Any:
    if isinstance(data, np.ndarray) or isinstance(sel, slice):
        return data[sel]
    return [data[int(i)] for i in sel]


def scan_lerobot_shards(
    shard_to_eps: dict[Path, list[int]],
    metadata: dict[str, Any],
    *,
    ep_cam_paths: dict[int, dict[str, Path]],
    ep_cam_segments: dict[int, dict[str, dict[str, float | None]]],
    header_cache: dict[Path, dict[str, Any]],
    cameras: list[str],
    fps: float,
    feature_names: list[str],
    inspect_profile: str,
    idle_trim_sensitivity: str,
    total_eps_to_scan: int,
    progress_cb: Callable[[int, int, str], None],
    custom_rules: dict[str, Any] | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Read each Parquet shard once and run Stage-1 table integrity checks on its episodes."""
    episodes_summary: dict[int, dict[str, Any]] = {}
    episodes_cache: dict[int, dict[str, Any]] = {}
    scanned_eps = 0

    for shard_path, ep_list in shard_to_eps.items():
        table = pq.read_table(shard_path)
        col_names = set(table.column_names)
        raw_cols = {
            "episode_index": table.column("episode_index").to_numpy(zero_copy_only=False) if "episode_index" in col_names else None,
            "frame_index": table.column("frame_index").to_numpy(zero_copy_only=False) if "frame_index" in col_names else None,
            "timestamp": table.column("timestamp").to_numpy(zero_copy_only=False) if "timestamp" in col_names else None,
            "observation.state": _arrow_vector_column_to_2d(table.column("observation.state")) if "observation.state" in col_names else None,
            "action": _arrow_vector_column_to_2d(table.column("action")) if "action" in col_names else None,
        }
        ep_col_np = raw_cols["episode_index"]
        slice_map = build_shard_slice_map(ep_col_np, ep_list)

        for ep_idx in ep_list:
            idx_sel = slice_map.get(ep_idx, slice(0, 0) if ep_col_np is not None else slice(0, len(table)))
            ep_cols = {k: _slice_any(v, idx_sel) for k, v in raw_cols.items() if v is not None}

            ep_meta_entry = metadata["episodes"][ep_idx]
            raw_expected_len = ep_meta_entry.get("length")
            expected_len = (
                int(raw_expected_len)
                if isinstance(raw_expected_len, (int, np.integer)) and not isinstance(raw_expected_len, bool)
                else None
            )
            analyzed = analyze_episode_table(
                ep_idx,
                ep_cols,
                fps=fps,
                feature_names=feature_names,
                expected_length=expected_len,
                inspect_profile=inspect_profile,
                idle_trim_sensitivity=idle_trim_sensitivity,
            )
            task_text = _extract_task_text(metadata, ep_meta_entry)
            cpaths = ep_cam_paths[ep_idx]
            cmeta = {cam: header_cache[cpaths[cam]] for cam in cameras}
            for cam, meta in cmeta.items():
                if meta.get("missing"):
                    analyzed["issues"].append({
                        "rule": "video_decode",
                        "label": "视频完整解码",
                        "severity": "error",
                        "message": f"相机 {cam} 视频文件缺失：{cpaths[cam].name}",
                        "frame_index": 0,
                        "timestamp": 0.0,
                        "evidence": {"camera": cam, "missing": cpaths[cam].name},
                    })
                    analyzed["score"], analyzed["grade"] = compute_quality_score(
                        analyzed["issues"], analyzed["metrics"]
                    )

            episodes_summary[ep_idx] = {
                "episode_index": ep_idx,
                "task": task_text,
                "row_count": analyzed["row_count"],
                "duration_s": analyzed["duration_s"],
                "score": analyzed["score"],
                "grade": analyzed["grade"],
                "issues": analyzed["issues"],
                "metrics": analyzed["metrics"],
                "deep_scanned": False,
            }
            episodes_cache[ep_idx] = {
                "state": _to_episode_2d_float32(ep_cols.get("observation.state"), analyzed["row_count"]),
                "action": _to_episode_2d_float32(ep_cols.get("action"), analyzed["row_count"]),
                "timestamps": np.asarray(
                    ep_cols.get("timestamp", np.arange(analyzed["row_count"]) / max(fps, 1.0)), dtype=np.float64
                ),
                "frame_indices": _safe_int_indices(ep_cols.get("frame_index"), analyzed["row_count"]),
                "camera_paths": cpaths,
                "camera_segments": ep_cam_segments[ep_idx],
                "camera_meta": cmeta,
                "has_motion": analyzed["has_motion"],
            }
            scanned_eps += 1

        progress_cb(scanned_eps, total_eps_to_scan, shard_path.name)

    calibrate_cohort_servo_lag(episodes_summary, fps=fps, score_fn=compute_quality_score)
    apply_custom_rules_to_episodes(
        episodes_summary, episodes_cache,
        cameras=cameras, feature_names=feature_names,
        custom_rules=custom_rules, score_fn=compute_quality_score,
    )
    return episodes_summary, episodes_cache


def analyze_frame_episodes(
    ep_items: list[dict[str, Any]],
    *,
    cameras: list[str],
    fps: float,
    feature_names: list[str],
    inspect_profile: str,
    idle_trim_sensitivity: str,
    progress_cb: Callable[[int, int, str], None],
    custom_rules: dict[str, Any] | None = None,
) -> tuple[list[int], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Run Stage-1 table & frame-count checks over loaded HDF5/MCAP/RLDS/ROSBAG episodes."""
    episodes_summary: dict[int, dict[str, Any]] = {}
    episodes_cache: dict[int, dict[str, Any]] = {}
    all_indices: list[int] = []
    total_ep_items = len(ep_items)

    for idx_i, item in enumerate(ep_items, start=1):
        progress_cb(idx_i, total_ep_items, str(item.get("task") or idx_i))
        ep_idx = int(item["episode_index"])
        all_indices.append(ep_idx)
        n_frames = int(item["state"].shape[0])
        ep_cols = {
            "episode_index": np.full(n_frames, ep_idx, dtype=np.int64),
            "frame_index": item["frame_indices"],
            "timestamp": item["timestamps"],
            "observation.state": item["state"],
            "action": item["action"],
        }
        analyzed = analyze_episode_table(
            ep_idx,
            ep_cols,
            fps=fps,
            feature_names=feature_names,
            inspect_profile=inspect_profile,
            idle_trim_sensitivity=idle_trim_sensitivity,
        )
        providers = item.get("frame_providers") or {}
        stream_counts: list[int] = []
        has_stream_issue = False
        for cam in cameras:
            prov = providers.get(cam)
            if prov is None:
                continue
            fc = int(prov.frame_count)
            if fc > 0:
                stream_counts.append(fc)
            if n_frames > 0 and (fc < n_frames or abs(fc - n_frames) > max(2, int(n_frames * 0.03))):
                has_stream_issue = True
                analyzed["issues"].append({
                    "rule": "video_frame_count",
                    "label": STUDIO_RULE_LABELS["video_frame_count"],
                    "severity": "error",
                    "message": f"相机 {cam} 图像帧数 ({fc}) 与状态行数 ({n_frames}) 不一致",
                    "frame_index": max(0, min(fc, n_frames) - 1),
                    "timestamp": round(float(max(0, min(fc, n_frames) - 1) / max(fps, 1.0)), 4),
                    "evidence": {"camera": cam, "image_frames": fc, "table_frames": n_frames},
                })
        if stream_counts:
            min_sf = min(stream_counts)
            if 1 <= min_sf < n_frames:
                analyzed["metrics"]["min_stream_frames"] = min_sf
        if stream_counts or has_stream_issue:
            analyzed["score"], analyzed["grade"] = compute_quality_score(analyzed["issues"], analyzed["metrics"])

        episodes_summary[ep_idx] = {
            "episode_index": ep_idx,
            "task": item["task"],
            "row_count": analyzed["row_count"],
            "duration_s": analyzed["duration_s"],
            "score": analyzed["score"],
            "grade": analyzed["grade"],
            "issues": analyzed["issues"],
            "metrics": analyzed["metrics"],
            "deep_scanned": False if cameras else True,
        }
        episodes_cache[ep_idx] = {
            "state": item["state"],
            "action": item["action"],
            "timestamps": item["timestamps"],
            "frame_indices": item["frame_indices"],
            "frame_providers": item["frame_providers"],
            "camera_meta": item["camera_meta"],
            "camera_segments": {},
            "has_motion": analyzed["has_motion"],
        }
    calibrate_cohort_servo_lag(episodes_summary, fps=fps, score_fn=compute_quality_score)
    apply_custom_rules_to_episodes(
        episodes_summary, episodes_cache,
        cameras=cameras, feature_names=feature_names,
        custom_rules=custom_rules, score_fn=compute_quality_score,
    )
    return all_indices, episodes_summary, episodes_cache


def build_frame_dataset_info(
    loaded: dict[str, Any],
    ep_items: list[dict[str, Any]],
    fps: float,
    feature_names: list[str],
) -> dict[str, Any]:
    st_dim = int(ep_items[0]["state"].shape[1]) if ep_items and ep_items[0]["state"].ndim == 2 else len(feature_names)
    ac_dim = int(ep_items[0]["action"].shape[1]) if ep_items and ep_items[0]["action"].ndim == 2 else st_dim
    ac_names = feature_names if ac_dim == len(feature_names) else [f"action_{i}" for i in range(ac_dim)]
    return {
        "codebase_version": loaded["format_version"],
        "robot_type": loaded["robot"],
        "fps": fps,
        "features": {
            "observation.state": {"dtype": "float32", "shape": [st_dim], "names": feature_names},
            "action": {"dtype": "float32", "shape": [ac_dim], "names": ac_names},
        },
    }
