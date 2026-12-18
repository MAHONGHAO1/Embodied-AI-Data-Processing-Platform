"""Shared format detection, mapping cache, RGB/JPEG helpers, and timestamp normalization."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Protocol
import uuid

import numpy as np
from PIL import Image

from ..config import runtime_home

_DEFAULT_PER_FRAME_FPS = 20.0
_TFRECORD_SUFFIX_RE = re.compile(r"\.tfrecord(?:-\d+-of-\d+)?(?:\.gz)?$", re.IGNORECASE)


def _is_compressed_image_dataset(ds: Any) -> bool:
    """Detect variable-length byte arrays or 2D byte buffers actually storing JPEG/PNG frames."""
    shape = getattr(ds, "shape", ())
    dtype = getattr(ds, "dtype", None)
    if dtype is None or len(shape) == 0 or shape[0] == 0:
        return False
    if dtype.kind in ("S", "V", "O") or (dtype.kind == "u" and dtype.itemsize == 1 and len(shape) in (1, 2)):
        try:
            sample = ds[0]
            if isinstance(sample, (bytes, bytearray, memoryview)):
                raw = bytes(sample)
            elif isinstance(sample, np.bytes_):
                raw = bytes(sample)
            else:
                arr = np.asarray(sample)
                if arr.dtype.kind in ("S", "V", "O") and arr.size >= 1:
                    val = arr.reshape(-1)[0]
                    raw = bytes(val) if isinstance(val, (bytes, bytearray, memoryview, np.bytes_)) else np.asarray(val, dtype=np.uint8).tobytes()
                else:
                    raw = np.asarray(sample, dtype=np.uint8).tobytes()
            if len(raw) >= 4 and (raw[:2] == b"\xff\xd8" or raw[:4] == b"\x89PNG"):
                return True
        except Exception:
            return False
    return False


def _get_h5py():
    """Call _require_h5py via robodata.studio.formats if loaded so monkeypatches stay compatible."""
    mod = sys.modules.get("robodata.studio.formats")
    fn = getattr(mod, "_require_h5py", None) if mod is not None else None
    return fn() if callable(fn) else _require_h5py()


def _get_mcap():
    """Call _require_mcap via robodata.studio.formats if loaded so monkeypatches stay compatible."""
    mod = sys.modules.get("robodata.studio.formats")
    fn = getattr(mod, "_require_mcap", None) if mod is not None else None
    return fn() if callable(fn) else _require_mcap()


class MissingFormatDependencyError(RuntimeError):
    """Raised with an actionable install hint when optional [formats] extras are missing."""

    def __init__(self, message: str, extra: str = "formats"):
        super().__init__(message)
        self.extra = extra


class FrameProvider(Protocol):
    width: int
    height: int
    frame_count: int
    codec: str

    def get_rgb(self, frame_index: int) -> np.ndarray: ...
    def get_jpeg(self, frame_index: int) -> bytes: ...


def _natural_sort_key(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _require_h5py():
    try:
        import h5py
        return h5py
    except ModuleNotFoundError as exc:
        raise MissingFormatDependencyError(
            '打开 HDF5 (.hdf5/.h5) 数据需要安装可选格式依赖，请执行：pip install "robodata-workbench[formats]"',
            extra="formats",
        ) from exc


def _require_mcap():
    try:
        from mcap.reader import make_reader
        from mcap_ros2.decoder import DecoderFactory
        return make_reader, DecoderFactory
    except ModuleNotFoundError as exc:
        raise MissingFormatDependencyError(
            '打开 ROS 2 MCAP (.mcap) 数据需要安装可选格式依赖，请执行：pip install "robodata-workbench[formats]"',
            extra="formats",
        ) from exc


def _match_direct_format_file(directory: Path) -> str | None:
    try:
        with os.scandir(directory) as sit:
            for sub in sit:
                if not sub.is_file(follow_symlinks=True):
                    continue
                low = sub.name.lower()
                if low.endswith((".hdf5", ".h5")):
                    return "hdf5"
                if low.endswith(".mcap"):
                    return "mcap"
                if low.endswith(".bag"):
                    return "rosbag"
                if _TFRECORD_SUFFIX_RE.search(sub.name):
                    return "rlds"
    except OSError:
        return None
    return None


def _has_two_level_nested_mcap(child_dirs: list[Path]) -> bool:
    """Match 2-level nested ROS 2 MCAP batches (`epXX/recording/*.mcap`) without matching mixed roots."""
    if any((c / "meta" / "info.json").is_file() for c in child_dirs):
        return False
    found_mcap = False
    for child in child_dirs:
        try:
            with os.scandir(child) as sit:
                for sub in sit:
                    if sub.name.startswith(".") or not sub.is_dir(follow_symlinks=True):
                        continue
                    sub_p = Path(sub.path)
                    if (sub_p / "meta" / "info.json").is_file():
                        return False
                    sub_fmt = _match_direct_format_file(sub_p)
                    if sub_fmt == "mcap":
                        found_mcap = True
                    elif sub_fmt is not None:
                        return False
        except OSError:
            continue
    return found_mcap


def _detect_nested_subdir_format(resolved: Path) -> str | None:
    """Detect per-frame HDF5, nested ROS 2 MCAP (1- or 2-level) / ROS 1 bag, or versioned RLDS subdirectories."""
    child_dirs: list[Path] = []
    for child in resolved.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        child_dirs.append(child)
        direct_fmt = _match_direct_format_file(child)
        if direct_fmt is not None:
            return direct_fmt
    if _has_two_level_nested_mcap(child_dirs):
        return "mcap"
    return None


def detect_local_format(root: Path) -> str:
    """Detect whether a local path is LeRobot v2/v3, HDF5, ROS 2 MCAP, ROS 1 .bag, or RLDS TFRecord."""
    resolved = Path(root).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"找不到路径：{resolved}")
    if resolved.is_file():
        suf = resolved.suffix.lower()
        if suf in {".hdf5", ".h5"}:
            return "hdf5"
        if suf == ".mcap":
            return "mcap"
        if suf == ".bag":
            return "rosbag"
        if _TFRECORD_SUFFIX_RE.search(resolved.name):
            return "rlds"
        raise ValueError(
            f"不支持直接打开单文件 {resolved.name}；支持 LeRobot 目录、.hdf5/.h5、.mcap、.bag 或 RLDS .tfrecord 文件"
        )

    if (resolved / "meta" / "info.json").is_file():
        return "lerobot"
    files = [p for p in resolved.iterdir() if p.is_file()]
    if any(p.suffix.lower() in {".hdf5", ".h5"} for p in files):
        return "hdf5"
    if any(p.suffix.lower() == ".mcap" for p in files):
        return "mcap"
    if any(p.suffix.lower() == ".bag" for p in files):
        return "rosbag"
    if any(_TFRECORD_SUFFIX_RE.search(p.name) for p in files):
        return "rlds"
    nested = _detect_nested_subdir_format(resolved)
    if nested is not None:
        return nested
    raise ValueError(
        f"目录 {resolved.name} 中未识别到 meta/info.json（LeRobot）、.hdf5/.h5、.mcap、.bag 或 RLDS .tfrecord 文件"
    )


# ---------- Non-destructive per-path mapping persistence ----------

def _mapping_path(root: Path, cache_root: Path | None = None) -> Path:
    base = (cache_root or (runtime_home() / "studio_mappings")).resolve()
    base.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return base / f"{digest}.json"


def load_saved_mapping(root: Path, cache_root: Path | None = None) -> dict[str, Any] | None:
    path = _mapping_path(root, cache_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_mapping(root: Path, mapping: dict[str, Any], cache_root: Path | None = None) -> Path:
    path = _mapping_path(root, cache_root)
    tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


def _rgb_to_jpeg(rgb: np.ndarray, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _bytes_to_rgb(raw: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(raw)) as img:
        if img.mode != "RGB":
            img = img.convert("RGB")
        return np.asarray(img, dtype=np.uint8)


def _normalize_rgb_frame(arr: np.ndarray) -> np.ndarray:
    """Normalize (H,W,3), (3,H,W), (H,W,4), or (H,W) uint8/float arrays into (H,W,3) uint8 RGB."""
    a = np.asarray(arr)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    elif a.ndim == 3 and a.shape[0] in (1, 3, 4) and a.shape[2] not in (1, 3, 4):
        a = np.transpose(a, (1, 2, 0))
    if a.ndim == 3 and a.shape[2] == 1:
        a = np.repeat(a, 3, axis=2)
    elif a.ndim == 3 and a.shape[2] == 4:
        a = a[:, :, :3]
    if a.dtype != np.uint8:
        if a.dtype == np.uint16:
            # Linearly scale 16-bit depth/IR images into visible [0, 255] grayscale
            hi = float(np.percentile(a, 99)) if a.size > 0 else 255.0
            scale = hi if hi > 255.0 else 255.0
            a = np.clip((a.astype(np.float32) / max(scale, 1.0)) * 255.0, 0, 255).astype(np.uint8)
        elif np.issubdtype(a.dtype, np.floating) and float(np.nanmax(a)) <= 1.05:
            a = np.clip(a * 255.0, 0, 255).astype(np.uint8)
        else:
            a = np.clip(a, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(a)


def _normalize_per_frame_timestamps(ts_values: list[float] | np.ndarray, fps: float) -> np.ndarray:
    """Convert raw timestamps (sec, ms, us, or ns — epoch or monotonic boot clock) into relative float64 seconds."""
    n = len(ts_values)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    arr = np.asarray(ts_values, dtype=np.float64)
    if not np.isfinite(arr).all():
        return np.arange(n, dtype=np.float64) / max(fps, 1.0)
    scale = 1.0
    a0 = abs(float(arr[0]))
    if a0 > 1e17:
        scale = 1e9  # Unix nanoseconds (~1.7e18)
    elif a0 > 1e14:
        scale = 1e6  # Unix microseconds (~1.7e15)
    elif a0 > 1e11:
        scale = 1e3  # Unix milliseconds (~1.7e12)
    elif n >= 2:
        # Handle monotonic / boot-clock timestamps (e.g., Telecom 3250827 ms with 50 ms step @ 20 FPS)
        diffs = np.diff(arr)
        pos = diffs[diffs > 0]
        if pos.size > 0:
            med_dt = float(np.median(pos))
            expected_dt = 1.0 / max(fps, 1.0)
            ratio = med_dt / expected_dt
            if 2e8 <= ratio <= 5e9:
                scale = 1e9
            elif 2e5 <= ratio <= 5e6:
                scale = 1e6
            elif 200.0 <= ratio <= 5000.0:
                scale = 1e3
    rel = (arr - arr[0]) / scale
    if n >= 2 and float(rel[-1]) == 0.0 and float(np.ptp(rel)) == 0.0:
        return np.arange(n, dtype=np.float64) / max(fps, 1.0)
    return rel
