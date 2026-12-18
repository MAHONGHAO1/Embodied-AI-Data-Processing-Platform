"""Nested ROS 2 MCAP discovery, dual-arm multi-topic preset sniffing, and clock-aligned assembly."""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any

import numpy as np

from .formats_common import _natural_sort_key

_ACTION_TOKENS = ("target", "cmd", "command", "leader", "action", "ctrl")
_STATE_TOKENS = ("feedback", "joint_state", "puppet", "follower", "state", "qpos", "obs")
_HIGH_RATE_RATIO = 2.0


def _list_direct_mcaps(directory: Path) -> list[Path]:
    try:
        with os.scandir(directory) as sit:
            found = [
                Path(entry.path)
                for entry in sit
                if entry.is_file(follow_symlinks=True) and entry.name.lower().endswith(".mcap")
            ]
    except OSError:
        return []
    found.sort(key=lambda p: _natural_sort_key(p.name))
    return found


def _list_child_dirs(directory: Path) -> list[Path]:
    try:
        with os.scandir(directory) as sit:
            dirs = [
                Path(entry.path)
                for entry in sit
                if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=True)
            ]
    except OSError:
        return []
    dirs.sort(key=lambda p: _natural_sort_key(p.name))
    return dirs


def discover_mcap_files(root: Path) -> list[Path]:
    """Discover `.mcap` files at root, 1 level (`ep/*.mcap`), or 2 levels (`ep/recording/*.mcap`)."""
    resolved = Path(root).expanduser().resolve()
    if resolved.is_file():
        return [resolved]
    files = _list_direct_mcaps(resolved)
    if files:
        return files
    nested: list[Path] = []
    for child in _list_child_dirs(resolved):
        sub_mcaps = _list_direct_mcaps(child)
        if sub_mcaps:
            nested.extend(sub_mcaps)
            continue
        for grandchild in _list_child_dirs(child):
            nested.extend(_list_direct_mcaps(grandchild))
    if not nested:
        raise ValueError(f"目录 {resolved.name} 中未找到 .mcap 文件")
    return nested


def _topic_short_prefix(topic: str) -> str:
    parts = [p for p in topic.strip("/").split("/") if p]
    tail = parts[-1] if parts else "ch"
    cleaned = re.sub(r"^(?:feedback_|target_joint_state_|target_position_|target_)", "", tail, flags=re.I)
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", cleaned).strip("_")
    return cleaned or "ch"


def _side_order_key(topic: str) -> tuple[int, int, str]:
    low = topic.lower()
    side = 0 if "left" in low else (1 if "right" in low else 2)
    role = 0 if "arm" in low else (1 if ("grip" in low or "hand" in low) else 2)
    return (side, role, low)


def _select_dual_arm_group(candidates: list[dict[str, Any]]) -> list[str]:
    """Return ordered left+right topic group if candidates form a dual-arm set, else empty."""
    left_c = [c["key"] for c in candidates if "left" in c["key"].lower()]
    right_c = [c["key"] for c in candidates if "right" in c["key"].lower()]
    if not (left_c and right_c):
        return []
    combined = sorted(set(left_c + right_c), key=_side_order_key)
    return combined if len(combined) >= 2 else []


def infer_mcap_mapping(
    numeric: list[dict[str, Any]],
    images: list[dict[str, Any]],
    duration_s: float,
) -> dict[str, Any]:
    """Infer single- or dual-arm multi-topic mapping, preset name, clock_mode, and FPS."""
    action_cands = [c for c in numeric if any(tok in c["key"].lower() for tok in _ACTION_TOKENS)]
    action_set = {c["key"] for c in action_cands}
    state_cands = [
        c for c in numeric
        if c["key"] not in action_set and any(tok in c["key"].lower() for tok in _STATE_TOKENS)
    ]

    dual_state = _select_dual_arm_group(state_cands)
    dual_action = _select_dual_arm_group(action_cands)
    is_dual = len(dual_state) >= 2

    if is_dual:
        state_keys = dual_state
        action_keys = dual_action if len(dual_action) >= 2 else list(dual_state)
        preset = "dual_arm_mcap"
        confident = bool(images)
    else:
        s_key = state_cands[0]["key"] if state_cands else (numeric[0]["key"] if numeric else "")
        a_key = action_cands[0]["key"] if action_cands else (
            next((c["key"] for c in numeric if c["key"] != s_key), s_key) if numeric else ""
        )
        state_keys = [s_key] if s_key else []
        action_keys = [a_key] if a_key else list(state_keys)
        preset = "ros2_mcap" if (state_cands and action_cands and s_key != a_key and images) else "custom_mcap"
        confident = preset == "ros2_mcap"

    length_by_key = {c["key"]: int(c.get("length") or 0) for c in numeric}
    primary_state_len = length_by_key.get(state_keys[0], 0) if state_keys else 0
    primary_cam_len = int(images[0].get("length") or 0) if images else 0

    if images and primary_cam_len >= 2 and primary_state_len > int(primary_cam_len * _HIGH_RATE_RATIO):
        clock_mode = "camera"
        ref_count = primary_cam_len
    else:
        clock_mode = "state"
        ref_count = primary_state_len

    est_fps = 20.0
    if duration_s > 0.1 and ref_count > 2:
        est_fps = round(max(1.0, min(120.0, (ref_count - 1) / duration_s)), 1)

    return {
        "preset": preset,
        "confident": confident,
        "suggested_mapping": {
            "state_key": state_keys[0] if state_keys else None,
            "action_key": action_keys[0] if action_keys else None,
            "state_keys": state_keys,
            "action_keys": action_keys,
            "camera_keys": [img["key"] for img in images],
            "clock_mode": clock_mode,
            "timestamp_key": None,
            "fps": est_fps,
        },
    }


def resolve_mcap_topic_lists(mapping: dict[str, Any]) -> tuple[list[str], list[str], list[str], str]:
    """Normalize legacy single-topic and new multi-topic MCAP mapping fields."""
    raw_s = mapping.get("state_keys")
    state_keys = [str(k).strip() for k in raw_s if str(k).strip()] if isinstance(raw_s, list) else []
    if not state_keys:
        single_s = str(mapping.get("state_key") or "").strip()
        if single_s:
            state_keys = [single_s]
    if not state_keys:
        raise ValueError("请指定至少一个状态 Topic (state_key / state_keys)")

    raw_a = mapping.get("action_keys")
    action_keys = [str(k).strip() for k in raw_a if str(k).strip()] if isinstance(raw_a, list) else []
    if not action_keys:
        single_a = str(mapping.get("action_key") or "").strip()
        action_keys = [single_a] if single_a else list(state_keys)

    cam_keys = [str(k).strip() for k in (mapping.get("camera_keys") or []) if str(k).strip()]
    clock_mode = str(mapping.get("clock_mode") or "auto").strip().lower()
    if clock_mode not in {"auto", "camera", "state"}:
        clock_mode = "auto"
    return state_keys, action_keys, cam_keys, clock_mode


def _nearest_ts_indices(src_ts: np.ndarray, target_ts: np.ndarray) -> np.ndarray:
    pos = np.clip(np.searchsorted(src_ts, target_ts), 0, len(src_ts) - 1)
    prev_pos = np.clip(pos - 1, 0, len(src_ts) - 1)
    choose_prev = np.abs(src_ts[prev_pos] - target_ts) < np.abs(src_ts[pos] - target_ts)
    return np.where(choose_prev, prev_pos, pos)


def _align_topic_group(
    topics: list[str],
    topic_streams: dict[str, tuple[list[int], list[np.ndarray], list[str]]],
    ref_ts_np: np.ndarray,
    *,
    file_name: str,
) -> tuple[np.ndarray, list[str]]:
    """Align and horizontally concatenate one or more numeric ROS 2 topics onto `ref_ts_np`."""
    blocks: list[np.ndarray] = []
    names_out: list[str] = []
    multi = len(topics) > 1
    for topic in topics:
        ts_list, vec_list, raw_names = topic_streams.get(topic, ([], [], []))
        if not vec_list:
            raise ValueError(f"{file_name} 中 Topic {topic} 没有可解码数值消息")
        dim = int(vec_list[0].size)
        paired = sorted(
            [(t, v) for t, v in zip(ts_list, vec_list) if int(v.size) == dim],
            key=lambda x: x[0],
        )
        t_np = np.asarray([p[0] for p in paired], dtype=np.int64)
        aligned_idx = _nearest_ts_indices(t_np, ref_ts_np)
        block = np.vstack([paired[int(i)][1] for i in aligned_idx]).astype(np.float32)
        blocks.append(block)
        prefix = _topic_short_prefix(topic)
        if raw_names and len(raw_names) == dim:
            names_out.extend([f"{prefix}/{n}" if multi else n for n in raw_names])
        else:
            names_out.extend([f"{prefix}_{i}" if multi else f"joint_{i}" for i in range(dim)])
    mat = blocks[0] if len(blocks) == 1 else np.ascontiguousarray(np.hstack(blocks), dtype=np.float32)
    return mat, names_out


def assemble_multi_topic_mcap_payload(
    ep_idx: int,
    mcap_file: Path,
    streams: dict[str, Any],
    *,
    state_topics: list[str],
    action_topics: list[str],
    cam_topics: list[str],
    cam_topic_to_name: dict[str, str],
    clock_mode: str,
    fps: float,
) -> tuple[dict[str, Any], list[str]]:
    """Align multi-topic state/action/cameras to the resolved reference clock and stack compact arrays."""
    topic_streams: dict[str, tuple[list[int], list[np.ndarray], list[str]]] = streams["topic_streams"]
    primary_state_ts, primary_state_vecs, _ = topic_streams.get(state_topics[0], ([], [], []))
    if not primary_state_vecs:
        raise ValueError(f"{mcap_file.name} 中 Topic {state_topics[0]} 没有可解码数值消息")

    primary_cam_ts = next((streams["cam_log_times"][t] for t in cam_topics if streams["cam_log_times"].get(t)), [])
    use_cam_clock = bool(
        primary_cam_ts
        and len(primary_cam_ts) >= 2
        and (
            clock_mode == "camera"
            or (clock_mode == "auto" and len(primary_state_ts) > int(len(primary_cam_ts) * _HIGH_RATE_RATIO))
        )
    )
    ref_ts = sorted(primary_cam_ts) if use_cam_clock else sorted(primary_state_ts)
    ref_ts_np = np.asarray(ref_ts, dtype=np.int64)
    ts_arr = np.asarray((ref_ts_np - ref_ts_np[0]) * 1e-9, dtype=np.float64)

    state_mat, feature_names = _align_topic_group(state_topics, topic_streams, ref_ts_np, file_name=mcap_file.name)
    if action_topics == state_topics:
        action_mat = state_mat.copy()
    else:
        try:
            action_mat, _ = _align_topic_group(action_topics, topic_streams, ref_ts_np, file_name=mcap_file.name)
        except ValueError:
            action_mat = state_mat.copy()

    cam_specs: dict[str, tuple[str, str, list[int], int, int]] = {}
    cam_meta: dict[str, dict[str, Any]] = {}
    for topic in cam_topics:
        cname = cam_topic_to_name[topic]
        raw_cam_ts = streams["cam_log_times"].get(topic) or []
        if not raw_cam_ts:
            cam_meta[cname] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            continue
        aligned_idx = _nearest_ts_indices(np.asarray(raw_cam_ts, dtype=np.int64), ref_ts_np)
        aligned_cam_ts = [raw_cam_ts[int(i)] for i in aligned_idx]
        w, h = streams["cam_dims"].get(topic, (0, 0))
        schema_name = streams["cam_schemas"].get(topic, "")
        cam_specs[cname] = (topic, schema_name, aligned_cam_ts, w, h)
        cam_meta[cname] = {
            "width": w, "height": h, "fps": fps,
            "codec": "jpeg" if "CompressedImage" in schema_name else "raw_rgb",
            "missing": False,
        }

    return {
        "episode_index": ep_idx,
        "task": mcap_file.stem,
        "state": state_mat,
        "action": action_mat,
        "timestamps": ts_arr,
        "n_frames": int(ref_ts_np.size),
        "cam_specs": cam_specs,
        "camera_meta": cam_meta,
    }, feature_names
