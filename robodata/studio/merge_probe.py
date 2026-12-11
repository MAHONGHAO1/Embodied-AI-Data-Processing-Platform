"""Merge source compatibility preflight, camera remap suggestions, and row validation helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import av
import numpy as np
import pyarrow.parquet as pq

from ..dataset import episode_camera_paths, episode_paths, load_metadata
from .fs import normalize_user_path
from .fs_discover import discover_datasets
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)

_TOP_HINTS = ("top", "high", "head", "front", "up", "overhead")
_WRIST_HINTS = ("wrist", "hand", "eye", "side", "gripper")


def inspect_mp4_brief(mp4_path: Path) -> dict[str, Any]:
    out: dict[str, Any] = {
        "codec": "unknown",
        "width": None,
        "height": None,
        "time_base": "unknown",
        "fps": None,
    }
    if not mp4_path.is_file():
        return out
    try:
        with av.open(str(mp4_path)) as container:
            if not container.streams.video:
                return out
            st = container.streams.video[0]
            out["codec"] = str(st.codec_context.name or "unknown")
            out["width"] = int(st.width or 0) or None
            out["height"] = int(st.height or 0) or None
            out["time_base"] = str(st.time_base) if st.time_base else "unknown"
            if st.average_rate:
                out["fps"] = round(float(st.average_rate), 3)
    except Exception as exc:
        logger.debug("Merge video stream probe fallback for %s: %s", mp4_path, exc)
    return out


def _infer_dims_from_parquet(resolved: Path, meta: dict[str, Any], ep_indices: list[int], state_dim: int, action_dim: int) -> tuple[int, int]:
    if (state_dim > 0 and action_dim > 0) or not ep_indices:
        return state_dim, action_dim
    first_pq = episode_paths(resolved, meta, ep_indices[0])[0]
    if not first_pq.is_file():
        return state_dim, action_dim
    tbl = pq.read_table(first_pq, columns=["observation.state", "action"])
    if tbl.num_rows <= 0:
        return state_dim, action_dim
    if state_dim == 0:
        v = tbl["observation.state"][0].as_py()
        state_dim = len(v) if isinstance(v, list) else 1
    if action_dim == 0:
        v = tbl["action"][0].as_py()
        action_dim = len(v) if isinstance(v, list) else 1
    return state_dim, action_dim


def read_source_summary(root: Path) -> dict[str, Any]:
    resolved = normalize_user_path(root)
    if not resolved.is_dir():
        raise FileNotFoundError(f"未找到数据集目录：{resolved}")
    meta = load_metadata(resolved, allow_generic_v2=True, allow_no_video=True)
    info = meta["info"]
    source = meta["source"]
    episodes_map: dict[int, dict[str, Any]] = meta["episodes"]
    ep_indices: list[int] = sorted(int(i) for i in meta["episode_indices"])
    cameras: list[str] = list(source.get("cameras") or [])
    features = info.get("features") or {}
    fps = float(source.get("fps") or info.get("fps") or 0.0)
    state_shape = (features.get("observation.state") or {}).get("shape") or []
    action_shape = (features.get("action") or {}).get("shape") or []
    state_dim = int(state_shape[0]) if state_shape else 0
    action_dim = int(action_shape[0]) if action_shape else 0
    state_dim, action_dim = _infer_dims_from_parquet(resolved, meta, ep_indices, state_dim, action_dim)

    cam_details: dict[str, dict[str, Any]] = {}
    first_ep_cams = episode_camera_paths(resolved, meta, ep_indices[0]) if ep_indices else {}
    for cam in cameras:
        brief = inspect_mp4_brief(first_ep_cams[cam]) if cam in first_ep_cams else {}
        shape = (features.get(cam) or {}).get("shape") or []
        if not brief.get("height") and len(shape) >= 2:
            brief["height"], brief["width"] = int(shape[0]), int(shape[1])
        cam_details[cam] = brief

    tasks_sample: list[str] = []
    for ep_i in ep_indices[:20]:
        raw_t = episodes_map[ep_i].get("tasks")
        t_iter = list(raw_t) if isinstance(raw_t, (list, tuple, np.ndarray)) else ([raw_t] if isinstance(raw_t, str) else [])
        for t in t_iter:
            s = str(t).strip()
            if s and s not in tasks_sample:
                tasks_sample.append(s)

    return {
        "path": str(resolved),
        "name": resolved.name,
        "codebase_version": str(info.get("codebase_version") or "v3.0"),
        "robot_type": str(info.get("robot_type") or "unknown"),
        "fps": fps,
        "total_episodes": len(ep_indices),
        "total_frames": sum(int(episodes_map[ep_i].get("length") or 0) for ep_i in ep_indices),
        "state_dim": state_dim,
        "action_dim": action_dim,
        "cameras": cameras,
        "camera_details": cam_details,
        "tasks_sample": tasks_sample[:5],
    }


def _cam_names_match(s_cam: str, r_cam: str) -> bool:
    s_tail = s_cam.split(".")[-1].lower()
    r_tail = r_cam.split(".")[-1].lower()
    if s_tail == r_tail:
        return True
    if any(k in s_tail for k in _TOP_HINTS) and any(k in r_tail for k in _TOP_HINTS):
        return True
    return any(k in s_tail for k in _WRIST_HINTS) and any(k in r_tail for k in _WRIST_HINTS)


def _suggest_camera_remap(src_cameras: list[str], canonical_cameras: list[str]) -> dict[str, str]:
    src_remap: dict[str, str] = {}
    unmatched_src = [c for c in src_cameras if c not in canonical_cameras]
    unmatched_ref = [c for c in canonical_cameras if c not in src_cameras]
    remaining_src: list[str] = []
    for s_cam in unmatched_src:
        matched = next((r_cam for r_cam in unmatched_ref if _cam_names_match(s_cam, r_cam)), None)
        if matched is not None:
            src_remap[s_cam] = matched
            unmatched_ref.remove(matched)
        else:
            remaining_src.append(s_cam)
    for s_cam, r_cam in zip(remaining_src, list(unmatched_ref)):
        src_remap[s_cam] = r_cam
        unmatched_ref.remove(r_cam)
    return src_remap


def _check_duplicate_paths(sources: list[dict[str, Any]]) -> list[str]:
    seen_paths: set[str] = set()
    dup_paths: set[str] = set()
    for s in sources:
        if s["path"] in seen_paths:
            dup_paths.add(s["name"])
        seen_paths.add(s["path"])
    if not dup_paths:
        return []
    return [
        f"检测到重复输入相同目录（{', '.join(sorted(dup_paths))}），合并将会复制重复轨迹，请确认是否误填了相同路径。"
    ]


_FMT_DISPLAY = {"mcap": "MCAP", "hdf5": "HDF5", "rosbag": "ROS 1 (.bag)", "rlds": "RLDS"}


def _diagnose_invalid_merge_source(idx: int, raw_path: str | Path) -> str | None:
    """Return a specific actionable Chinese error if `raw_path` is not a direct LeRobot v2/v3 dir."""
    try:
        resolved = normalize_user_path(raw_path)
    except ValueError as exc:
        return f"源 #{idx} 路径无效：{exc}"
    name = resolved.name or str(raw_path)
    if not resolved.exists():
        return f"源 #{idx} ({name}) 路径不存在，请检查路径是否正确"
    if not resolved.is_dir():
        return f"源 #{idx} ({name}) 不是文件夹，多批次合并仅支持 LeRobot 数据集目录"
    if (resolved / "meta" / "info.json").is_file():
        return None
    try:
        found = discover_datasets(resolved, max_depth=3, max_results=60)
    except Exception:
        return f"源 #{idx} ({name}) 缺少 meta/info.json，不是有效的 LeRobot v2/v3 目录"
    items = found.get("items") or []
    if len(items) == 1 and items[0].get("rel_path") == ".":
        fmt = str(items[0].get("format") or "")
        label = _FMT_DISPLAY.get(fmt, fmt.upper())
        return f"源 #{idx} ({name}) 是 {label} 格式，不能直接合并，请先在「批处理队列」中转为 LeRobot 格式"
    lr_cnt = int((found.get("counts_by_format") or {}).get("lerobot") or 0)
    if lr_cnt > 0:
        return f"源 #{idx} ({name}) 是父目录（内含 {lr_cnt} 个 LeRobot 子数据集），请点「扫描总目录批量添加」直接勾选子集"
    if items:
        return f"源 #{idx} ({name}) 是父目录（内含 {len(items)} 个非 LeRobot 数据集），请先在「批处理队列」转为 LeRobot 后再合并"
    return f"源 #{idx} ({name}) 缺少 meta/info.json，未识别到 LeRobot v2/v3 数据集"


def probe_merge_sources(source_paths: list[str | Path]) -> dict[str, Any]:
    """Preflight 2..N LeRobot datasets for merge compatibility, camera mismatches & time_base drift risks."""
    if len(source_paths) < 2:
        raise ValueError("多批次合并至少需要指定 2 个数据集目录")

    bad_msgs = [msg for idx, p in enumerate(source_paths) if (msg := _diagnose_invalid_merge_source(idx, p)) is not None]
    if bad_msgs:
        raise ValueError("\n".join(bad_msgs))

    sources = [read_source_summary(Path(p)) for p in source_paths]
    ref = sources[0]
    canonical_cameras = list(ref["cameras"])
    blocking_errors: list[str] = []
    warnings = _check_duplicate_paths(sources)
    suggested_remaps: dict[str, dict[str, str]] = {}
    time_bases_seen: set[str] = set()
    codecs_seen: set[str] = set()
    resolutions_by_cam: dict[str, set[str]] = {c: set() for c in canonical_cameras}

    for idx, src in enumerate(sources):
        if abs(src["fps"] - ref["fps"]) > 1e-3:
            blocking_errors.append(
                f"源集 #{idx} ({src['name']}) 帧率 {src['fps']} FPS 与基准源集 #0 ({ref['name']}, {ref['fps']} FPS) 不一致，禁止直接合并以免破坏策略动力学"
            )
        if src["state_dim"] != ref["state_dim"] or src["action_dim"] != ref["action_dim"]:
            blocking_errors.append(
                f"源集 #{idx} ({src['name']}) 状态/动作维度 ({src['state_dim']}/{src['action_dim']}) 与基准源集 ({ref['state_dim']}/{ref['action_dim']}) 不一致"
            )
        if idx > 0 and len(src["cameras"]) < len(canonical_cameras):
            blocking_errors.append(
                f"源集 #{idx} ({src['name']}) 仅含 {len(src['cameras'])} 路相机 {src['cameras']}，少于基准源集所需的 {len(canonical_cameras)} 路相机 {canonical_cameras}，无法对齐合并"
            )
        for det in src["camera_details"].values():
            if det.get("time_base") and det["time_base"] != "unknown":
                time_bases_seen.add(str(det["time_base"]))
            if det.get("codec") and det["codec"] != "unknown":
                codecs_seen.add(str(det["codec"]))
        if idx > 0 and len(src["cameras"]) >= len(canonical_cameras) and set(src["cameras"]) != set(canonical_cameras):
            suggested_remaps[str(idx)] = _suggest_camera_remap(src["cameras"], canonical_cameras)
            warnings.append(
                f"源集 #{idx} ({src['name']}) 相机键 {src['cameras']} 与基准 {canonical_cameras} 不一致，合并前请确认下方相机映射"
            )
        inv_remap = {v: k for k, v in suggested_remaps.get(str(idx), {}).items()}
        for cam in canonical_cameras:
            det = src["camera_details"].get(inv_remap.get(cam, cam)) or src["camera_details"].get(cam)
            if det and det.get("width") and det.get("height"):
                resolutions_by_cam[cam].add(f"{det['width']}x{det['height']}")

    heterogeneous_tb = len(time_bases_seen) > 1 or len(codecs_seen) > 1
    if heterogeneous_tb:
        warnings.append(
            f"检测到跨源集视频 time_base/编码异构（time_base={sorted(time_bases_seen)}, codec={sorted(codecs_seen)}）；"
            "RoboData 默认 safe_sharded 模式会独立保留分片避免 LeRobot #5576/#3177 时间戳漂移，也可选择 reencode_h264 统一重编码。"
        )
    mixed_res = {cam: sorted(rs) for cam, rs in resolutions_by_cam.items() if len(rs) > 1}
    if mixed_res:
        warnings.append(
            f"检测到跨源集相机分辨率不一致（{mixed_res}）；如需在 PyTorch batch 中无报错拼接，建议选择 reencode_h264 统一分辨率。"
        )
    return {
        "can_merge": len(blocking_errors) == 0,
        "blocking_errors": blocking_errors,
        "warnings": warnings,
        "canonical_fps": ref["fps"],
        "canonical_state_dim": ref["state_dim"],
        "canonical_action_dim": ref["action_dim"],
        "canonical_cameras": canonical_cameras,
        "suggested_camera_remaps": suggested_remaps,
        "time_base_heterogeneous": heterogeneous_tb,
        "time_bases_seen": sorted(time_bases_seen),
        "codecs_seen": sorted(codecs_seen),
        "total_episodes": sum(s["total_episodes"] for s in sources),
        "total_frames": sum(s["total_frames"] for s in sources),
        "sources": sources,
    }


def validate_merge_numeric_row(
    raw: Any, expected_dim: int, field_name: str, src_name: str, ep_idx: int, row_idx: int
) -> list[float]:
    if raw is None:
        raise ValueError(f"源集 {src_name} 轨迹 #{ep_idx} 第 {row_idx} 帧的 {field_name} 为空值 (null)，请先在 Studio 中清洗或剔除该坏片")
    try:
        vals = [float(x) for x in raw]
    except TypeError as exc:
        raise ValueError(f"源集 {src_name} 轨迹 #{ep_idx} 第 {row_idx} 帧的 {field_name} 格式异常") from exc
    if len(vals) != expected_dim:
        raise ValueError(
            f"源集 {src_name} 轨迹 #{ep_idx} 第 {row_idx} 帧的 {field_name} 维度为 {len(vals)}，与声明维度 {expected_dim} 不一致"
        )
    return vals


def build_source_camera_lookups(
    resolved_sources: list[Path],
    canonical_cams: list[str],
    remaps_norm: dict[int, dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    loaded_metas: list[dict[str, Any]] = []
    source_cam_lookup: list[dict[str, str]] = []
    for s_idx, src_root in enumerate(resolved_sources):
        meta = load_metadata(src_root, allow_generic_v2=True, allow_no_video=True)
        loaded_metas.append(meta)
        src_cameras = list(meta["source"].get("cameras") or [])
        remap = remaps_norm.get(s_idx) or {}
        seen_explicit: dict[str, str] = {}
        for sk, sv in remap.items():
            if not sv:
                continue
            if sv in seen_explicit and seen_explicit[sv] != sk:
                raise ValueError(
                    f"源集 #{s_idx} ({src_root.name}) 中多个相机（{seen_explicit[sv]}、{sk}）同时映射到了同一个目标相机 {sv}，请修正 camera_remaps"
                )
            seen_explicit[sv] = sk
        inv: dict[str, str] = {}
        for src_cam in src_cameras:
            mapped_cam = remap.get(src_cam, src_cam)
            if not mapped_cam or mapped_cam not in canonical_cams:
                continue
            if mapped_cam in inv and inv[mapped_cam] != src_cam:
                raise ValueError(
                    f"源集 #{s_idx} ({src_root.name}) 中多个相机（{inv[mapped_cam]}、{src_cam}）同时映射到了同一个目标相机 {mapped_cam}，请修正 camera_remaps"
                )
            inv[mapped_cam] = src_cam
        missing = [c for c in canonical_cams if c not in inv]
        if missing:
            raise ValueError(
                f"源集 #{s_idx} ({src_root.name}) 缺少目标相机 {missing}（当前相机：{src_cameras}），请配置 camera_remaps 对齐相机名"
            )
        source_cam_lookup.append(inv)
    return loaded_metas, source_cam_lookup
