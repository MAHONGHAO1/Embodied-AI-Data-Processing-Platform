"""Safe Multi-Dataset LeRobot Merge Engine (curing LeRobot #5576, #3177, #4976 & #2326)."""

from __future__ import annotations

from dataclasses import dataclass, field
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
from ..dataset import episode_camera_paths, episode_paths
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
from .logging_utils import get_studio_logger
from .merge_probe import (
    build_source_camera_lookups,
    inspect_mp4_brief as _inspect_mp4_brief,
    probe_merge_sources,
    read_source_summary as _read_source_summary,
    validate_merge_numeric_row as _validate_numeric_row,
)
from .settings import effective_video_preset, load_settings

logger = get_studio_logger(__name__)

__all__ = [
    "_inspect_mp4_brief",
    "_read_source_summary",
    "_validate_numeric_row",
    "merge_lerobot_datasets",
    "probe_merge_sources",
]


@dataclass
class _MergeAccum:
    all_ep_idx: list[int] = field(default_factory=list)
    all_frame_idx: list[int] = field(default_factory=list)
    all_index: list[int] = field(default_factory=list)
    all_ts: list[float] = field(default_factory=list)
    all_task_idx: list[int] = field(default_factory=list)
    all_state: list[list[float]] = field(default_factory=list)
    all_action: list[list[float]] = field(default_factory=list)
    tasks_list: list[str] = field(default_factory=list)
    task_to_idx: dict[str, int] = field(default_factory=dict)
    new_episode_rows: list[dict[str, Any]] = field(default_factory=list)
    link_modes: set[str] = field(default_factory=set)
    skipped_short: list[str] = field(default_factory=list)
    global_frame: int = 0
    new_ep_idx: int = 0


def _validate_merge_target(resolved_sources: list[Path], target: Path, *, mode: str, val_ratio: float) -> None:
    if mode not in {"safe_sharded", "reencode_h264"}:
        raise ValueError("合并模式必须是 safe_sharded 或 reencode_h264")
    if val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集比例 val_ratio 必须在 [0.0, 0.5) 之间")
    for src in resolved_sources:
        if target == src or target.is_relative_to(src) or src.is_relative_to(target):
            raise ValueError(f"输出目录不能与源数据目录重合或嵌套：{src}")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"输出路径已存在且为普通文件，请指定目录路径：{target}")
        if any(target.iterdir()):
            raise ValueError(f"输出目录非空，请指定一个新的空目录：{target}")


def _init_reencode_streams(
    target: Path,
    canonical_cams: list[str],
    probe: dict[str, Any],
    *,
    export_fps: float,
    target_width: int | None,
    target_height: int | None,
) -> tuple[dict[str, av.container.OutputContainer], dict[str, av.video.stream.VideoStream], dict[str, tuple[int, int]]]:
    cfg = load_settings(sync_env=False)
    preset = effective_video_preset(None, fallback_preset="fast")
    crf = str(max(18, min(28, int(cfg.get("video_crf") or 23))))
    containers: dict[str, av.container.OutputContainer] = {}
    streams: dict[str, av.video.stream.VideoStream] = {}
    dims: dict[str, tuple[int, int]] = {}
    for cam in canonical_cams:
        det = probe["sources"][0]["camera_details"].get(cam) or {}
        w = int(target_width or det.get("width") or 320)
        h = int(target_height or det.get("height") or 240)
        w, h = max(2, w - (w % 2)), max(2, h - (h % 2))
        dims[cam] = (w, h)
        container = av.open(str(target / "videos" / cam / "chunk-000" / "file-000.mp4"), mode="w")
        stream = container.add_stream("h264", rate=int(export_fps))
        stream.width, stream.height, stream.pix_fmt = w, h, "yuv420p"
        stream.options = {"preset": preset, "crf": crf, "g": str(int(export_fps))}
        containers[cam], streams[cam] = container, stream
    return containers, streams, dims


def _load_parquet_shard(d_path: Path, pq_cache: dict[Path, dict[str, Any]]) -> dict[str, Any]:
    if d_path in pq_cache:
        return pq_cache[d_path]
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
    return pq_cache[d_path]


def _append_episode_rows(
    acc: _MergeAccum,
    *,
    shard: dict[str, Any],
    idxs: np.ndarray,
    s_idx: int,
    src_name: str,
    old_ep_idx: int,
    ep_meta: dict[str, Any],
    task_ov_norm: dict[int, str],
    task_table_map: dict[int, str],
    mode: str,
    fps: float,
    export_fps: float,
    expected_state_dim: int,
    expected_action_dim: int,
) -> list[str]:
    raw_ep_tasks = ep_meta.get("tasks")
    ep_task_first = (
        str(raw_ep_tasks[0])
        if isinstance(raw_ep_tasks, (list, tuple, np.ndarray)) and len(raw_ep_tasks) > 0
        else (str(raw_ep_tasks) if isinstance(raw_ep_tasks, str) else "")
    )
    default_ep_task = task_ov_norm.get(s_idx) or ep_task_first or "robot demonstration"
    ep_unique_tasks: list[str] = []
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
        if t_text not in acc.task_to_idx:
            acc.task_to_idx[t_text] = len(acc.tasks_list)
            acc.tasks_list.append(t_text)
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

        st_vals = _validate_numeric_row(shard["state"][row_i], expected_state_dim, "observation.state", src_name, old_ep_idx, local_f)
        ac_vals = _validate_numeric_row(shard["action"][row_i], expected_action_dim, "action", src_name, old_ep_idx, local_f)
        acc.all_ep_idx.append(acc.new_ep_idx)
        acc.all_frame_idx.append(local_f)
        acc.all_index.append(acc.global_frame + local_f)
        acc.all_ts.append(rel_ts)
        acc.all_task_idx.append(acc.task_to_idx[t_text])
        acc.all_state.append(st_vals)
        acc.all_action.append(ac_vals)
    return ep_unique_tasks


def _merge_episode_videos(
    acc: _MergeAccum,
    *,
    ep_row: dict[str, Any],
    s_idx: int,
    src_root: Path,
    meta: dict[str, Any],
    old_ep_idx: int,
    ep_meta: dict[str, Any],
    seg_len: int,
    canonical_cams: list[str],
    cam_map: dict[str, str],
    mode: str,
    fps: float,
    export_fps: float,
    target: Path,
    sharded_cam_map: dict[str, dict[tuple[int, Path], int]],
    phys_containers: dict[str, av.container.OutputContainer],
    phys_streams: dict[str, av.video.stream.VideoStream],
    phys_dims: dict[str, tuple[int, int]],
) -> None:
    src_cam_paths = episode_camera_paths(src_root, meta, old_ep_idx)
    for target_cam in canonical_cams:
        src_cam = cam_map[target_cam]
        src_mp4 = src_cam_paths[src_cam].resolve()
        if not src_mp4.is_file():
            raise FileNotFoundError(f"源集 #{s_idx} 轨迹 #{old_ep_idx} 缺少视频文件：{src_mp4}")
        old_from = _finite_float_or(ep_meta.get(f"videos/{src_cam}/from_timestamp"), 0.0)
        explicit_to = _finite_float_or(ep_meta.get(f"videos/{src_cam}/to_timestamp"), -1.0)
        src_to_ts = explicit_to if explicit_to > old_from else None

        if mode == "safe_sharded":
            key = (s_idx, src_mp4)
            fmap = sharded_cam_map[target_cam]
            if key not in fmap:
                f_idx = len(fmap)
                fmap[key] = f_idx
                dst_mp4 = target / "videos" / target_cam / "chunk-000" / f"file-{f_idx:03d}.mp4"
                acc.link_modes.add(_link_or_copy(src_mp4, dst_mp4))
            else:
                f_idx = fmap[key]
            ep_row[f"videos/{target_cam}/chunk_index"] = 0
            ep_row[f"videos/{target_cam}/file_index"] = f_idx
            ep_row[f"videos/{target_cam}/from_timestamp"] = round(old_from, 6)
            ep_row[f"videos/{target_cam}/to_timestamp"] = round(old_from + (seg_len / max(fps, 1.0)), 6)
        else:
            w, h = phys_dims[target_cam]
            written = _encode_trimmed_video_segment(
                src_mp4, container=phys_containers[target_cam], out_stream=phys_streams[target_cam],
                fps=fps, src_from_ts=old_from, src_to_ts=src_to_ts, trim_in=0, trim_out=seg_len - 1,
                global_frame_offset=acc.global_frame, target_width=w, target_height=h,
            )
            if written != seg_len:
                raise RuntimeError(
                    f"统一重编码源集 #{s_idx} 轨迹 #{old_ep_idx} 相机 {src_cam} 帧数不匹配：期望 {seg_len}，实际 {written}"
                )
            ep_row[f"videos/{target_cam}/chunk_index"] = 0
            ep_row[f"videos/{target_cam}/file_index"] = 0
            ep_row[f"videos/{target_cam}/from_timestamp"] = round(acc.global_frame / export_fps, 6)
            ep_row[f"videos/{target_cam}/to_timestamp"] = round((acc.global_frame + seg_len) / export_fps, 6)


def _write_merged_outputs(
    acc: _MergeAccum,
    *,
    target: Path,
    ref_info: dict[str, Any],
    probe: dict[str, Any],
    canonical_cams: list[str],
    mode: str,
    export_fps: float,
    phys_dims: dict[str, tuple[int, int]],
    val_ratio: float,
    resolved_sources: list[Path],
    remaps_norm: dict[int, dict[str, str]],
    started: float,
) -> dict[str, Any]:
    ref_features = ref_info.get("features") or {}
    data_table = pa.table({
        "episode_index": pa.array(acc.all_ep_idx, type=pa.int64()),
        "frame_index": pa.array(acc.all_frame_idx, type=pa.int64()),
        "index": pa.array(acc.all_index, type=pa.int64()),
        "timestamp": pa.array(acc.all_ts, type=pa.float32()),
        "task_index": pa.array(acc.all_task_idx, type=pa.int64()),
        "observation.state": pa.array(acc.all_state, type=pa.list_(pa.float32())),
        "action": pa.array(acc.all_action, type=pa.list_(pa.float32())),
    })
    pq.write_table(data_table, target / "data" / "chunk-000" / "file-000.parquet")
    pq.write_table(pa.Table.from_pylist(acc.new_episode_rows), target / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", acc.tasks_list)

    state_dim = len(acc.all_state[0]) if acc.all_state else 0
    action_dim = len(acc.all_action[0]) if acc.all_action else 0
    new_features: dict[str, Any] = {
        "observation.state": {
            "dtype": "float32", "shape": [state_dim],
            **({"names": ref_features["observation.state"]["names"]}
               if isinstance(ref_features.get("observation.state"), dict) and ref_features["observation.state"].get("names") else {}),
        },
        "action": {
            "dtype": "float32", "shape": [action_dim],
            **({"names": ref_features["action"]["names"]}
               if isinstance(ref_features.get("action"), dict) and ref_features["action"].get("names") else {}),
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
            shape, codec_name = [h, w, 3], "h264"
        else:
            shape = [int(det.get("height") or 240), int(det.get("width") or 320), 3]
            codec_name = str(det.get("codec") or "h264")
        new_features[cam] = {
            "dtype": "video", "shape": shape, "names": ["height", "width", "channels"],
            "info": {
                "video.fps": export_fps, "video.codec": codec_name,
                "video.height": int(shape[0]), "video.width": int(shape[1]),
                "video.pix_fmt": "yuv420p", "video.is_depth_map": False, "has_audio": False,
            },
        }

    splits = compute_splits_dict(len(acc.new_episode_rows), val_ratio)
    new_info: dict[str, Any] = {
        "codebase_version": "v3.0",
        "robot_type": ref_info.get("robot_type") or "LeRobot Merged",
        "total_episodes": len(acc.new_episode_rows), "total_frames": acc.global_frame,
        "total_tasks": len(acc.tasks_list), "chunks_size": 1000, "fps": export_fps, "splits": splits,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet", "features": new_features,
    }
    if canonical_cams:
        new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
    (target / "meta" / "info.json").write_text(json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")

    stats_payload, stats_warnings = compute_lerobot_stats(
        target_root=target, cameras=canonical_cams, all_state=acc.all_state, all_action=acc.all_action,
        all_ts=acc.all_ts, all_frame_idx=acc.all_frame_idx, all_ep_idx=acc.all_ep_idx,
        all_index=acc.all_index, all_task_idx=acc.all_task_idx,
        state_names=_extract_channel_names(ref_features, "observation.state"),
        action_names=_extract_channel_names(ref_features, "action"),
    )
    (target / "meta" / "stats.json").write_text(json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")

    ts_verify = verify_exported_timestamps(target, acc.new_episode_rows, canonical_cams, export_fps)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    report = {
        "generator": f"robodata-merge {APP_VERSION} (rules {RULE_VERSION})",
        "merged_at": datetime.now(timezone.utc).isoformat(), "mode": mode, "elapsed_ms": elapsed_ms,
        "sources": [str(p) for p in resolved_sources], "camera_remaps": {str(k): v for k, v in remaps_norm.items()},
        "episodes_merged": len(acc.new_episode_rows), "frames_merged": acc.global_frame, "tasks_merged": len(acc.tasks_list),
        "splits": splits, "skipped_short": acc.skipped_short, "video_link_modes": sorted(acc.link_modes),
        "stats_warnings": stats_warnings, "timestamp_verification": ts_verify,
    }
    (target / "MERGE_REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    md_lines = [
        "# RoboData 多批次安全合并报告", "",
        f"- **合并模式**：`{mode}`（耗时 `{elapsed_ms} ms`）",
        f"- **合并源集**：`{len(resolved_sources)}` 个目录 → 输出 **`{len(acc.new_episode_rows)}` 条轨迹 / `{acc.global_frame}` 帧 / `{len(acc.tasks_list)}` 个任务**",
        f"- **数据集切分**：`{json.dumps(splits, ensure_ascii=False)}`",
        f"- **meta/stats.json 重算**：已生成（零方差通道预警 `{len(stats_warnings)}` 项）",
        f"- **视频时间戳容差自检**：`{'PASS' if ts_verify['ok'] else 'WARN'}`（校验 `{ts_verify['checked_segments']}` 段，最大漂移 `{ts_verify['max_duration_drift_s']} s`）", "",
    ]
    (target / "MERGE_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")
    return {"splits": splits, "stats_warnings": stats_warnings, "ts_verify": ts_verify, "elapsed_ms": elapsed_ms}


def _cleanup_failed_merge(target: Path, *, created_target: bool) -> None:
    if created_target and target.exists():
        shutil.rmtree(target, ignore_errors=True)
        return
    if not target.is_dir():
        return
    for child in ("meta", "data", "videos", "MERGE_REPORT.json", "MERGE_REPORT.md"):
        p = target / child
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink(missing_ok=True)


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
    min_frames = max(1, int(min_frames))
    resolved_sources = [normalize_user_path(p) for p in source_paths]
    target = normalize_user_path(output_dir)
    _validate_merge_target(resolved_sources, target, mode=mode, val_ratio=val_ratio)

    probe = probe_merge_sources(resolved_sources)
    if not probe["can_merge"]:
        raise ValueError("；".join(probe["blocking_errors"]))

    started = time.perf_counter()
    fps = float(probe["canonical_fps"])
    export_fps = float(max(1, int(round(fps)))) if mode == "reencode_h264" else fps
    canonical_cams = list(target_cameras) if target_cameras is not None else list(probe["canonical_cameras"])
    remaps_norm = {int(k): {str(sk): str(sv) for sk, sv in v.items()} for k, v in (camera_remaps or {}).items()}
    task_ov_norm = {int(k): str(v).strip() for k, v in (task_overrides or {}).items() if str(v).strip()}
    loaded_metas, source_cam_lookup = build_source_camera_lookups(resolved_sources, canonical_cams, remaps_norm)

    created_target = not target.exists()
    acc = _MergeAccum()
    sharded_cam_map: dict[str, dict[tuple[int, Path], int]] = {cam: {} for cam in canonical_cams}
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}
    merge_failed = False

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in canonical_cams:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        if mode == "reencode_h264":
            phys_containers, phys_streams, phys_dims = _init_reencode_streams(
                target, canonical_cams, probe, export_fps=export_fps,
                target_width=target_width, target_height=target_height,
            )

        for s_idx, (src_root, meta) in enumerate(zip(resolved_sources, loaded_metas)):
            pq_cache: dict[Path, dict[str, Any]] = {}
            task_table_map = {
                int(tid): str(entry["task"]).strip()
                for tid, entry in (meta.get("tasks") or {}).items()
                if isinstance(entry, dict) and entry.get("task")
            }
            for old_ep_idx in sorted(int(i) for i in meta["episode_indices"]):
                ep_meta = meta["episodes"][old_ep_idx]
                shard = _load_parquet_shard(episode_paths(src_root, meta, old_ep_idx)[0].resolve(), pq_cache)
                idxs = np.nonzero(shard["ep"] == old_ep_idx)[0]
                seg_len = int(len(idxs))
                if seg_len <= 0:
                    continue
                if seg_len < min_frames:
                    label = f"{src_root.name}#ep{old_ep_idx}（{seg_len} 帧 < {min_frames}）"
                    if skip_short:
                        acc.skipped_short.append(label)
                        continue
                    raise ValueError(f"源轨迹 {label} 短于最短帧保护（min_frames={min_frames}），请调低 min_frames 或开启 skip_short")

                ep_unique_tasks = _append_episode_rows(
                    acc, shard=shard, idxs=idxs, s_idx=s_idx, src_name=src_root.name, old_ep_idx=old_ep_idx,
                    ep_meta=ep_meta, task_ov_norm=task_ov_norm, task_table_map=task_table_map,
                    mode=mode, fps=fps, export_fps=export_fps,
                    expected_state_dim=int(probe["canonical_state_dim"]),
                    expected_action_dim=int(probe["canonical_action_dim"]),
                )
                ep_row: dict[str, Any] = {
                    "episode_index": acc.new_ep_idx, "tasks": ep_unique_tasks, "length": seg_len,
                    "dataset_from_index": acc.global_frame, "dataset_to_index": acc.global_frame + seg_len,
                    "data/chunk_index": 0, "data/file_index": 0,
                }
                _merge_episode_videos(
                    acc, ep_row=ep_row, s_idx=s_idx, src_root=src_root, meta=meta, old_ep_idx=old_ep_idx,
                    ep_meta=ep_meta, seg_len=seg_len, canonical_cams=canonical_cams,
                    cam_map=source_cam_lookup[s_idx], mode=mode, fps=fps, export_fps=export_fps,
                    target=target, sharded_cam_map=sharded_cam_map,
                    phys_containers=phys_containers, phys_streams=phys_streams, phys_dims=phys_dims,
                )
                acc.new_episode_rows.append(ep_row)
                acc.global_frame += seg_len
                acc.new_ep_idx += 1

        if not acc.new_episode_rows:
            raise ValueError("合并后没有保留任何有效轨迹")

        if mode == "reencode_h264":
            for cam in canonical_cams:
                for pkt in phys_streams[cam].encode():
                    phys_containers[cam].mux(pkt)
            for container in phys_containers.values():
                container.close()
            phys_containers.clear()

        out_meta = _write_merged_outputs(
            acc, target=target, ref_info=loaded_metas[0]["info"], probe=probe, canonical_cams=canonical_cams,
            mode=mode, export_fps=export_fps, phys_dims=phys_dims, val_ratio=val_ratio,
            resolved_sources=resolved_sources, remaps_norm=remaps_norm, started=started,
        )
    except BaseException:
        merge_failed = True
        raise
    finally:
        for container in phys_containers.values():
            try:
                container.close()
            except Exception as close_exc:
                logger.debug("Merge container close ignored: %s", close_exc)
        if merge_failed:
            _cleanup_failed_merge(target, created_target=created_target)

    logger.info("Merged %d sources into %s (%d eps, %d frames)", len(resolved_sources), target, len(acc.new_episode_rows), acc.global_frame)
    return {
        "output_dir": str(target), "mode": mode, "elapsed_ms": out_meta["elapsed_ms"],
        "sources_count": len(resolved_sources), "episodes_merged": len(acc.new_episode_rows),
        "frames_merged": acc.global_frame, "tasks_merged": len(acc.tasks_list),
        "splits": out_meta["splits"], "skipped_short": acc.skipped_short,
        "stats_warnings": out_meta["stats_warnings"], "timestamp_verification": out_meta["ts_verify"],
        "video_link_modes": sorted(acc.link_modes), "cross_device_copy": "copy" in acc.link_modes,
    }
