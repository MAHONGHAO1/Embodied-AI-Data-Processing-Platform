"""Per-frame HDF5 parallel extraction and Parquet numeric index cache I/O."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Callable
import uuid

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .formats_common import _normalize_per_frame_timestamps
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


def _build_per_frame_camera_map(camera_keys: list[str]) -> dict[str, str]:
    cam_key_to_name: dict[str, str] = {}
    used_names: set[str] = set()
    for ckey in camera_keys:
        short = re.sub(r"[^a-zA-Z0-9_]+", "_", ckey.split("/")[-1]).strip("_") or "camera"
        cand = f"observation.images.{short}"
        idx = 2
        while cand in used_names:
            cand = f"observation.images.{short}_{idx}"
            idx += 1
        used_names.add(cand)
        cam_key_to_name[ckey] = cand
    return cam_key_to_name


def _arrow_list_col_to_2d(col: pa.ChunkedArray | pa.Array, dim: int) -> np.ndarray | None:
    """Fast zero-Python-loop conversion of FixedSizeList/List<float32> Arrow column into (N, D) float32."""
    try:
        combined = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
        n = len(combined)
        if n == 0:
            return np.zeros((0, dim), dtype=np.float32)
        if pa.types.is_fixed_size_list(combined.type):
            flat = combined.values.to_numpy(zero_copy_only=False).astype(np.float32, copy=False)
            return flat.reshape(n, combined.type.list_size)
        if pa.types.is_list(combined.type) and dim > 0:
            offsets = combined.offsets.to_numpy(zero_copy_only=False)
            if len(offsets) == n + 1 and np.all(np.diff(offsets) == dim):
                flat = combined.values.to_numpy(zero_copy_only=False).astype(np.float32, copy=False)
                return flat[offsets[0] : offsets[-1]].reshape(n, dim)
    except Exception:
        return None
    return None


def _try_load_per_frame_cache(
    cache_pq: Path,
    cache_meta: Path,
    episode_groups: list[tuple[str, list[Path]]],
    camera_keys: list[str],
    cam_key_to_name: dict[str, str],
    provider_cls: Any,
) -> list[dict[str, Any]] | None:
    if not (cache_pq.is_file() and cache_meta.is_file()):
        return None
    try:
        meta = json.loads(cache_meta.read_text(encoding="utf-8"))
        table = pq.read_table(cache_pq)
        ts_all = table.column("timestamp").to_numpy(zero_copy_only=False).astype(np.float64, copy=False)
        ep_metas = meta.get("episodes") or []
        if len(ep_metas) != len(episode_groups):
            return None
        if not all(isinstance(em.get("n_frames"), int) for em in ep_metas):
            return None
        if sum(int(em["n_frames"]) for em in ep_metas) != len(ts_all):
            return None

        state_2d = _arrow_list_col_to_2d(table.column("state"), int(meta.get("state_dim") or 0))
        action_2d = _arrow_list_col_to_2d(table.column("action"), int(meta.get("action_dim") or 0))
        state_py = None if state_2d is not None else table.column("state").to_pylist()
        action_py = None if action_2d is not None else table.column("action").to_pylist()

        episodes_loaded: list[dict[str, Any]] = []
        cursor = 0
        for ep_idx, ((ep_name, frame_files), em) in enumerate(zip(episode_groups, ep_metas)):
            end = cursor + int(em["n_frames"])
            s_slice = (
                np.ascontiguousarray(state_2d[cursor:end])
                if state_2d is not None
                else np.asarray(state_py[cursor:end], dtype=np.float32)
            )
            a_slice = (
                np.ascontiguousarray(action_2d[cursor:end])
                if action_2d is not None
                else np.asarray(action_py[cursor:end], dtype=np.float32)
            )
            t_slice = np.ascontiguousarray(ts_all[cursor:end])
            cursor = end
            cam_meta_ep = em.get("camera_meta") or {}
            providers: dict[str, Any] = {}
            for ckey in camera_keys:
                cname = cam_key_to_name[ckey]
                cm = cam_meta_ep.get(cname) or {}
                if not cm.get("missing"):
                    providers[cname] = provider_cls(
                        frame_files,
                        ckey,
                        compressed=(cm.get("codec") == "jpeg"),
                        width=int(cm.get("width") or 0),
                        height=int(cm.get("height") or 0),
                    )
            if hasattr(provider_cls, "link_siblings"):
                provider_cls.link_siblings(providers.values())
            episodes_loaded.append({
                "episode_index": ep_idx,
                "task": str(em.get("task") or f"episode_{ep_name}"),
                "state": s_slice,
                "action": a_slice,
                "timestamps": t_slice,
                "frame_indices": np.arange(s_slice.shape[0], dtype=np.int64),
                "frame_providers": providers,
                "camera_meta": cam_meta_ep,
            })
        return episodes_loaded if len(episodes_loaded) == len(episode_groups) else None
    except Exception as exc:
        logger.debug("Per-frame HDF5 parquet index cache miss/corrupt fallback: %s", exc)
        return None


def _extract_first_frame_cameras_and_task(
    hf: Any,
    *,
    default_task: str,
    frame_files: list[Path],
    camera_keys: list[str],
    cam_key_to_name: dict[str, str],
    fps: float,
    classify_image_fn: Callable[[Any], tuple[bool, bool, int, int]],
    provider_cls: Any,
) -> tuple[str, dict[str, Any], dict[str, dict[str, Any]]]:
    task_text = default_task
    t_attr = hf.attrs.get("task")
    if t_attr is not None:
        decoded = t_attr.decode("utf-8", errors="ignore") if isinstance(t_attr, bytes) else str(t_attr)
        task_text = decoded.strip() or task_text

    providers: dict[str, Any] = {}
    cam_meta_ep: dict[str, dict[str, Any]] = {}
    for ckey in camera_keys:
        cname = cam_key_to_name[ckey]
        if ckey not in hf:
            cam_meta_ep[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            continue
        is_img, compressed, w, h = classify_image_fn(hf[ckey])
        if not is_img:
            cam_meta_ep[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            continue
        providers[cname] = provider_cls(frame_files, ckey, compressed=compressed, width=w, height=h)
        cam_meta_ep[cname] = {
            "width": w,
            "height": h,
            "fps": fps,
            "codec": "jpeg" if compressed else "raw_rgb",
            "missing": False,
        }
    if hasattr(provider_cls, "link_siblings"):
        provider_cls.link_siblings(providers.values())
    return task_text, providers, cam_meta_ep


def _extract_per_frame_episode(
    ep_idx: int,
    ep_name: str,
    frame_files: list[Path],
    *,
    h5py_mod: Any,
    state_key: str,
    action_key: str,
    timestamp_key: str | None,
    camera_keys: list[str],
    cam_key_to_name: dict[str, str],
    fps: float,
    classify_image_fn: Callable[[Any], tuple[bool, bool, int, int]],
    provider_cls: Any,
) -> dict[str, Any]:
    states: list[np.ndarray] = []
    actions: list[np.ndarray] = []
    ts_raw: list[float] = []
    has_ts = bool(timestamp_key)
    cam_meta_ep: dict[str, dict[str, Any]] = {}
    providers: dict[str, Any] = {}
    task_text = f"episode_{ep_name}"

    for f_i, fpath in enumerate(frame_files):
        try:
            with h5py_mod.File(fpath, "r") as hf:
                if state_key not in hf:
                    raise ValueError(f"帧文件 {ep_name}/{fpath.name} 中缺少状态字段 {state_key}")
                s_vec = np.asarray(hf[state_key][()], dtype=np.float32).reshape(-1)
                a_vec = np.asarray(hf[action_key][()], dtype=np.float32).reshape(-1) if action_key in hf else s_vec.copy()
                if states and s_vec.shape != states[0].shape:
                    raise ValueError(
                        f"帧文件 {ep_name}/{fpath.name} 状态维度 ({s_vec.shape[0]}) 与首帧 ({states[0].shape[0]}) 不一致"
                    )
                states.append(s_vec)
                actions.append(a_vec)

                if has_ts:
                    if timestamp_key in hf:
                        t_val = np.asarray(hf[timestamp_key][()], dtype=np.float64).reshape(-1)
                        ts_raw.append(float(t_val[0]) if t_val.size > 0 else float("nan"))
                    else:
                        has_ts = False

                if f_i == 0:
                    task_text, providers, cam_meta_ep = _extract_first_frame_cameras_and_task(
                        hf,
                        default_task=task_text,
                        frame_files=frame_files,
                        camera_keys=camera_keys,
                        cam_key_to_name=cam_key_to_name,
                        fps=fps,
                        classify_image_fn=classify_image_fn,
                        provider_cls=provider_cls,
                    )
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"无法读取逐帧 HDF5 文件 {ep_name}/{fpath.name}：{exc}") from exc

    state_mat = np.stack(states, axis=0) if states else np.zeros((0, 0), dtype=np.float32)
    action_mat = np.stack(actions, axis=0) if actions else np.zeros((0, 0), dtype=np.float32)
    n_frames = min(state_mat.shape[0], action_mat.shape[0])
    state_mat = state_mat[:n_frames]
    action_mat = action_mat[:n_frames]
    ts_arr = (
        _normalize_per_frame_timestamps(ts_raw[:n_frames], fps)
        if (has_ts and len(ts_raw) >= n_frames)
        else np.arange(n_frames, dtype=np.float64) / max(fps, 1.0)
    )
    return {
        "episode_index": ep_idx,
        "task": task_text,
        "state": state_mat,
        "action": action_mat,
        "timestamps": ts_arr,
        "frame_indices": np.arange(n_frames, dtype=np.int64),
        "frame_providers": providers,
        "camera_meta": cam_meta_ep,
    }


def _run_per_frame_extraction(
    episode_groups: list[tuple[str, list[Path]]],
    extract_one: Callable[[tuple[int, str, list[Path]]], dict[str, Any]],
    progress_cb: Callable[[int, int, str], None] | None,
) -> list[dict[str, Any]]:
    work_items = [(idx, ep_name, files) for idx, (ep_name, files) in enumerate(episode_groups)]
    total_work = len(work_items)
    if progress_cb and total_work > 0:
        progress_cb(0, total_work, episode_groups[0][0])
    done_lock = threading.Lock()
    done_count = 0

    def _extract_with_progress(item: tuple[int, str, list[Path]]) -> dict[str, Any]:
        nonlocal done_count
        res = extract_one(item)
        if progress_cb:
            with done_lock:
                done_count += 1
                cur_done = done_count
            progress_cb(cur_done, total_work, item[1])
        return res

    workers = min(8, max(1, os.cpu_count() or 4), len(work_items))
    if workers > 1 and len(work_items) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_extract_with_progress, work_items))
    return [_extract_with_progress(item) for item in work_items]


def _to_arrow_vec_col(parts: list[np.ndarray], dims: set[int]) -> tuple[int, pa.Array]:
    if len(dims) == 1 and next(iter(dims)) > 0:
        dim = next(iter(dims))
        cat = np.ascontiguousarray(np.concatenate(parts, axis=0), dtype=np.float32)
        return dim, pa.FixedSizeListArray.from_arrays(pa.array(cat.reshape(-1), type=pa.float32()), dim)
    return 0, pa.array([r for p in parts for r in p.tolist()], type=pa.list_(pa.float32()))


def _persist_per_frame_cache(
    cache_dir: Path,
    digest: str,
    cache_pq: Path,
    cache_meta: Path,
    episodes_loaded: list[dict[str, Any]],
) -> None:
    tmp_pq: Path | None = None
    tmp_meta: Path | None = None
    try:
        meta_eps: list[dict[str, Any]] = []
        ep_idx_parts: list[np.ndarray] = []
        fr_idx_parts: list[np.ndarray] = []
        ts_parts: list[np.ndarray] = []
        state_parts: list[np.ndarray] = []
        action_parts: list[np.ndarray] = []
        s_dims: set[int] = set()
        a_dims: set[int] = set()

        for ep in episodes_loaded:
            n_f = int(ep["state"].shape[0])
            ep_idx_parts.append(np.full(n_f, int(ep["episode_index"]), dtype=np.int64))
            fr_idx_parts.append(np.arange(n_f, dtype=np.int64))
            ts_parts.append(np.asarray(ep["timestamps"], dtype=np.float64))
            state_parts.append(np.asarray(ep["state"], dtype=np.float32))
            action_parts.append(np.asarray(ep["action"], dtype=np.float32))
            if ep["state"].ndim == 2:
                s_dims.add(int(ep["state"].shape[1]))
            if ep["action"].ndim == 2:
                a_dims.add(int(ep["action"].shape[1]))
            meta_eps.append({"task": ep["task"], "n_frames": n_f, "camera_meta": ep["camera_meta"]})

        s_dim, state_col_pa = _to_arrow_vec_col(state_parts, s_dims)
        a_dim, action_col_pa = _to_arrow_vec_col(action_parts, a_dims)
        tbl = pa.table({
            "episode_index": pa.array(np.concatenate(ep_idx_parts) if ep_idx_parts else np.zeros(0, dtype=np.int64), type=pa.int64()),
            "frame_index": pa.array(np.concatenate(fr_idx_parts) if fr_idx_parts else np.zeros(0, dtype=np.int64), type=pa.int64()),
            "timestamp": pa.array(np.concatenate(ts_parts) if ts_parts else np.zeros(0, dtype=np.float64), type=pa.float64()),
            "state": state_col_pa,
            "action": action_col_pa,
        })
        tag = uuid.uuid4().hex[:8]
        tmp_pq = cache_dir / f"{digest}.{tag}.parquet.tmp"
        tmp_meta = cache_dir / f"{digest}.{tag}.meta.tmp"
        pq.write_table(tbl, tmp_pq)
        tmp_meta.write_text(
            json.dumps({"state_dim": s_dim, "action_dim": a_dim, "episodes": meta_eps}, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_pq.replace(cache_pq)
        tmp_meta.replace(cache_meta)
    except Exception as cache_exc:
        logger.warning("Failed to persist per-frame HDF5 parquet index cache: %s", cache_exc)
    finally:
        if tmp_pq is not None and tmp_pq.exists():
            tmp_pq.unlink(missing_ok=True)
        if tmp_meta is not None and tmp_meta.exists():
            tmp_meta.unlink(missing_ok=True)
