"""Pure-Python read-only ROS 1 `.bag` (`#ROSBAG V2.0`) sniffer, lazy frame provider, and loader.

Zero ROS 1 Noetic / `rospy` / `rosbags` dependency required: parses ROS 1 Bag v2.0 chunks
(uncompressed & bz2, including unindexed `Ctrl+C` crashed bags!) and deserializes standard
ROS 1 genpy binary messages (`sensor_msgs/JointState`, `CompressedImage`, `Image`,
`geometry_msgs/PoseStamped`, `TwistStamped`, `std_msgs/Float32MultiArray`, `Float64MultiArray`).
"""

from __future__ import annotations

import bz2
from collections import OrderedDict
from pathlib import Path
import re
import struct
import threading
from typing import Any, Callable

import numpy as np

from .formats_common import (
    _bytes_to_rgb,
    _natural_sort_key,
    _normalize_rgb_frame,
    _rgb_to_jpeg,
)

_ROSBAG_V2_MAGIC = b"#ROSBAG V2.0\n"


def discover_rosbag_files(root: Path) -> list[Path]:
    resolved = Path(root).expanduser().resolve()
    if resolved.is_file():
        if resolved.suffix.lower() == ".bag":
            return [resolved]
        raise ValueError(f"不是有效的 ROS 1 .bag 文件：{resolved.name}")
    files = [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() == ".bag"]
    if not files:
        raise ValueError(f"目录 {resolved.name} 中未找到 ROS 1 .bag 文件")
    return sorted(files, key=lambda p: _natural_sort_key(p.name))


# ---------- ROS 1 Bag V2.0 Record & Genpy Binary Helpers ----------

def _parse_bag_header_fields(raw: bytes | memoryview) -> dict[str, bytes]:
    mv = raw if isinstance(raw, memoryview) else memoryview(raw)
    pos = 0
    end = len(mv)
    fields: dict[str, bytes] = {}
    while pos + 4 <= end:
        flen = struct.unpack_from("<I", mv, pos)[0]
        pos += 4
        fend = pos + flen
        if fend > end:
            break
        chunk = bytes(mv[pos:fend])
        eq = chunk.find(b"=")
        if eq > 0:
            fields[chunk[:eq].decode("ascii", errors="ignore")] = chunk[eq + 1 :]
        pos = fend
    return fields


def _skip_std_header(mv: memoryview, pos: int) -> tuple[int, int]:
    """Skip `std_msgs/Header` (seq u32, secs u32, nsecs u32, frame_id str) -> (next_pos, stamp_ns)."""
    if pos + 16 > len(mv):
        raise ValueError("Truncated ROS 1 std_msgs/Header")
    _seq, secs, nsecs, fid_len = struct.unpack_from("<IIII", mv, pos)
    pos += 16 + fid_len
    return pos, int(secs) * 1_000_000_000 + int(nsecs)


def _decode_ros1_numeric_msg(payload: bytes | memoryview, msg_type: str) -> tuple[np.ndarray | None, list[str]]:
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    end = len(mv)
    try:
        if "JointState" in msg_type:
            pos, _ = _skip_std_header(mv, 0)
            name_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            names: list[str] = []
            for _ in range(name_cnt):
                slen = struct.unpack_from("<I", mv, pos)[0]
                pos += 4
                names.append(bytes(mv[pos : pos + slen]).decode("utf-8", errors="ignore"))
                pos += slen
            pos_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if pos_cnt > 0 and pos + pos_cnt * 8 <= end:
                vec = np.frombuffer(mv[pos : pos + pos_cnt * 8], dtype="<f8").astype(np.float32)
                return vec, names[:pos_cnt]
            pos += pos_cnt * 8
            vel_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if vel_cnt > 0 and pos + vel_cnt * 8 <= end:
                vec = np.frombuffer(mv[pos : pos + vel_cnt * 8], dtype="<f8").astype(np.float32)
                return vec, names[:vel_cnt]
            return None, []

        if "MultiArray" in msg_type:
            dim_cnt = struct.unpack_from("<I", mv, 0)[0]
            pos = 4
            for _ in range(dim_cnt):
                lbl_len = struct.unpack_from("<I", mv, pos)[0]
                pos += 4 + lbl_len + 8  # label + size(u32) + stride(u32)
            pos += 4  # data_offset(u32)
            data_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if data_cnt <= 0:
                return None, []
            dt = "<f4" if "Float32" in msg_type else "<f8"
            item_sz = 4 if dt == "<f4" else 8
            if pos + data_cnt * item_sz > end:
                return None, []
            vec = np.frombuffer(mv[pos : pos + data_cnt * item_sz], dtype=dt).astype(np.float32)
            return vec, []

        if "PoseStamped" in msg_type or msg_type.endswith("/Pose"):
            pos = _skip_std_header(mv, 0)[0] if "Stamped" in msg_type else 0
            if pos + 56 <= end:
                vals = np.frombuffer(mv[pos : pos + 56], dtype="<f8").astype(np.float32)
                return vals.copy(), ["px", "py", "pz", "qx", "qy", "qz", "qw"]

        if "TwistStamped" in msg_type or msg_type.endswith("/Twist"):
            pos = _skip_std_header(mv, 0)[0] if "Stamped" in msg_type else 0
            if pos + 48 <= end:
                vals = np.frombuffer(mv[pos : pos + 48], dtype="<f8").astype(np.float32)
                return vals.copy(), ["vx", "vy", "vz", "wx", "wy", "wz"]
    except Exception:
        return None, []
    return None, []


def _decode_ros1_image_msg(payload: bytes | memoryview, msg_type: str) -> tuple[np.ndarray | None, bytes | None]:
    """Decode `sensor_msgs/CompressedImage` or `sensor_msgs/Image` into `(rgb_or_None, jpeg_or_None)`."""
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    pos, _ = _skip_std_header(mv, 0)
    if "CompressedImage" in msg_type:
        fmt_len = struct.unpack_from("<I", mv, pos)[0]
        pos += 4 + fmt_len
        data_len = struct.unpack_from("<I", mv, pos)[0]
        pos += 4
        raw = bytes(mv[pos : pos + data_len])
        if raw[:2] == b"\xff\xd8":
            return None, raw
        return _bytes_to_rgb(raw), None

    # sensor_msgs/Image
    height, width, enc_len = struct.unpack_from("<III", mv, pos)
    pos += 12
    enc = bytes(mv[pos : pos + enc_len]).decode("ascii", errors="ignore").lower()
    pos += enc_len
    _big_endian, step, data_len = struct.unpack_from("<BII", mv, pos)
    pos += 9
    raw_pix = mv[pos : pos + data_len]
    if height <= 0 or width <= 0:
        raise ValueError("ROS 1 Image 分辨率无效")
    if enc in ("16uc1", "mono16"):
        arr16 = np.frombuffer(raw_pix, dtype=">u2" if _big_endian else "<u2")[: height * width].reshape(height, width)
        return _normalize_rgb_frame(arr16), None
    channels = 3 if enc in ("rgb8", "bgr8") else 4 if enc in ("rgba8", "bgra8") else 1 if enc == "mono8" else 0
    if channels == 0:
        raise ValueError(f"暂不支持的 ROS 1 Image 编码：{enc}")
    buf = np.frombuffer(raw_pix, dtype=np.uint8)
    row_stride = max(int(step) if step else width * channels, width * channels)
    needed = (height - 1) * row_stride + width * channels
    if buf.size < needed:
        raise ValueError(f"ROS 1 Image 像素字节不足（期望 {needed}，实际 {buf.size}）")
    if row_stride == width * channels:
        img = buf[: height * width * channels].reshape(height, width, channels)
    else:
        padded = buf[: height * row_stride]
        if padded.size < height * row_stride:
            padded = np.pad(padded, (0, height * row_stride - padded.size))
        img = padded.reshape(height, row_stride)[:, : width * channels].reshape(height, width, channels)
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


class Ros1BagFrameProvider:
    """Lazy single-frame reader seeking directly to uncompressed or bz2-chunked ROS 1 `.bag` offsets."""

    def __init__(
        self,
        bag_path: Path,
        msg_type: str,
        pointers: list[tuple[str, int, int, int, int]],
        *,
        width: int = 0,
        height: int = 0,
    ):
        # Each pointer: (compression, chunk_file_offset, chunk_raw_len, msg_data_offset_in_chunk, msg_data_len)
        self.bag_path = Path(bag_path)
        self.msg_type = msg_type
        self._pointers = pointers
        self.frame_count = len(pointers)
        self.width = width
        self.height = height
        self.codec = "jpeg" if "CompressedImage" in msg_type else "raw_rgb"
        self._lock = threading.Lock()
        self._jpeg_cache: OrderedDict[int, bytes] = OrderedDict()
        self._chunk_cache: OrderedDict[int, bytes] = OrderedDict()

    def _read_msg_bytes(self, idx: int) -> bytes:
        comp, c_off, c_len, m_off, m_len = self._pointers[idx]
        if comp == "none":
            with open(self.bag_path, "rb") as fh:
                fh.seek(c_off + m_off)
                return fh.read(m_len)
        with self._lock:
            chunk_buf = self._chunk_cache.get(c_off)
        if chunk_buf is None:
            with open(self.bag_path, "rb") as fh:
                fh.seek(c_off)
                raw_comp = fh.read(c_len)
            if comp == "bz2":
                chunk_buf = bz2.decompress(raw_comp)
            else:
                raise ValueError(f"不支持的 ROS 1 Bag chunk 压缩算法：{comp}")
            with self._lock:
                self._chunk_cache[c_off] = chunk_buf
                while len(self._chunk_cache) > 2:
                    self._chunk_cache.popitem(last=False)
        return chunk_buf[m_off : m_off + m_len]

    def get_rgb(self, frame_index: int) -> np.ndarray:
        if self.frame_count <= 0:
            raise ValueError("ROS 1 Bag 相机流为空")
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        rgb, jpg = _decode_ros1_image_msg(self._read_msg_bytes(idx), self.msg_type)
        return rgb if rgb is not None else _bytes_to_rgb(jpg or b"")

    def get_jpeg(self, frame_index: int) -> bytes:
        if self.frame_count <= 0:
            raise ValueError("ROS 1 Bag 相机流为空")
        idx = max(0, min(self.frame_count - 1, int(frame_index)))
        with self._lock:
            hit = self._jpeg_cache.get(idx)
            if hit is not None:
                self._jpeg_cache.move_to_end(idx)
                return hit
        rgb, jpg = _decode_ros1_image_msg(self._read_msg_bytes(idx), self.msg_type)
        out = jpg if jpg is not None else _rgb_to_jpeg(rgb)  # type: ignore[arg-type]
        with self._lock:
            self._jpeg_cache[idx] = out
            while len(self._jpeg_cache) > 48:
                self._jpeg_cache.popitem(last=False)
        return out


def _scan_bag_structure(
    bag_path: Path,
    *,
    summary_only: bool,
    numeric_topics: set[str] | None = None,
    camera_topics: set[str] | None = None,
) -> dict[str, Any]:
    """Parse ROS 1 Bag v2.0 connections, counts, numeric vectors, and lazy camera pointers."""
    conns: dict[int, tuple[str, str]] = {}  # conn_id -> (topic, msg_type)
    counts: dict[str, int] = {}
    t_min_ns: int | None = None
    t_max_ns: int | None = None
    num_msgs: dict[str, list[tuple[int, np.ndarray, list[str]]]] = {t: [] for t in (numeric_topics or set())}
    cam_ptrs: dict[str, list[tuple[int, tuple[str, int, int, int, int]]]] = {t: [] for t in (camera_topics or set())}

    def _register_conn(hdr: dict[str, bytes], data: bytes | memoryview) -> None:
        if "conn" not in hdr:
            return
        cid = struct.unpack_from("<I", hdr["conn"], 0)[0]
        c_fields = _parse_bag_header_fields(data)
        topic = (hdr.get("topic") or c_fields.get("topic") or b"").decode("utf-8", errors="ignore")
        mtype = (c_fields.get("type") or b"").decode("utf-8", errors="ignore")
        if topic:
            conns[cid] = (topic, mtype)

    with open(bag_path, "rb") as fh:
        magic = fh.read(len(_ROSBAG_V2_MAGIC))
        if magic != _ROSBAG_V2_MAGIC:
            raise ValueError(f"{bag_path.name} 不是标准 ROS 1 Bag V2.0 文件")

        # Fast path for summary_only when bag has a clean tail index (`index_pos > 0`)
        if summary_only:
            pos0 = fh.tell()
            h_len_b = fh.read(4)
            if len(h_len_b) == 4:
                h_len = struct.unpack("<I", h_len_b)[0]
                hdr0 = _parse_bag_header_fields(fh.read(h_len))
                d_len = struct.unpack("<I", fh.read(4))[0]
                fh.seek(d_len, 1)
                if hdr0.get("op") == b"\x03" and "index_pos" in hdr0:
                    idx_pos = struct.unpack("<Q", hdr0["index_pos"])[0]
                    if idx_pos > pos0:
                        fh.seek(idx_pos)
                        idx_counts: dict[int, int] = {}
                        while True:
                            hlb = fh.read(4)
                            if len(hlb) < 4:
                                break
                            hl = struct.unpack("<I", hlb)[0]
                            hdr = _parse_bag_header_fields(fh.read(hl))
                            dlb = fh.read(4)
                            if len(dlb) < 4:
                                break
                            dl = struct.unpack("<I", dlb)[0]
                            op = hdr.get("op", b"")
                            if op == b"\x07":
                                _register_conn(hdr, fh.read(dl))
                            elif op == b"\x06":  # ChunkInfo
                                data = fh.read(dl)
                                if "start_time" in hdr and len(hdr["start_time"]) >= 8:
                                    s, ns = struct.unpack_from("<II", hdr["start_time"], 0)
                                    ts = int(s) * 1_000_000_000 + int(ns)
                                    t_min_ns = ts if t_min_ns is None else min(t_min_ns, ts)
                                if "end_time" in hdr and len(hdr["end_time"]) >= 8:
                                    s, ns = struct.unpack_from("<II", hdr["end_time"], 0)
                                    ts = int(s) * 1_000_000_000 + int(ns)
                                    t_max_ns = ts if t_max_ns is None else max(t_max_ns, ts)
                                cnt_n = struct.unpack_from("<I", hdr["count"], 0)[0] if "count" in hdr else 0
                                for i in range(min(cnt_n, len(data) // 8)):
                                    cid, mcnt = struct.unpack_from("<II", data, i * 8)
                                    idx_counts[cid] = idx_counts.get(cid, 0) + int(mcnt)
                            else:
                                fh.seek(dl, 1)
                        if conns and idx_counts:
                            for cid, (topic, _mt) in conns.items():
                                counts[topic] = counts.get(topic, 0) + idx_counts.get(cid, 0)
                            return {
                                "conns": conns,
                                "counts": counts,
                                "duration_s": ((t_max_ns - t_min_ns) * 1e-9) if (t_min_ns and t_max_ns and t_max_ns > t_min_ns) else 0.0,
                            }
            fh.seek(len(_ROSBAG_V2_MAGIC))

        # Full chunk scan (also recovers unindexed Ctrl+C crashed .bag files!)
        while True:
            hlb = fh.read(4)
            if len(hlb) < 4:
                break
            hl = struct.unpack("<I", hlb)[0]
            hdr = _parse_bag_header_fields(fh.read(hl))
            dlb = fh.read(4)
            if len(dlb) < 4:
                break
            dl = struct.unpack("<I", dlb)[0]
            op = hdr.get("op", b"")
            if op == b"\x07":
                _register_conn(hdr, fh.read(dl))
            elif op == b"\x05":  # Chunk
                comp = (hdr.get("compression") or b"none").decode("ascii", errors="ignore").lower()
                chunk_file_off = fh.tell()
                raw_chunk = fh.read(dl)
                if len(raw_chunk) < dl:
                    break
                if comp == "none":
                    cbuf = memoryview(raw_chunk)
                elif comp == "bz2":
                    cbuf = memoryview(bz2.decompress(raw_chunk))
                else:
                    raise ValueError(f"暂不支持压缩格式为 {comp} 的 ROS 1 Bag chunk")
                cpos = 0
                cend = len(cbuf)
                while cpos + 4 <= cend:
                    ihl = struct.unpack_from("<I", cbuf, cpos)[0]
                    cpos += 4
                    ihdr = _parse_bag_header_fields(cbuf[cpos : cpos + ihl])
                    cpos += ihl
                    if cpos + 4 > cend:
                        break
                    idl = struct.unpack_from("<I", cbuf, cpos)[0]
                    cpos += 4
                    idata_off = cpos
                    idata = cbuf[cpos : cpos + idl]
                    cpos += idl
                    iop = ihdr.get("op", b"")
                    if iop == b"\x07":
                        _register_conn(ihdr, idata)
                    elif iop == b"\x02" and "conn" in ihdr and "time" in ihdr:
                        cid = struct.unpack_from("<I", ihdr["conn"], 0)[0]
                        secs, nsecs = struct.unpack_from("<II", ihdr["time"], 0)
                        ts_ns = int(secs) * 1_000_000_000 + int(nsecs)
                        t_min_ns = ts_ns if t_min_ns is None else min(t_min_ns, ts_ns)
                        t_max_ns = ts_ns if t_max_ns is None else max(t_max_ns, ts_ns)
                        topic, mtype = conns.get(cid, ("", ""))
                        if not topic:
                            continue
                        counts[topic] = counts.get(topic, 0) + 1
                        if not summary_only:
                            if numeric_topics and topic in numeric_topics:
                                vec, names = _decode_ros1_numeric_msg(idata, mtype)
                                if vec is not None:
                                    num_msgs[topic].append((ts_ns, vec, names))
                            if camera_topics and topic in camera_topics:
                                cam_ptrs[topic].append((ts_ns, (comp, chunk_file_off, dl, idata_off, idl)))
            else:
                fh.seek(dl, 1)

    dur = ((t_max_ns - t_min_ns) * 1e-9) if (t_min_ns is not None and t_max_ns is not None and t_max_ns > t_min_ns) else 0.0
    return {"conns": conns, "counts": counts, "duration_s": dur, "num_msgs": num_msgs, "cam_ptrs": cam_ptrs}


def probe_rosbag(root: Path) -> dict[str, Any]:
    """Probe ROS 1 `.bag` topics in milliseconds (uses tail index when present; recovers crashed bags)."""
    files = discover_rosbag_files(root)
    info = _scan_bag_structure(files[0], summary_only=True)
    topic_types: dict[str, str] = {}
    for _cid, (topic, mtype) in info["conns"].items():
        topic_types[topic] = mtype

    numeric: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    for topic in sorted(topic_types.keys()):
        cnt = int(info["counts"].get(topic, 0))
        if cnt <= 0:
            continue
        mtype = topic_types[topic]
        if "CompressedImage" in mtype or mtype.endswith("/Image") or mtype.endswith("Image"):
            images.append({"key": topic, "schema": mtype, "length": cnt, "compressed": "CompressedImage" in mtype})
        elif any(tok in mtype for tok in ("JointState", "MultiArray", "Pose", "Twist")):
            numeric.append({"key": topic, "schema": mtype, "length": cnt})

    state_key: str | None = None
    action_key: str | None = None
    for item in numeric:
        low = item["key"].lower()
        if state_key is None and any(tok in low for tok in ("joint_state", "puppet", "follower", "state", "qpos", "obs")):
            state_key = item["key"]
        if action_key is None and any(tok in low for tok in ("action", "leader", "master", "cmd", "command", "target")):
            action_key = item["key"]

    confident = bool(state_key and action_key and state_key != action_key and images)
    if state_key is None and numeric:
        state_key = numeric[0]["key"]
    if action_key is None and numeric:
        action_key = next((n["key"] for n in numeric if n["key"] != state_key), numeric[0]["key"])

    est_fps = 20.0
    ref_cnt = next((n["length"] for n in numeric if n["key"] == state_key), 0)
    if info["duration_s"] > 0.1 and ref_cnt > 2:
        est_fps = round(max(1.0, min(120.0, (ref_cnt - 1) / info["duration_s"])), 1)

    cam_keys = [im["key"] for im in images if "depth" not in im["key"].lower()] or [im["key"] for im in images]
    return {
        "format_kind": "rosbag",
        "layout": "rosbag_dir" if len(files) > 1 else "rosbag_single",
        "preset": "ros1_bag" if confident else "custom_rosbag",
        "episode_count": len(files),
        "confident": confident,
        "numeric_candidates": numeric,
        "image_candidates": images,
        "suggested_mapping": {
            "state_key": state_key,
            "action_key": action_key,
            "camera_keys": cam_keys,
            "timestamp_key": None,
            "fps": est_fps,
        },
    }


def _topic_to_cam_name(topic: str) -> str:
    cleaned = re.sub(r"/(?:image_raw|image_rect_color|compressed|image|color|rgb)$", "", topic.strip("/"), flags=re.I)
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", cleaned).strip("_") or "cam"
    return f"observation.images.{cleaned}"


def load_rosbag_dataset(
    root: Path,
    mapping: dict[str, Any],
    *,
    max_episodes: int | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Load ROS 1 `.bag` trajectories strictly read-only with timestamp-aligned lazy frame providers."""
    files = discover_rosbag_files(root)
    if max_episodes and max_episodes > 0:
        files = files[:max_episodes]
    state_topic = str(mapping.get("state_key") or "").strip()
    action_topic = str(mapping.get("action_key") or state_topic).strip()
    cam_topics = [str(k).strip() for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    fps = float(mapping.get("fps") or 20.0)
    if not state_topic:
        raise ValueError("ROS 1 Bag 映射必须指定状态 Topic (state_key)")

    cam_map = {t: _topic_to_cam_name(t) for t in cam_topics}
    cameras = [cam_map[t] for t in cam_topics]
    episodes_loaded: list[dict[str, Any]] = []
    discovered_names: list[str] = []

    for ep_idx, bag_file in enumerate(files):
        if progress_cb is not None:
            progress_cb(ep_idx + 1, len(files), bag_file.name)
        scanned = _scan_bag_structure(
            bag_file,
            summary_only=False,
            numeric_topics={state_topic, action_topic},
            camera_topics=set(cam_topics),
        )
        topic_types = {topic: mtype for _cid, (topic, mtype) in scanned["conns"].items()}
        s_raw = scanned["num_msgs"].get(state_topic) or []
        if not s_raw:
            raise ValueError(f"{bag_file.name} 中 Topic {state_topic} 无可解码数值消息")
        primary_dim = int(s_raw[0][1].size)
        s_sorted = sorted([x for x in s_raw if int(x[1].size) == primary_dim], key=lambda x: x[0])
        if s_sorted[0][2] and not discovered_names:
            discovered_names = list(s_sorted[0][2])
        s_ts = np.asarray([x[0] for x in s_sorted], dtype=np.int64)
        state_mat = np.vstack([x[1] for x in s_sorted]).astype(np.float32)
        ts_arr = (s_ts - s_ts[0]).astype(np.float64) * 1e-9

        a_raw = scanned["num_msgs"].get(action_topic) or []
        if action_topic == state_topic or not a_raw:
            action_mat = state_mat.copy()
        else:
            a_dim = int(a_raw[0][1].size)
            a_sorted = sorted([x for x in a_raw if int(x[1].size) == a_dim], key=lambda x: x[0])
            a_ts = np.asarray([x[0] for x in a_sorted], dtype=np.int64)
            pos = np.clip(np.searchsorted(a_ts, s_ts), 0, len(a_sorted) - 1)
            prev_p = np.clip(pos - 1, 0, len(a_sorted) - 1)
            pick = np.where(np.abs(a_ts[prev_p] - s_ts) < np.abs(a_ts[pos] - s_ts), prev_p, pos)
            action_mat = np.vstack([a_sorted[int(i)][1] for i in pick]).astype(np.float32)

        providers: dict[str, Ros1BagFrameProvider] = {}
        cam_meta: dict[str, dict[str, Any]] = {}
        for c_topic in cam_topics:
            cname = cam_map[c_topic]
            c_raw = sorted(scanned["cam_ptrs"].get(c_topic) or [], key=lambda x: x[0])
            if not c_raw:
                cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
                continue
            c_ts = np.asarray([x[0] for x in c_raw], dtype=np.int64)
            pos = np.clip(np.searchsorted(c_ts, s_ts), 0, len(c_raw) - 1)
            prev_p = np.clip(pos - 1, 0, len(c_raw) - 1)
            pick = np.where(np.abs(c_ts[prev_p] - s_ts) < np.abs(c_ts[pos] - s_ts), prev_p, pos)
            aligned_ptrs = [c_raw[int(i)][1] for i in pick]
            mtype = topic_types.get(c_topic, "sensor_msgs/Image")
            prov = Ros1BagFrameProvider(bag_file, mtype, aligned_ptrs)
            try:
                rgb0 = prov.get_rgb(0)
                w, h = int(rgb0.shape[1]), int(rgb0.shape[0])
            except Exception:
                w, h = 0, 0
            prov.width, prov.height = w, h
            providers[cname] = prov
            cam_meta[cname] = {"width": w, "height": h, "fps": fps, "codec": prov.codec, "missing": False}

        episodes_loaded.append({
            "episode_index": ep_idx,
            "task": bag_file.stem,
            "state": state_mat,
            "action": action_mat,
            "timestamps": ts_arr,
            "frame_indices": np.arange(len(s_sorted), dtype=np.int64),
            "frame_providers": providers,
            "camera_meta": cam_meta,
        })

    if not mapping.get("fps") and episodes_loaded and len(episodes_loaded[0]["timestamps"]) >= 2:
        dt = np.diff(episodes_loaded[0]["timestamps"])
        pos_dt = dt[dt > 1e-4]
        if pos_dt.size > 0:
            fps = round(max(1.0, min(120.0, float(1.0 / np.median(pos_dt)))), 2)
    s_dim = int(episodes_loaded[0]["state"].shape[1]) if episodes_loaded else 0
    fnames = discovered_names if len(discovered_names) == s_dim else [f"joint_{i}" for i in range(s_dim)]
    return {
        "format_version": "ROS 1 (.bag)",
        "robot": "ROS 1 Bag",
        "fps": round(max(1.0, min(120.0, fps)), 2),
        "cameras": cameras,
        "feature_names": fnames,
        "episodes": episodes_loaded,
    }
