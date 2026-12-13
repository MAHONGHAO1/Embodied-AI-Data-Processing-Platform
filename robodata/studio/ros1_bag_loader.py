"""Pure-Python read-only ROS 1 `.bag` (`#ROSBAG V2.0`) sniffer, lazy frame provider, and loader."""

from __future__ import annotations

import bz2
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing as mp
from pathlib import Path
import re
import struct
import threading
from typing import Any, Callable

import numpy as np

from .export_parallel import select_ingest_process_workers
from .formats_common import _bytes_to_rgb, _natural_sort_key, _rgb_to_jpeg
from .logging_utils import get_studio_logger
from .ros1_bag_codec import (
    _decode_ros1_image_msg,
    _decode_ros1_numeric_msg,
    _parse_bag_header_fields,
    _skip_std_header,
)

_ROSBAG_V2_MAGIC = b"#ROSBAG V2.0\n"
_MAX_BAG_HEADER_BYTES = 16 * 1024 * 1024
_MAX_BAG_CHUNK_BYTES = 256 * 1024 * 1024


def discover_rosbag_files(root: Path) -> list[Path]:
    resolved = Path(root).expanduser().resolve()
    if resolved.is_file():
        if resolved.suffix.lower() == ".bag":
            return [resolved]
        raise ValueError(f"不是有效的 ROS 1 .bag 文件：{resolved.name}")
    files = [p for p in resolved.iterdir() if p.is_file() and p.suffix.lower() == ".bag"]
    if not files:
        for sub in sorted(resolved.iterdir(), key=lambda p: _natural_sort_key(p.name)):
            if sub.is_dir() and not sub.name.startswith("."):
                files.extend(p for p in sub.iterdir() if p.is_file() and p.suffix.lower() == ".bag")
    if not files:
        raise ValueError(f"目录 {resolved.name} 中未找到 ROS 1 .bag 文件")
    return sorted(files, key=lambda p: _natural_sort_key(p.relative_to(resolved).as_posix()))


# Re-exported codec helpers for backward compatibility
_ROS1_CODEC_EXPORTS = (
    _parse_bag_header_fields,
    _skip_std_header,
    _decode_ros1_numeric_msg,
    _decode_ros1_image_msg,
)


class Ros1BagFrameProvider:
    """Lazy single-frame reader seeking directly to uncompressed or bz2-chunked ROS 1 `.bag` offsets."""

    def __init__(self, bag_path: Path, msg_type: str, pointers: list[tuple[str, int, int, int, int]], *, width: int = 0, height: int = 0):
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
            if c_len < 0 or c_len > _MAX_BAG_CHUNK_BYTES:
                raise ValueError(f"ROS 1 Bag chunk 大小异常（{c_len} bytes）")
            with open(self.bag_path, "rb") as fh:
                fh.seek(c_off)
                raw_comp = fh.read(c_len)
            if comp == "bz2":
                chunk_buf = bz2.decompress(raw_comp)
                if len(chunk_buf) > _MAX_BAG_CHUNK_BYTES:
                    raise ValueError("ROS 1 Bag 解压后 chunk 超出安全上限")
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


def _read_bag_record_header(fh: Any) -> tuple[dict[str, bytes], int] | None:
    hlb = fh.read(4)
    if len(hlb) < 4:
        return None
    hlen = struct.unpack("<I", hlb)[0]
    if hlen > _MAX_BAG_HEADER_BYTES:
        raise ValueError(f"ROS 1 Bag 记录头长度异常（{hlen} bytes）")
    hdr = _parse_bag_header_fields(fh.read(hlen))
    dlb = fh.read(4)
    if len(dlb) < 4:
        return None
    return hdr, struct.unpack("<I", dlb)[0]


def _register_bag_conn(conns: dict[int, tuple[str, str]], hdr: dict[str, bytes], data: bytes | memoryview) -> None:
    if "conn" not in hdr:
        return
    cid = struct.unpack_from("<I", hdr["conn"], 0)[0]
    c_fields = _parse_bag_header_fields(data)
    topic = (hdr.get("topic") or c_fields.get("topic") or b"").decode("utf-8", errors="ignore")
    mtype = (c_fields.get("type") or b"").decode("utf-8", errors="ignore")
    if topic:
        conns[cid] = (topic, mtype)


def _scan_bag_tail_index(fh: Any, pos0: int, conns: dict[int, tuple[str, str]]) -> dict[str, Any] | None:
    first = _read_bag_record_header(fh)
    if first is None:
        return None
    hdr0, d_len = first
    fh.seek(d_len, 1)
    if hdr0.get("op") != b"\x03" or "index_pos" not in hdr0:
        return None
    idx_pos = struct.unpack("<Q", hdr0["index_pos"])[0]
    if idx_pos <= pos0:
        return None

    fh.seek(idx_pos)
    idx_counts: dict[int, int] = {}
    t_min_ns: int | None = None
    t_max_ns: int | None = None
    while (rec := _read_bag_record_header(fh)) is not None:
        hdr, dl = rec
        op = hdr.get("op", b"")
        if op == b"\x07":
            _register_bag_conn(conns, hdr, fh.read(dl))
        elif op == b"\x06":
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

    if not (conns and idx_counts):
        return None
    counts: dict[str, int] = {}
    for cid, (topic, _mt) in conns.items():
        counts[topic] = counts.get(topic, 0) + idx_counts.get(cid, 0)
    dur = ((t_max_ns - t_min_ns) * 1e-9) if (t_min_ns and t_max_ns and t_max_ns > t_min_ns) else 0.0
    return {"conns": conns, "counts": counts, "duration_s": dur}


def _scan_bag_chunk_payload(
    cbuf: memoryview,
    *,
    comp: str,
    chunk_file_off: int,
    chunk_len: int,
    conns: dict[int, tuple[str, str]],
    counts: dict[str, int],
    t_bounds: list[int | None],
    summary_only: bool,
    numeric_topics: set[str] | None,
    camera_topics: set[str] | None,
    num_msgs: dict[str, list[tuple[int, np.ndarray, list[str]]]],
    cam_ptrs: dict[str, list[tuple[int, tuple[str, int, int, int, int]]]],
) -> None:
    cpos, cend = 0, len(cbuf)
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
            _register_bag_conn(conns, ihdr, idata)
        elif iop == b"\x02" and "conn" in ihdr and "time" in ihdr:
            cid = struct.unpack_from("<I", ihdr["conn"], 0)[0]
            secs, nsecs = struct.unpack_from("<II", ihdr["time"], 0)
            ts_ns = int(secs) * 1_000_000_000 + int(nsecs)
            t_bounds[0] = ts_ns if t_bounds[0] is None else min(t_bounds[0], ts_ns)
            t_bounds[1] = ts_ns if t_bounds[1] is None else max(t_bounds[1], ts_ns)
            topic, mtype = conns.get(cid, ("", ""))
            if not topic:
                continue
            counts[topic] = counts.get(topic, 0) + 1
            if summary_only:
                continue
            if numeric_topics and topic in numeric_topics:
                vec, names = _decode_ros1_numeric_msg(idata, mtype)
                if vec is not None:
                    num_msgs[topic].append((ts_ns, vec, names))
            if camera_topics and topic in camera_topics:
                cam_ptrs[topic].append((ts_ns, (comp, chunk_file_off, chunk_len, idata_off, idl)))


def _scan_bag_structure(
    bag_path: Path,
    *,
    summary_only: bool,
    numeric_topics: set[str] | None = None,
    camera_topics: set[str] | None = None,
) -> dict[str, Any]:
    """Parse ROS 1 Bag v2.0 connections, counts, numeric vectors, and lazy camera pointers."""
    conns: dict[int, tuple[str, str]] = {}
    counts: dict[str, int] = {}
    t_bounds: list[int | None] = [None, None]
    num_msgs: dict[str, list[tuple[int, np.ndarray, list[str]]]] = {t: [] for t in (numeric_topics or set())}
    cam_ptrs: dict[str, list[tuple[int, tuple[str, int, int, int, int]]]] = {t: [] for t in (camera_topics or set())}

    with open(bag_path, "rb") as fh:
        if fh.read(len(_ROSBAG_V2_MAGIC)) != _ROSBAG_V2_MAGIC:
            raise ValueError(f"{bag_path.name} 不是标准 ROS 1 Bag V2.0 文件")

        if summary_only:
            fast_res = _scan_bag_tail_index(fh, fh.tell(), conns)
            if fast_res is not None:
                return fast_res
            fh.seek(len(_ROSBAG_V2_MAGIC))

        while (rec := _read_bag_record_header(fh)) is not None:
            hdr, dl = rec
            op = hdr.get("op", b"")
            if op == b"\x07":
                _register_bag_conn(conns, hdr, fh.read(dl))
            elif op == b"\x05":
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
                _scan_bag_chunk_payload(
                    cbuf,
                    comp=comp,
                    chunk_file_off=chunk_file_off,
                    chunk_len=dl,
                    conns=conns,
                    counts=counts,
                    t_bounds=t_bounds,
                    summary_only=summary_only,
                    numeric_topics=numeric_topics,
                    camera_topics=camera_topics,
                    num_msgs=num_msgs,
                    cam_ptrs=cam_ptrs,
                )
            else:
                fh.seek(dl, 1)

    t_min_ns, t_max_ns = t_bounds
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


def _parse_single_rosbag_payload(
    ep_idx: int,
    bag_file: Path,
    *,
    state_topic: str,
    action_topic: str,
    cam_topics: list[str],
    cam_map: dict[str, str],
    fps: float,
) -> tuple[int, dict[str, Any], list[str]]:
    """Scan and stack one ROS 1 `.bag` file into compact picklable arrays + camera pointer specs."""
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
    ep_names = list(s_sorted[0][2]) if s_sorted[0][2] else []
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

    cam_specs: dict[str, tuple[str, list[tuple[str, int, int, int, int]], int, int]] = {}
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
        prov_tmp = Ros1BagFrameProvider(bag_file, mtype, aligned_ptrs)
        try:
            rgb0 = prov_tmp.get_rgb(0)
            w, h = int(rgb0.shape[1]), int(rgb0.shape[0])
        except Exception:
            w, h = 0, 0
        cam_specs[cname] = (mtype, aligned_ptrs, w, h)
        cam_meta[cname] = {"width": w, "height": h, "fps": fps, "codec": prov_tmp.codec, "missing": False}

    return ep_idx, {
        "episode_index": ep_idx,
        "task": bag_file.stem,
        "state": state_mat,
        "action": action_mat,
        "timestamps": ts_arr,
        "n_frames": len(s_sorted),
        "cam_specs": cam_specs,
        "camera_meta": cam_meta,
    }, ep_names


def _rosbag_file_worker(
    args: tuple[int, str, str, str, list[str], dict[str, str], float],
) -> tuple[int, dict[str, Any], list[str]]:
    """Top-level spawn-safe worker returning compact stacked arrays for one `.bag` file."""
    ep_idx, file_str, state_topic, action_topic, cam_topics, cam_map, fps = args
    return _parse_single_rosbag_payload(
        ep_idx, Path(file_str),
        state_topic=state_topic, action_topic=action_topic,
        cam_topics=cam_topics, cam_map=cam_map, fps=fps,
    )


def _scan_rosbag_files(
    files: list[Path],
    *,
    state_topic: str,
    action_topic: str,
    cam_topics: list[str],
    cam_map: dict[str, str],
    fps: float,
    progress_cb: Callable[[int, int, str], None] | None,
) -> list[tuple[int, dict[str, Any], list[str]]]:
    """Parse all `.bag` files in parallel across processes when size-gated, preserving order."""
    mp_workers = select_ingest_process_workers(files)
    if mp_workers > 1:
        tasks = [
            (idx, str(fp), state_topic, action_topic, cam_topics, cam_map, fps)
            for idx, fp in enumerate(files)
        ]
        try:
            ordered: list[tuple[int, dict[str, Any], list[str]] | None] = [None] * len(files)
            done = 0
            with ProcessPoolExecutor(max_workers=mp_workers, mp_context=mp.get_context("spawn")) as pool:
                futs = {pool.submit(_rosbag_file_worker, t): t[0] for t in tasks}
                for fut in as_completed(futs):
                    ep_idx, payload, ep_names = fut.result()
                    ordered[ep_idx] = (ep_idx, payload, ep_names)
                    done += 1
                    if progress_cb is not None:
                        progress_cb(done, len(files), files[ep_idx].name)
            return [item for item in ordered if item is not None]
        except Exception as mp_exc:
            get_studio_logger(__name__).debug("ROS1 bag multiprocess scan fallback: %s", mp_exc)

    results: list[tuple[int, dict[str, Any], list[str]]] = []
    for ep_idx, bag_file in enumerate(files):
        if progress_cb is not None:
            progress_cb(ep_idx + 1, len(files), bag_file.name)
        results.append(
            _parse_single_rosbag_payload(
                ep_idx, bag_file,
                state_topic=state_topic, action_topic=action_topic,
                cam_topics=cam_topics, cam_map=cam_map, fps=fps,
            )
        )
    return results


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

    cam_map: dict[str, str] = {}
    used_cams: set[str] = set()
    for t in cam_topics:
        base_c = _topic_to_cam_name(t)
        cand_c = base_c
        suffix = 2
        while cand_c in used_cams:
            cand_c = f"{base_c}_{suffix}"
            suffix += 1
        used_cams.add(cand_c)
        cam_map[t] = cand_c
    cameras = [cam_map[t] for t in cam_topics]
    episodes_loaded: list[dict[str, Any]] = []
    discovered_names: list[str] = []

    parsed_all = _scan_rosbag_files(
        files,
        state_topic=state_topic,
        action_topic=action_topic,
        cam_topics=cam_topics,
        cam_map=cam_map,
        fps=fps,
        progress_cb=progress_cb,
    )

    for ep_idx, payload, ep_names in parsed_all:
        if ep_names and not discovered_names:
            discovered_names = ep_names
        bag_file = files[ep_idx]
        providers = {
            cname: Ros1BagFrameProvider(bag_file, mtype, aligned_ptrs, width=w, height=h)
            for cname, (mtype, aligned_ptrs, w, h) in payload["cam_specs"].items()
        }
        episodes_loaded.append({
            "episode_index": ep_idx,
            "task": payload["task"],
            "state": payload["state"],
            "action": payload["action"],
            "timestamps": payload["timestamps"],
            "frame_indices": np.arange(int(payload["n_frames"]), dtype=np.int64),
            "frame_providers": providers,
            "camera_meta": payload["camera_meta"],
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
