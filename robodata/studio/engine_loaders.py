"""Stage-1 LeRobot shard scanning and frame-native episode analysis helpers for StudioManager."""

from __future__ import annotations

import atexit
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import multiprocessing as mp
import os
from pathlib import Path
import threading
from typing import Any, Callable

import numpy as np

from ..dataset import episode_camera_paths, episode_paths
from .custom_rules import apply_custom_rules_to_episodes, calibrate_cohort_servo_lag
from .metrics import (
    STUDIO_RULE_LABELS,
    analyze_episode_table,
    compute_quality_score,
    inspect_video_header_fast,
)
from .session import (
    _extract_task_text,
    _finite_float,
    _safe_int_indices,
    _to_episode_2d_float32,
)
from .shard_worker import (
    build_shard_slice_map_fast as build_shard_slice_map,
    load_shard_raw_cols as _load_shard_raw_cols,
    scan_shard_summary_worker as _scan_shard_summary_worker,
)


_HEADER_WORKERS = min(12, max(2, os.cpu_count() or 4))
_SHARD_WORKERS = min(8, max(2, os.cpu_count() or 4))
_PROC_WORKERS = min(6, max(2, os.cpu_count() or 4))
_SHARD_PROC_POOL: ProcessPoolExecutor | None = None
_POOL_LOCK = threading.Lock()


def _get_shard_proc_pool() -> ProcessPoolExecutor:
    global _SHARD_PROC_POOL
    with _POOL_LOCK:
        if _SHARD_PROC_POOL is None or bool(getattr(_SHARD_PROC_POOL, "_broken", False)):
            if _SHARD_PROC_POOL is not None:
                _SHARD_PROC_POOL.shutdown(wait=False, cancel_futures=True)
            _SHARD_PROC_POOL = ProcessPoolExecutor(
                max_workers=_PROC_WORKERS,
                mp_context=mp.get_context("spawn"),
            )
            atexit.register(_SHARD_PROC_POOL.shutdown, wait=False, cancel_futures=True)
        return _SHARD_PROC_POOL


def _probe_single_video_header(vpath: Path, fps: float) -> dict[str, Any]:
    if not vpath.is_file():
        return {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
    try:
        return {**inspect_video_header_fast(vpath), "missing": False}
    except Exception:
        return {"width": 0, "height": 0, "fps": fps, "codec": "error", "missing": False}


def _probe_video_headers_bounded(unique_vpaths: list[Path], fps: float) -> dict[Path, dict[str, Any]]:
    if len(unique_vpaths) <= 8:
        return {vp: _probe_single_video_header(vp, fps) for vp in unique_vpaths}
    with ThreadPoolExecutor(max_workers=_HEADER_WORKERS, thread_name_prefix="robodata-hdr") as pool:
        results = list(pool.map(lambda vp: _probe_single_video_header(vp, fps), unique_vpaths))
    return dict(zip(unique_vpaths, results))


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
    unique_vpaths: list[Path] = []
    seen_vpaths: set[Path] = set()
    root_resolved = Path(root).resolve()
    rel_cache: dict[str, Path] = {}

    def _fast_safe_rel(rel: str) -> Path:
        cached = rel_cache.get(rel)
        if cached is not None:
            return cached
        resolved = (root_resolved / rel).resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ValueError("元数据引用的路径超出数据目录")
        rel_cache[rel] = resolved
        return resolved

    data_tpl = info.get("data_path") if is_v3 else None
    vid_tpl = info.get("video_path") if is_v3 else None

    for ep_idx in all_indices:
        entry = metadata["episodes"][ep_idx]
        if is_v3 and isinstance(data_tpl, str):
            d_rel = data_tpl.format(
                chunk_index=int(entry["data/chunk_index"]),
                file_index=int(entry["data/file_index"]),
            )
            data_path = _fast_safe_rel(d_rel)
        else:
            data_path, _ = episode_paths(root, metadata, ep_idx)
        shard_to_eps.setdefault(data_path, []).append(ep_idx)

        if is_v3 and isinstance(vid_tpl, str):
            cpaths = {
                cam: _fast_safe_rel(
                    vid_tpl.format(
                        video_key=cam,
                        chunk_index=int(entry[f"videos/{cam}/chunk_index"]),
                        file_index=int(entry[f"videos/{cam}/file_index"]),
                    )
                )
                for cam in cameras
            }
        else:
            cpaths = episode_camera_paths(root, metadata, ep_idx)
        ep_cam_paths[ep_idx] = cpaths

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
            if vpath not in seen_vpaths:
                seen_vpaths.add(vpath)
                unique_vpaths.append(vpath)
        ep_cam_segments[ep_idx] = segs

    header_cache = _probe_video_headers_bounded(unique_vpaths, fps)
    return shard_to_eps, ep_cam_paths, ep_cam_segments, header_cache


def _safe_float_timestamps(ts_raw: Any, rc: int, fps: float) -> np.ndarray:
    if isinstance(ts_raw, np.ndarray) and ts_raw.ndim == 1 and ts_raw.dtype == np.float64 and ts_raw.shape[0] == rc:
        return ts_raw
    if ts_raw is None:
        return np.arange(rc, dtype=np.float64) / max(fps, 1.0)
    try:
        arr = np.asarray(ts_raw, dtype=np.float64)
        if arr.ndim == 1 and arr.shape[0] == rc:
            return arr
    except (TypeError, ValueError):
        pass
    return np.arange(rc, dtype=np.float64) / max(fps, 1.0)


def _slice_any(data: Any, sel: slice | np.ndarray) -> Any:
    if isinstance(data, np.ndarray) or isinstance(sel, slice):
        return data[sel]
    return [data[int(i)] for i in sel]


def _scan_single_lerobot_shard(
    shard_path: Path,
    ep_list: list[int],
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
    robot_profile: str = "auto",
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], str]:
    raw_cols, table_len = _load_shard_raw_cols(shard_path)
    slice_map = build_shard_slice_map(raw_cols["episode_index"], ep_list)
    shard_summary: dict[int, dict[str, Any]] = {}
    shard_cache: dict[int, dict[str, Any]] = {}

    for ep_idx in ep_list:
        idx_sel = slice_map.get(ep_idx, slice(0, 0) if raw_cols["episode_index"] is not None else slice(0, table_len))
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
            robot_profile=robot_profile,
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

        shard_summary[ep_idx] = {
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
        shard_cache[ep_idx] = {
            "state": _to_episode_2d_float32(ep_cols.get("observation.state"), analyzed["row_count"]),
            "action": _to_episode_2d_float32(ep_cols.get("action"), analyzed["row_count"]),
            "timestamps": _safe_float_timestamps(ep_cols.get("timestamp"), analyzed["row_count"], fps),
            "frame_indices": _safe_int_indices(ep_cols.get("frame_index"), analyzed["row_count"]),
            "camera_paths": cpaths,
            "camera_segments": ep_cam_segments[ep_idx],
            "camera_meta": cmeta,
            "has_motion": analyzed["has_motion"],
        }
    return shard_summary, shard_cache, shard_path.name


def _fast_cache_arrays(
    ep_cols: dict[str, Any],
    rc: int,
    fps: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int] | np.ndarray]:
    st_raw = ep_cols.get("observation.state")
    st = (
        st_raw
        if (isinstance(st_raw, np.ndarray) and st_raw.ndim == 2 and st_raw.dtype == np.float32 and st_raw.shape[0] == rc)
        else _to_episode_2d_float32(st_raw, rc)
    )
    ac_raw = ep_cols.get("action")
    ac = (
        ac_raw
        if (isinstance(ac_raw, np.ndarray) and ac_raw.ndim == 2 and ac_raw.dtype == np.float32 and ac_raw.shape[0] == rc)
        else _to_episode_2d_float32(ac_raw, rc)
    )
    ts = _safe_float_timestamps(ep_cols.get("timestamp"), rc, fps)
    fi_raw = ep_cols.get("frame_index")
    fi: list[int] | np.ndarray = (
        fi_raw
        if (isinstance(fi_raw, np.ndarray) and fi_raw.ndim == 1 and np.issubdtype(fi_raw.dtype, np.integer) and fi_raw.shape[0] == rc)
        else _safe_int_indices(fi_raw, rc)
    )
    return st, ac, ts, fi


def _populate_parent_shard_cache(
    shard_items: list[tuple[Path, list[int]]],
    *,
    ep_cam_paths: dict[int, dict[str, Path]],
    ep_cam_segments: dict[int, dict[str, dict[str, float | None]]],
    header_cache: dict[Path, dict[str, Any]],
    cameras: list[str],
    fps: float,
) -> dict[int, dict[str, Any]]:
    """Populate zero-copy float32 views in parent RAM concurrently while child workers compute QC summaries."""
    cache_out: dict[int, dict[str, Any]] = {}
    for shard_path, ep_list in shard_items:
        raw_cols, table_len = _load_shard_raw_cols(shard_path)
        slice_map = build_shard_slice_map(raw_cols["episode_index"], ep_list)
        for ep_idx in ep_list:
            idx_sel = slice_map.get(ep_idx, slice(0, 0) if raw_cols["episode_index"] is not None else slice(0, table_len))
            ep_cols = {k: _slice_any(v, idx_sel) for k, v in raw_cols.items() if v is not None}
            first_col = next(iter(ep_cols.values()), ())
            rc = len(first_col)
            st, ac, ts, fi = _fast_cache_arrays(ep_cols, rc, fps)
            cpaths = ep_cam_paths[ep_idx]
            cache_out[ep_idx] = {
                "state": st,
                "action": ac,
                "timestamps": ts,
                "frame_indices": fi,
                "camera_paths": cpaths,
                "camera_segments": ep_cam_segments[ep_idx],
                "camera_meta": {cam: header_cache[cpaths[cam]] for cam in cameras},
                "has_motion": False,
            }
    return cache_out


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
    robot_profile: str = "auto",
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Read each Parquet shard once and run Stage-1 table integrity checks on its episodes."""
    raw_summary: dict[int, dict[str, Any]] = {}
    raw_cache: dict[int, dict[str, Any]] = {}
    scanned_eps = 0

    def _run_shard(item: tuple[Path, list[int]]) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], str]:
        return _scan_single_lerobot_shard(
            item[0],
            item[1],
            metadata,
            ep_cam_paths=ep_cam_paths,
            ep_cam_segments=ep_cam_segments,
            header_cache=header_cache,
            cameras=cameras,
            fps=fps,
            feature_names=feature_names,
            inspect_profile=inspect_profile,
            idle_trim_sensitivity=idle_trim_sensitivity,
            robot_profile=robot_profile,
        )

    shard_items = list(shard_to_eps.items())
    use_multiprocess = total_eps_to_scan >= 1000 and len(shard_items) >= 4 and _PROC_WORKERS >= 2
    if use_multiprocess:
        try:
            tasks_meta = metadata.get("tasks") or {}
            info_meta = metadata.get("info") or {}
            payloads = [
                {
                    "shard_path": str(sp),
                    "ep_list": eps,
                    "mini_meta": {
                        "info": info_meta,
                        "tasks": tasks_meta,
                        "episodes": {eid: metadata["episodes"][eid] for eid in eps},
                    },
                    "ep_cam_names": {eid: {c: ep_cam_paths[eid][c].name for c in cameras} for eid in eps},
                    "missing_cams_by_ep": {
                        eid: [c for c in cameras if header_cache[ep_cam_paths[eid][c]].get("missing")]
                        for eid in eps
                    },
                    "fps": fps,
                    "feature_names": feature_names,
                    "inspect_profile": inspect_profile,
                    "idle_trim_sensitivity": idle_trim_sensitivity,
                    "robot_profile": robot_profile,
                }
                for sp, eps in shard_items
            ]
            futs: list[Any] = []
            proc_pool = _get_shard_proc_pool()
            futs = [proc_pool.submit(_scan_shard_summary_worker, p) for p in payloads]
            # Overlap zero-copy parent RAM array slicing while child processes execute CPU-bound QC rules
            raw_cache = _populate_parent_shard_cache(
                shard_items,
                ep_cam_paths=ep_cam_paths,
                ep_cam_segments=ep_cam_segments,
                header_cache=header_cache,
                cameras=cameras,
                fps=fps,
            )
            for fut in as_completed(futs):
                s_sum, s_motion, s_name = fut.result()
                raw_summary.update(s_sum)
                for eid, hm in s_motion.items():
                    if eid in raw_cache:
                        raw_cache[eid]["has_motion"] = hm
                scanned_eps += len(s_sum)
                progress_cb(scanned_eps, total_eps_to_scan, s_name)
        except Exception:
            for fut in locals().get("futs", ()):
                fut.cancel()
            raw_summary.clear()
            raw_cache.clear()
            scanned_eps = 0
            use_multiprocess = False

    if not use_multiprocess and len(shard_items) <= 32:
        for item in shard_items:
            s_sum, s_cache, s_name = _run_shard(item)
            raw_summary.update(s_sum)
            raw_cache.update(s_cache)
            scanned_eps += len(s_sum)
            progress_cb(scanned_eps, total_eps_to_scan, s_name)
    elif not use_multiprocess:
        with ThreadPoolExecutor(max_workers=_SHARD_WORKERS, thread_name_prefix="robodata-shard") as pool:
            futs = [pool.submit(_run_shard, item) for item in shard_items]
            for fut in as_completed(futs):
                s_sum, s_cache, s_name = fut.result()
                raw_summary.update(s_sum)
                raw_cache.update(s_cache)
                scanned_eps += len(s_sum)
                progress_cb(scanned_eps, total_eps_to_scan, s_name)

    sorted_keys = sorted(raw_summary)
    episodes_summary = {k: raw_summary[k] for k in sorted_keys}
    episodes_cache = {k: raw_cache[k] for k in sorted_keys}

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
    robot_profile: str = "auto",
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
            robot_profile=robot_profile,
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
