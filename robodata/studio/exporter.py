"""Non-destructive logical hardlink and physical H.264 LeRobot v3.0 dataset exporter."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
import time
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import APP_VERSION, RULE_VERSION
from .fs import normalize_user_path
from .lerobot_stats import (
    _encode_trimmed_video_segment,
    _extract_channel_names,
    _finite_float_or,
    _link_or_copy,
    compute_lerobot_stats,
    compute_splits_dict,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .metrics import apply_spike_repairs_to_matrices


def export_clean_lerobot_v3(
    session_meta: dict[str, Any],
    episodes_data: dict[int, dict[str, Any]],
    episodes_summary: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    output_dir: Path,
    mode: str = "logical",
    subtask_mode: str = "split_episodes",
    min_frames: int = 1,
    skip_short: bool = False,
    val_ratio: float = 0.0,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Export curated, relabeled, trimmed & segmented dataset into clean LeRobot v3.0."""
    from .curation import compute_before_after_summary, normalize_segments

    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("子任务导出模式必须是 split_episodes 或 dense_task_index")
    if val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集比例 val_ratio 必须在 [0.0, 0.5) 之间")
    min_frames = max(1, int(min_frames))

    source_root = normalize_user_path(session_meta["root_path"])
    target = normalize_user_path(output_dir)
    if target == source_root or target.is_relative_to(source_root) or source_root.is_relative_to(target):
        raise ValueError("导出目标目录不能与原始数据目录重合或嵌套，以确保原始数据 100% 只读安全")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"导出目标路径已存在且为普通文件，请指定目录路径：{target}")
        if any(target.iterdir()):
            raise ValueError(f"导出目录非空，请指定一个新的空目录：{target}")

    started = time.perf_counter()
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}
    segments_map = recipe.get("segments") or {}
    spike_repairs_map = recipe.get("spike_repairs") or {}
    info = session_meta["info"]
    fps = float(session_meta["fps"])
    cameras: list[str] = list(session_meta["cameras"])
    media_kind: str = str(session_meta.get("media_kind") or "video")
    effective_mode = "physical" if media_kind == "frames" else mode

    ordered_eps = sorted(episodes_summary, key=lambda item: int(item["episode_index"]))
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]] = []
    skipped_short: list[str] = []
    too_short_errors: list[str] = []

    for ep in ordered_eps:
        ep_idx = int(ep["episode_index"])
        key = str(ep_idx)
        if decisions.get(key) == "drop":
            continue
        n_frames = int(ep["row_count"])
        if n_frames <= 0:
            continue
        base_task = str(task_overrides.get(key) or ep.get("task") or "robot demonstration").strip() or "robot demonstration"
        segs = normalize_segments(segments_map.get(key), n_frames, base_task)
        trim = trims.get(key)
        if segs and trim and n_frames > 0:
            t_in_c = max(0, min(n_frames - 1, int(trim[0])))
            t_out_c = max(t_in_c, min(n_frames - 1, int(trim[1])))
            clamped = []
            for s in segs:
                ns, ne = max(s["start"], t_in_c), min(s["end"], t_out_c)
                if ns <= ne:
                    clamped.append({"start": ns, "end": ne, "task": s["task"]})
            segs = clamped

        if segs and subtask_mode == "split_episodes":
            for seg_i, seg in enumerate(segs):
                seg_len = seg["end"] - seg["start"] + 1
                if seg_len < min_frames:
                    label = f"轨迹 #{ep_idx} 第 {seg_i + 1} 段（{seg_len} 帧 < {min_frames}）"
                    if skip_short:
                        skipped_short.append(label)
                        continue
                    too_short_errors.append(label)
                    continue
                kept_plan.append((ep_idx, seg["start"], seg["end"], [seg["task"]] * seg_len, ep))
        elif segs and subtask_mode == "dense_task_index":
            t_in = segs[0]["start"]
            t_out = segs[-1]["end"]
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                if skip_short:
                    skipped_short.append(label)
                    continue
                too_short_errors.append(label)
                continue
            frame_tasks = [segs[0]["task"]] * seg_len
            prev_task = segs[0]["task"]
            prev_end = t_in - 1
            for seg in segs:
                if seg["start"] > prev_end + 1:
                    for gf in range(prev_end + 1, seg["start"]):
                        frame_tasks[gf - t_in] = prev_task
                for f in range(seg["start"], seg["end"] + 1):
                    frame_tasks[f - t_in] = seg["task"]
                prev_task = seg["task"]
                prev_end = seg["end"]
            kept_plan.append((ep_idx, t_in, t_out, frame_tasks, ep))
        else:
            trim = trims.get(key)
            if trim:
                t_in = max(0, min(n_frames - 1, int(trim[0])))
                t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            else:
                t_in, t_out = 0, n_frames - 1
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                if skip_short:
                    skipped_short.append(label)
                    continue
                too_short_errors.append(label)
                continue
            kept_plan.append((ep_idx, t_in, t_out, [base_task] * seg_len, ep))

    if too_short_errors:
        preview = "、".join(too_short_errors[:5])
        raise ValueError(
            f"检测到 {len(too_short_errors)} 条保留轨迹/子任务短于最短长度保护（min_frames={min_frames}）：{preview}。"
            "请放宽裁剪范围、降低 min_frames，或勾选「自动跳过过短片段」后再导出。"
        )

    if not kept_plan:
        raise ValueError("没有保留任何有效轨迹，无法导出空数据集")

    expected_state_dim: int | None = None
    expected_action_dim: int | None = None
    for old_ep_idx, _t_in, _t_out, _ft, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        s_mat = cached["state"]
        a_mat = cached["action"]
        s_dim = int(s_mat.shape[1]) if s_mat.ndim == 2 else 0
        a_dim = int(a_mat.shape[1]) if a_mat.ndim == 2 else 0
        if expected_state_dim is None:
            expected_state_dim, expected_action_dim = s_dim, a_dim
        elif s_dim != expected_state_dim or a_dim != expected_action_dim:
            raise ValueError(
                f"保留轨迹 #{old_ep_idx} 的状态/动作维度 ({s_dim}/{a_dim}) 与首条保留轨迹 ({expected_state_dim}/{expected_action_dim}) 不一致，请先剔除异常轨迹再导出"
            )

    for old_ep_idx, _t_in, _t_out, _ft, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        if media_kind == "frames":
            providers = cached.get("frame_providers") or {}
            for cam in cameras:
                prov = providers.get(cam)
                if prov is None or int(prov.frame_count) <= _t_out:
                    avail = int(prov.frame_count) if prov is not None else 0
                    raise ValueError(
                        f"轨迹 #{old_ep_idx} 相机 {cam} 可用帧数（{avail}）不足以覆盖导出终点帧 {_t_out}，请裁剪或剔除后再导出"
                    )
        else:
            cam_paths = cached.get("camera_paths") or {}
            for cam in cameras:
                vpath = Path(cam_paths[cam]).resolve() if cam in cam_paths else None
                if vpath is None or not vpath.is_file():
                    raise ValueError(
                        f"轨迹 #{old_ep_idx} 缺少相机 {cam} 的视频文件，请先剔除该坏片再导出"
                    )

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

    logical_cam_map: dict[str, dict[Path, int]] = {cam: {} for cam in cameras}
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}

    export_fps = float(max(1, int(round(fps)))) if effective_mode == "physical" else fps
    global_frame = 0
    total_steps = len(kept_plan)
    export_failed = False

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in cameras:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        if effective_mode == "physical":
            for cam in cameras:
                feat = (info.get("features") or {}).get(cam) or {}
                shape = feat.get("shape") or [240, 320, 3]
                h = int(shape[0]) if len(shape) >= 2 else 240
                w = int(shape[1]) if len(shape) >= 2 else 320
                first_ep_meta = episodes_data[kept_plan[0][0]]
                cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
                if cam_info.get("width") and cam_info.get("height"):
                    w, h = int(cam_info["width"]), int(cam_info["height"])
                w = max(2, w - (w % 2))
                h = max(2, h - (h % 2))
                phys_dims[cam] = (w, h)
                out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                container = av.open(str(out_mp4), mode="w")
                stream = container.add_stream("h264", rate=int(export_fps))
                stream.width = w
                stream.height = h
                stream.pix_fmt = "yuv420p"
                stream.options = {"preset": "fast", "crf": "23", "g": str(int(export_fps))}
                phys_containers[cam] = container
                phys_streams[cam] = stream

        for new_ep_idx, (old_ep_idx, t_in, t_out, frame_tasks, _ep_summary) in enumerate(kept_plan):
            if progress_cb:
                progress_cb({
                    "stage": "exporting",
                    "completed": new_ep_idx,
                    "total": total_steps,
                    "episode_index": old_ep_idx,
                })
            cached = episodes_data[old_ep_idx]
            ep_repairs = spike_repairs_map.get(str(old_ep_idx))
            state_mat, action_mat, _ = apply_spike_repairs_to_matrices(
                cached["state"],
                cached["action"],
                ep_repairs,
            )
            ts_arr: np.ndarray = cached["timestamps"]

            seg_len = t_out - t_in + 1
            from_index = global_frame
            ep_unique_tasks: list[str] = []

            raw_base = ts_arr[t_in] if len(ts_arr) > t_in else None
            base_ts = _finite_float_or(raw_base, t_in / max(fps, 1.0))
            for local_f in range(seg_len):
                src_f = t_in + local_f
                task_text = frame_tasks[local_f]
                if task_text not in task_to_idx:
                    task_to_idx[task_text] = len(tasks_list)
                    tasks_list.append(task_text)
                if task_text not in ep_unique_tasks:
                    ep_unique_tasks.append(task_text)
                t_idx = task_to_idx[task_text]

                if effective_mode == "physical":
                    rel_ts = round(local_f / export_fps, 6)
                else:
                    cur_ts = _finite_float_or(ts_arr[src_f] if len(ts_arr) > src_f else None, base_ts + local_f / max(fps, 1.0))
                    rel_ts = round(cur_ts - base_ts, 6)
                    if not math.isfinite(rel_ts):
                        rel_ts = round(local_f / max(fps, 1.0), 6)
                all_ep_idx.append(new_ep_idx)
                all_frame_idx.append(local_f)
                all_index.append(global_frame + local_f)
                all_ts.append(rel_ts)
                all_task_idx.append(t_idx)
                all_state.append(state_mat[src_f].astype(np.float32).tolist())
                all_action.append(action_mat[src_f].astype(np.float32).tolist())

            ep_row: dict[str, Any] = {
                "episode_index": new_ep_idx,
                "tasks": ep_unique_tasks,
                "length": seg_len,
                "dataset_from_index": from_index,
                "dataset_to_index": from_index + seg_len,
                "data/chunk_index": 0,
                "data/file_index": 0,
            }

            if media_kind == "frames":
                frame_providers = cached.get("frame_providers") or {}
                new_from = round(global_frame / export_fps, 6)
                new_to = round((global_frame + seg_len) / export_fps, 6)
                for cam in cameras:
                    provider = frame_providers.get(cam)
                    if provider is None:
                        raise RuntimeError(f"轨迹 {old_ep_idx} 缺少相机 {cam} 的帧数据源")
                    w, h = phys_dims[cam]
                    for local_f in range(seg_len):
                        rgb = provider.get_rgb(t_in + local_f)
                        out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                        if out_frame.width != w or out_frame.height != h:
                            out_frame = out_frame.reformat(width=w, height=h, format="yuv420p")
                        out_frame.pts = global_frame + local_f
                        for pkt in phys_streams[cam].encode(out_frame):
                            phys_containers[cam].mux(pkt)
                    ep_row[f"videos/{cam}/chunk_index"] = 0
                    ep_row[f"videos/{cam}/file_index"] = 0
                    ep_row[f"videos/{cam}/from_timestamp"] = new_from
                    ep_row[f"videos/{cam}/to_timestamp"] = new_to
            else:
                cam_paths: dict[str, Path] = cached["camera_paths"]
                cam_segments: dict[str, dict[str, float | None]] = cached["camera_segments"]

                if effective_mode == "logical":
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        file_map = logical_cam_map[cam]
                        if src_mp4 not in file_map:
                            file_idx = len(file_map)
                            file_map[src_mp4] = file_idx
                            dst_mp4 = target / "videos" / cam / "chunk-000" / f"file-{file_idx:03d}.mp4"
                            link_modes.add(_link_or_copy(src_mp4, dst_mp4))
                        else:
                            file_idx = file_map[src_mp4]
                        seg = cam_segments.get(cam) or {}
                        old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
                        new_from = round(old_from + (t_in / max(fps, 1.0)), 6)
                        new_to = round(old_from + ((t_out + 1) / max(fps, 1.0)), 6)
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = file_idx
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to
                else:
                    new_from = round(global_frame / export_fps, 6)
                    new_to = round((global_frame + seg_len) / export_fps, 6)
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        seg = cam_segments.get(cam) or {}
                        old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
                        raw_old_to = seg.get("to_timestamp")
                        old_to = _finite_float_or(raw_old_to, -1.0)
                        w, h = phys_dims[cam]
                        written = _encode_trimmed_video_segment(
                            src_mp4,
                            container=phys_containers[cam],
                            out_stream=phys_streams[cam],
                            fps=fps,
                            src_from_ts=old_from,
                            src_to_ts=old_to if old_to > old_from else None,
                            trim_in=t_in,
                            trim_out=t_out,
                            global_frame_offset=global_frame,
                            target_width=w,
                            target_height=h,
                        )
                        if written != seg_len:
                            raise RuntimeError(
                                f"物理裁剪编码相机 {cam}（轨迹 {old_ep_idx}）帧数不匹配：期望 {seg_len} 帧，实际 {written} 帧"
                            )
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = 0
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to

            new_episode_rows.append(ep_row)
            global_frame += seg_len

        if effective_mode == "physical":
            for cam in cameras:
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
        src_features = info.get("features") or {}
        first_ep_meta = episodes_data[kept_plan[0][0]]
        new_features: dict[str, Any] = {
            "observation.state": {
                "dtype": "float32",
                "shape": [state_dim],
                **({"names": src_features["observation.state"]["names"]}
                   if isinstance(src_features.get("observation.state"), dict) and src_features["observation.state"].get("names")
                   else {}),
            },
            "action": {
                "dtype": "float32",
                "shape": [action_dim],
                **({"names": src_features["action"]["names"]}
                   if isinstance(src_features.get("action"), dict) and src_features["action"].get("names")
                   else {}),
            },
            "timestamp": {"dtype": "float32", "shape": [1]},
            "frame_index": {"dtype": "int64", "shape": [1]},
            "episode_index": {"dtype": "int64", "shape": [1]},
            "index": {"dtype": "int64", "shape": [1]},
            "task_index": {"dtype": "int64", "shape": [1]},
        }
        for cam in cameras:
            src_cam_feat = src_features.get(cam) or {}
            cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
            if effective_mode == "physical" and cam in phys_dims:
                w, h = phys_dims[cam]
                shape = [h, w, 3]
                codec_name = "h264"
            else:
                src_shape = src_cam_feat.get("shape")
                if isinstance(src_shape, list) and len(src_shape) >= 2:
                    shape = list(src_shape)
                elif cam_info.get("width") and cam_info.get("height"):
                    shape = [int(cam_info["height"]), int(cam_info["width"]), 3]
                else:
                    shape = [240, 320, 3]
                vinfo = src_cam_feat.get("video_info") or src_cam_feat.get("info") or {}
                codec_name = str(cam_info.get("codec") or vinfo.get("video.codec") or "h264")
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
            "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
            "total_episodes": len(new_episode_rows),
            "total_frames": global_frame,
            "total_tasks": len(tasks_list),
            "chunks_size": 1000,
            "fps": export_fps,
            "splits": splits,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "features": new_features,
        }
        if cameras:
            new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
        (target / "meta" / "info.json").write_text(
            json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        stats_payload, stats_warnings = compute_lerobot_stats(
            target_root=target,
            cameras=cameras,
            all_state=all_state,
            all_action=all_action,
            all_ts=all_ts,
            all_frame_idx=all_frame_idx,
            all_ep_idx=all_ep_idx,
            all_index=all_index,
            all_task_idx=all_task_idx,
            state_names=_extract_channel_names(src_features, "observation.state"),
            action_names=_extract_channel_names(src_features, "action"),
        )
        (target / "meta" / "stats.json").write_text(
            json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )

        ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
    except Exception:
        export_failed = True
        raise
    finally:
        for container in phys_containers.values():
            try:
                container.close()
            except Exception:
                pass
        if export_failed:
            if created_target and target.exists():
                shutil.rmtree(target, ignore_errors=True)
            elif target.is_dir():
                for child in ("meta", "data", "videos", "QUALITY_REPORT.json", "QUALITY_REPORT.md"):
                    p = target / child
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    elif p.exists():
                        p.unlink(missing_ok=True)

    summary = compute_before_after_summary(episodes_summary, recipe, repo_or_path=str(source_root))
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    report_payload = {
        "generator": f"robodata-studio {APP_VERSION} (rules {RULE_VERSION})",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "export_mode": effective_mode,
        "subtask_mode": subtask_mode,
        "min_frames": min_frames,
        "skipped_short": skipped_short,
        "splits": splits,
        "video_link_modes": sorted(link_modes),
        "elapsed_ms": elapsed_ms,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "before_after": summary,
        "recipe": recipe,
    }
    (target / "QUALITY_REPORT.json").write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_lines = [
        "# RoboData Studio 清洗导出报告",
        "",
        f"- **导出模式**：`{effective_mode}` / 子任务模式 `{subtask_mode}`（耗时 `{elapsed_ms} ms`）",
        f"- **轨迹数量**：`{summary['episodes_before']}` → **`{len(new_episode_rows)}`**（剔除 `{summary['dropped_count']}` 条坏片，跳过过短 `{len(skipped_short)}` 条）",
        f"- **总帧数**：`{summary['frames_before']}` → **`{global_frame}`**（裁剪 `{summary['trimmed_episodes']}` 条轨迹，净省 `{summary['removed_frames']}` 帧 / `{summary['frame_savings_pct']}%`；线性插值修复 `{summary['repaired_spike_count']}` 处孤立单帧飞点）",
        f"- **任务指令**：重标 `{summary['relabeled_episodes']}` 条 · 切分子任务 `{summary['segmented_episodes']}` 条（输出 `{len(tasks_list)}` 个任务指令）",
        f"- **数据集切分**：`{json.dumps(splits, ensure_ascii=False)}`",
        f"- **meta/stats.json 重算**：已生成（含 `q01/q99`；零方差预警 `{len(stats_warnings)}` 项）",
        f"- **视频时间戳容差自检**：`{'PASS' if ts_verify['ok'] else 'WARN'}`（校验 `{ts_verify['checked_segments']}` 段，最大漂移 `{ts_verify['max_duration_drift_s']} s`）",
        "",
    ]
    (target / "QUALITY_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")

    if progress_cb:
        progress_cb({"stage": "done", "completed": total_steps, "total": total_steps})

    return {
        "output_dir": str(target),
        "mode": effective_mode,
        "subtask_mode": subtask_mode,
        "elapsed_ms": elapsed_ms,
        "episodes_exported": len(new_episode_rows),
        "frames_exported": global_frame,
        "tasks_exported": len(tasks_list),
        "splits": splits,
        "skipped_short": skipped_short,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "video_link_modes": sorted(link_modes),
        "cross_device_copy": "copy" in link_modes,
        "repaired_spike_episodes": summary["repaired_spike_episodes"],
        "repaired_spike_count": summary["repaired_spike_count"],
        "summary": summary,
    }
