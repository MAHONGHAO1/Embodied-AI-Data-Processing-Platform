"""Non-destructive logical hardlink and parallel physical H.264 LeRobot v3.0 dataset exporter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .export_accel import (
    build_acceleration_summary,
    format_accel_labels,
    open_h264_output_stream,
    resolve_physical_camera_dims,
    select_export_execution_plan,
    write_export_quality_reports,
)
from .export_pipeline import (
    dispatch_episode_frames,
    finalize_frame_encoder_workers,
    has_compressed_hdf5_providers,
    numpy_2d_to_arrow_list,
    resolve_video_preset,
    resolve_worker_error,
    start_frame_encoder_workers,
)
from .fs import normalize_user_path
from .lerobot_stats import (
    OnlineRgbStatsAccumulator,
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
    accel_mode: str = "auto",
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Export curated, relabeled, trimmed & segmented dataset into clean LeRobot v3.0."""
    from .curation import compute_before_after_summary, normalize_segments

    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("子任务导出模式必须是 split_episodes 或 dense_task_index")
    if accel_mode not in {"auto", "compat"}:
        raise ValueError("加速模式 accel_mode 必须是 auto 或 compat")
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
            segs = [
                {"start": max(s["start"], t_in_c), "end": min(s["end"], t_out_c), "task": s["task"]}
                for s in segs
                if max(s["start"], t_in_c) <= min(s["end"], t_out_c)
            ]

        if segs and subtask_mode == "split_episodes":
            for seg_i, seg in enumerate(segs):
                seg_len = seg["end"] - seg["start"] + 1
                if seg_len < min_frames:
                    label = f"轨迹 #{ep_idx} 第 {seg_i + 1} 段（{seg_len} 帧 < {min_frames}）"
                    (skipped_short if skip_short else too_short_errors).append(label)
                    continue
                kept_plan.append((ep_idx, seg["start"], seg["end"], [seg["task"]] * seg_len, ep))
        elif segs and subtask_mode == "dense_task_index":
            t_in, t_out = segs[0]["start"], segs[-1]["end"]
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                (skipped_short if skip_short else too_short_errors).append(label)
                continue
            frame_tasks = [segs[0]["task"]] * seg_len
            prev_task, prev_end = segs[0]["task"], t_in - 1
            for seg in segs:
                if seg["start"] > prev_end + 1:
                    for gf in range(prev_end + 1, seg["start"]):
                        frame_tasks[gf - t_in] = prev_task
                for f in range(seg["start"], seg["end"] + 1):
                    frame_tasks[f - t_in] = seg["task"]
                prev_task, prev_end = seg["task"], seg["end"]
            kept_plan.append((ep_idx, t_in, t_out, frame_tasks, ep))
        else:
            if trim:
                t_in = max(0, min(n_frames - 1, int(trim[0])))
                t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            else:
                t_in, t_out = 0, n_frames - 1
            seg_len = t_out - t_in + 1
            if seg_len < min_frames:
                label = f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）"
                (skipped_short if skip_short else too_short_errors).append(label)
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
        s_mat, a_mat = cached["state"], cached["action"]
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
    ep_idx_parts: list[np.ndarray] = []
    frame_idx_parts: list[np.ndarray] = []
    index_parts: list[np.ndarray] = []
    ts_parts: list[np.ndarray] = []
    task_idx_parts: list[np.ndarray] = []
    state_parts: list[np.ndarray] = []
    action_parts: list[np.ndarray] = []

    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    new_episode_rows: list[dict[str, Any]] = []
    link_modes: set[str] = set()

    logical_cam_map: dict[str, dict[Path, int]] = {cam: {} for cam in cameras}
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}
    phys_video_stats: dict[str, OnlineRgbStatsAccumulator] = {}
    actual_codecs: dict[str, str] = {}
    frame_enc_workers: dict[str, Any] = {}
    abort_event: Any = threading.Event()
    runtime_fallback: str | None = None
    process_worker_count = 0

    export_fps = float(max(1, int(round(fps)))) if effective_mode == "physical" else fps
    video_preset = resolve_video_preset()
    total_steps = len(kept_plan)
    total_planned_frames = sum(t_out - t_in + 1 for _ep_i, t_in, t_out, _ft, _ep in kept_plan)
    global_frame = 0
    export_failed = False
    last_progress_emit = 0.0

    if effective_mode == "physical" and cameras:
        phys_dims = resolve_physical_camera_dims(info, episodes_data[kept_plan[0][0]], cameras)

    exec_plan = select_export_execution_plan(
        accel_mode=accel_mode,
        effective_mode=effective_mode,
        media_kind=media_kind,
        cameras=cameras,
        total_frames=total_planned_frames,
        dims_by_cam=phys_dims,
        export_fps=export_fps,
        has_compressed_hdf5_frames=has_compressed_hdf5_providers(episodes_data, kept_plan, cameras),
    )
    cpu_count = int(exec_plan["cpu_count"])
    active_accel_zh = str(exec_plan["preview_label_zh"])
    active_accel_en = str(exec_plan["preview_label_en"])

    def _emit_progress(
        stage: str,
        *,
        completed_eps: int,
        completed_frames: int,
        episode_index: int | None = None,
        detail: str = "",
        force: bool = False,
    ) -> None:
        nonlocal last_progress_emit
        if progress_cb is None:
            return
        now = time.perf_counter()
        if not force and (now - last_progress_emit) < 0.15:
            return
        last_progress_emit = now
        elapsed_s = max(1e-3, now - started)
        cur_fps = round(completed_frames / elapsed_s, 1) if completed_frames > 0 else 0.0
        rem_frames = max(0, total_planned_frames - completed_frames)
        eta_s = round(rem_frames / cur_fps, 1) if cur_fps > 0.1 and rem_frames > 0 else 0.0
        payload: dict[str, Any] = {
            "stage": stage,
            "completed": completed_eps,
            "total": total_steps,
            "completed_frames": completed_frames,
            "total_frames": total_planned_frames,
            "fps": cur_fps,
            "eta_seconds": eta_s,
            "detail": detail,
            "accel_label": active_accel_zh,
            "accel_label_en": active_accel_en,
        }
        if episode_index is not None:
            payload["episode_index"] = episode_index
        progress_cb(payload)

    def _check_encoder_errors() -> None:
        root_err = resolve_worker_error(frame_enc_workers)
        if root_err is not None:
            raise root_err

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in cameras:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        if effective_mode == "physical" and cameras:
            x264_threads = max(1, cpu_count // max(1, len(cameras)))
            if media_kind == "frames":
                frame_enc_workers, abort_event, runtime_fallback = start_frame_encoder_workers(
                    cameras=cameras,
                    phys_dims=phys_dims,
                    target=target,
                    export_fps=export_fps,
                    video_preset=video_preset,
                    x264_threads=x264_threads,
                    total_planned_frames=total_planned_frames,
                    plan=exec_plan,
                )
                process_worker_count = sum(1 for w in frame_enc_workers.values() if getattr(w, "is_process", False))
                if runtime_fallback:
                    active_accel_zh, active_accel_en, _, _ = format_accel_labels(
                        accel_mode=accel_mode,
                        effective_mode=effective_mode,
                        codecs=exec_plan.get("preferred_codecs") or {c: "libx264" for c in cameras},
                        process_worker_count=0,
                        fallback_suffix=True,
                    )
            else:
                pref_codecs = exec_plan.get("preferred_codecs") or {}
                pref_opts = exec_plan.get("preferred_opts") or {}
                for cam in cameras:
                    w, h = phys_dims[cam]
                    out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                    container, stream, used_codec = open_h264_output_stream(
                        out_mp4, width=w, height=h, export_fps=export_fps,
                        preset=video_preset, x264_threads=x264_threads,
                        preferred_codec=str(pref_codecs.get(cam) or "libx264"),
                        preferred_opts=pref_opts.get(cam),
                    )
                    phys_containers[cam] = container
                    phys_streams[cam] = stream
                    actual_codecs[cam] = used_codec
                    phys_video_stats[cam] = OnlineRgbStatsAccumulator(
                        max_samples=48, total_expected_frames=total_planned_frames
                    )
                active_accel_zh, active_accel_en, _, _ = format_accel_labels(
                    accel_mode=accel_mode,
                    effective_mode=effective_mode,
                    codecs=actual_codecs,
                    process_worker_count=0,
                )

        io_workers = min(8, cpu_count)
        io_pool: ThreadPoolExecutor | None = (
            ThreadPoolExecutor(max_workers=io_workers)
            if (effective_mode == "physical" and cameras and io_workers > 1)
            else None
        )
        try:
            for new_ep_idx, (old_ep_idx, t_in, t_out, frame_tasks, _ep_summary) in enumerate(kept_plan):
                _emit_progress(
                    "exporting",
                    completed_eps=new_ep_idx,
                    completed_frames=global_frame,
                    episode_index=old_ep_idx,
                    detail=f"ep #{old_ep_idx}",
                    force=True,
                )
                cached = episodes_data[old_ep_idx]
                state_mat, action_mat, _ = apply_spike_repairs_to_matrices(
                    cached["state"],
                    cached["action"],
                    spike_repairs_map.get(str(old_ep_idx)),
                )
                ts_arr: np.ndarray = cached["timestamps"]
                seg_len = t_out - t_in + 1
                from_index = global_frame
                ep_unique_tasks: list[str] = []

                ep_task_indices = np.empty(seg_len, dtype=np.int64)
                for local_f, task_text in enumerate(frame_tasks):
                    t_idx = task_to_idx.get(task_text)
                    if t_idx is None:
                        t_idx = len(tasks_list)
                        task_to_idx[task_text] = t_idx
                        tasks_list.append(task_text)
                    if task_text not in ep_unique_tasks:
                        ep_unique_tasks.append(task_text)
                    ep_task_indices[local_f] = t_idx

                if effective_mode == "physical":
                    ep_rel_ts = np.round(np.arange(seg_len, dtype=np.float64) / export_fps, 6).astype(np.float32)
                else:
                    raw_base = ts_arr[t_in] if len(ts_arr) > t_in else None
                    base_ts = _finite_float_or(raw_base, t_in / max(fps, 1.0))
                    ep_ts_f64 = np.empty(seg_len, dtype=np.float64)
                    for local_f in range(seg_len):
                        src_f = t_in + local_f
                        cur_ts = _finite_float_or(
                            ts_arr[src_f] if len(ts_arr) > src_f else None,
                            base_ts + local_f / max(fps, 1.0),
                        )
                        rel_ts = round(cur_ts - base_ts, 6)
                        ep_ts_f64[local_f] = rel_ts if math.isfinite(rel_ts) else round(local_f / max(fps, 1.0), 6)
                    ep_rel_ts = ep_ts_f64.astype(np.float32)

                ep_idx_parts.append(np.full(seg_len, new_ep_idx, dtype=np.int64))
                frame_idx_parts.append(np.arange(seg_len, dtype=np.int64))
                index_parts.append(np.arange(global_frame, global_frame + seg_len, dtype=np.int64))
                ts_parts.append(ep_rel_ts)
                task_idx_parts.append(ep_task_indices)
                state_parts.append(np.ascontiguousarray(state_mat[t_in : t_out + 1], dtype=np.float32))
                action_parts.append(np.ascontiguousarray(action_mat[t_in : t_out + 1], dtype=np.float32))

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
                        if frame_providers.get(cam) is None:
                            raise RuntimeError(f"轨迹 {old_ep_idx} 缺少相机 {cam} 的帧数据源")
                    dispatch_episode_frames(
                        cameras=cameras,
                        frame_providers=frame_providers,
                        workers=frame_enc_workers,
                        io_pool=io_pool,
                        t_in=t_in,
                        seg_len=seg_len,
                        global_frame=global_frame,
                        batch_size=min(32, max(8, io_workers * 2)),
                        check_errors=_check_encoder_errors,
                        on_batch_done=lambda done_f, ei=new_ep_idx, oei=old_ep_idx: _emit_progress(
                            "exporting",
                            completed_eps=ei,
                            completed_frames=done_f,
                            episode_index=oei,
                            detail=f"ep #{oei}",
                        ),
                    )
                    for cam in cameras:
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
                            ep_row[f"videos/{cam}/chunk_index"] = 0
                            ep_row[f"videos/{cam}/file_index"] = file_idx
                            ep_row[f"videos/{cam}/from_timestamp"] = round(old_from + (t_in / max(fps, 1.0)), 6)
                            ep_row[f"videos/{cam}/to_timestamp"] = round(old_from + ((t_out + 1) / max(fps, 1.0)), 6)
                    else:
                        new_from = round(global_frame / export_fps, 6)
                        new_to = round((global_frame + seg_len) / export_fps, 6)

                        def _recut_one_cam(cam: str) -> None:
                            src_mp4 = Path(cam_paths[cam]).resolve()
                            seg = cam_segments.get(cam) or {}
                            old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
                            old_to = _finite_float_or(seg.get("to_timestamp"), -1.0)
                            w, h = phys_dims[cam]
                            try:
                                written = _encode_trimmed_video_segment(
                                    src_mp4, container=phys_containers[cam], out_stream=phys_streams[cam],
                                    fps=fps, src_from_ts=old_from, src_to_ts=old_to if old_to > old_from else None,
                                    trim_in=t_in, trim_out=t_out, global_frame_offset=global_frame,
                                    target_width=w, target_height=h, stats_acc=phys_video_stats.get(cam),
                                )
                            except Exception:
                                if global_frame != 0 or actual_codecs.get(cam) == "libx264":
                                    raise
                                # First-episode HW encode() fallback to libx264 for video-source physical recut
                                out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                                try:
                                    phys_containers[cam].close()
                                except Exception:
                                    pass
                                out_mp4.unlink(missing_ok=True)
                                c_fb, s_fb, used_fb = open_h264_output_stream(
                                    out_mp4, width=w, height=h, export_fps=export_fps,
                                    preset=video_preset, x264_threads=x264_threads, preferred_codec="libx264",
                                )
                                phys_containers[cam], phys_streams[cam], actual_codecs[cam] = c_fb, s_fb, used_fb
                                phys_video_stats[cam] = OnlineRgbStatsAccumulator(
                                    max_samples=48, total_expected_frames=total_planned_frames
                                )
                                written = _encode_trimmed_video_segment(
                                    src_mp4, container=c_fb, out_stream=s_fb,
                                    fps=fps, src_from_ts=old_from, src_to_ts=old_to if old_to > old_from else None,
                                    trim_in=t_in, trim_out=t_out, global_frame_offset=global_frame,
                                    target_width=w, target_height=h, stats_acc=phys_video_stats.get(cam),
                                )
                            if written != seg_len:
                                raise RuntimeError(
                                    f"物理裁剪编码相机 {cam}（轨迹 {old_ep_idx}）帧数不匹配：期望 {seg_len} 帧，实际 {written} 帧"
                                )

                        if io_pool is not None and len(cameras) > 1:
                            for fut in [io_pool.submit(_recut_one_cam, cam) for cam in cameras]:
                                fut.result()
                        else:
                            for cam in cameras:
                                _recut_one_cam(cam)

                        for cam in cameras:
                            ep_row[f"videos/{cam}/chunk_index"] = 0
                            ep_row[f"videos/{cam}/file_index"] = 0
                            ep_row[f"videos/{cam}/from_timestamp"] = new_from
                            ep_row[f"videos/{cam}/to_timestamp"] = new_to

                new_episode_rows.append(ep_row)
                global_frame += seg_len
        finally:
            if io_pool is not None:
                io_pool.shutdown(wait=True, cancel_futures=True)

        precomputed_cam_stats: dict[str, dict[str, Any]] = {}
        if effective_mode == "physical":
            if frame_enc_workers:
                actual_codecs, precomputed_cam_stats = finalize_frame_encoder_workers(frame_enc_workers)
            else:
                for cam in cameras:
                    for pkt in phys_streams[cam].encode():
                        phys_containers[cam].mux(pkt)
                for container in phys_containers.values():
                    container.close()
                phys_containers.clear()
                for cam, acc in phys_video_stats.items():
                    if acc.sampled > 0:
                        precomputed_cam_stats[cam] = acc.finalize()

        accel_summary = build_acceleration_summary(
            plan=exec_plan,
            effective_mode=effective_mode,
            actual_codecs=actual_codecs,
            process_worker_count=process_worker_count,
            runtime_fallback=runtime_fallback,
        )
        active_accel_zh = str(accel_summary["label_zh"])
        active_accel_en = str(accel_summary["label_en"])

        _emit_progress("writing_parquet", completed_eps=total_steps, completed_frames=global_frame, detail="Parquet", force=True)

        all_ep_arr = np.concatenate(ep_idx_parts) if ep_idx_parts else np.zeros(0, dtype=np.int64)
        all_frame_arr = np.concatenate(frame_idx_parts) if frame_idx_parts else np.zeros(0, dtype=np.int64)
        all_index_arr = np.concatenate(index_parts) if index_parts else np.zeros(0, dtype=np.int64)
        all_ts_arr = np.concatenate(ts_parts) if ts_parts else np.zeros(0, dtype=np.float32)
        all_task_arr = np.concatenate(task_idx_parts) if task_idx_parts else np.zeros(0, dtype=np.int64)
        state_dim, action_dim = int(expected_state_dim or 0), int(expected_action_dim or 0)
        state_all = (
            np.ascontiguousarray(np.concatenate(state_parts, axis=0), dtype=np.float32)
            if state_parts
            else np.zeros((0, state_dim), dtype=np.float32)
        )
        action_all = (
            np.ascontiguousarray(np.concatenate(action_parts, axis=0), dtype=np.float32)
            if action_parts
            else np.zeros((0, action_dim), dtype=np.float32)
        )

        data_table = pa.table({
            "episode_index": pa.array(all_ep_arr, type=pa.int64()),
            "frame_index": pa.array(all_frame_arr, type=pa.int64()),
            "index": pa.array(all_index_arr, type=pa.int64()),
            "timestamp": pa.array(all_ts_arr, type=pa.float32()),
            "task_index": pa.array(all_task_arr, type=pa.int64()),
            "observation.state": numpy_2d_to_arrow_list(state_all),
            "action": numpy_2d_to_arrow_list(action_all),
        })
        pq.write_table(data_table, target / "data" / "chunk-000" / "file-000.parquet")
        pq.write_table(
            pa.Table.from_pylist(new_episode_rows),
            target / "meta" / "episodes" / "chunk-000" / "file-000.parquet",
        )
        write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", tasks_list)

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
                shape, codec_name = [h, w, 3], "h264"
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
            json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        _emit_progress("computing_stats", completed_eps=total_steps, completed_frames=global_frame, detail="stats.json", force=True)
        stats_payload, stats_warnings = compute_lerobot_stats(
            target_root=target, cameras=cameras, all_state=state_all, all_action=action_all,
            all_ts=all_ts_arr, all_frame_idx=all_frame_arr, all_ep_idx=all_ep_arr,
            all_index=all_index_arr, all_task_idx=all_task_arr,
            state_names=_extract_channel_names(src_features, "observation.state"),
            action_names=_extract_channel_names(src_features, "action"),
            precomputed_camera_stats=precomputed_cam_stats,
        )
        (target / "meta" / "stats.json").write_text(
            json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )

        _emit_progress("verifying", completed_eps=total_steps, completed_frames=global_frame, detail="PTS", force=True)
        ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
    except BaseException as exc:
        export_failed = True
        abort_event.set()
        if frame_enc_workers:
            for worker in frame_enc_workers.values():
                worker.join(timeout=2.0)
            root_err = resolve_worker_error(frame_enc_workers, exc)
            if root_err is not None and root_err is not exc:
                raise root_err from exc
        raise
    finally:
        if frame_enc_workers:
            abort_event.set()
            for worker in frame_enc_workers.values():
                worker.join(timeout=5.0)
                worker.cleanup()
            frame_enc_workers.clear()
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
    write_export_quality_reports(
        target, effective_mode=effective_mode, subtask_mode=subtask_mode, accel_summary=accel_summary,
        min_frames=min_frames, skipped_short=skipped_short, splits=splits, link_modes=link_modes,
        elapsed_ms=elapsed_ms, stats_warnings=stats_warnings, ts_verify=ts_verify, summary=summary,
        recipe=recipe, exported_episodes=len(new_episode_rows), global_frame=global_frame, tasks_count=len(tasks_list),
    )
    _emit_progress("done", completed_eps=total_steps, completed_frames=global_frame, detail="done", force=True)

    return {
        "output_dir": str(target),
        "mode": effective_mode,
        "subtask_mode": subtask_mode,
        "acceleration": accel_summary,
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
