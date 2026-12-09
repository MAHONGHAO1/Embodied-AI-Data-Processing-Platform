"""Pure-Python read-only RLDS (Open X-Embodiment TFRecord) sniffer, lazy frame provider, and loader.

Zero TensorFlow / protobuf package dependency required: parses TFRecord framing and
`tensorflow.core.example.Example` wire format directly in pure Python + NumPy.
Supports both episode-level OXE/TFDS records (`steps/observation/...`, `steps/action`)
and flat step-stream TFRecords delimited by `is_first` / `is_last` / `episode_index`.
"""

from __future__ import annotations

from collections import OrderedDict
import gzip
from pathlib import Path
import re
import struct
import threading
from typing import Any, Callable

import numpy as np

from .formats_common import (
    _bytes_to_rgb,
    _natural_sort_key,
    _normalize_per_frame_timestamps,
    _rgb_to_jpeg,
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


# ---------- Minimal pure-Python protobuf wire decoder for tf.train.Example ----------

def _read_varint(buf: memoryview | bytes, pos: int, end: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < end:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValueError("Protobuf varint overflow")
    raise ValueError("Truncated protobuf varint")


def _decode_signed_varint64(val: int) -> int:
    return val - (1 << 64) if (val & (1 << 63)) else val


def _parse_feature_value(
    buf: memoryview,
    start: int,
    end: int,
    *,
    file_path: Path | None,
    file_base_offset: int | None,
) -> tuple[str, Any]:
    """Parse `tensorflow.core.example.Feature` into ('bytes'|'float'|'int64', values)."""
    pos = start
    while pos < end:
        tag, pos = _read_varint(buf, pos, end)
        field_no = tag >> 3
        wire_type = tag & 0x07
        if wire_type != 2:
            pos = _skip_wire(buf, pos, end, wire_type)
            continue
        sub_len, pos = _read_varint(buf, pos, end)
        sub_end = pos + sub_len
        if field_no == 1:  # BytesList
            items: list[bytes | tuple[Path, int, int]] = []
            p2 = pos
            while p2 < sub_end:
                t2, p2 = _read_varint(buf, p2, sub_end)
                if (t2 >> 3) == 1 and (t2 & 0x07) == 2:
                    blen, p2 = _read_varint(buf, p2, sub_end)
                    b_end = p2 + blen
                    is_img = (
                        blen >= 4
                        and ((buf[p2] == 0xFF and buf[p2 + 1] == 0xD8) or bytes(buf[p2 : p2 + 4]) == b"\x89PNG")
                    )
                    if is_img and file_path is not None and file_base_offset is not None:
                        items.append((file_path, file_base_offset + p2, blen))
                    else:
                        items.append(bytes(buf[p2:b_end]))
                    p2 = b_end
                else:
                    p2 = _skip_wire(buf, p2, sub_end, t2 & 0x07)
            return "bytes", items
        if field_no == 2:  # FloatList
            floats: list[float] = []
            p2 = pos
            while p2 < sub_end:
                t2, p2 = _read_varint(buf, p2, sub_end)
                wt2 = t2 & 0x07
                if (t2 >> 3) == 1 and wt2 == 2:
                    plen, p2 = _read_varint(buf, p2, sub_end)
                    arr = np.frombuffer(buf[p2 : p2 + plen], dtype="<f4").astype(np.float32, copy=True)
                    p2 += plen
                    if not floats and p2 >= sub_end:
                        return "float", arr
                    floats.extend(arr.tolist())
                elif (t2 >> 3) == 1 and wt2 == 5:
                    floats.append(struct.unpack_from("<f", buf, p2)[0])
                    p2 += 4
                else:
                    p2 = _skip_wire(buf, p2, sub_end, wt2)
            return "float", np.asarray(floats, dtype=np.float32)
        if field_no == 3:  # Int64List
            ints: list[int] = []
            p2 = pos
            while p2 < sub_end:
                t2, p2 = _read_varint(buf, p2, sub_end)
                wt2 = t2 & 0x07
                if (t2 >> 3) == 1 and wt2 == 2:
                    plen, p2 = _read_varint(buf, p2, sub_end)
                    pend = p2 + plen
                    while p2 < pend:
                        v, p2 = _read_varint(buf, p2, pend)
                        ints.append(_decode_signed_varint64(v))
                elif (t2 >> 3) == 1 and wt2 == 0:
                    v, p2 = _read_varint(buf, p2, sub_end)
                    ints.append(_decode_signed_varint64(v))
                else:
                    p2 = _skip_wire(buf, p2, sub_end, wt2)
            return "int64", np.asarray(ints, dtype=np.int64)
        pos = sub_end
    return "empty", []


def _skip_wire(buf: memoryview, pos: int, end: int, wire_type: int) -> int:
    if wire_type == 0:
        _, pos = _read_varint(buf, pos, end)
        return pos
    if wire_type == 1:
        return pos + 8
    if wire_type == 2:
        ln, pos = _read_varint(buf, pos, end)
        return pos + ln
    if wire_type == 5:
        return pos + 4
    raise ValueError(f"Unsupported protobuf wire_type={wire_type}")


def parse_tf_example(
    payload: bytes | memoryview,
    *,
    file_path: Path | None = None,
    file_base_offset: int | None = None,
) -> dict[str, tuple[str, Any]]:
    """Decode `tf.train.Example` bytes into `{key: (kind, values)}`."""
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    end = len(mv)
    pos = 0
    out: dict[str, tuple[str, Any]] = {}
    while pos < end:
        tag, pos = _read_varint(mv, pos, end)
        if (tag >> 3) == 1 and (tag & 0x07) == 2:  # Example.features
            flen, pos = _read_varint(mv, pos, end)
            fend = pos + flen
            p2 = pos
            while p2 < fend:
                t2, p2 = _read_varint(mv, p2, fend)
                if (t2 >> 3) == 1 and (t2 & 0x07) == 2:  # Features.feature map entry
                    elen, p2 = _read_varint(mv, p2, fend)
                    eend = p2 + elen
                    key = ""
                    val: tuple[str, Any] = ("empty", [])
                    p3 = p2
                    while p3 < eend:
                        t3, p3 = _read_varint(mv, p3, eend)
                        fn3, wt3 = t3 >> 3, t3 & 0x07
                        if fn3 == 1 and wt3 == 2:
                            klen, p3 = _read_varint(mv, p3, eend)
                            key = bytes(mv[p3 : p3 + klen]).decode("utf-8", errors="replace")
                            p3 += klen
                        elif fn3 == 2 and wt3 == 2:
                            vlen, p3 = _read_varint(mv, p3, eend)
                            val = _parse_feature_value(
                                mv, p3, p3 + vlen, file_path=file_path, file_base_offset=file_base_offset
                            )
                            p3 += vlen
                        else:
                            p3 = _skip_wire(mv, p3, eend, wt3)
                    if key:
                        out[key] = val
                    p2 = eend
                else:
                    p2 = _skip_wire(mv, p2, fend, t2 & 0x07)
            pos = fend
        else:
            pos = _skip_wire(mv, pos, end, tag & 0x07)
    return out


def iter_tfrecord_examples(shard_path: Path, *, max_records: int | None = None):
    """Yield `(parsed_features, payload_file_offset_or_None)` from `.tfrecord` or `.tfrecord.gz`."""
    is_gz = shard_path.name.lower().endswith(".gz")
    opener = gzip.open if is_gz else open
    count = 0
    with opener(shard_path, "rb") as fh:
        while True:
            if max_records is not None and count >= max_records:
                break
            hdr = fh.read(12)
            if not hdr:
                break
            if len(hdr) < 12:
                raise ValueError(f"TFRecord 记录头截断：{shard_path.name}")
            rec_len, _len_crc = struct.unpack("<QI", hdr)
            payload_offset = None if is_gz else fh.tell()
            payload = fh.read(rec_len)
            crc_tail = fh.read(4)
            if len(payload) < rec_len or len(crc_tail) < 4:
                raise ValueError(f"TFRecord 数据负载截断：{shard_path.name}")
            parsed = parse_tf_example(
                payload,
                file_path=None if is_gz else shard_path,
                file_base_offset=payload_offset,
            )
            count += 1
            yield parsed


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

    cam_map: dict[str, str] = {}
    used_cams: set[str] = set()
    for k in cam_keys:
        base = _cam_name_from_rlds_key(k)
        cand = base
        idx = 2
        while cand in used_cams:
            cand = f"{base}_{idx}"
            idx += 1
        used_cams.add(cand)
        cam_map[k] = cand
    cameras = [cam_map[k] for k in cam_keys]
    raw_episodes: list[tuple[str, np.ndarray, np.ndarray, np.ndarray | None, dict[str, list[Any]]]] = []

    step_buf_s: list[np.ndarray] = []
    step_buf_a: list[np.ndarray] = []
    step_buf_ts: list[float] = []
    step_buf_cams: dict[str, list[Any]] = {k: [] for k in cam_keys}
    step_task = meta_dir.name

    def _flush_step_episode() -> None:
        nonlocal step_buf_s, step_buf_a, step_buf_ts, step_buf_cams, step_task
        if not step_buf_s:
            return
        s_mat = np.vstack(step_buf_s).astype(np.float32)
        a_mat = np.vstack(step_buf_a).astype(np.float32) if step_buf_a else s_mat.copy()
        ts_np = np.asarray(step_buf_ts, dtype=np.float64) if len(step_buf_ts) == len(step_buf_s) else None
        raw_episodes.append((step_task, s_mat, a_mat, ts_np, step_buf_cams))
        step_buf_s, step_buf_a, step_buf_ts = [], [], []
        step_buf_cams = {k: [] for k in cam_keys}
        step_task = meta_dir.name

    for shard_idx, shard in enumerate(shards, start=1):
        if progress_cb is not None:
            progress_cb(shard_idx, len(shards), shard.name)
        for feat in iter_tfrecord_examples(shard):
            if max_episodes and len(raw_episodes) >= max_episodes:
                break
            is_ep = any(k.startswith("steps/") for k in feat) or _infer_episode_step_count(feat) > 1
            if is_ep:
                if state_key not in feat:
                    continue
                s_flat = np.asarray(feat[state_key][1], dtype=np.float32)
                t_len = _infer_episode_step_count(feat)
                if s_flat.size == 0 or t_len <= 0:
                    continue
                s_dim = max(1, s_flat.size // t_len)
                t_eff = s_flat.size // s_dim
                s_mat = s_flat[: t_eff * s_dim].reshape(t_eff, s_dim)
                if action_key in feat and len(feat[action_key][1]) >= t_eff:
                    a_flat = np.asarray(feat[action_key][1], dtype=np.float32)
                    a_dim = max(1, a_flat.size // t_eff)
                    a_mat = a_flat[: t_eff * a_dim].reshape(t_eff, a_dim)
                else:
                    a_mat = s_mat.copy()
                ts_np = None
                if ts_key and ts_key in feat and len(feat[ts_key][1]) >= t_eff:
                    ts_np = np.asarray(feat[ts_key][1][:t_eff], dtype=np.float64)
                c_lists = {ck: list(feat[ck][1]) if ck in feat else [] for ck in cam_keys}
                task_txt = _extract_language_task(feat, meta_dir.name)
                raw_episodes.append((task_txt, s_mat, a_mat, ts_np, c_lists))
            else:
                if state_key not in feat:
                    continue
                is_first = bool(feat.get("is_first", ("int64", [0]))[1][0]) if "is_first" in feat and len(feat["is_first"][1]) else False
                if is_first and step_buf_s:
                    _flush_step_episode()
                    if max_episodes and len(raw_episodes) >= max_episodes:
                        break
                step_task = _extract_language_task(feat, step_task)
                s_vec = np.asarray(feat[state_key][1], dtype=np.float32).reshape(1, -1)
                a_vec = (
                    np.asarray(feat[action_key][1], dtype=np.float32).reshape(1, -1)
                    if action_key in feat and len(feat[action_key][1]) > 0
                    else s_vec.copy()
                )
                step_buf_s.append(s_vec)
                step_buf_a.append(a_vec)
                if ts_key and ts_key in feat and len(feat[ts_key][1]) > 0:
                    step_buf_ts.append(float(feat[ts_key][1][0]))
                for ck in cam_keys:
                    if ck in feat and feat[ck][1]:
                        step_buf_cams[ck].append(feat[ck][1][0])
                is_end = any(
                    k in feat and len(feat[k][1]) and bool(feat[k][1][0])
                    for k in ("is_last", "is_terminal")
                )
                if is_end:
                    _flush_step_episode()
        if max_episodes and len(raw_episodes) >= max_episodes:
            break
    _flush_step_episode()
    if max_episodes:
        raw_episodes = raw_episodes[:max_episodes]
    if not raw_episodes:
        raise ValueError(f"未能从 RLDS 数据集 {Path(root).name} 解析出有效轨迹（请检查 state_key={state_key}）")

    episodes_loaded: list[dict[str, Any]] = []
    cam_wh_cache: dict[str, tuple[int, int]] = {}
    for ep_idx, (task_txt, s_mat, a_mat, ts_np, c_lists) in enumerate(raw_episodes):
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

        episodes_loaded.append({
            "episode_index": ep_idx,
            "task": task_txt,
            "state": s_mat,
            "action": a_mat,
            "timestamps": ts_arr,
            "frame_indices": np.arange(n_frames, dtype=np.int64),
            "frame_providers": providers,
            "camera_meta": cam_meta,
        })

    s_dim = int(episodes_loaded[0]["state"].shape[1])
    return {
        "format_version": "RLDS (OXE TFRecord)",
        "robot": f"RLDS ({meta_dir.name})",
        "fps": round(max(1.0, min(120.0, fps)), 2),
        "cameras": cameras,
        "feature_names": [f"state_{i}" for i in range(s_dim)],
        "episodes": episodes_loaded,
    }
