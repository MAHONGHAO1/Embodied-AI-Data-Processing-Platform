"""Per-frame HDF5 discovery, lazy image provider, and local Parquet index cache."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path
import threading
from typing import Any, Callable

import numpy as np
from PIL import Image

from ..config import runtime_home
from .formats_common import (
    _DEFAULT_PER_FRAME_FPS,
    _bytes_to_rgb,
    _get_h5py,
    _is_compressed_image_dataset,
    _natural_sort_key,
    _normalize_rgb_frame,
    _rgb_to_jpeg,
)
from .hdf5_per_frame_io import (
    _arrow_list_col_to_2d,
    _build_per_frame_camera_map,
    _extract_per_frame_episode,
    _persist_per_frame_cache,
    _run_per_frame_extraction,
    _try_load_per_frame_cache,
)
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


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
        self._group_lock: threading.Lock | None = None
        self._siblings: tuple[PerFrameHdf5FrameProvider, ...] = ()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()

    @classmethod
    def link_siblings(cls, providers: list[PerFrameHdf5FrameProvider] | Any) -> None:
        """Link cameras sharing identical per-frame HDF5 files so one file open warms all cameras."""
        groups: dict[tuple[int, str, str], list[PerFrameHdf5FrameProvider]] = {}
        for prov in providers:
            if not isinstance(prov, cls) or prov.frame_count <= 0:
                continue
            sig = (prov.frame_count, str(prov.frame_files[0]), str(prov.frame_files[-1]))
            groups.setdefault(sig, []).append(prov)
        for group in groups.values():
            if len(group) <= 1:
                continue
            shared_lock = threading.Lock()
            for prov in group:
                prov._group_lock = shared_lock
                prov._siblings = tuple(other for other in group if other is not prov)

    @staticmethod
    def _read_dataset_from_handle(hf: Any, file_name: str, dataset_path: str, compressed: bool) -> Any:
        if dataset_path not in hf:
            raise ValueError(f"帧文件 {file_name} 缺少相机字段 {dataset_path}")
        ds = hf[dataset_path]
        if ds.ndim == 0:
            return ds[()]
        if ds.ndim >= 1 and ds.shape[0] == 1 and (compressed or ds.ndim == 4):
            return ds[0]
        return ds[:]

    def _read_raw_frame(self, frame_index: int) -> Any:
        if self.frame_count <= 0:
            raise ValueError(f"相机数据集 {self.dataset_path} 不包含任何图像帧")
        h5py = _get_h5py()
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with h5py.File(self.frame_files[idx], "r") as hf:
            return self._read_dataset_from_handle(
                hf, self.frame_files[idx].name, self.dataset_path, self.compressed
            )

    def _item_to_jpeg(self, item: Any, idx: int) -> bytes:
        if self.compressed:
            raw = _extract_compressed_bytes(item)
            if raw is None:
                raise ValueError(f"无法解析压缩图像帧 {self.dataset_path}[{idx}]")
            return raw if raw[:2] == b"\xff\xd8" else _rgb_to_jpeg(_bytes_to_rgb(raw))
        arr = np.asarray(item)
        if arr.ndim == 4 and arr.shape[0] == 1:
            arr = arr[0]
        return _rgb_to_jpeg(_normalize_rgb_frame(arr))

    def _put_cached_jpeg(self, idx: int, jpeg_bytes: bytes) -> None:
        with self._lock:
            self._jpeg_cache[idx] = jpeg_bytes
            self._jpeg_cache.move_to_end(idx)
            if len(self._jpeg_cache) > 160:
                self._jpeg_cache.popitem(last=False)

    def _get_cached_jpeg(self, idx: int) -> bytes | None:
        with self._lock:
            cached = self._jpeg_cache.get(idx)
            if cached is not None:
                self._jpeg_cache.move_to_end(idx)
            return cached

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
        if self.frame_count <= 0:
            raise ValueError(f"相机数据集 {self.dataset_path} 不包含任何图像帧")
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        cached = self._get_cached_jpeg(idx)
        if cached is not None:
            return cached

        group_lock = self._group_lock
        if group_lock is None:
            jpeg_bytes = self._item_to_jpeg(self._read_raw_frame(idx), idx)
            self._put_cached_jpeg(idx, jpeg_bytes)
            return jpeg_bytes

        h5py = _get_h5py()
        sibling_items: list[tuple[PerFrameHdf5FrameProvider, Any]] = []
        with group_lock:
            cached = self._get_cached_jpeg(idx)
            if cached is not None:
                return cached
            target_file = self.frame_files[idx]
            with h5py.File(target_file, "r") as hf:
                self_item = self._read_dataset_from_handle(hf, target_file.name, self.dataset_path, self.compressed)
                for sib in self._siblings:
                    if sib._get_cached_jpeg(idx) is not None or sib.dataset_path not in hf:
                        continue
                    try:
                        sib_item = self._read_dataset_from_handle(hf, target_file.name, sib.dataset_path, sib.compressed)
                        sibling_items.append((sib, sib_item))
                    except Exception as exc:
                        logger.debug("Sibling camera %s pre-read skipped: %s", sib.dataset_path, exc)
            jpeg_bytes = self._item_to_jpeg(self_item, idx)
            self._put_cached_jpeg(idx, jpeg_bytes)
            for sib, sib_item in sibling_items:
                try:
                    sib._put_cached_jpeg(idx, sib._item_to_jpeg(sib_item, idx))
                except Exception as exc:
                    logger.debug("Sibling camera %s JPEG warm skipped: %s", sib.dataset_path, exc)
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
                except Exception as img_exc:
                    logger.debug("Per-frame compressed image size probe fallback: %s", img_exc)
                return True, True, w, h
        except Exception as exc:
            logger.debug("Per-frame image dataset probe skipped: %s", exc)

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


# Re-export _arrow_list_col_to_2d for backward compatibility
_PER_FRAME_IO_EXPORTS = (_arrow_list_col_to_2d,)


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

    cam_key_to_name = _build_per_frame_camera_map(camera_keys)
    cameras = [cam_key_to_name[k] for k in camera_keys]

    cache_dir = (runtime_home() / "hdf5_index").resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _per_frame_index_fingerprint(root, episode_groups, mapping)
    cache_pq = cache_dir / f"{digest}.parquet"
    cache_meta = cache_dir / f"{digest}.meta.json"

    cached = _try_load_per_frame_cache(
        cache_pq, cache_meta, episode_groups, camera_keys, cam_key_to_name, PerFrameHdf5FrameProvider,
    )
    cache_hit = cached is not None
    if cached is not None:
        episodes_loaded = cached
    else:
        episodes_loaded = _run_per_frame_extraction(
            episode_groups,
            lambda item: _extract_per_frame_episode(
                item[0],
                item[1],
                item[2],
                h5py_mod=h5py,
                state_key=state_key,
                action_key=action_key,
                timestamp_key=timestamp_key,
                camera_keys=camera_keys,
                cam_key_to_name=cam_key_to_name,
                fps=fps,
                classify_image_fn=_classify_single_frame_image_dataset,
                provider_cls=PerFrameHdf5FrameProvider,
            ),
            progress_cb,
        )
        _persist_per_frame_cache(cache_dir, digest, cache_pq, cache_meta, episodes_loaded)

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
