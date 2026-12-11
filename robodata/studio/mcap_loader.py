"""Pure-Python ROS 2 MCAP lazy frame provider, topic sniffer, and dataset loader."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
from pathlib import Path
import re
import threading
from typing import Any

import numpy as np

from .export_parallel import select_ingest_process_workers
from .formats_common import (
    _bytes_to_rgb,
    _get_mcap,
    _natural_sort_key,
    _rgb_to_jpeg,
)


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
        make_reader, DecoderFactory = _get_mcap()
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
        raw_bytes = bytes(ros_msg.data)
        if enc in ("16uc1", "mono16"):
            arr16 = np.frombuffer(raw_bytes, dtype=np.uint16)
            if h <= 0 or w <= 0 or arr16.size < h * w:
                raise ValueError(f"ROS 16-bit Image 像素缓冲区长度不足（期望 >= {h * w}，实际 {arr16.size}）")
            depth = arr16[: h * w].reshape(h, w).astype(np.float32)
            hi = float(np.percentile(depth, 98)) if depth.size else 1.0
            norm = np.clip(depth * (255.0 / max(hi, 1.0)), 0, 255).astype(np.uint8)
            return np.stack([norm, norm, norm], axis=-1), None
        buf = np.frombuffer(raw_bytes, dtype=np.uint8)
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
    make_reader, _ = _get_mcap()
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


def _build_mcap_camera_map(cam_topics: list[str]) -> dict[str, str]:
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
    return cam_topic_to_name


def _nearest_ts_indices(src_ts: np.ndarray, target_ts: np.ndarray) -> np.ndarray:
    pos = np.clip(np.searchsorted(src_ts, target_ts), 0, len(src_ts) - 1)
    prev_pos = np.clip(pos - 1, 0, len(src_ts) - 1)
    choose_prev = np.abs(src_ts[prev_pos] - target_ts) < np.abs(src_ts[pos] - target_ts)
    return np.where(choose_prev, prev_pos, pos)


def _read_mcap_episode_streams(
    mcap_file: Path,
    *,
    numeric_topics: list[str],
    state_topic: str,
    action_topic: str,
    cam_topics: list[str],
    make_reader: Any,
    decoder_factory: Any,
) -> tuple[dict[str, Any], list[str]]:
    state_ts: list[int] = []
    state_vecs: list[np.ndarray] = []
    action_ts: list[int] = []
    action_vecs: list[np.ndarray] = []
    cam_log_times: dict[str, list[int]] = {t: [] for t in cam_topics}
    cam_schemas: dict[str, str] = {}
    cam_dims: dict[str, tuple[int, int]] = {}
    discovered_names: list[str] = []

    try:
        with mcap_file.open("rb") as stream:
            reader = make_reader(stream, decoder_factories=[decoder_factory()])
            for schema, channel, message, ros_msg in reader.iter_decoded_messages(topics=numeric_topics):
                vec, names = _extract_ros_vector(ros_msg, schema.name if schema else "")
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
            with mcap_file.open("rb") as stream:
                reader = make_reader(stream)
                for schema, channel, message in reader.iter_messages(topics=cam_topics):
                    cam_log_times[channel.topic].append(int(message.log_time))
                    if channel.topic not in cam_schemas and schema is not None:
                        cam_schemas[channel.topic] = schema.name
    except Exception as exc:
        raise ValueError(f"读取 MCAP 文件失败（{mcap_file.name}）：{exc}") from exc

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

    return {
        "state_ts": state_ts,
        "state_vecs": state_vecs,
        "action_ts": action_ts,
        "action_vecs": action_vecs,
        "cam_log_times": cam_log_times,
        "cam_schemas": cam_schemas,
        "cam_dims": cam_dims,
    }, discovered_names


def _assemble_mcap_episode_payload(
    ep_idx: int,
    mcap_file: Path,
    streams: dict[str, Any],
    *,
    state_topic: str,
    action_topic: str,
    cam_topics: list[str],
    cam_topic_to_name: dict[str, str],
    fps: float,
) -> dict[str, Any]:
    """Assemble compact picklable episode arrays and camera pointer specs (zero Lock objects)."""
    state_vecs: list[np.ndarray] = streams["state_vecs"]
    if not state_vecs:
        raise ValueError(f"{mcap_file.name} 中 Topic {state_topic} 没有可解码数值消息")

    primary_dim = int(state_vecs[0].size)
    paired_state = sorted(
        [(t, v) for t, v in zip(streams["state_ts"], state_vecs) if int(v.size) == primary_dim],
        key=lambda x: x[0],
    )
    state_ts = [p[0] for p in paired_state]
    state_mat = np.vstack([p[1] for p in paired_state]).astype(np.float32)
    n_frames = len(paired_state)
    t0_ns = state_ts[0]
    ts_arr = np.asarray([(t - t0_ns) * 1e-9 for t in state_ts], dtype=np.float64)
    s_ts_np = np.asarray(state_ts, dtype=np.int64)

    action_vecs: list[np.ndarray] = streams["action_vecs"]
    if action_topic == state_topic or not action_vecs:
        action_mat = state_mat.copy()
    else:
        act_dim = int(action_vecs[0].size)
        paired_act = sorted(
            [(t, v) for t, v in zip(streams["action_ts"], action_vecs) if int(v.size) == act_dim],
            key=lambda x: x[0],
        )
        a_ts_np = np.asarray([p[0] for p in paired_act], dtype=np.int64)
        aligned_idx = _nearest_ts_indices(a_ts_np, s_ts_np)
        action_mat = np.vstack([paired_act[int(i)][1] for i in aligned_idx]).astype(np.float32)

    cam_specs: dict[str, tuple[str, str, list[int], int, int]] = {}
    cam_meta: dict[str, dict[str, Any]] = {}
    for topic in cam_topics:
        cname = cam_topic_to_name[topic]
        raw_cam_ts = streams["cam_log_times"][topic]
        if not raw_cam_ts:
            cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            continue
        aligned_idx = _nearest_ts_indices(np.asarray(raw_cam_ts, dtype=np.int64), s_ts_np)
        aligned_cam_ts = [raw_cam_ts[int(i)] for i in aligned_idx]
        w, h = streams["cam_dims"].get(topic, (0, 0))
        schema_name = streams["cam_schemas"].get(topic, "")
        cam_specs[cname] = (topic, schema_name, aligned_cam_ts, w, h)
        cam_meta[cname] = {
            "width": w,
            "height": h,
            "fps": fps,
            "codec": "jpeg" if "CompressedImage" in schema_name else "raw_rgb",
            "missing": False,
        }

    return {
        "episode_index": ep_idx,
        "task": mcap_file.stem,
        "state": state_mat,
        "action": action_mat,
        "timestamps": ts_arr,
        "n_frames": n_frames,
        "cam_specs": cam_specs,
        "camera_meta": cam_meta,
    }


def _hydrate_mcap_episode(mcap_file: Path, payload: dict[str, Any]) -> dict[str, Any]:
    providers = {
        cname: McapFrameProvider(mcap_file, topic, schema_name, aligned_cam_ts, width=w, height=h)
        for cname, (topic, schema_name, aligned_cam_ts, w, h) in payload["cam_specs"].items()
    }
    return {
        "episode_index": payload["episode_index"],
        "task": payload["task"],
        "state": payload["state"],
        "action": payload["action"],
        "timestamps": payload["timestamps"],
        "frame_indices": np.arange(int(payload["n_frames"]), dtype=np.int64),
        "frame_providers": providers,
        "camera_meta": payload["camera_meta"],
    }


def _mcap_file_worker(
    args: tuple[int, str, list[str], str, str, list[str], dict[str, str], float],
) -> tuple[int, dict[str, Any], list[str]]:
    """Top-level spawn-safe worker returning compact stacked NumPy arrays (no per-msg IPC overhead)."""
    ep_idx, file_str, numeric_topics, state_topic, action_topic, cam_topics, cam_topic_to_name, fps = args
    make_reader, DecoderFactory = _get_mcap()
    mcap_file = Path(file_str)
    streams, ep_names = _read_mcap_episode_streams(
        mcap_file,
        numeric_topics=numeric_topics,
        state_topic=state_topic,
        action_topic=action_topic,
        cam_topics=cam_topics,
        make_reader=make_reader,
        decoder_factory=DecoderFactory,
    )
    payload = _assemble_mcap_episode_payload(
        ep_idx, mcap_file, streams,
        state_topic=state_topic, action_topic=action_topic,
        cam_topics=cam_topics, cam_topic_to_name=cam_topic_to_name, fps=fps,
    )
    return ep_idx, payload, ep_names


def load_mcap_dataset(root: Path, mapping: dict[str, Any]) -> dict[str, Any]:
    """Decode numeric topics & build lazy chunk-indexed McapFrameProviders for every .mcap file."""
    make_reader, DecoderFactory = _get_mcap()
    files = _discover_mcap_files(root)
    state_topic = str(mapping.get("state_key") or "").strip()
    action_topic = str(mapping.get("action_key") or state_topic).strip()
    cam_topics: list[str] = [str(k) for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    fps = float(mapping.get("fps") or 20.0)
    if not state_topic:
        raise ValueError("请指定状态 Topic (state_key)")

    cam_topic_to_name = _build_mcap_camera_map(cam_topics)
    cameras = [cam_topic_to_name[t] for t in cam_topics]
    numeric_topics = sorted({state_topic, action_topic})
    episodes_loaded: list[dict[str, Any]] = []
    discovered_names: list[str] = []

    raw_results: list[tuple[int, dict[str, Any], list[str]]] | None = None
    mp_workers = select_ingest_process_workers(files)
    if mp_workers > 1:
        tasks = [
            (ep_idx, str(mcap_file), numeric_topics, state_topic, action_topic, cam_topics, cam_topic_to_name, fps)
            for ep_idx, mcap_file in enumerate(files)
        ]
        try:
            with ProcessPoolExecutor(max_workers=mp_workers, mp_context=mp.get_context("spawn")) as pool:
                raw_results = list(pool.map(_mcap_file_worker, tasks))
        except Exception:
            raw_results = None

    if raw_results is None:
        raw_results = []
        for ep_idx, mcap_file in enumerate(files):
            streams, ep_names = _read_mcap_episode_streams(
                mcap_file,
                numeric_topics=numeric_topics,
                state_topic=state_topic,
                action_topic=action_topic,
                cam_topics=cam_topics,
                make_reader=make_reader,
                decoder_factory=DecoderFactory,
            )
            payload = _assemble_mcap_episode_payload(
                ep_idx, mcap_file, streams,
                state_topic=state_topic, action_topic=action_topic,
                cam_topics=cam_topics, cam_topic_to_name=cam_topic_to_name, fps=fps,
            )
            raw_results.append((ep_idx, payload, ep_names))

    for ep_idx, payload, ep_names in raw_results:
        if ep_names and not discovered_names:
            discovered_names = ep_names
        episodes_loaded.append(_hydrate_mcap_episode(files[ep_idx], payload))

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
