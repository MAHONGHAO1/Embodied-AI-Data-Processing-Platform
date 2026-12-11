"""Pure-Python read-only RLDS (Open X-Embodiment TFRecord) sniffer, lazy frame provider, and loader.

Zero TensorFlow / protobuf package dependency required: parses TFRecord framing and
`tensorflow.core.example.Example` wire format directly in pure Python + NumPy.
Supports both episode-level OXE/TFDS records (`steps/observation/...`, `steps/action`)
and flat step-stream TFRecords delimited by `is_first` / `is_last` / `episode_index`.
"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing as mp
from pathlib import Path
import re
import threading
from typing import Any, Callable

import numpy as np

from .export_parallel import select_ingest_process_workers
from .formats_common import (
    _bytes_to_rgb,
    _natural_sort_key,
    _normalize_per_frame_timestamps,
    _rgb_to_jpeg,
)
from .rlds_wire import (
    _decode_signed_varint64,
    _parse_feature_value,
    _read_varint,
    _skip_wire,
    iter_tfrecord_examples,
    parse_tf_example,
)

_TFRECORD_NAME_RE = re.compile(r"\.tfrecord(?:-\d+-of-\d+)?(?:\.gz)?$", re.IGNORECASE)


def is_tfrecord_filename(name: str) -> bool:
    return bool(_TFRECORD_NAME_RE.search(name))


def discover_rlds_files(root: Path) -> tuple[list[Path], Path]:
    """Return sorted TFRecord shard files and the dataset metadata directory."""
    resolved = Path(root).expanduser().resolve()
    if resolved.is_file():
        if is_tfrecord_filename(resolved.name):
            return [resolved], resolved.parent
        raise ValueError(f"不是有效的 RLDS TFRecord 文件：{resolved.name}")

    direct = [p for p in resolved.iterdir() if p.is_file() and is_tfrecord_filename(p.name)]
    if direct:
        return sorted(direct, key=lambda p: _natural_sort_key(p.name)), resolved

    # TFDS versioned subdirectory layout: <dataset_name>/<version>/*.tfrecord*
    subdirs = sorted(
        [d for d in resolved.iterdir() if d.is_dir() and not d.name.startswith(".")],
        key=lambda d: _natural_sort_key(d.name),
    )
    for sub in reversed(subdirs):
        nested = [p for p in sub.iterdir() if p.is_file() and is_tfrecord_filename(p.name)]
        if nested:
            return sorted(nested, key=lambda p: _natural_sort_key(p.name)), sub

    raise ValueError(f"目录 {resolved.name} 中未找到 RLDS .tfrecord 分片文件")


# Re-exported wire helpers for backward compatibility
_RLDS_WIRE_EXPORTS = (
    _read_varint,
    _decode_signed_varint64,
    _parse_feature_value,
    _skip_wire,
    parse_tf_example,
    iter_tfrecord_examples,
)


class RldsFrameProvider:
    """Lazy single-frame image provider backed by TFRecord byte-slice pointers or compressed JPEG/PNG bytes."""

    def __init__(self, frames: list[bytes | tuple[Path, int, int]], *, width: int = 0, height: int = 0):
        self._frames = frames
        self.frame_count = len(frames)
        self.width = width
        self.height = height
        self.codec = "jpeg"
        self._lock = threading.Lock()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()

    def _read_raw_bytes(self, idx: int) -> bytes:
        item = self._frames[idx]
        if isinstance(item, (bytes, bytearray)):
            return bytes(item)
        fpath, offset, length = item
        with open(fpath, "rb") as fh:
            fh.seek(offset)
            return fh.read(length)

    def get_rgb(self, frame_index: int) -> np.ndarray:
        if self.frame_count <= 0:
            raise ValueError("RLDS 图像流为空")
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        return _bytes_to_rgb(self._read_raw_bytes(idx))

    def get_jpeg(self, frame_index: int) -> bytes:
        if self.frame_count <= 0:
            raise ValueError("RLDS 图像流为空")
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with self._lock:
            hit = self._jpeg_cache.get(idx)
            if hit is not None:
                self._jpeg_cache.move_to_end(idx)
                return hit
        raw = self._read_raw_bytes(idx)
        jpg = raw if raw[:2] == b"\xff\xd8" else _rgb_to_jpeg(_bytes_to_rgb(raw))
        with self._lock:
            self._jpeg_cache[idx] = jpg
            while len(self._jpeg_cache) > 48:
                self._jpeg_cache.popitem(last=False)
        return jpg


def _peek_is_image_item(item: bytes | tuple[Path, int, int]) -> bool:
    if isinstance(item, tuple):
        return True
    return len(item) >= 4 and (item[:2] == b"\xff\xd8" or item[:4] == b"\x89PNG")


def _infer_episode_step_count(feat_map: dict[str, tuple[str, Any]]) -> int:
    """Infer step count T for an episode-level RLDS Example."""
    for marker in ("steps/is_first", "steps/is_last", "steps/is_terminal", "steps/discount", "steps/reward"):
        if marker in feat_map and len(feat_map[marker][1]) >= 1:
            return len(feat_map[marker][1])
    for _k, (kind, vals) in feat_map.items():
        if kind == "bytes" and vals and _peek_is_image_item(vals[0]):
            return len(vals)
    return 1


def _extract_language_task(feat_map: dict[str, tuple[str, Any]], fallback: str) -> str:
    for k, (kind, vals) in feat_map.items():
        low = k.lower()
        if kind == "bytes" and vals and any(tok in low for tok in ("instruction", "language", "task")):
            first = vals[0]
            if isinstance(first, (bytes, bytearray)) and not _peek_is_image_item(first):
                txt = bytes(first).decode("utf-8", errors="ignore").strip()
                if txt:
                    return txt
    return fallback


def _read_tfds_fps_hint(meta_dir: Path) -> float:
    for fname in ("dataset_info.json", "features.json"):
        p = meta_dir / fname
        if p.is_file():
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"(\d+(?:\.\d+)?)\s*hz", txt, re.IGNORECASE)
                if m:
                    val = float(m.group(1))
                    if 1.0 <= val <= 120.0:
                        return val
            except OSError:
                pass
    return 10.0


def probe_rlds(root: Path) -> dict[str, Any]:
    """Inspect first RLDS TFRecord in milliseconds to classify state, action, and image streams."""
    shards, meta_dir = discover_rlds_files(root)
    sample_records = list(iter_tfrecord_examples(shards[0], max_records=6))
    if not sample_records:
        raise ValueError(f"RLDS 文件 {shards[0].name} 中不包含任何有效 Example 记录")

    first = sample_records[0]
    step_t = _infer_episode_step_count(first)
    is_episode_level = any(k.startswith("steps/") for k in first) or step_t > 1

    numeric: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    t_ref = step_t if is_episode_level else len(sample_records)

    for key in sorted(first.keys()):
        kind, vals = first[key]
        low = key.lower()
        if any(low.endswith(suf) for suf in ("/is_first", "/is_last", "/is_terminal", "/discount", "/reward", "is_first", "is_last", "is_terminal")):
            continue
        if kind == "bytes" and vals and _peek_is_image_item(vals[0]):
            img_len = len(vals) if is_episode_level else t_ref
            images.append({
                "key": key,
                "shape": [img_len],
                "length": img_len,
                "dtype": "jpeg/png",
                "compressed": True,
            })
        elif kind in ("float", "int64") and len(vals) > 0:
            total_n = int(len(vals))
            if is_episode_level:
                if step_t > 0 and total_n % step_t == 0:
                    dim = total_n // step_t
                    numeric.append({"key": key, "shape": [step_t, dim], "length": step_t, "dim": dim, "dtype": kind})
            else:
                numeric.append({"key": key, "shape": [t_ref, total_n], "length": t_ref, "dim": total_n, "dtype": kind})

    state_key: str | None = None
    action_key: str | None = None
    ts_key: str | None = None
    for item in numeric:
        low = item["key"].lower()
        if ts_key is None and "timestamp" in low and item["shape"][-1] == 1:
            ts_key = item["key"]
            continue
        if action_key is None and ("steps/action" in low or low == "action" or low.endswith("/action")):
            action_key = item["key"]
        elif state_key is None and any(tok in low for tok in ("state", "proprio", "joint", "qpos", "eef", "pose")):
            state_key = item["key"]

    confident = bool(state_key and action_key and state_key != action_key)
    if state_key is None and numeric:
        state_key = numeric[0]["key"]
    if action_key is None and numeric:
        action_key = next((n["key"] for n in numeric if n["key"] != state_key), numeric[0]["key"])

    cam_keys = [
        im["key"] for im in images
        if not any(tok in im["key"].lower() for tok in ("depth", "mask", "seg"))
    ] or [im["key"] for im in images]
    est_fps = _read_tfds_fps_hint(meta_dir)

    return {
        "format_kind": "rlds",
        "layout": "rlds_episode_tfrecord" if is_episode_level else "rlds_step_tfrecord",
        "preset": "oxe_rlds" if confident else "custom_rlds",
        "episode_count": len(shards),
        "confident": confident,
        "numeric_candidates": numeric,
        "image_candidates": images,
        "suggested_mapping": {
            "state_key": state_key,
            "action_key": action_key,
            "camera_keys": cam_keys,
            "timestamp_key": ts_key,
            "fps": est_fps,
        },
    }


def _cam_name_from_rlds_key(key: str) -> str:
    cleaned = re.sub(r"^steps/(?:observation/)?", "", key).strip("/").replace("/", "_")
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", cleaned).strip("_") or "image"
    return f"observation.images.{cleaned}"


def _build_rlds_camera_map(cam_keys: list[str]) -> dict[str, str]:
    cam_map: dict[str, str] = {}
    used_cams: set[str] = set()
    for k in cam_keys:
        base = _cam_name_from_rlds_key(k)
        cand, idx = base, 2
        while cand in used_cams:
            cand = f"{base}_{idx}"
            idx += 1
        used_cams.add(cand)
        cam_map[k] = cand
    return cam_map


def _extract_rlds_episode_record(
    feat: dict[str, tuple[str, Any]],
    *,
    state_key: str,
    action_key: str,
    ts_key: str | None,
    cam_keys: list[str],
    fallback_task: str,
) -> tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]] | None:
    if state_key not in feat:
        return None
    s_flat = np.asarray(feat[state_key][1], dtype=np.float32)
    t_len = _infer_episode_step_count(feat)
    if s_flat.size == 0 or t_len <= 0:
        return None
    s_dim = max(1, s_flat.size // t_len)
    t_eff = s_flat.size // s_dim
    s_mat = s_flat[: t_eff * s_dim].reshape(t_eff, s_dim)
    if action_key in feat and len(feat[action_key][1]) >= t_eff:
        a_flat = np.asarray(feat[action_key][1], dtype=np.float32)
        a_dim = max(1, a_flat.size // t_eff)
        a_mat = a_flat[: t_eff * a_dim].reshape(t_eff, a_dim)
    else:
        a_mat = s_mat.copy()
    ts_np = (
        np.asarray(feat[ts_key][1][:t_eff], dtype=np.float64)
        if (ts_key and ts_key in feat and len(feat[ts_key][1]) >= t_eff)
        else None
    )
    c_lists = {ck: list(feat[ck][1]) if ck in feat else [] for ck in cam_keys}
    return _extract_language_task(feat, fallback_task), s_mat, a_mat, ts_np, c_lists


def _rlds_shard_worker(
    args: tuple[int, str, str, str, str, list[str], str | None],
) -> tuple[int, list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]], bool]:
    """Top-level spawn-safe worker parsing episode-level TFRecords in a single RLDS shard."""
    shard_idx, shard_str, fallback_task, state_key, action_key, cam_keys, ts_key = args
    episodes: list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]] = []
    for feat in iter_tfrecord_examples(Path(shard_str)):
        if any(k.startswith("steps/") for k in feat) or _infer_episode_step_count(feat) > 1:
            ep = _extract_rlds_episode_record(
                feat, state_key=state_key, action_key=action_key, ts_key=ts_key,
                cam_keys=cam_keys, fallback_task=fallback_task,
            )
            if ep is not None:
                episodes.append(ep)
        elif state_key in feat:
            return shard_idx, [], True
    return shard_idx, episodes, False


def _collect_rlds_raw_episodes_parallel(
    shards: list[Path],
    meta_dir: Path,
    *,
    state_key: str,
    action_key: str,
    cam_keys: list[str],
    ts_key: str | None,
    max_episodes: int | None,
    progress_cb: Callable[[int, int, str], None] | None,
) -> list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]] | None:
    """Parse episode-level RLDS TFRecord shards in parallel across processes when size-gated."""
    if max_episodes and max_episodes < len(shards):
        return None
    mp_workers = select_ingest_process_workers(shards)
    if mp_workers <= 1:
        return None
    tasks = [
        (idx, str(shard), meta_dir.name, state_key, action_key, cam_keys, ts_key)
        for idx, shard in enumerate(shards)
    ]
    ordered: list[list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]] | None] = [
        None
    ] * len(shards)
    done = 0
    try:
        with ProcessPoolExecutor(max_workers=mp_workers, mp_context=mp.get_context("spawn")) as pool:
            futs = {pool.submit(_rlds_shard_worker, t): t[0] for t in tasks}
            for fut in as_completed(futs):
                s_idx, s_eps, saw_step_stream = fut.result()
                if saw_step_stream:
                    return None
                ordered[s_idx] = s_eps
                done += 1
                if progress_cb is not None:
                    progress_cb(done, len(shards), shards[s_idx].name)
    except Exception:
        return None
    merged = [ep for part in ordered if part for ep in part]
    return merged[:max_episodes] if max_episodes else merged


def _collect_rlds_raw_episodes(
    shards: list[Path],
    meta_dir: Path,
    *,
    state_key: str,
    action_key: str,
    cam_keys: list[str],
    ts_key: str | None,
    max_episodes: int | None,
    progress_cb: Callable[[int, int, str], None] | None,
) -> list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]]:
    par = _collect_rlds_raw_episodes_parallel(
        shards, meta_dir, state_key=state_key, action_key=action_key, cam_keys=cam_keys,
        ts_key=ts_key, max_episodes=max_episodes, progress_cb=progress_cb,
    )
    if par is not None:
        return par
    raw_episodes: list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]] = []
    step_s: list[np.ndarray] = []
    step_a: list[np.ndarray] = []
    step_ts: list[float] = []
    step_cams: dict[str, list[Any]] = {k: [] for k in cam_keys}
    step_task = meta_dir.name

    def _flush() -> None:
        nonlocal step_s, step_a, step_ts, step_cams, step_task
        if not step_s:
            return
        s_mat = np.vstack(step_s).astype(np.float32)
        a_mat = np.vstack(step_a).astype(np.float32) if step_a else s_mat.copy()
        ts_np = np.asarray(step_ts, dtype=np.float64) if len(step_ts) == len(step_s) else None
        raw_episodes.append((step_task, s_mat, a_mat, ts_np, step_cams))
        step_s, step_a, step_ts, step_cams, step_task = [], [], [], {k: [] for k in cam_keys}, meta_dir.name

    for shard_idx, shard in enumerate(shards, start=1):
        if progress_cb is not None:
            progress_cb(shard_idx, len(shards), shard.name)
        for feat in iter_tfrecord_examples(shard):
            if max_episodes and len(raw_episodes) >= max_episodes:
                break
            if any(k.startswith("steps/") for k in feat) or _infer_episode_step_count(feat) > 1:
                ep = _extract_rlds_episode_record(
                    feat, state_key=state_key, action_key=action_key, ts_key=ts_key,
                    cam_keys=cam_keys, fallback_task=meta_dir.name,
                )
                if ep is not None:
                    raw_episodes.append(ep)
                continue
            if state_key not in feat:
                continue
            if "is_first" in feat and len(feat["is_first"][1]) and bool(feat["is_first"][1][0]) and step_s:
                _flush()
                if max_episodes and len(raw_episodes) >= max_episodes:
                    break
            step_task = _extract_language_task(feat, step_task)
            s_vec = np.asarray(feat[state_key][1], dtype=np.float32).reshape(1, -1)
            a_vec = (
                np.asarray(feat[action_key][1], dtype=np.float32).reshape(1, -1)
                if action_key in feat and len(feat[action_key][1]) > 0
                else s_vec.copy()
            )
            step_s.append(s_vec)
            step_a.append(a_vec)
            if ts_key and ts_key in feat and len(feat[ts_key][1]) > 0:
                step_ts.append(float(feat[ts_key][1][0]))
            for ck in cam_keys:
                if ck in feat and feat[ck][1]:
                    step_cams[ck].append(feat[ck][1][0])
            if any(k in feat and len(feat[k][1]) and bool(feat[k][1][0]) for k in ("is_last", "is_terminal")):
                _flush()
        if max_episodes and len(raw_episodes) >= max_episodes:
            break
    _flush()
    return raw_episodes[:max_episodes] if max_episodes else raw_episodes


def _build_rlds_episode_entry(
    ep_idx: int,
    raw_ep: tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]],
    *,
    cam_keys: list[str],
    cam_map: dict[str, str],
    cam_wh_cache: dict[str, tuple[int, int]],
    fps: float,
) -> dict[str, Any]:
    task_txt, s_mat, a_mat, ts_np, c_lists = raw_ep
    n_frames = int(s_mat.shape[0])
    ts_arr = (
        _normalize_per_frame_timestamps(ts_np, fps)
        if ts_np is not None and len(ts_np) == n_frames
        else np.arange(n_frames, dtype=np.float64) / max(fps, 1.0)
    )
    providers: dict[str, RldsFrameProvider] = {}
    cam_meta: dict[str, dict[str, Any]] = {}
    for ck in cam_keys:
        cname = cam_map[ck]
        flist = c_lists.get(ck) or []
        if not flist:
            cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            continue
        prov = RldsFrameProvider(flist)
        if ck not in cam_wh_cache:
            try:
                rgb0 = prov.get_rgb(0)
                cam_wh_cache[ck] = (int(rgb0.shape[1]), int(rgb0.shape[0]))
            except Exception:
                cam_wh_cache[ck] = (0, 0)
        w, h = cam_wh_cache[ck]
        prov.width, prov.height = w, h
        providers[cname] = prov
        cam_meta[cname] = {"width": w, "height": h, "fps": fps, "codec": "jpeg", "missing": False}
    return {
        "episode_index": ep_idx,
        "task": task_txt,
        "state": s_mat,
        "action": a_mat,
        "timestamps": ts_arr,
        "frame_indices": np.arange(n_frames, dtype=np.int64),
        "frame_providers": providers,
        "camera_meta": cam_meta,
    }


def load_rlds_dataset(
    root: Path,
    mapping: dict[str, Any],
    *,
    max_episodes: int | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Load RLDS (OXE TFRecord) episodes strictly read-only with lazy image frame providers."""
    shards, meta_dir = discover_rlds_files(root)
    state_key = str(mapping.get("state_key") or "").strip()
    action_key = str(mapping.get("action_key") or state_key).strip()
    cam_keys = [str(k).strip() for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    ts_key = str(mapping.get("timestamp_key") or "").strip() or None
    fps = float(mapping.get("fps") or _read_tfds_fps_hint(meta_dir) or 10.0)
    if not state_key:
        raise ValueError("RLDS 字段映射必须指定关节状态字段 (state_key)")

    cam_map = _build_rlds_camera_map(cam_keys)
    raw_episodes = _collect_rlds_raw_episodes(
        shards, meta_dir, state_key=state_key, action_key=action_key, cam_keys=cam_keys,
        ts_key=ts_key, max_episodes=max_episodes, progress_cb=progress_cb,
    )
    if not raw_episodes:
        raise ValueError(f"未能从 RLDS 数据集 {Path(root).name} 解析出有效轨迹（请检查 state_key={state_key}）")

    cam_wh_cache: dict[str, tuple[int, int]] = {}
    episodes_loaded = [
        _build_rlds_episode_entry(
            ep_idx, raw_ep, cam_keys=cam_keys, cam_map=cam_map, cam_wh_cache=cam_wh_cache, fps=fps,
        )
        for ep_idx, raw_ep in enumerate(raw_episodes)
    ]
    s_dim = int(episodes_loaded[0]["state"].shape[1])
    return {
        "format_version": "RLDS (OXE TFRecord)",
        "robot": f"RLDS ({meta_dir.name})",
        "fps": round(max(1.0, min(120.0, fps)), 2),
        "cameras": [cam_map[k] for k in cam_keys],
        "feature_names": [f"state_{i}" for i in range(s_dim)],
        "episodes": episodes_loaded,
    }
