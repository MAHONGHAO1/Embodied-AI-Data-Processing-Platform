"""Zero-heavy-import Parquet shard summary worker for fast multi-core Stage-1 dataset scanning.

Avoids importing pandas, PyAV (FFmpeg DLLs), Pillow, or FastAPI in spawned child processes so
multi-thousand-episode datasets open in < 3 seconds even under Windows `spawn`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .metrics import analyze_episode_table, compute_quality_score

STAGE1_PARQUET_COLS = (
    "episode_index",
    "frame_index",
    "timestamp",
    "observation.state",
    "action",
)


def arrow_vector_column_to_2d_fast(col: pa.ChunkedArray) -> np.ndarray | list[Any]:
    """Convert fixed-size or uniform list Arrow columns into a zero-copy 2D float32 NumPy view."""
    combined = col.combine_chunks()
    if len(combined) == 0:
        return np.empty((0, 0), dtype=np.float32)
    t = combined.type
    if pa.types.is_fixed_size_list(t) and combined.null_count == 0:
        val_buf = (
            combined.values.slice(combined.offset * t.list_size, len(combined) * t.list_size)
            if combined.offset > 0
            else combined.values
        )
        flat = val_buf.to_numpy(zero_copy_only=False)
        if flat.dtype != object:
            return np.asarray(flat, dtype=np.float32).reshape(len(combined), t.list_size)
    if (pa.types.is_list(t) or pa.types.is_large_list(t)) and combined.null_count == 0:
        offsets = combined.offsets.to_numpy(zero_copy_only=False)
        lengths = offsets[1:] - offsets[:-1]
        if len(lengths) > 0 and int(lengths.min()) == int(lengths.max()) and int(lengths[0]) > 0:
            dim = int(lengths[0])
            flat = combined.values[int(offsets[0]) : int(offsets[-1])].to_numpy(zero_copy_only=False)
            if flat.dtype != object and len(flat) == len(combined) * dim:
                return np.asarray(flat, dtype=np.float32).reshape(len(combined), dim)
    return combined.to_pylist()


def build_shard_slice_map_fast(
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
    change_pts = np.flatnonzero(ep_col_int[1:] != ep_col_int[:-1]) + 1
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


def load_shard_raw_cols(shard_path: Path) -> tuple[dict[str, Any], int]:
    pf = pq.ParquetFile(shard_path)
    schema_names = set(pf.schema_arrow.names)
    wanted = [col for col in STAGE1_PARQUET_COLS if col in schema_names]
    table = pf.read(columns=wanted) if wanted else pf.read()
    col_names = set(table.column_names)
    raw_cols = {
        "episode_index": table.column("episode_index").to_numpy(zero_copy_only=False) if "episode_index" in col_names else None,
        "frame_index": table.column("frame_index").to_numpy(zero_copy_only=False) if "frame_index" in col_names else None,
        "timestamp": table.column("timestamp").to_numpy(zero_copy_only=False) if "timestamp" in col_names else None,
        "observation.state": arrow_vector_column_to_2d_fast(table.column("observation.state")) if "observation.state" in col_names else None,
        "action": arrow_vector_column_to_2d_fast(table.column("action")) if "action" in col_names else None,
    }
    return raw_cols, len(table)


def _lookup_task_idx(mini_meta: dict[str, Any], raw_idx: Any) -> str | None:
    if isinstance(raw_idx, bool) or raw_idx is None:
        return None
    try:
        as_float = float(raw_idx)
        if not np.isfinite(as_float) or int(as_float) != as_float:
            return None
        t_obj = (mini_meta.get("tasks") or {}).get(int(as_float))
        if isinstance(t_obj, dict) and t_obj.get("task"):
            return str(t_obj["task"])
    except (TypeError, ValueError):
        return None
    return None


def _extract_task_fast(mini_meta: dict[str, Any], ep_entry: dict[str, Any]) -> str:
    tasks_raw = ep_entry.get("tasks")
    if isinstance(tasks_raw, str) and tasks_raw.strip():
        return tasks_raw.strip()
    if isinstance(tasks_raw, (list, tuple, np.ndarray)) and len(tasks_raw) > 0:
        first = tasks_raw[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
        resolved = _lookup_task_idx(mini_meta, first)
        if resolved:
            return resolved
    if isinstance(ep_entry.get("task"), str) and ep_entry["task"].strip():
        return ep_entry["task"].strip()
    resolved_idx = _lookup_task_idx(mini_meta, ep_entry.get("task_index"))
    if resolved_idx:
        return resolved_idx
    return "Robot Demonstration"


def scan_shard_summary_worker(payload: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], dict[int, bool], str]:
    """Top-level picklable worker returning ONLY lightweight JSON-like summaries (zero NumPy arrays over IPC)."""
    shard_path = Path(payload["shard_path"])
    ep_list: list[int] = payload["ep_list"]
    mini_meta: dict[str, Any] = payload["mini_meta"]
    ep_cam_names: dict[int, dict[str, str]] = payload["ep_cam_names"]
    missing_cams_by_ep: dict[int, list[str]] = payload["missing_cams_by_ep"]
    fps: float = payload["fps"]
    feature_names: list[str] = payload["feature_names"]
    inspect_profile: str = payload["inspect_profile"]
    idle_trim_sensitivity: str = payload["idle_trim_sensitivity"]
    robot_profile: str = payload["robot_profile"]

    raw_cols, table_len = load_shard_raw_cols(shard_path)
    slice_map = build_shard_slice_map_fast(raw_cols["episode_index"], ep_list)
    shard_summary: dict[int, dict[str, Any]] = {}
    shard_motion: dict[int, bool] = {}

    for ep_idx in ep_list:
        sel = slice_map.get(ep_idx, slice(0, 0) if raw_cols["episode_index"] is not None else slice(0, table_len))
        ep_cols = {
            k: (v[sel] if (isinstance(v, np.ndarray) or isinstance(sel, slice)) else [v[int(i)] for i in sel])
            for k, v in raw_cols.items()
            if v is not None
        }
        ep_meta_entry = mini_meta["episodes"][ep_idx]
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
        for cam in missing_cams_by_ep.get(ep_idx) or ():
            miss_name = ep_cam_names[ep_idx][cam]
            analyzed["issues"].append({
                "rule": "video_decode",
                "label": "视频完整解码",
                "severity": "error",
                "message": f"相机 {cam} 视频文件缺失：{miss_name}",
                "frame_index": 0,
                "timestamp": 0.0,
                "evidence": {"camera": cam, "missing": miss_name},
            })
            analyzed["score"], analyzed["grade"] = compute_quality_score(analyzed["issues"], analyzed["metrics"])

        shard_summary[ep_idx] = {
            "episode_index": ep_idx,
            "task": _extract_task_fast(mini_meta, ep_meta_entry),
            "row_count": analyzed["row_count"],
            "duration_s": analyzed["duration_s"],
            "score": analyzed["score"],
            "grade": analyzed["grade"],
            "issues": analyzed["issues"],
            "metrics": analyzed["metrics"],
            "deep_scanned": False,
        }
        shard_motion[ep_idx] = bool(analyzed["has_motion"])
    return shard_summary, shard_motion, shard_path.name
