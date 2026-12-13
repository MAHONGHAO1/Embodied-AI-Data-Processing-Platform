"""Universal zero-copy HDF5 & ROS 2 MCAP facade, frame quality deep inspection, and re-exports.

Implementation is split by responsibility:
  - formats_common.py: format detection, mapping cache, RGB/JPEG helpers, timestamp normalization
  - hdf5_per_frame.py: per-frame HDF5 directory discovery, lazy provider, Parquet index cache
  - hdf5_loader.py:    episode-level HDF5 provider, schema sniffer, unified HDF5 loader
  - mcap_loader.py:    pure-Python ROS 2 MCAP provider, topic sniffer, dataset loader
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .formats_common import (
    FrameProvider,
    MissingFormatDependencyError,
    _bytes_to_rgb,
    _mapping_path,
    _natural_sort_key,
    _normalize_per_frame_timestamps,
    _normalize_rgb_frame,
    _require_h5py,
    _require_mcap,
    _rgb_to_jpeg,
    detect_local_format,
    load_saved_mapping,
    save_mapping,
)
from .hdf5_loader import (
    Hdf5FrameProvider,
    load_hdf5_dataset,
    probe_hdf5,
)
from .hdf5_per_frame import (
    PerFrameHdf5FrameProvider,
    _classify_single_frame_image_dataset,
    _discover_per_frame_hdf5_episodes,
    _extract_compressed_bytes,
    _is_single_frame_hdf5_file,
    _per_frame_index_fingerprint,
)
from .mcap_loader import (
    McapFrameProvider,
    _extract_ros_vector,
    load_mcap_dataset,
    probe_mcap,
)
from .metrics import STUDIO_RULE_LABELS
from .visual_qc import downsample_gray_64x36, evaluate_visual_sequence
from .rlds_loader import (
    RldsFrameProvider,
    is_tfrecord_filename,
    load_rlds_dataset,
    probe_rlds,
)
from .ros1_bag_loader import (
    Ros1BagFrameProvider,
    load_rosbag_dataset,
    probe_rosbag,
)

FRAME_NATIVE_FORMATS = frozenset({"hdf5", "mcap", "rlds", "rosbag"})

__all__ = [
    "FRAME_NATIVE_FORMATS",
    "FrameProvider",
    "Hdf5FrameProvider",
    "McapFrameProvider",
    "MissingFormatDependencyError",
    "PerFrameHdf5FrameProvider",
    "RldsFrameProvider",
    "Ros1BagFrameProvider",
    "_bytes_to_rgb",
    "_classify_single_frame_image_dataset",
    "_discover_per_frame_hdf5_episodes",
    "_extract_compressed_bytes",
    "_extract_ros_vector",
    "_is_single_frame_hdf5_file",
    "_mapping_path",
    "_natural_sort_key",
    "_normalize_per_frame_timestamps",
    "_normalize_rgb_frame",
    "_per_frame_index_fingerprint",
    "_require_h5py",
    "_require_mcap",
    "_rgb_to_jpeg",
    "detect_local_format",
    "inspect_frame_provider_deep",
    "is_tfrecord_filename",
    "load_frame_format",
    "load_hdf5_dataset",
    "load_mcap_dataset",
    "load_rlds_dataset",
    "load_rosbag_dataset",
    "load_saved_mapping",
    "probe_frame_format",
    "probe_hdf5",
    "probe_mcap",
    "probe_rlds",
    "probe_rosbag",
    "save_mapping",
]


def probe_frame_format(fmt: str, root: Path) -> dict[str, Any]:
    """Unified schema probe dispatcher across HDF5, ROS 2 MCAP, RLDS TFRecord, and ROS 1 .bag."""
    if fmt == "hdf5":
        return probe_hdf5(root)
    if fmt == "mcap":
        return probe_mcap(root)
    if fmt == "rlds":
        return probe_rlds(root)
    if fmt == "rosbag":
        return probe_rosbag(root)
    raise ValueError(f"不支持的数据集格式：{fmt}")


def load_frame_format(
    fmt: str,
    root: Path,
    mapping: dict[str, Any],
    *,
    max_episodes: int | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Unified read-only dataset loader across HDF5, ROS 2 MCAP, RLDS TFRecord, and ROS 1 .bag."""
    if fmt == "hdf5":
        return load_hdf5_dataset(root, mapping, max_episodes=max_episodes, progress_cb=progress_cb)
    if fmt == "mcap":
        return load_mcap_dataset(root, mapping, max_episodes=max_episodes, progress_cb=progress_cb)
    if fmt == "rlds":
        return load_rlds_dataset(root, mapping, max_episodes=max_episodes, progress_cb=progress_cb)
    if fmt == "rosbag":
        return load_rosbag_dataset(root, mapping, max_episodes=max_episodes, progress_cb=progress_cb)
    raise ValueError(f"不支持的数据集格式：{fmt}")


def inspect_frame_provider_deep(
    provider: FrameProvider,
    *,
    camera_name: str,
    expected_frames: int,
    fps: float,
    has_robot_motion: bool = True,
    state_matrix: np.ndarray | None = None,
    sample_count: int = 12,
    inspect_profile: str = "balanced",
) -> dict[str, Any]:
    """Stage-2 sparse 12-frame blackout, freeze & visual usability check for HDF5 / MCAP streams."""
    issues: list[dict[str, Any]] = []
    blackout_frames: list[int] = []
    freeze_runs: list[dict[str, Any]] = []
    blur_frames: list[int] = []
    exposure_frames: list[int] = []
    occlusion_frames: list[int] = []
    sharpness_median: float | None = None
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

    if expected_frames > 0 and (
        frame_count < expected_frames
        or abs(frame_count - expected_frames) > max(2, int(expected_frames * 0.03))
    ):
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
    decode_errors = 0
    first_err_idx: int | None = None
    first_err_msg: str = ""
    for idx in indices:
        try:
            rgb = provider.get_rgb(idx)
            gray_hi = np.asarray(
                Image.fromarray(rgb, mode="RGB").resize((320, 180)).convert("L"),
                dtype=np.float32,
            )
            sampled.append((int(idx), gray_hi))
        except Exception as exc:
            decode_errors += 1
            if first_err_idx is None:
                first_err_idx = int(idx)
                first_err_msg = str(exc)
            continue

    if n_samples > 0 and (len(sampled) == 0 or decode_errors * 2 >= n_samples):
        err_f = first_err_idx or 0
        issues.append({
            "rule": "video_decode",
            "label": STUDIO_RULE_LABELS["video_decode"],
            "severity": "error",
            "message": f"相机 {camera_name} 抽检解码失败（{decode_errors}/{n_samples} 帧失败，首个在第 {err_f} 帧：{first_err_msg[:120]}）",
            "frame_index": err_f,
            "timestamp": round(float(err_f / max(fps, 1.0)), 4),
            "evidence": {"camera": camera_name, "decode_errors": decode_errors, "sampled": n_samples},
        })
        if len(sampled) == 0:
            return {"issues": issues, "blackout_frames": [], "freeze_runs": [], "frame_count": frame_count}

    sampled_small = [(idx, downsample_gray_64x36(gray)) for idx, gray in sampled]
    for idx, gray in sampled_small:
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
            mad = float(np.mean(np.abs(sampled_small[i][1] - sampled_small[i - 1][1])))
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

    vis_res = evaluate_visual_sequence(sampled, camera_name=camera_name, fps=fps, profile=inspect_profile)
    issues.extend(vis_res["issues"])
    blur_frames = vis_res["blur_frames"]
    exposure_frames = vis_res["exposure_frames"]
    occlusion_frames = vis_res["occlusion_frames"]
    sharpness_median = vis_res["sharpness_median"]

    return {
        "issues": issues,
        "blackout_frames": blackout_frames,
        "freeze_runs": freeze_runs,
        "blur_frames": blur_frames,
        "exposure_frames": exposure_frames,
        "occlusion_frames": occlusion_frames,
        "sharpness_median": sharpness_median,
        "frame_count": frame_count,
    }
