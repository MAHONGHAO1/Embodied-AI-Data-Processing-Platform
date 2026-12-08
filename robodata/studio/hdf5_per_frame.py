"""Per-frame HDF5 discovery, lazy image provider, and local Parquet index cache."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Callable
import uuid

import numpy as np
from PIL import Image
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import runtime_home
from .formats_common import (
    _DEFAULT_PER_FRAME_FPS,
    _bytes_to_rgb,
    _get_h5py,
    _is_compressed_image_dataset,
    _natural_sort_key,
    _normalize_per_frame_timestamps,
    _normalize_rgb_frame,
    _rgb_to_jpeg,
)


class PerFrameHdf5FrameProvider:
    """Thread-safe lazy single-frame reader across per-frame HDF5 files (e.g. matching_cable)."""

    def __init__(
        self,
        frame_files: list[Path],
        dataset_path: str,
        *,
        compressed: bool,
        width: int,
        height: int,
    ):
        # Avoid O(E * F * C) Path.resolve() syscalls on Windows; caller supplies absolute paths
        self.frame_files = [p if isinstance(p, Path) else Path(p) for p in frame_files]
        self.dataset_path = dataset_path
        self.compressed = compressed
        self.frame_count = len(self.frame_files)
        self.width = width
        self.height = height
        self.codec = "jpeg" if compressed else "raw_rgb"
        self._lock = threading.Lock()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()

    def _read_raw_frame(self, frame_index: int) -> Any:
        if self.frame_count <= 0:
            raise ValueError(f"相机数据集 {self.dataset_path} 不包含任何图像帧")
        h5py = _get_h5py()
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with h5py.File(self.frame_files[idx], "r") as hf:
            if self.dataset_path not in hf:
                raise ValueError(f"帧文件 {self.frame_files[idx].name} 缺少相机字段 {self.dataset_path}")
            ds = hf[self.dataset_path]
            if ds.ndim == 0:
                return ds[()]
            if ds.ndim >= 1 and ds.shape[0] == 1 and (self.compressed or ds.ndim == 4):
                return ds[0]
            return ds[:]

    def get_rgb(self, frame_index: int) -> np.ndarray:
        item = self._read_raw_frame(frame_index)
        if self.compressed:
            raw = _extract_compressed_bytes(item)
            if raw is None:
                raise ValueError(f"无法解析压缩图像帧 {self.dataset_path}[{frame_index}]")
            return _bytes_to_rgb(raw)
        arr = np.asarray(item)
        if arr.ndim == 4 and arr.shape[0] == 1:
            arr = arr[0]
        return _normalize_rgb_frame(arr)

    def get_jpeg(self, frame_index: int) -> bytes:
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with self._lock:
            cached = self._jpeg_cache.get(idx)
            if cached is not None:
                self._jpeg_cache.move_to_end(idx)
                return cached

        item = self._read_raw_frame(idx)
        if self.compressed:
            raw = _extract_compressed_bytes(item)
            if raw is None:
                raise ValueError(f"无法解析压缩图像帧 {self.dataset_path}[{idx}]")
            if raw[:2] == b"\xff\xd8":
                jpeg_bytes = raw
            else:
                jpeg_bytes = _rgb_to_jpeg(_bytes_to_rgb(raw))
        else:
            arr = np.asarray(item)
            if arr.ndim == 4 and arr.shape[0] == 1:
                arr = arr[0]
            jpeg_bytes = _rgb_to_jpeg(_normalize_rgb_frame(arr))

        with self._lock:
            self._jpeg_cache[idx] = jpeg_bytes
            if len(self._jpeg_cache) > 96:
                self._jpeg_cache.popitem(last=False)
        return jpeg_bytes


def _extract_compressed_bytes(sample: Any) -> bytes | None:
    """Extract raw JPEG/PNG bytes from 0D bytes, 1D uint8 buffer, or length-1 byte array."""
    try:
        if isinstance(sample, (bytes, bytearray, memoryview)):
            raw = bytes(sample)
        elif isinstance(sample, np.bytes_):
            raw = bytes(sample)
        else:
            arr = np.asarray(sample)
            if arr.ndim == 0:
                val = arr.item()
                raw = bytes(val) if isinstance(val, (bytes, bytearray, memoryview)) else arr.tobytes()
            elif arr.dtype.kind in ("S", "V", "O") and arr.size == 1:
                val = arr.reshape(-1)[0]
                raw = bytes(val) if isinstance(val, (bytes, bytearray, memoryview)) else np.asarray(val, dtype=np.uint8).tobytes()
            elif arr.dtype == np.uint8:
                raw = arr.tobytes()
            else:
                return None
        if len(raw) >= 4 and (raw[:2] == b"\xff\xd8" or raw[:4] == b"\x89PNG"):
            return raw
    except Exception:
        return None
    return None


def _classify_single_frame_image_dataset(ds: Any) -> tuple[bool, bool, int, int]:
    """Classify whether an HDF5 dataset inside a single-frame file holds 1 image frame.

    Returns (is_image, compressed, width, height).
    """
    shape = tuple(int(x) for x in ds.shape)
    dt = ds.dtype

    # 1. Compressed JPEG/PNG bytes stored as 0D scalar, 1D uint8 stream, (1,) bytes, or (1, N) uint8
    if dt.kind in ("S", "V", "O") or (dt.kind == "u" and dt.itemsize == 1 and len(shape) in (1, 2)):
        try:
            if len(shape) == 0:
                sample = ds[()]
            elif len(shape) == 1 and dt.kind == "u" and shape[0] >= 16:
                sample = ds[:]
            elif shape[0] == 1:
                sample = ds[0]
            else:
                sample = None
            raw = _extract_compressed_bytes(sample) if sample is not None else None
            if raw is not None:
                w, h = 0, 0
                try:
                    with Image.open(io.BytesIO(raw)) as im:
                        w, h = im.size
                except Exception:
                    pass
                return True, True, w, h
        except Exception:
            pass

    # 2. 4D single-frame array: (1, H, W, C) or (1, C, H, W)
    if len(shape) == 4 and shape[0] == 1 and dt.kind in ("u", "f"):
        if shape[3] in (1, 3, 4) and shape[1] >= 16 and shape[2] >= 16:
            return True, False, shape[2], shape[1]
        if shape[1] in (1, 3, 4) and shape[2] >= 16 and shape[3] >= 16:
            return True, False, shape[3], shape[2]

    # 3. 3D raw frame: (H, W, C) or (C, H, W)
    if len(shape) == 3 and dt.kind in ("u", "f"):
        if shape[2] in (1, 3, 4) and shape[0] >= 16 and shape[1] >= 16:
            return True, False, shape[1], shape[0]
        if shape[0] in (1, 3, 4) and shape[1] >= 16 and shape[2] >= 16:
            return True, False, shape[2], shape[1]

    # 4. 2D grayscale/depth image: (H, W) with H,W >= 16 (exclude obvious float state/action tables)
    if len(shape) == 2 and dt.kind in ("u", "i", "f") and shape[0] >= 16 and shape[1] >= 16:
        name_low = str(getattr(ds, "name", "") or "").lower()
        looks_numeric_series = (
            dt.kind == "f"
            and any(tok in name_low for tok in ("qpos", "qvel", "state", "action", "joint", "eef", "cmd"))
            and not any(tok in name_low for tok in ("depth", "image", "rgb", "cam", "mask"))
        )
        if not looks_numeric_series:
            return True, False, shape[1], shape[0]

    return False, False, 0, 0


_NON_SERIES_2D_TOKENS = ("intrinsic", "extrinsic", "transform", "matrix", "calib", "tactile", "depth", "image", "mask")


def _is_single_frame_hdf5_file(file_path: Path) -> bool:
    """Distinguish a per-frame HDF5 file (1 frame/file) from a full multi-frame episode HDF5."""
    h5py = _get_h5py()
    has_multi_frame = False
    has_single_frame_signal = False

    def visit(name: str, obj: Any) -> None:
        nonlocal has_multi_frame, has_single_frame_signal
        if has_multi_frame or not isinstance(obj, h5py.Dataset):
            return
        shape = tuple(int(x) for x in obj.shape)
        dt = obj.dtype
        name_low = name.lower()

        # Multi-frame 4D image sequence: (T>1, H, W, C) or (T>1, C, H, W)
        if len(shape) == 4 and shape[0] > 1 and dt.kind in ("u", "f"):
            if shape[3] in (1, 3, 4) or shape[1] in (1, 3, 4):
                has_multi_frame = True
                return

        # Multi-frame compressed image sequence: (T>1,) bytes/object or (T>1, N) uint8
        if len(shape) >= 1 and shape[0] > 1:
            if dt.kind in ("S", "V", "O"):
                if _is_compressed_image_dataset(obj):
                    has_multi_frame = True
                    return
            elif len(shape) == 2 and dt.kind == "u" and dt.itemsize == 1:
                if _is_compressed_image_dataset(obj):
                    has_multi_frame = True
                    return

        # Multi-frame 2D numeric time series: (T>=5, D) while ignoring small 2D matrices ((3,3)/(4,4)),
        # calibration/tactile grids, and 2D depth/grayscale images.
        if len(shape) == 2 and shape[0] >= 5 and dt.kind in ("f", "i", "u"):
            is_u_image = shape[0] >= 16 and shape[1] >= 16 and dt.kind == "u" and dt.itemsize in (1, 2)
            is_large_depth = (
                shape[0] >= 64
                and shape[1] >= 64
                and any(tok in name_low for tok in ("depth", "image", "mask", "rgb", "cam"))
            )
            is_non_series = any(tok in name_low for tok in _NON_SERIES_2D_TOKENS)
            is_small_square = shape[0] == shape[1] and shape[0] <= 16
            if not (is_u_image or is_large_depth or is_non_series or is_small_square):
                has_multi_frame = True
                return

        is_img, _, _, _ = _classify_single_frame_image_dataset(obj)
        if is_img:
            has_single_frame_signal = True
            return

        # Single-frame numeric vector: 0D scalar, 1D (D,), or 2D (1, D)
        if dt.kind in ("f", "i", "u"):
            if len(shape) == 0 or len(shape) == 1 or (len(shape) == 2 and shape[0] == 1):
                has_single_frame_signal = True

    try:
        with h5py.File(file_path, "r") as hf:
            hf.visititems(visit)
    except Exception:
        return False
    return (not has_multi_frame) and has_single_frame_signal


def _scan_per_frame_hdf5(sample_file: Path, frame_count: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan datasets inside one representative frame HDF5 file for per-frame episode directories."""
    h5py = _get_h5py()
    numeric: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []

    def visit(name: str, obj: Any) -> None:
        if not isinstance(obj, h5py.Dataset):
            return
        shape = tuple(int(x) for x in obj.shape)
        is_img, compressed, w, h = _classify_single_frame_image_dataset(obj)
        if is_img:
            images.append({
                "key": name,
                "shape": [frame_count, *shape],
                "dtype": "compressed_bytes" if compressed else str(obj.dtype),
                "length": frame_count,
                "compressed": compressed,
                "width": w,
                "height": h,
            })
            return

        if obj.dtype.kind in ("f", "i", "u"):
            if len(shape) == 0:
                dim = 1
            elif len(shape) == 1:
                dim = shape[0]
            elif len(shape) == 2 and shape[0] == 1:
                dim = shape[1]
            else:
                return
            if dim <= 0:
                return
            numeric.append({
                "key": name,
                "shape": [frame_count, dim],
                "dtype": str(obj.dtype),
                "length": frame_count,
                "dim": dim,
            })

    with h5py.File(sample_file, "r") as hf:
        hf.visititems(visit)
    numeric.sort(key=lambda x: x["key"])
    images.sort(key=lambda x: x["key"])
    return numeric, images


def _any_sample_is_single_frame(files: list[Path], max_tries: int = 3) -> bool:
    """Probe up to `max_tries` files so one corrupt 0-byte first frame cannot break layout detection."""
    for fpath in files[:max_tries]:
        try:
            if fpath.stat().st_size == 0:
                continue
        except OSError:
            continue
        if _is_single_frame_hdf5_file(fpath):
            return True
    return False


def _scan_hdf5_files_fast(directory: Path) -> list[Path]:
    """Enumerate direct .hdf5/.h5 files via os.scandir without redundant per-file stat() calls."""
    found: list[Path] = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                name_l = entry.name.lower()
                if not name_l.endswith((".hdf5", ".h5")):
                    continue
                try:
                    if entry.is_file(follow_symlinks=True):
                        found.append(directory / entry.name)
                except OSError:
                    continue
    except OSError:
        return []
    found.sort(key=lambda p: _natural_sort_key(p.name))
    return found


def _discover_per_frame_hdf5_episodes(root: Path) -> tuple[str, list[tuple[str, list[Path]]]] | None:
    """Detect per-frame HDF5 layouts:
      - 'hdf5_per_frame_dir': root/<ep_dir>/<frame>.hdf5 (multiple episodes)
      - 'hdf5_per_frame_single': root/<frame>.hdf5 where each file is 1 frame (single episode guard)
    Returns None if the path is a standard multi-frame HDF5 dataset.
    """
    resolved = Path(root).expanduser().resolve()
    if not resolved.is_dir():
        return None

    direct_files = _scan_hdf5_files_fast(resolved)
    if len(direct_files) >= 2 and _any_sample_is_single_frame(direct_files):
        return "hdf5_per_frame_single", [(resolved.name, direct_files)]

    subdirs: list[Path] = []
    try:
        with os.scandir(resolved) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=True):
                        subdirs.append(resolved / entry.name)
                except OSError:
                    continue
    except OSError:
        return None
    subdirs.sort(key=lambda p: _natural_sort_key(p.name))

    grouped: list[tuple[str, list[Path]]] = []
    for sub in subdirs:
        sub_files = _scan_hdf5_files_fast(sub)
        if sub_files:
            grouped.append((sub.name, sub_files))

    if grouped and _any_sample_is_single_frame(grouped[0][1]):
        # Prefer per-frame episode subdirs even if 1 stray metadata .hdf5 exists at root
        if len(direct_files) <= 1:
            return "hdf5_per_frame_dir", grouped
    return None


def _per_frame_index_fingerprint(
    root: Path,
    episode_groups: list[tuple[str, list[Path]]],
    mapping: dict[str, Any],
) -> str:
    """Compute a fast directory+mapping fingerprint so cached Parquet index auto-invalidates on change."""
    sig_groups = []
    for ep_name, files in episode_groups:
        try:
            dir_mtime = files[0].parent.stat().st_mtime_ns
        except OSError:
            dir_mtime = 0
        try:
            first_mtime = files[0].stat().st_mtime_ns
            last_mtime = files[-1].stat().st_mtime_ns
        except OSError:
            first_mtime, last_mtime = 0, 0
        sig_groups.append([ep_name, len(files), files[0].name, files[-1].name, dir_mtime, first_mtime, last_mtime])
    payload = {
        "v": 3,
        "root": str(Path(root).resolve()),
        "state_key": mapping.get("state_key"),
        "action_key": mapping.get("action_key"),
        "timestamp_key": mapping.get("timestamp_key"),
        "camera_keys": list(mapping.get("camera_keys") or []),
        "fps": float(mapping.get("fps") or _DEFAULT_PER_FRAME_FPS),
        "groups": sig_groups,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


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


def _load_per_frame_hdf5_dataset(
    root: Path,
    layout: str,
    episode_groups: list[tuple[str, list[Path]]],
    mapping: dict[str, Any],
    *,
    max_episodes: int | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Hybrid zero-copy loader for per-frame HDF5 directories with local Parquet numeric cache."""
    h5py = _get_h5py()
    if max_episodes and max_episodes > 0:
        episode_groups = episode_groups[:max_episodes]
    state_key = str(mapping.get("state_key") or "").strip()
    action_key = str(mapping.get("action_key") or state_key).strip()
    camera_keys: list[str] = [str(k) for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    timestamp_key = str(mapping.get("timestamp_key") or "").strip() or None
    fps = float(mapping.get("fps") or _DEFAULT_PER_FRAME_FPS)
    if not state_key:
        raise ValueError("请指定状态字段 (state_key)")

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
    cameras = [cam_key_to_name[k] for k in camera_keys]

    cache_dir = (runtime_home() / "hdf5_index").resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _per_frame_index_fingerprint(root, episode_groups, mapping)
    cache_pq = cache_dir / f"{digest}.parquet"
    cache_meta = cache_dir / f"{digest}.meta.json"

    cache_hit = False
    episodes_loaded: list[dict[str, Any]] = []

    if cache_pq.is_file() and cache_meta.is_file():
        try:
            meta = json.loads(cache_meta.read_text(encoding="utf-8"))
            table = pq.read_table(cache_pq)
            ts_all = table.column("timestamp").to_numpy(zero_copy_only=False).astype(np.float64, copy=False)
            ep_metas = meta.get("episodes") or []
            s_dim_meta = int(meta.get("state_dim") or 0)
            a_dim_meta = int(meta.get("action_dim") or 0)
            state_2d = _arrow_list_col_to_2d(table.column("state"), s_dim_meta)
            action_2d = _arrow_list_col_to_2d(table.column("action"), a_dim_meta)
            state_py = None if state_2d is not None else table.column("state").to_pylist()
            action_py = None if action_2d is not None else table.column("action").to_pylist()

            if len(ep_metas) == len(episode_groups):
                # O(N) offset slicing using recorded per-episode row counts (zero O(E*N) scanning)
                cursor = 0
                total_rows = len(ts_all)
                valid_offsets = all(isinstance(em.get("n_frames"), int) for em in ep_metas)
                if valid_offsets and sum(int(em["n_frames"]) for em in ep_metas) == total_rows:
                    for ep_idx, ((ep_name, frame_files), em) in enumerate(zip(episode_groups, ep_metas)):
                        n_f = int(em["n_frames"])
                        end = cursor + n_f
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
                        providers: dict[str, PerFrameHdf5FrameProvider] = {}
                        for ckey in camera_keys:
                            cname = cam_key_to_name[ckey]
                            cm = cam_meta_ep.get(cname) or {}
                            if not cm.get("missing"):
                                providers[cname] = PerFrameHdf5FrameProvider(
                                    frame_files,
                                    ckey,
                                    compressed=(cm.get("codec") == "jpeg"),
                                    width=int(cm.get("width") or 0),
                                    height=int(cm.get("height") or 0),
                                )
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
                    if len(episodes_loaded) == len(episode_groups):
                        cache_hit = True
        except Exception:
            episodes_loaded = []
            cache_hit = False

    if not cache_hit:
        def _extract_one_episode(args: tuple[int, str, list[Path]]) -> dict[str, Any]:
            ep_idx, ep_name, frame_files = args
            states: list[np.ndarray] = []
            actions: list[np.ndarray] = []
            ts_raw: list[float] = []
            has_ts = bool(timestamp_key)
            cam_meta_ep: dict[str, dict[str, Any]] = {}
            providers: dict[str, PerFrameHdf5FrameProvider] = {}
            task_text = f"episode_{ep_name}"

            for f_i, fpath in enumerate(frame_files):
                try:
                    with h5py.File(fpath, "r") as hf:
                        if state_key not in hf:
                            raise ValueError(f"帧文件 {ep_name}/{fpath.name} 中缺少状态字段 {state_key}")
                        s_vec = np.asarray(hf[state_key][()], dtype=np.float32).reshape(-1)
                        if action_key in hf:
                            a_vec = np.asarray(hf[action_key][()], dtype=np.float32).reshape(-1)
                        else:
                            a_vec = s_vec.copy()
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
                            t_attr = hf.attrs.get("task")
                            if t_attr is not None:
                                task_text = (
                                    t_attr.decode("utf-8", errors="ignore")
                                    if isinstance(t_attr, bytes)
                                    else str(t_attr)
                                ).strip() or task_text
                            for ckey in camera_keys:
                                cname = cam_key_to_name[ckey]
                                if ckey not in hf:
                                    cam_meta_ep[cname] = {
                                        "width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True,
                                    }
                                    continue
                                is_img, compressed, w, h = _classify_single_frame_image_dataset(hf[ckey])
                                if not is_img:
                                    cam_meta_ep[cname] = {
                                        "width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True,
                                    }
                                    continue
                                providers[cname] = PerFrameHdf5FrameProvider(
                                    frame_files,
                                    ckey,
                                    compressed=compressed,
                                    width=w,
                                    height=h,
                                )
                                cam_meta_ep[cname] = {
                                    "width": w,
                                    "height": h,
                                    "fps": fps,
                                    "codec": "jpeg" if compressed else "raw_rgb",
                                    "missing": False,
                                }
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

        work_items = [(idx, ep_name, files) for idx, (ep_name, files) in enumerate(episode_groups)]
        total_work = len(work_items)
        if progress_cb and total_work > 0:
            progress_cb(0, total_work, episode_groups[0][0])
        done_lock = threading.Lock()
        done_count = 0

        def _extract_with_progress(item: tuple[int, str, list[Path]]) -> dict[str, Any]:
            nonlocal done_count
            res = _extract_one_episode(item)
            if progress_cb:
                with done_lock:
                    done_count += 1
                    cur_done = done_count
                progress_cb(cur_done, total_work, item[1])
            return res

        workers = min(8, max(1, os.cpu_count() or 4), len(work_items))
        if workers > 1 and len(work_items) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                episodes_loaded = list(pool.map(_extract_with_progress, work_items))
        else:
            episodes_loaded = [_extract_with_progress(item) for item in work_items]

        # Persist numeric index cache atomically using zero-.tolist() FixedSizeList arrays when dims are uniform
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

            all_ep_arr = np.concatenate(ep_idx_parts) if ep_idx_parts else np.zeros(0, dtype=np.int64)
            all_fr_arr = np.concatenate(fr_idx_parts) if fr_idx_parts else np.zeros(0, dtype=np.int64)
            all_ts_arr = np.concatenate(ts_parts) if ts_parts else np.zeros(0, dtype=np.float64)

            uniform_s = len(s_dims) == 1 and next(iter(s_dims)) > 0
            uniform_a = len(a_dims) == 1 and next(iter(a_dims)) > 0
            def _to_arrow_vec_col(parts: list[np.ndarray], dims: set[int], uniform: bool) -> tuple[int, pa.Array]:
                if uniform:
                    dim = next(iter(dims))
                    cat = np.ascontiguousarray(np.concatenate(parts, axis=0), dtype=np.float32)
                    return dim, pa.FixedSizeListArray.from_arrays(pa.array(cat.reshape(-1), type=pa.float32()), dim)
                return 0, pa.array([r for p in parts for r in p.tolist()], type=pa.list_(pa.float32()))

            s_dim, state_col_pa = _to_arrow_vec_col(state_parts, s_dims, uniform_s)
            a_dim, action_col_pa = _to_arrow_vec_col(action_parts, a_dims, uniform_a)

            tbl = pa.table({
                "episode_index": pa.array(all_ep_arr, type=pa.int64()),
                "frame_index": pa.array(all_fr_arr, type=pa.int64()),
                "timestamp": pa.array(all_ts_arr, type=pa.float64()),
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
        except Exception:
            pass
        finally:
            if tmp_pq is not None and tmp_pq.exists():
                tmp_pq.unlink(missing_ok=True)
            if tmp_meta is not None and tmp_meta.exists():
                tmp_meta.unlink(missing_ok=True)

    state_dim = episodes_loaded[0]["state"].shape[1] if episodes_loaded else 0
    prefix_name = "puppet_joint" if state_key == "puppet/joint_position" else "dim"
    feature_names = [f"{prefix_name}_{i}" for i in range(state_dim)]
    return {
        "format_version": "HDF5 (per-frame)" if layout.startswith("hdf5_per_frame") else "HDF5 (native)",
        "robot": f"HDF5 ({layout})",
        "fps": fps,
        "cameras": cameras,
        "feature_names": feature_names,
        "episodes": episodes_loaded,
        "cache_hit": cache_hit,
    }
