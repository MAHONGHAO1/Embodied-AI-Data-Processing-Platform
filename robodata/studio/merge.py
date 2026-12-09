"""Safe Multi-Dataset LeRobot Merge Engine (curing LeRobot #5576, #3177, #4976 & #2326).

Why naive `lerobot-edit-dataset merge` fails in production:
  1. Concatenating MP4s with heterogeneous time_bases (e.g. 1/15360 vs 1/90000) or codecs
     corrupts PTS at boundaries (#5576).
  2. Accumulating floating-point `from_timestamp` across concatenated videos triggers
     `FrameTimestampError` during training (#3177).
  3. Merging datasets with slightly different camera keys (e.g. `cam_top` vs `cam_high`)
     crashes without remapping (#2326).
  4. Stale `meta/stats.json` after merging causes normalization drift or NaN loss.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
import time
from typing import Any

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import APP_VERSION, RULE_VERSION
from ..dataset import episode_camera_paths, episode_paths, load_metadata
from .curation import (
    _encode_trimmed_video_segment,
    _extract_channel_names,
    _finite_float_or,
    _link_or_copy,
    compute_lerobot_stats,
    compute_splits_dict,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .fs import normalize_user_path
from .settings import effective_video_preset, load_settings


def _inspect_mp4_brief(mp4_path: Path) -> dict[str, Any]:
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
    except Exception:
        pass
    return out


def _read_source_summary(root: Path) -> dict[str, Any]:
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

    if (state_dim == 0 or action_dim == 0) and ep_indices:
        first_pq = episode_paths(resolved, meta, ep_indices[0])[0]
        if first_pq.is_file():
            tbl = pq.read_table(first_pq, columns=["observation.state", "action"])
            if tbl.num_rows > 0:
                if state_dim == 0:
                    v = tbl["observation.state"][0].as_py()
                    state_dim = len(v) if isinstance(v, list) else 1
                if action_dim == 0:
                    v = tbl["action"][0].as_py()
                    action_dim = len(v) if isinstance(v, list) else 1

    cam_details: dict[str, dict[str, Any]] = {}
    first_ep_cams = episode_camera_paths(resolved, meta, ep_indices[0]) if ep_indices else {}
    for cam in cameras:
        brief = _inspect_mp4_brief(first_ep_cams[cam]) if cam in first_ep_cams else {}
        feat = features.get(cam) or {}
        shape = feat.get("shape") or []
        if not brief.get("height") and len(shape) >= 2:
            brief["height"] = int(shape[0])
            brief["width"] = int(shape[1])
        cam_details[cam] = brief

    tasks_sample: list[str] = []
    for ep_i in ep_indices[:20]:
        raw_t = episodes_map[ep_i].get("tasks")
        t_iter = list(raw_t) if isinstance(raw_t, (list, tuple, np.ndarray)) else ([raw_t] if isinstance(raw_t, str) else [])
        for t in t_iter:
            s = str(t).strip()
            if s and s not in tasks_sample:
                tasks_sample.append(s)

    total_frames = sum(int(episodes_map[ep_i].get("length") or 0) for ep_i in ep_indices)
    return {
        "path": str(resolved),
        "name": resolved.name,
        "codebase_version": str(info.get("codebase_version") or "v3.0"),
        "robot_type": str(info.get("robot_type") or "unknown"),
        "fps": fps,
        "total_episodes": len(ep_indices),
        "total_frames": total_frames,
        "state_dim": state_dim,
        "action_dim": action_dim,
        "cameras": cameras,
        "camera_details": cam_details,
        "tasks_sample": tasks_sample[:5],
    }


def probe_merge_sources(source_paths: list[str | Path]) -> dict[str, Any]:
    """Preflight 2..N LeRobot datasets for merge compatibility, camera mismatches & time_base drift risks."""
    if len(source_paths) < 2:
        raise ValueError("多批次合并至少需要指定 2 个数据集目录")

    sources = [_read_source_summary(Path(p)) for p in source_paths]
    ref = sources[0]
    canonical_cameras = list(ref["cameras"])

    blocking_errors: list[str] = []
    warnings: list[str] = []
    suggested_remaps: dict[str, dict[str, str]] = {}

    seen_paths: set[str] = set()
    dup_paths: set[str] = set()
    for s in sources:
        if s["path"] in seen_paths:
            dup_paths.add(s["name"])
        seen_paths.add(s["path"])
    if dup_paths:
        warnings.append(
            f"检测到重复输入相同目录（{', '.join(sorted(dup_paths))}），合并将会复制重复轨迹，请确认是否误填了相同路径。"
        )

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

        for cam, det in src["camera_details"].items():
            if det.get("time_base") and det["time_base"] != "unknown":
                time_bases_seen.add(str(det["time_base"]))
            if det.get("codec") and det["codec"] != "unknown":
                codecs_seen.add(str(det["codec"]))

        if idx > 0 and len(src["cameras"]) >= len(canonical_cameras) and set(src["cameras"]) != set(canonical_cameras):
            src_remap: dict[str, str] = {}
            unmatched_src = [c for c in src["cameras"] if c not in canonical_cameras]
            unmatched_ref = [c for c in canonical_cameras if c not in src["cameras"]]
            # Pass 1: semantic keyword hint matching
            remaining_src: list[str] = []
            for s_cam in unmatched_src:
                s_tail = s_cam.split(".")[-1].lower()
                matched = None
                for r_cam in unmatched_ref:
                    r_tail = r_cam.split(".")[-1].lower()
                    if s_tail == r_tail or (
                        any(k in s_tail for k in ("top", "high", "head", "front", "up", "overhead"))
                        and any(k in r_tail for k in ("top", "high", "head", "front", "up", "overhead"))
                    ) or (
                        any(k in s_tail for k in ("wrist", "hand", "eye", "side", "gripper"))
                        and any(k in r_tail for k in ("wrist", "hand", "eye", "side", "gripper"))
                    ):
                        matched = r_cam
                        break
                if matched is not None:
                    src_remap[s_cam] = matched
                    unmatched_ref.remove(matched)
                else:
                    remaining_src.append(s_cam)
            # Pass 2: positional 1-to-1 fallback so users get a complete editable default (e.g., up/side <-> front/wrist)
            for s_cam, r_cam in zip(remaining_src, list(unmatched_ref)):
                src_remap[s_cam] = r_cam
                unmatched_ref.remove(r_cam)

            suggested_remaps[str(idx)] = src_remap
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


def _validate_numeric_row(raw: Any, expected_dim: int, field_name: str, src_name: str, ep_idx: int, row_idx: int) -> list[float]:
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


def merge_lerobot_datasets(
    source_paths: list[str | Path],
    *,
    output_dir: Path,
    mode: str = "safe_sharded",
    camera_remaps: dict[int, dict[str, str]] | None = None,
    task_overrides: dict[int, str] | None = None,
    target_cameras: list[str] | None = None,
    min_frames: int = 1,
    skip_short: bool = False,
    val_ratio: float = 0.0,
    target_width: int | None = None,
    target_height: int | None = None,
) -> dict[str, Any]:
    """Safely merge 2..N LeRobot v2/v3 datasets into one clean LeRobot v3.0 dataset."""
    if mode not in {"safe_sharded", "reencode_h264"}:
        raise ValueError("合并模式必须是 safe_sharded 或 reencode_h264")
    if val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集比例 val_ratio 必须在 [0.0, 0.5) 之间")
    min_frames = max(1, int(min_frames))

    resolved_sources = [normalize_user_path(p) for p in source_paths]
    target = normalize_user_path(output_dir)
    for src in resolved_sources:
        if target == src or target.is_relative_to(src) or src.is_relative_to(target):
            raise ValueError(f"输出目录不能与源数据目录重合或嵌套：{src}")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"输出路径已存在且为普通文件，请指定目录路径：{target}")
        if any(target.iterdir()):
            raise ValueError(f"输出目录非空，请指定一个新的空目录：{target}")

    probe = probe_merge_sources(resolved_sources)
    if not probe["can_merge"]:
        raise ValueError("；".join(probe["blocking_errors"]))

    started = time.perf_counter()
    fps = float(probe["canonical_fps"])
    export_fps = float(max(1, int(round(fps)))) if mode == "reencode_h264" else fps
    expected_state_dim = int(probe["canonical_state_dim"])
    expected_action_dim = int(probe["canonical_action_dim"])
    canonical_cams = list(target_cameras) if target_cameras is not None else list(probe["canonical_cameras"])
    remaps_norm: dict[int, dict[str, str]] = {
        int(k): {str(sk): str(sv) for sk, sv in v.items()}
        for k, v in (camera_remaps or {}).items()
    }
    task_ov_norm: dict[int, str] = {
        int(k): str(v).strip()
        for k, v in (task_overrides or {}).items()
        if str(v).strip()
    }

    # Pre-validate that every source maps cleanly and uniquely to every canonical camera BEFORE writing disk
    loaded_metas: list[dict[str, Any]] = []
    source_cam_lookup: list[dict[str, str]] = []  # target_cam -> source_cam_key
    for s_idx, src_root in enumerate(resolved_sources):
        meta = load_metadata(src_root, allow_generic_v2=True, allow_no_video=True)
        loaded_metas.append(meta)
        src_cameras = list(meta["source"].get("cameras") or [])
        remap = remaps_norm.get(s_idx) or {}
        # Reject explicit duplicate targets inside camera_remaps even before scanning camera list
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
            if not mapped_cam:
                continue
            if mapped_cam in canonical_cams:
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

    created_target = not target.exists()
    all_ep_idx: list[int] = []
    all_frame_idx: list[int] = []
    all_index: list[int] = []
    all_ts: list[float] = []
    all_task_idx: list[int] = []
    all_state: list[list[float]] = []
    all_action: list[list[float]] = []
    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    new_episode_rows: list[dict[str, Any]] = []
    link_modes: set[str] = set()
    skipped_short: list[str] = []

    sharded_cam_map: dict[str, dict[tuple[int, Path], int]] = {cam: {} for cam in canonical_cams}
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}

    ref_info = loaded_metas[0]["info"]
    ref_features = ref_info.get("features") or {}
    global_frame = 0
    new_ep_idx = 0
    merge_failed = False

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in canonical_cams:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        if mode == "reencode_h264":
            _cfg = load_settings(sync_env=False)
            _preset = effective_video_preset(None, fallback_preset="fast")
            _crf = str(max(18, min(28, int(_cfg.get("video_crf") or 23))))
            for cam in canonical_cams:
                det = probe["sources"][0]["camera_details"].get(cam) or {}
                w = int(target_width or det.get("width") or 320)
                h = int(target_height or det.get("height") or 240)
                w, h = max(2, w - (w % 2)), max(2, h - (h % 2))
                phys_dims[cam] = (w, h)
                container = av.open(str(target / "videos" / cam / "chunk-000" / "file-000.mp4"), mode="w")
                stream = container.add_stream("h264", rate=int(export_fps))
                stream.width, stream.height, stream.pix_fmt = w, h, "yuv420p"
                stream.options = {"preset": _preset, "crf": _crf, "g": str(int(export_fps))}
                phys_containers[cam], phys_streams[cam] = container, stream

        for s_idx, (src_root, meta) in enumerate(zip(resolved_sources, loaded_metas)):
            cam_map = source_cam_lookup[s_idx]
            pq_cache: dict[Path, dict[str, Any]] = {}
            # Use already-parsed meta["tasks"] (handles official index-based v3.0 tasks.parquet AND v2.x tasks.jsonl!)
            task_table_map: dict[int, str] = {}
            for tid, entry in (meta.get("tasks") or {}).items():
                if isinstance(entry, dict) and entry.get("task"):
                    task_table_map[int(tid)] = str(entry["task"]).strip()

            ep_indices = sorted(int(i) for i in meta["episode_indices"])
            episodes_map = meta["episodes"]
            for old_ep_idx in ep_indices:
                ep_meta = episodes_map[old_ep_idx]
                d_path = episode_paths(src_root, meta, old_ep_idx)[0].resolve()
                if d_path not in pq_cache:
                    cols = ["episode_index", "observation.state", "action"]
                    schema_names = set(pq.read_schema(d_path).names)
                    for opt_c in ("timestamp", "task_index"):
                        if opt_c in schema_names:
                            cols.append(opt_c)
                    tbl = pq.read_table(d_path, columns=cols)
                    pq_cache[d_path] = {
                        "ep": tbl["episode_index"].to_numpy(zero_copy_only=False),
                        "state": tbl["observation.state"].to_pylist(),
                        "action": tbl["action"].to_pylist(),
                        "timestamp": tbl["timestamp"].to_numpy(zero_copy_only=False) if "timestamp" in tbl.column_names else None,
                        "task_index": tbl["task_index"].to_numpy(zero_copy_only=False) if "task_index" in tbl.column_names else None,
                    }
                shard = pq_cache[d_path]
                idxs = np.nonzero(shard["ep"] == old_ep_idx)[0]
                seg_len = int(len(idxs))
                if seg_len <= 0:
                    continue
                if seg_len < min_frames:
                    label = f"{src_root.name}#ep{old_ep_idx}（{seg_len} 帧 < {min_frames}）"
                    if skip_short:
                        skipped_short.append(label)
                        continue
                    raise ValueError(
                        f"源轨迹 {label} 短于最短帧保护（min_frames={min_frames}），请调低 min_frames 或开启 skip_short"
                    )

                raw_ep_tasks = ep_meta.get("tasks")
                ep_task_first = (
                    str(raw_ep_tasks[0])
                    if isinstance(raw_ep_tasks, (list, tuple, np.ndarray)) and len(raw_ep_tasks) > 0
                    else (str(raw_ep_tasks) if isinstance(raw_ep_tasks, str) else "")
                )
                default_ep_task = task_ov_norm.get(s_idx) or ep_task_first or "robot demonstration"
                ep_unique_tasks: list[str] = []
                from_index = global_frame
                src_ts_arr = shard["timestamp"]
                src_tidx_arr = shard["task_index"]
                base_ts = _finite_float_or(src_ts_arr[idxs[0]] if src_ts_arr is not None else None, 0.0)

                for local_f, row_i in enumerate(idxs):
                    if s_idx in task_ov_norm:
                        t_text = task_ov_norm[s_idx]
                    elif src_tidx_arr is not None and math.isfinite(float(src_tidx_arr[row_i])) and int(src_tidx_arr[row_i]) in task_table_map:
                        t_text = task_table_map[int(src_tidx_arr[row_i])]
                    else:
                        t_text = default_ep_task
                    t_text = t_text.strip() or "robot demonstration"
                    if t_text not in task_to_idx:
                        task_to_idx[t_text] = len(tasks_list)
                        tasks_list.append(t_text)
                    if t_text not in ep_unique_tasks:
                        ep_unique_tasks.append(t_text)

                    if mode == "reencode_h264":
                        rel_ts = round(local_f / export_fps, 6)
                    else:
                        cur_ts = _finite_float_or(
                            src_ts_arr[row_i] if src_ts_arr is not None else None,
                            base_ts + local_f / max(fps, 1.0),
                        )
                        rel_ts = round(cur_ts - base_ts, 6)
                        if not math.isfinite(rel_ts):
                            rel_ts = round(local_f / max(fps, 1.0), 6)

                    st_vals = _validate_numeric_row(shard["state"][row_i], expected_state_dim, "observation.state", src_root.name, old_ep_idx, local_f)
                    ac_vals = _validate_numeric_row(shard["action"][row_i], expected_action_dim, "action", src_root.name, old_ep_idx, local_f)

                    all_ep_idx.append(new_ep_idx)
                    all_frame_idx.append(local_f)
                    all_index.append(global_frame + local_f)
                    all_ts.append(rel_ts)
                    all_task_idx.append(task_to_idx[t_text])
                    all_state.append(st_vals)
                    all_action.append(ac_vals)

                ep_row: dict[str, Any] = {
                    "episode_index": new_ep_idx,
                    "tasks": ep_unique_tasks,
                    "length": seg_len,
                    "dataset_from_index": from_index,
                    "dataset_to_index": from_index + seg_len,
                    "data/chunk_index": 0,
                    "data/file_index": 0,
                }

                src_cam_paths = episode_camera_paths(src_root, meta, old_ep_idx)
                for target_cam in canonical_cams:
                    src_cam = cam_map[target_cam]
                    src_mp4 = src_cam_paths[src_cam].resolve()
                    if not src_mp4.is_file():
                        raise FileNotFoundError(f"源集 #{s_idx} 轨迹 #{old_ep_idx} 缺少视频文件：{src_mp4}")
                    old_from = _finite_float_or(ep_meta.get(f"videos/{src_cam}/from_timestamp"), 0.0)
                    raw_to = ep_meta.get(f"videos/{src_cam}/to_timestamp")
                    # Preserve None when v2.x source has no explicit to_timestamp so slightly slower webcam FPS isn't clipped!
                    explicit_to = _finite_float_or(raw_to, -1.0)
                    src_to_ts = explicit_to if explicit_to > old_from else None

                    if mode == "safe_sharded":
                        key = (s_idx, src_mp4)
                        fmap = sharded_cam_map[target_cam]
                        if key not in fmap:
                            f_idx = len(fmap)
                            fmap[key] = f_idx
                            dst_mp4 = target / "videos" / target_cam / "chunk-000" / f"file-{f_idx:03d}.mp4"
                            link_modes.add(_link_or_copy(src_mp4, dst_mp4))
                        else:
                            f_idx = fmap[key]
                        clean_to = round(old_from + (seg_len / max(fps, 1.0)), 6)
                        ep_row[f"videos/{target_cam}/chunk_index"] = 0
                        ep_row[f"videos/{target_cam}/file_index"] = f_idx
                        ep_row[f"videos/{target_cam}/from_timestamp"] = round(old_from, 6)
                        ep_row[f"videos/{target_cam}/to_timestamp"] = clean_to
                    else:
                        w, h = phys_dims[target_cam]
                        written = _encode_trimmed_video_segment(
                            src_mp4,
                            container=phys_containers[target_cam],
                            out_stream=phys_streams[target_cam],
                            fps=fps,
                            src_from_ts=old_from,
                            src_to_ts=src_to_ts,
                            trim_in=0,
                            trim_out=seg_len - 1,
                            global_frame_offset=global_frame,
                            target_width=w,
                            target_height=h,
                        )
                        if written != seg_len:
                            raise RuntimeError(
                                f"统一重编码源集 #{s_idx} 轨迹 #{old_ep_idx} 相机 {src_cam} 帧数不匹配：期望 {seg_len}，实际 {written}"
                            )
                        ep_row[f"videos/{target_cam}/chunk_index"] = 0
                        ep_row[f"videos/{target_cam}/file_index"] = 0
                        ep_row[f"videos/{target_cam}/from_timestamp"] = round(global_frame / export_fps, 6)
                        ep_row[f"videos/{target_cam}/to_timestamp"] = round((global_frame + seg_len) / export_fps, 6)

                new_episode_rows.append(ep_row)
                global_frame += seg_len
                new_ep_idx += 1

        if not new_episode_rows:
            raise ValueError("合并后没有保留任何有效轨迹")

        if mode == "reencode_h264":
            for cam in canonical_cams:
                for pkt in phys_streams[cam].encode():
                    phys_containers[cam].mux(pkt)
            for container in phys_containers.values():
                container.close()
            phys_containers.clear()

        data_table = pa.table({
            "episode_index": pa.array(all_ep_idx, type=pa.int64()),
            "frame_index": pa.array(all_frame_idx, type=pa.int64()),
            "index": pa.array(all_index, type=pa.int64()),
            "timestamp": pa.array(all_ts, type=pa.float32()),
            "task_index": pa.array(all_task_idx, type=pa.int64()),
            "observation.state": pa.array(all_state, type=pa.list_(pa.float32())),
            "action": pa.array(all_action, type=pa.list_(pa.float32())),
        })
        pq.write_table(data_table, target / "data" / "chunk-000" / "file-000.parquet")
        pq.write_table(
            pa.Table.from_pylist(new_episode_rows),
            target / "meta" / "episodes" / "chunk-000" / "file-000.parquet",
        )
        write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", tasks_list)

        state_dim = len(all_state[0]) if all_state else 0
        action_dim = len(all_action[0]) if all_action else 0
        new_features: dict[str, Any] = {
            "observation.state": {
                "dtype": "float32",
                "shape": [state_dim],
                **({"names": ref_features["observation.state"]["names"]}
                   if isinstance(ref_features.get("observation.state"), dict) and ref_features["observation.state"].get("names")
                   else {}),
            },
            "action": {
                "dtype": "float32",
                "shape": [action_dim],
                **({"names": ref_features["action"]["names"]}
                   if isinstance(ref_features.get("action"), dict) and ref_features["action"].get("names")
                   else {}),
            },
            "timestamp": {"dtype": "float32", "shape": [1]},
            "frame_index": {"dtype": "int64", "shape": [1]},
            "episode_index": {"dtype": "int64", "shape": [1]},
            "index": {"dtype": "int64", "shape": [1]},
            "task_index": {"dtype": "int64", "shape": [1]},
        }
        for cam in canonical_cams:
            det = probe["sources"][0]["camera_details"].get(cam) or {}
            if mode == "reencode_h264" and cam in phys_dims:
                w, h = phys_dims[cam]
                shape = [h, w, 3]
                codec_name = "h264"
            else:
                shape = [int(det.get("height") or 240), int(det.get("width") or 320), 3]
                codec_name = str(det.get("codec") or "h264")
            new_features[cam] = {
                "dtype": "video",
                "shape": shape,
                "names": ["height", "width", "channels"],
                "info": {
                    "video.fps": export_fps,
                    "video.codec": codec_name,
                    "video.height": int(shape[0]),
                    "video.width": int(shape[1]),
                    "video.pix_fmt": "yuv420p",
                    "video.is_depth_map": False,
                    "has_audio": False,
                },
            }

        splits = compute_splits_dict(len(new_episode_rows), val_ratio)
        new_info: dict[str, Any] = {
            "codebase_version": "v3.0",
            "robot_type": ref_info.get("robot_type") or "LeRobot Merged",
            "total_episodes": len(new_episode_rows),
            "total_frames": global_frame,
            "total_tasks": len(tasks_list),
            "chunks_size": 1000,
            "fps": export_fps,
            "splits": splits,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "features": new_features,
        }
        if canonical_cams:
            new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
        (target / "meta" / "info.json").write_text(
            json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        stats_payload, stats_warnings = compute_lerobot_stats(
            target_root=target,
            cameras=canonical_cams,
            all_state=all_state,
            all_action=all_action,
            all_ts=all_ts,
            all_frame_idx=all_frame_idx,
            all_ep_idx=all_ep_idx,
            all_index=all_index,
            all_task_idx=all_task_idx,
            state_names=_extract_channel_names(ref_features, "observation.state"),
            action_names=_extract_channel_names(ref_features, "action"),
        )
        (target / "meta" / "stats.json").write_text(
            json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        ts_verify = verify_exported_timestamps(target, new_episode_rows, canonical_cams, export_fps)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)

        report = {
            "generator": f"robodata-merge {APP_VERSION} (rules {RULE_VERSION})",
            "merged_at": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "elapsed_ms": elapsed_ms,
            "sources": [str(p) for p in resolved_sources],
            "camera_remaps": {str(k): v for k, v in remaps_norm.items()},
            "episodes_merged": len(new_episode_rows),
            "frames_merged": global_frame,
            "tasks_merged": len(tasks_list),
            "splits": splits,
            "skipped_short": skipped_short,
            "video_link_modes": sorted(link_modes),
            "stats_warnings": stats_warnings,
            "timestamp_verification": ts_verify,
        }
        (target / "MERGE_REPORT.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        md_lines = [
            "# RoboData 多批次安全合并报告",
            "",
            f"- **合并模式**：`{mode}`（耗时 `{elapsed_ms} ms`）",
            f"- **合并源集**：`{len(resolved_sources)}` 个目录 → 输出 **`{len(new_episode_rows)}` 条轨迹 / `{global_frame}` 帧 / `{len(tasks_list)}` 个任务**",
            f"- **数据集切分**：`{json.dumps(splits, ensure_ascii=False)}`",
            f"- **meta/stats.json 重算**：已生成（零方差通道预警 `{len(stats_warnings)}` 项）",
            f"- **视频时间戳容差自检**：`{'PASS' if ts_verify['ok'] else 'WARN'}`（校验 `{ts_verify['checked_segments']}` 段，最大漂移 `{ts_verify['max_duration_drift_s']} s`）",
            "",
        ]
        (target / "MERGE_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")
    except BaseException:
        merge_failed = True
        raise
    finally:
        for container in phys_containers.values():
            try:
                container.close()
            except Exception:
                pass
        if merge_failed:
            if created_target and target.exists():
                shutil.rmtree(target, ignore_errors=True)
            elif target.is_dir():
                for child in ("meta", "data", "videos", "MERGE_REPORT.json", "MERGE_REPORT.md"):
                    p = target / child
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    elif p.exists():
                        p.unlink(missing_ok=True)

    return {
        "output_dir": str(target),
        "mode": mode,
        "elapsed_ms": elapsed_ms,
        "sources_count": len(resolved_sources),
        "episodes_merged": len(new_episode_rows),
        "frames_merged": global_frame,
        "tasks_merged": len(tasks_list),
        "splits": splits,
        "skipped_short": skipped_short,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "video_link_modes": sorted(link_modes),
        "cross_device_copy": "copy" in link_modes,
    }
