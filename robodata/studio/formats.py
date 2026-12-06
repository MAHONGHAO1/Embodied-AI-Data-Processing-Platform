"""Universal zero-copy HDF5 & ROS 2 MCAP readers, smart auto-sniffer, and lazy frame providers.

Design guarantees:
  - Source files/directories are opened strictly read-only (0 bytes mutated).
  - HDF5 raw RGB arrays are NEVER loaded wholesale into RAM (lazy h5py[frame_idx] slicing).
  - ROS 2 .mcap files are decoded in pure Python via mcap + mcap-ros2-support (no ROS 2 install required).
  - Non-standard schemas return a structured probe so the UI pops a 3-second dropdown mapping card,
    and confirmed mappings are remembered under runtime_home()/studio_mappings/<hash>.json.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import json
import math
from pathlib import Path
import re
import threading
from typing import Any, Protocol

import numpy as np
from PIL import Image

from ..config import runtime_home
from .metrics import STUDIO_RULE_LABELS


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


def detect_local_format(root: Path) -> str:
    """Detect whether a local path is LeRobot v2/v3, HDF5, or ROS 2 MCAP."""
    resolved = Path(root).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"找不到路径：{resolved}")
    if resolved.is_file():
        suf = resolved.suffix.lower()
        if suf in {".hdf5", ".h5"}:
            return "hdf5"
        if suf == ".mcap":
            return "mcap"
        raise ValueError(f"不支持直接打开单文件 {resolved.name}；支持 LeRobot 目录、.hdf5/.h5 或 .mcap 文件")

    if (resolved / "meta" / "info.json").is_file():
        return "lerobot"
    hdf5_files = [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() in {".hdf5", ".h5"}]
    if hdf5_files:
        return "hdf5"
    mcap_files = [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() == ".mcap"]
    if mcap_files:
        return "mcap"
    raise ValueError(
        f"目录 {resolved.name} 中未识别到 meta/info.json（LeRobot）、.hdf5/.h5 或 .mcap 文件"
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
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def _rgb_to_jpeg(rgb: np.ndarray, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _bytes_to_rgb(raw: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(raw)) as img:
        return np.asarray(img.convert("RGB"), dtype=np.uint8)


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
        if np.issubdtype(a.dtype, np.floating) and float(np.nanmax(a)) <= 1.05:
            a = np.clip(a * 255.0, 0, 255).astype(np.uint8)
        else:
            a = np.clip(a, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(a)


# =====================================================================
# 1. Universal HDF5 Adapter (ALOHA dir, Robomimic multi-demo, custom)
# =====================================================================

class Hdf5FrameProvider:
    """Thread-safe lazy single-frame reader for an HDF5 image dataset (zero full-array RAM copy)."""

    def __init__(
        self,
        file_path: Path,
        dataset_path: str,
        *,
        compressed: bool,
        frame_count: int,
        width: int,
        height: int,
    ):
        self.file_path = Path(file_path).resolve()
        self.dataset_path = dataset_path
        self.compressed = compressed
        self.frame_count = frame_count
        self.width = width
        self.height = height
        self.codec = "jpeg" if compressed else "raw_rgb"
        self._lock = threading.Lock()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()

    def _read_raw_item(self, frame_index: int) -> Any:
        if self.frame_count <= 0:
            raise ValueError(f"相机数据集 {self.dataset_path} 不包含任何图像帧")
        h5py = _require_h5py()
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with h5py.File(self.file_path, "r") as hf:
            return hf[self.dataset_path][idx]

    def get_rgb(self, frame_index: int) -> np.ndarray:
        item = self._read_raw_item(frame_index)
        if self.compressed:
            raw = bytes(item) if isinstance(item, (bytes, bytearray, memoryview)) else np.asarray(item, dtype=np.uint8).tobytes()
            return _bytes_to_rgb(raw)
        return _normalize_rgb_frame(item)

    def get_jpeg(self, frame_index: int) -> bytes:
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with self._lock:
            cached = self._jpeg_cache.get(idx)
            if cached is not None:
                self._jpeg_cache.move_to_end(idx)
                return cached

        item = self._read_raw_item(idx)
        if self.compressed:
            raw = bytes(item) if isinstance(item, (bytes, bytearray, memoryview)) else np.asarray(item, dtype=np.uint8).tobytes()
            # Serve native JPEG straight through without re-encoding; convert PNG if needed
            if raw[:2] == b"\xff\xd8":
                jpeg_bytes = raw
            else:
                jpeg_bytes = _rgb_to_jpeg(_bytes_to_rgb(raw))
        else:
            jpeg_bytes = _rgb_to_jpeg(_normalize_rgb_frame(item))

        with self._lock:
            self._jpeg_cache[idx] = jpeg_bytes
            if len(self._jpeg_cache) > 96:
                self._jpeg_cache.popitem(last=False)
        return jpeg_bytes


def _is_compressed_image_dataset(ds: Any) -> bool:
    """Detect variable-length byte arrays or 2D byte buffers storing JPEG/PNG frames."""
    if ds.ndim == 0 or ds.shape[0] == 0:
        return False
    dt = ds.dtype
    if dt.kind in ("S", "V", "O") or (dt.kind == "u" and dt.itemsize == 1 and ds.ndim in (1, 2)):
        try:
            sample = ds[0]
            raw = bytes(sample) if isinstance(sample, (bytes, bytearray, memoryview)) else np.asarray(sample, dtype=np.uint8).tobytes()
            if raw[:2] == b"\xff\xd8" or raw[:4] == b"\x89PNG":
                return True
        except Exception:
            return False
    return False


def _scan_hdf5_group(group: Any, prefix: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Recursively enumerate numeric time-series and image datasets inside one episode group."""
    h5py = _require_h5py()
    numeric: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []

    def visit(name: str, obj: Any) -> None:
        if not isinstance(obj, h5py.Dataset):
            return
        full_key = f"{prefix}/{name}".lstrip("/") if prefix else name
        shape = tuple(int(x) for x in obj.shape)
        if not shape or shape[0] == 0:
            return

        # 4D raw image sequence: (T, H, W, C) or (T, C, H, W)
        if len(shape) == 4 and obj.dtype.kind in ("u", "f") and (shape[3] in (1, 3, 4) or shape[1] in (1, 3, 4)):
            if shape[3] in (1, 3, 4):
                h, w = shape[1], shape[2]
            else:
                h, w = shape[2], shape[3]
            images.append({
                "key": full_key,
                "shape": list(shape),
                "dtype": str(obj.dtype),
                "length": shape[0],
                "compressed": False,
                "width": w,
                "height": h,
            })
            return

        # Compressed byte-stream image sequence (ALOHA style)
        if _is_compressed_image_dataset(obj):
            w, h = 0, 0
            try:
                sample = obj[0]
                raw = bytes(sample) if isinstance(sample, (bytes, bytearray, memoryview)) else np.asarray(sample, dtype=np.uint8).tobytes()
                with Image.open(io.BytesIO(raw)) as im:
                    w, h = im.size
            except Exception:
                pass
            images.append({
                "key": full_key,
                "shape": list(shape),
                "dtype": "compressed_bytes",
                "length": shape[0],
                "compressed": True,
                "width": w,
                "height": h,
            })
            return

        # 1D / 2D numeric time-series
        if len(shape) in (1, 2) and obj.dtype.kind in ("f", "i", "u"):
            dim = 1 if len(shape) == 1 else shape[1]
            numeric.append({
                "key": full_key,
                "shape": list(shape),
                "dtype": str(obj.dtype),
                "length": shape[0],
                "dim": dim,
            })

    group.visititems(visit)
    numeric.sort(key=lambda x: x["key"])
    images.sort(key=lambda x: x["key"])
    return numeric, images


def _discover_hdf5_episodes(root: Path) -> tuple[str, list[tuple[Path, str]]]:
    """Return (layout_kind, [(file_path, group_prefix), ...])."""
    h5py = _require_h5py()
    resolved = Path(root).expanduser().resolve()
    if resolved.is_dir():
        files = sorted(
            [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() in {".hdf5", ".h5"}],
            key=lambda p: _natural_sort_key(p.name),
        )
        if not files:
            raise ValueError(f"目录 {resolved.name} 中未找到 .hdf5/.h5 文件")
        return "hdf5_dir", [(p, "") for p in files]

    # Single HDF5 file: check Robomimic /data/demo_* layout first
    with h5py.File(resolved, "r") as hf:
        if "data" in hf and isinstance(hf["data"], h5py.Group):
            demos = sorted(
                [k for k in hf["data"].keys() if isinstance(hf["data"][k], h5py.Group)],
                key=_natural_sort_key,
            )
            if demos:
                return "hdf5_robomimic", [(resolved, f"data/{d}") for d in demos]
    return "hdf5_single", [(resolved, "")]


def probe_hdf5(root: Path) -> dict[str, Any]:
    """Inspect an HDF5 file/directory and determine auto-sniff confidence & candidate fields."""
    h5py = _require_h5py()
    layout, entries = _discover_hdf5_episodes(root)
    sample_file, sample_prefix = entries[0]

    with h5py.File(sample_file, "r") as hf:
        grp = hf[sample_prefix] if sample_prefix else hf
        numeric, images = _scan_hdf5_group(grp, prefix="")

    num_keys = {item["key"] for item in numeric}
    img_keys = [item["key"] for item in images]

    # Try exact well-known schemas first
    confident = False
    preset = "custom_hdf5"
    state_key: str | None = None
    action_key: str | None = None
    timestamp_key: str | None = None
    camera_keys: list[str] = list(img_keys)

    # 1. Standard ALOHA layout
    if "observations/qpos" in num_keys and "action" in num_keys:
        state_key = "observations/qpos"
        action_key = "action"
        confident = True
        preset = "aloha_hdf5"
    # 2. Standard Robomimic layout
    elif "actions" in num_keys and any(k in num_keys for k in ("obs/robot0_eef_pos", "obs/robot0_joint_pos", "states")):
        action_key = "actions"
        for cand in ("obs/robot0_joint_pos", "obs/robot0_eef_pos", "states"):
            if cand in num_keys:
                state_key = cand
                break
        confident = True
        preset = "robomimic_hdf5"
    else:
        # Best-effort heuristic suggestions for the 3-second mapping card
        for item in numeric:
            low = item["key"].lower()
            if timestamp_key is None and ("timestamp" in low or low.endswith("time") or low == "t"):
                timestamp_key = item["key"]
            if state_key is None and any(tok in low for tok in ("qpos", "state", "joint_pos", "obs")):
                state_key = item["key"]
            if action_key is None and any(tok in low for tok in ("action", "cmd", "command", "target")):
                action_key = item["key"]
        if state_key is None and numeric:
            state_key = numeric[0]["key"]
        if action_key is None and numeric:
            action_key = numeric[1]["key"] if len(numeric) > 1 else numeric[0]["key"]

    if timestamp_key is None:
        for item in numeric:
            low = item["key"].lower()
            if "timestamp" in low or low == "timestamps":
                timestamp_key = item["key"]
                break

    return {
        "format_kind": "hdf5",
        "layout": layout,
        "preset": preset,
        "episode_count": len(entries),
        "confident": confident,
        "numeric_candidates": numeric,
        "image_candidates": images,
        "suggested_mapping": {
            "state_key": state_key,
            "action_key": action_key,
            "camera_keys": camera_keys,
            "timestamp_key": timestamp_key,
            "fps": 20.0 if preset == "robomimic_hdf5" else 30.0,
        },
    }


def load_hdf5_dataset(
    root: Path,
    mapping: dict[str, Any],
) -> dict[str, Any]:
    """Load all episodes' numeric arrays into RAM and attach lazy Hdf5FrameProviders."""
    h5py = _require_h5py()
    layout, entries = _discover_hdf5_episodes(root)
    state_key = str(mapping.get("state_key") or "").strip()
    action_key = str(mapping.get("action_key") or state_key).strip()
    camera_keys: list[str] = [str(k) for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    timestamp_key = str(mapping.get("timestamp_key") or "").strip() or None
    fps = float(mapping.get("fps") or 30.0)
    if not state_key:
        raise ValueError("请指定状态字段 (state_key)")

    # Friendly normalized camera names (LeRobot style)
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
    episodes_loaded: list[dict[str, Any]] = []

    def _to_2d(raw: np.ndarray) -> np.ndarray:
        arr = np.asarray(raw, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr[:, None]
        elif arr.ndim > 2:
            arr = arr.reshape(arr.shape[0], -1)
        return arr

    for ep_idx, (file_path, prefix) in enumerate(entries):
        with h5py.File(file_path, "r") as hf:
            grp = hf[prefix] if prefix else hf
            if state_key not in grp:
                raise ValueError(f"{file_path.name} 中缺少状态字段 {state_key}")
            state_mat = _to_2d(grp[state_key][:])
            action_mat = _to_2d(grp[action_key][:]) if action_key in grp else state_mat.copy()
            n_frames = min(state_mat.shape[0], action_mat.shape[0])
            state_mat = state_mat[:n_frames]
            action_mat = action_mat[:n_frames]

            if timestamp_key and timestamp_key in grp:
                ts_raw = np.asarray(grp[timestamp_key][:n_frames], dtype=np.float64).reshape(-1)
                ts_arr = ts_raw - float(ts_raw[0]) if len(ts_raw) > 0 else np.arange(n_frames, dtype=np.float64) / fps
            else:
                ts_arr = np.arange(n_frames, dtype=np.float64) / max(fps, 1.0)

            providers: dict[str, Hdf5FrameProvider] = {}
            cam_meta: dict[str, dict[str, Any]] = {}
            for ckey in camera_keys:
                cname = cam_key_to_name[ckey]
                if ckey not in grp:
                    cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
                    continue
                ds = grp[ckey]
                compressed = _is_compressed_image_dataset(ds)
                w, h = 0, 0
                if compressed and ds.shape[0] > 0:
                    try:
                        s0 = ds[0]
                        raw = bytes(s0) if isinstance(s0, (bytes, bytearray, memoryview)) else np.asarray(s0, dtype=np.uint8).tobytes()
                        with Image.open(io.BytesIO(raw)) as im:
                            w, h = im.size
                    except Exception:
                        pass
                elif ds.ndim == 4:
                    if ds.shape[3] in (1, 3, 4):
                        h, w = int(ds.shape[1]), int(ds.shape[2])
                    else:
                        h, w = int(ds.shape[2]), int(ds.shape[3])
                full_ds_path = f"{prefix}/{ckey}".lstrip("/") if prefix else ckey
                providers[cname] = Hdf5FrameProvider(
                    file_path,
                    full_ds_path,
                    compressed=compressed,
                    frame_count=int(ds.shape[0]),
                    width=w,
                    height=h,
                )
                cam_meta[cname] = {
                    "width": w,
                    "height": h,
                    "fps": fps,
                    "codec": "jpeg" if compressed else "raw_rgb",
                    "missing": False,
                }

            task_attr = grp.attrs.get("task") or hf.attrs.get("task") or file_path.stem
            task_text = task_attr.decode("utf-8", errors="ignore") if isinstance(task_attr, bytes) else str(task_attr)

        episodes_loaded.append({
            "episode_index": ep_idx,
            "task": task_text,
            "state": state_mat,
            "action": action_mat,
            "timestamps": ts_arr,
            "frame_indices": np.arange(n_frames, dtype=np.int64),
            "frame_providers": providers,
            "camera_meta": cam_meta,
        })

    state_dim = episodes_loaded[0]["state"].shape[1] if episodes_loaded else 0
    feature_names = [f"dim_{i}" for i in range(state_dim)]
    return {
        "format_version": "HDF5 (native)",
        "robot": f"HDF5 ({layout})",
        "fps": fps,
        "cameras": cameras,
        "feature_names": feature_names,
        "episodes": episodes_loaded,
    }


# =====================================================================
# 2. Universal ROS 2 MCAP Adapter (Pure Python CDR, zero ROS 2 install)
# =====================================================================

class McapFrameProvider:
    """Lazy single-frame image provider backed by MCAP indexed [start_time, end_time] chunks."""

    def __init__(
        self,
        file_path: Path,
        topic: str,
        schema_name: str,
        log_times: list[int],
        *,
        width: int,
        height: int,
    ):
        self.file_path = Path(file_path).resolve()
        self.topic = topic
        self.schema_name = schema_name
        self.log_times = log_times
        self.frame_count = len(log_times)
        self.width = width
        self.height = height
        self.codec = "jpeg" if "CompressedImage" in schema_name else "raw_rgb"
        self._lock = threading.Lock()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()

    def _decode_message_at(self, frame_index: int) -> Any:
        if self.frame_count <= 0:
            raise ValueError(f"相机 Topic {self.topic} 不包含任何图像消息")
        make_reader, DecoderFactory = _require_mcap()
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        target_t = self.log_times[idx]
        try:
            with self.file_path.open("rb") as stream:
                reader = make_reader(stream, decoder_factories=[DecoderFactory()])
                try:
                    it = reader.iter_decoded_messages(
                        topics=[self.topic],
                        starting_at=target_t,
                        ending_at=target_t,
                    )
                except TypeError:
                    it = reader.iter_decoded_messages(
                        topics=[self.topic],
                        start_time=target_t,
                        end_time=target_t + 1,
                    )
                for _schema, _channel, _msg, ros_msg in it:
                    return ros_msg
        except Exception as exc:
            raise ValueError(f"读取 MCAP 图像帧失败（{self.file_path.name}）：{exc}") from exc
        raise ValueError(f"未能在 {self.file_path.name} 中定位时间 {target_t} 的图像消息")

    @staticmethod
    def _ros_msg_to_rgb_and_jpeg(ros_msg: Any, schema_name: str) -> tuple[np.ndarray | None, bytes | None]:
        if "CompressedImage" in schema_name:
            raw = bytes(ros_msg.data)
            if raw[:2] == b"\xff\xd8":
                return None, raw
            return _bytes_to_rgb(raw), None
        # sensor_msgs/msg/Image (respects row alignment padding via ros_msg.step!)
        h = int(ros_msg.height)
        w = int(ros_msg.width)
        enc = str(getattr(ros_msg, "encoding", "rgb8")).lower()
        buf = np.frombuffer(bytes(ros_msg.data), dtype=np.uint8)
        channels = 3 if enc in ("rgb8", "bgr8") else 4 if enc in ("rgba8", "bgra8") else 1 if enc == "mono8" else 0
        if channels == 0:
            raise ValueError(f"暂不支持的 ROS Image 编码格式：{enc}")
        step = int(getattr(ros_msg, "step", 0) or (w * channels))
        row_stride = max(step, w * channels)
        needed = (h - 1) * row_stride + w * channels if h > 0 else 0
        if h <= 0 or w <= 0 or buf.size < needed:
            raise ValueError(f"ROS Image 像素缓冲区长度不足（期望 >= {needed}，实际 {buf.size}）")
        if row_stride == w * channels:
            img = buf[: h * w * channels].reshape(h, w, channels)
        else:
            # Handle padded row stride cleanly
            padded = buf[: h * row_stride]
            if padded.size < h * row_stride:
                padded = np.pad(padded, (0, h * row_stride - padded.size))
            img = padded.reshape(h, row_stride)[:, : w * channels].reshape(h, w, channels)
        if enc == "bgr8":
            return img[:, :, ::-1].copy(), None
        if enc == "rgb8":
            return img.copy(), None
        if enc == "rgba8":
            return img[:, :, :3].copy(), None
        if enc == "bgra8":
            return img[:, :, :3][:, :, ::-1].copy(), None
        gray = img[:, :, 0]
        return np.stack([gray, gray, gray], axis=-1), None

    def get_rgb(self, frame_index: int) -> np.ndarray:
        ros_msg = self._decode_message_at(frame_index)
        rgb, raw_jpeg = self._ros_msg_to_rgb_and_jpeg(ros_msg, self.schema_name)
        if rgb is not None:
            return rgb
        assert raw_jpeg is not None
        return _bytes_to_rgb(raw_jpeg)

    def get_jpeg(self, frame_index: int) -> bytes:
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with self._lock:
            cached = self._jpeg_cache.get(idx)
            if cached is not None:
                self._jpeg_cache.move_to_end(idx)
                return cached
        ros_msg = self._decode_message_at(idx)
        rgb, raw_jpeg = self._ros_msg_to_rgb_and_jpeg(ros_msg, self.schema_name)
        jpeg_bytes = raw_jpeg if raw_jpeg is not None else _rgb_to_jpeg(rgb)  # type: ignore[arg-type]
        with self._lock:
            self._jpeg_cache[idx] = jpeg_bytes
            if len(self._jpeg_cache) > 96:
                self._jpeg_cache.popitem(last=False)
        return jpeg_bytes


def _discover_mcap_files(root: Path) -> list[Path]:
    resolved = Path(root).expanduser().resolve()
    if resolved.is_file():
        return [resolved]
    files = sorted(
        [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() == ".mcap"],
        key=lambda p: _natural_sort_key(p.name),
    )
    if not files:
        raise ValueError(f"目录 {resolved.name} 中未找到 .mcap 文件")
    return files


def _extract_ros_vector(ros_msg: Any, schema_name: str) -> tuple[np.ndarray | None, list[str]]:
    """Extract a 1D float32 numeric vector + optional channel names from a decoded ROS 2 message."""
    if "JointState" in schema_name:
        pos = list(getattr(ros_msg, "position", []) or [])
        names = [str(n) for n in (getattr(ros_msg, "name", []) or [])]
        if pos:
            return np.asarray(pos, dtype=np.float32), names
        vel = list(getattr(ros_msg, "velocity", []) or [])
        if vel:
            return np.asarray(vel, dtype=np.float32), names
        return None, names
    if "MultiArray" in schema_name or hasattr(ros_msg, "data"):
        data = getattr(ros_msg, "data", None)
        if isinstance(data, (list, tuple, np.ndarray)) and len(data) > 0 and not isinstance(data, (bytes, bytearray)):
            return np.asarray(data, dtype=np.float32).reshape(-1), []
    if "PoseStamped" in schema_name and hasattr(ros_msg, "pose"):
        p = ros_msg.pose.position
        o = ros_msg.pose.orientation
        return np.asarray([p.x, p.y, p.z, o.x, o.y, o.z, o.w], dtype=np.float32), ["x", "y", "z", "qx", "qy", "qz", "qw"]
    if "JointTrajectory" in schema_name:
        points = list(getattr(ros_msg, "points", []) or [])
        names = [str(n) for n in (getattr(ros_msg, "joint_names", []) or [])]
        if points:
            pos = list(getattr(points[0], "positions", []) or [])
            if pos:
                return np.asarray(pos, dtype=np.float32), names
        pos = list(getattr(ros_msg, "positions", []) or [])
        if pos:
            return np.asarray(pos, dtype=np.float32), names
        return None, names
    if "Twist" in schema_name and hasattr(ros_msg, "linear"):
        lin = ros_msg.linear
        ang = ros_msg.angular
        return np.asarray([lin.x, lin.y, lin.z, ang.x, ang.y, ang.z], dtype=np.float32), ["vx", "vy", "vz", "wx", "wy", "wz"]
    return None, []


def probe_mcap(root: Path) -> dict[str, Any]:
    """Read MCAP summary index in milliseconds to classify numeric & camera topics."""
    make_reader, _ = _require_mcap()
    files = _discover_mcap_files(root)
    sample_file = files[0]

    numeric: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    est_fps = 20.0

    try:
        with sample_file.open("rb") as stream:
            reader = make_reader(stream)
            summary = reader.get_summary()
            topics_raw: list[tuple[str, str, int]] = []
            duration_s = 0.0
            if summary is not None and summary.statistics is not None and summary.statistics.channel_message_counts:
                stats = summary.statistics
                counts = stats.channel_message_counts
                if stats.message_end_time > stats.message_start_time:
                    duration_s = (stats.message_end_time - stats.message_start_time) * 1e-9
                for ch in summary.channels.values():
                    sch = summary.schemas.get(ch.schema_id)
                    sname = sch.name if sch else ""
                    topics_raw.append((ch.topic, sname, int(counts.get(ch.id, 0))))
            else:
                cnt: dict[str, int] = {}
                sch_map: dict[str, str] = {}
                t_min, t_max = None, None
                for sch, ch, msg in reader.iter_messages():
                    cnt[ch.topic] = cnt.get(ch.topic, 0) + 1
                    sch_map[ch.topic] = sch.name if sch else ""
                    t_min = msg.log_time if t_min is None else min(t_min, msg.log_time)
                    t_max = msg.log_time if t_max is None else max(t_max, msg.log_time)
                if t_min is not None and t_max is not None and t_max > t_min:
                    duration_s = (t_max - t_min) * 1e-9
                topics_raw = [(t, sch_map[t], cnt[t]) for t in cnt]
    except Exception as exc:
        raise ValueError(f"MCAP 文件损坏或无法解析（{sample_file.name}）：{exc}") from exc

    for topic, sname, count in sorted(topics_raw, key=lambda x: x[0]):
        if count <= 0:
            continue
        if "CompressedImage" in sname or sname.endswith("/Image") or sname.endswith("Image"):
            images.append({
                "key": topic,
                "schema": sname,
                "length": count,
                "compressed": "CompressedImage" in sname,
            })
        elif any(tok in sname for tok in ("JointState", "MultiArray", "PoseStamped", "Twist", "JointTrajectory")):
            numeric.append({
                "key": topic,
                "schema": sname,
                "length": count,
            })

    # Smart auto-sniffing
    state_key: str | None = None
    action_key: str | None = None
    for item in numeric:
        low = item["key"].lower()
        if state_key is None and any(tok in low for tok in ("joint_state", "puppet", "follower", "state", "qpos", "obs")):
            state_key = item["key"]
        if action_key is None and any(tok in low for tok in ("action", "leader", "cmd", "command", "target")):
            action_key = item["key"]

    confident = bool(state_key and action_key and state_key != action_key and images)
    if state_key is None and numeric:
        state_key = numeric[0]["key"]
    if action_key is None and numeric:
        action_key = numeric[1]["key"] if len(numeric) > 1 else numeric[0]["key"]

    ref_count = 0
    for item in numeric:
        if item["key"] == state_key:
            ref_count = item["length"]
            break
    if duration_s > 0.1 and ref_count > 2:
        est_fps = round(max(1.0, min(120.0, (ref_count - 1) / duration_s)), 1)

    return {
        "format_kind": "mcap",
        "layout": "mcap_dir" if len(files) > 1 else "mcap_single",
        "preset": "ros2_mcap" if confident else "custom_mcap",
        "episode_count": len(files),
        "confident": confident,
        "numeric_candidates": numeric,
        "image_candidates": images,
        "suggested_mapping": {
            "state_key": state_key,
            "action_key": action_key,
            "camera_keys": [img["key"] for img in images],
            "timestamp_key": None,
            "fps": est_fps,
        },
    }


def load_mcap_dataset(root: Path, mapping: dict[str, Any]) -> dict[str, Any]:
    """Decode numeric topics & build lazy chunk-indexed McapFrameProviders for every .mcap file."""
    make_reader, DecoderFactory = _require_mcap()
    files = _discover_mcap_files(root)
    state_topic = str(mapping.get("state_key") or "").strip()
    action_topic = str(mapping.get("action_key") or state_topic).strip()
    cam_topics: list[str] = [str(k) for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    fps = float(mapping.get("fps") or 20.0)
    if not state_topic:
        raise ValueError("请指定状态 Topic (state_key)")

    cam_topic_to_name: dict[str, str] = {}
    used: set[str] = set()
    for topic in cam_topics:
        parts = [p for p in topic.strip("/").split("/") if p and p not in ("image_raw", "compressed", "color")]
        short = re.sub(r"[^a-zA-Z0-9_]+", "_", "_".join(parts[-2:]) if parts else "camera").strip("_") or "camera"
        cand = f"observation.images.{short}"
        idx = 2
        while cand in used:
            cand = f"observation.images.{short}_{idx}"
            idx += 1
        used.add(cand)
        cam_topic_to_name[topic] = cand

    cameras = [cam_topic_to_name[t] for t in cam_topics]
    numeric_topics = sorted({state_topic, action_topic})
    episodes_loaded: list[dict[str, Any]] = []
    discovered_names: list[str] = []

    for ep_idx, mcap_file in enumerate(files):
        state_ts: list[int] = []
        state_vecs: list[np.ndarray] = []
        action_ts: list[int] = []
        action_vecs: list[np.ndarray] = []
        cam_log_times: dict[str, list[int]] = {t: [] for t in cam_topics}
        cam_schemas: dict[str, str] = {}
        cam_dims: dict[str, tuple[int, int]] = {}

        try:
            with mcap_file.open("rb") as stream:
                reader = make_reader(stream, decoder_factories=[DecoderFactory()])
                # 1. Decode only numeric topics (lightweight!)
                for schema, channel, message, ros_msg in reader.iter_decoded_messages(topics=numeric_topics):
                    sname = schema.name if schema else ""
                    vec, names = _extract_ros_vector(ros_msg, sname)
                    if vec is None:
                        continue
                    if names and not discovered_names:
                        discovered_names = names
                    if channel.topic == state_topic:
                        state_ts.append(int(message.log_time))
                        state_vecs.append(vec)
                    if channel.topic == action_topic:
                        action_ts.append(int(message.log_time))
                        action_vecs.append(vec)

            if cam_topics:
                # 2. Scan camera topic log_times WITHOUT decoding all image payloads!
                with mcap_file.open("rb") as stream:
                    reader = make_reader(stream)
                    for schema, channel, message in reader.iter_messages(topics=cam_topics):
                        cam_log_times[channel.topic].append(int(message.log_time))
                        if channel.topic not in cam_schemas and schema is not None:
                            cam_schemas[channel.topic] = schema.name
        except Exception as exc:
            raise ValueError(f"读取 MCAP 文件失败（{mcap_file.name}）：{exc}") from exc

        if cam_topics:
            # Decode ONLY 1st frame per camera to inspect width/height
            for topic in cam_topics:
                if not cam_log_times[topic]:
                    continue
                cam_log_times[topic].sort()
                prov_tmp = McapFrameProvider(
                    mcap_file, topic, cam_schemas.get(topic, ""), cam_log_times[topic], width=0, height=0,
                )
                try:
                    rgb0 = prov_tmp.get_rgb(0)
                    cam_dims[topic] = (int(rgb0.shape[1]), int(rgb0.shape[0]))
                except Exception:
                    cam_dims[topic] = (0, 0)

        if not state_vecs:
            raise ValueError(f"{mcap_file.name} 中 Topic {state_topic} 没有可解码数值消息")

        # Keep consistent vector dimension (handles multi-publisher /joint_states mixes safely)
        primary_dim = int(state_vecs[0].size)
        paired_state = sorted(
            [(t, v) for t, v in zip(state_ts, state_vecs) if int(v.size) == primary_dim],
            key=lambda x: x[0],
        )
        state_ts = [p[0] for p in paired_state]
        state_vecs = [p[1] for p in paired_state]
        n_frames = len(state_vecs)
        state_mat = np.vstack(state_vecs).astype(np.float32)
        t0_ns = state_ts[0]
        ts_arr = np.asarray([(t - t0_ns) * 1e-9 for t in state_ts], dtype=np.float64)

        # Sort & nearest-neighbor align action topic onto state timeline
        if action_topic == state_topic or not action_vecs:
            action_mat = state_mat.copy()
        else:
            act_dim = int(action_vecs[0].size)
            paired_act = sorted(
                [(t, v) for t, v in zip(action_ts, action_vecs) if int(v.size) == act_dim],
                key=lambda x: x[0],
            )
            a_ts_np = np.asarray([p[0] for p in paired_act], dtype=np.int64)
            a_vecs_sorted = [p[1] for p in paired_act]
            s_ts_np = np.asarray(state_ts, dtype=np.int64)
            pos = np.searchsorted(a_ts_np, s_ts_np)
            pos = np.clip(pos, 0, len(a_vecs_sorted) - 1)
            prev_pos = np.clip(pos - 1, 0, len(a_vecs_sorted) - 1)
            choose_prev = np.abs(a_ts_np[prev_pos] - s_ts_np) < np.abs(a_ts_np[pos] - s_ts_np)
            aligned_idx = np.where(choose_prev, prev_pos, pos)
            action_mat = np.vstack([a_vecs_sorted[int(i)] for i in aligned_idx]).astype(np.float32)

        # Nearest-neighbor align each camera's log_times onto the state timeline
        providers: dict[str, McapFrameProvider] = {}
        cam_meta: dict[str, dict[str, Any]] = {}
        for topic in cam_topics:
            cname = cam_topic_to_name[topic]
            raw_cam_ts = cam_log_times[topic]
            if not raw_cam_ts:
                cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
                continue
            c_ts_np = np.asarray(raw_cam_ts, dtype=np.int64)
            s_ts_np = np.asarray(state_ts, dtype=np.int64)
            pos = np.clip(np.searchsorted(c_ts_np, s_ts_np), 0, len(raw_cam_ts) - 1)
            prev_pos = np.clip(pos - 1, 0, len(raw_cam_ts) - 1)
            choose_prev = np.abs(c_ts_np[prev_pos] - s_ts_np) < np.abs(c_ts_np[pos] - s_ts_np)
            aligned_cam_ts = [raw_cam_ts[int(i)] for i in np.where(choose_prev, prev_pos, pos)]
            w, h = cam_dims.get(topic, (0, 0))
            providers[cname] = McapFrameProvider(
                mcap_file,
                topic,
                cam_schemas.get(topic, ""),
                aligned_cam_ts,
                width=w,
                height=h,
            )
            cam_meta[cname] = {
                "width": w,
                "height": h,
                "fps": fps,
                "codec": "jpeg" if "CompressedImage" in cam_schemas.get(topic, "") else "raw_rgb",
                "missing": False,
            }

        episodes_loaded.append({
            "episode_index": ep_idx,
            "task": mcap_file.stem,
            "state": state_mat,
            "action": action_mat,
            "timestamps": ts_arr,
            "frame_indices": np.arange(n_frames, dtype=np.int64),
            "frame_providers": providers,
            "camera_meta": cam_meta,
        })

    # Only estimate FPS when caller didn't explicitly supply a valid positive FPS; clamp to [1, 120]
    if not mapping.get("fps") and episodes_loaded and len(episodes_loaded[0]["timestamps"]) >= 2:
        dt = np.diff(episodes_loaded[0]["timestamps"])
        pos_dt = dt[dt > 1e-4]
        if pos_dt.size > 0:
            fps = round(max(1.0, min(120.0, float(1.0 / np.median(pos_dt)))), 2)
    fps = round(max(1.0, min(120.0, fps)), 2)

    state_dim = episodes_loaded[0]["state"].shape[1] if episodes_loaded else 0
    feature_names = discovered_names if len(discovered_names) == state_dim else [f"joint_{i}" for i in range(state_dim)]
    return {
        "format_version": "ROS 2 MCAP (native)",
        "robot": "ROS 2 MCAP",
        "fps": fps,
        "cameras": cameras,
        "feature_names": feature_names,
        "episodes": episodes_loaded,
    }


def inspect_frame_provider_deep(
    provider: FrameProvider,
    *,
    camera_name: str,
    expected_frames: int,
    fps: float,
    has_robot_motion: bool = True,
    state_matrix: np.ndarray | None = None,
    sample_count: int = 8,
) -> dict[str, Any]:
    """Stage-2 sparse 8-frame blackout & motion-correlated freeze check for HDF5 / MCAP streams."""
    issues: list[dict[str, Any]] = []
    blackout_frames: list[int] = []
    freeze_runs: list[dict[str, Any]] = []
    frame_count = int(provider.frame_count)

    if frame_count <= 0:
        issues.append({
            "rule": "video_decode",
            "label": STUDIO_RULE_LABELS["video_decode"],
            "severity": "error",
            "message": f"相机 {camera_name} 没有可读取图像帧",
            "frame_index": 0,
            "timestamp": 0.0,
            "evidence": {"camera": camera_name},
        })
        return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": 0}

    if expected_frames > 0 and abs(frame_count - expected_frames) > max(2, int(expected_frames * 0.03)):
        issues.append({
            "rule": "video_frame_count",
            "label": STUDIO_RULE_LABELS["video_frame_count"],
            "severity": "error",
            "message": f"相机 {camera_name} 图像帧数 ({frame_count}) 与状态行数 ({expected_frames}) 不一致",
            "frame_index": min(frame_count, expected_frames) - 1,
            "timestamp": round(float((min(frame_count, expected_frames) - 1) / max(fps, 1.0)), 4),
            "evidence": {"camera": camera_name, "image_frames": frame_count, "table_frames": expected_frames},
        })

    n_samples = min(sample_count, frame_count)
    indices = np.linspace(0, frame_count - 1, n_samples, dtype=int).tolist()
    sampled: list[tuple[int, np.ndarray]] = []
    for idx in indices:
        try:
            rgb = provider.get_rgb(idx)
            small = np.asarray(
                Image.fromarray(rgb, mode="RGB").resize((64, 36)).convert("L"),
                dtype=np.float32,
            )
            sampled.append((int(idx), small))
        except Exception:
            continue

    for idx, gray in sampled:
        if float(gray.mean()) < 6.0 and float(gray.std()) < 3.0:
            blackout_frames.append(idx)

    if blackout_frames:
        first_b = blackout_frames[0]
        issues.append({
            "rule": "camera_blackout_or_freeze",
            "label": STUDIO_RULE_LABELS["camera_blackout_or_freeze"],
            "severity": "warning",
            "message": f"相机 {camera_name} 检测到黑屏/遮挡画面（抽检命中 {len(blackout_frames)}/{len(sampled)} 帧，首个在第 {first_b} 帧）",
            "frame_index": first_b,
            "timestamp": round(float(first_b / max(fps, 1.0)), 4),
            "evidence": {"camera": camera_name, "kind": "blackout", "frames": blackout_frames},
        })

    if has_robot_motion and len(sampled) >= 4 and not blackout_frames:
        state_span = None
        if state_matrix is not None and state_matrix.ndim == 2 and state_matrix.shape[0] >= 2 and np.isfinite(state_matrix).all():
            state_span = np.maximum(np.ptp(state_matrix, axis=0), 1e-4)
        moving_intervals = 0
        static_while_moving: list[tuple[int, int]] = []
        for i in range(1, len(sampled)):
            f_prev, f_curr = sampled[i - 1][0], sampled[i][0]
            interval_moved = True
            if state_span is not None and f_curr < state_matrix.shape[0] and f_prev < state_matrix.shape[0]:
                seg = state_matrix[f_prev : f_curr + 1]
                rel_move = float((np.ptp(seg, axis=0) / state_span).max()) if seg.shape[0] >= 2 else 0.0
                interval_moved = rel_move > 0.04
            if not interval_moved:
                continue
            moving_intervals += 1
            mad = float(np.mean(np.abs(sampled[i][1] - sampled[i - 1][1])))
            if mad < 0.8:
                static_while_moving.append((f_prev, f_curr))

        if moving_intervals >= 2 and len(static_while_moving) >= max(2, int(math.ceil(moving_intervals * 0.5))):
            start_f, end_f = static_while_moving[0][0], static_while_moving[-1][1]
            freeze_runs.append({"camera": camera_name, "start_frame": start_f, "end_frame": end_f})
            issues.append({
                "rule": "camera_blackout_or_freeze",
                "label": STUDIO_RULE_LABELS["camera_blackout_or_freeze"],
                "severity": "warning",
                "message": f"相机 {camera_name} 疑似画面冻结/卡死（机械臂运动期间第 {start_f}–{end_f} 帧画面几乎完全静止）",
                "frame_index": start_f,
                "timestamp": round(float(start_f / max(fps, 1.0)), 4),
                "evidence": {"camera": camera_name, "kind": "freeze", "start_frame": start_f, "end_frame": end_f},
            })

    return {
        "issues": issues,
        "blackout_frames": blackout_frames,
        "freeze_runs": freeze_runs,
        "frame_count": frame_count,
    }
