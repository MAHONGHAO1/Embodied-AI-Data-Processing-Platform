"""Multi-format & transformed exporters: LeRobot v3.0 (transformed), LeRobot v2.1, and ALOHA HDF5."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import time
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .curation import compute_before_after_summary, normalize_segments
from .export_accel import (
    build_acceleration_summary,
    build_lerobot_v3_features,
    open_h264_output_stream,
    resolve_physical_camera_dims,
    select_export_execution_plan,
    write_export_quality_reports,
)
from .export_pipeline import OnlineRgbStatsAccumulator, numpy_2d_to_arrow_list, resolve_video_preset
from .exporter import export_clean_lerobot_v3
from .formats_common import _get_h5py
from .fs import normalize_user_path
from .lerobot_stats import (
    _compute_scalar_stats,
    _compute_vector_stats,
    _extract_channel_names,
    compute_lerobot_stats,
    compute_splits_dict,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .metrics import apply_spike_repairs_to_matrices
from .settings import effective_video_preset, load_settings, normalize_accel_mode, write_export_html_report
from .transforms import (
    VALID_EXPORT_FORMATS,
    build_hf_upload_command,
    has_any_transform,
    iter_episode_rgb_frames,
    normalize_transform_spec,
    resample_indices,
    transform_tabular_arrays,
)


def _plan_kept_segments(
    *,
    episodes_summary: list[dict[str, Any]],
    episodes_data: dict[int, dict[str, Any]],
    recipe: dict[str, Any],
    src_fps: float,
    target_fps: float | None,
    subtask_mode: str,
    min_frames: int,
    skip_short: bool,
    cameras: list[str],
    media_kind: str,
) -> tuple[list[tuple[int, int, int, np.ndarray, list[str], dict[str, Any]]], list[str]]:
    decisions = recipe.get("decisions", {})
    trims = recipe.get("trims", {})
    task_overrides = recipe.get("task_overrides", {})
    segments_map = recipe.get("segments", {})
    kept_plan: list[tuple[int, int, int, np.ndarray, list[str], dict[str, Any]]] = []
    skipped_short: list[str] = []

    ordered = sorted(episodes_summary, key=lambda item: int(item["episode_index"]))
    for ep in ordered:
        ep_idx = int(ep["episode_index"])
        if decisions.get(str(ep_idx)) == "drop":
            continue
        cached = episodes_data[ep_idx]
        n = int(ep.get("row_count") or len(cached.get("timestamps") or ()))
        if n <= 0:
            continue
        trim = trims.get(str(ep_idx))
        t_in = max(0, min(n - 1, int(trim[0]))) if isinstance(trim, list) and len(trim) == 2 else 0
        t_out = max(t_in, min(n - 1, int(trim[1]))) if isinstance(trim, list) and len(trim) == 2 else n - 1
        base_task = str(task_overrides.get(str(ep_idx)) or cached.get("task") or ep.get("task") or "robot demonstration").strip()
        raw_segs = normalize_segments(segments_map.get(str(ep_idx)), n, default_task=base_task)
        clipped = [
            {"start": max(t_in, s["start"]), "end": min(t_out, s["end"]), "task": s["task"]}
            for s in raw_segs
            if min(t_out, s["end"]) >= max(t_in, s["start"])
        ]

        candidates: list[tuple[int, int, list[str], str]] = []
        if clipped and subtask_mode == "split_episodes":
            for si, seg in enumerate(clipped):
                seg_len = seg["end"] - seg["start"] + 1
                candidates.append((seg["start"], seg["end"], [seg["task"]] * seg_len, f"ep#{ep_idx}.seg{si}"))
        elif clipped:
            c_in, c_out = clipped[0]["start"], clipped[-1]["end"]
            seg_len = c_out - c_in + 1
            frame_tasks = [clipped[0]["task"]] * seg_len
            prev_task, prev_end = clipped[0]["task"], c_in - 1
            for seg in clipped:
                if seg["start"] > prev_end + 1:
                    for gf in range(prev_end + 1, seg["start"]):
                        frame_tasks[gf - c_in] = prev_task
                for f in range(seg["start"], seg["end"] + 1):
                    frame_tasks[f - c_in] = seg["task"]
                prev_task, prev_end = seg["task"], seg["end"]
            candidates.append((c_in, c_out, frame_tasks, f"ep#{ep_idx}"))
        else:
            seg_len = t_out - t_in + 1
            candidates.append((t_in, t_out, [base_task] * seg_len, f"ep#{ep_idx}"))

        for c_in, c_out, f_tasks, label in candidates:
            pick = resample_indices(c_out - c_in + 1, src_fps, target_fps)
            out_len = int(pick.size)
            if out_len < min_frames:
                if skip_short:
                    skipped_short.append(f"{label}({out_len}f)")
                    continue
                raise ValueError(
                    f"轨迹 {label} 重采样/裁剪后仅剩 {out_len} 帧，低于最短帧数阈值 min_frames={min_frames}；请开启「跳过过短」或降低阈值"
                )
            kept_plan.append((ep_idx, c_in, c_out, pick, f_tasks, ep))

    if not kept_plan:
        raise ValueError("所有轨迹均已被剔除或短于最短帧数阈值，无法导出空数据集")

    # Preflight dimension homogeneity & media existence before creating output files
    exp_s_dim: int | None = None
    exp_a_dim: int | None = None
    for old_ep_idx, _t_in, t_out, _pick, _ft, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        s_dim = int(cached["state"].shape[1]) if cached["state"].ndim == 2 else 0
        a_dim = int(cached["action"].shape[1]) if cached["action"].ndim == 2 else 0
        if exp_s_dim is None:
            exp_s_dim, exp_a_dim = s_dim, a_dim
        elif s_dim != exp_s_dim or a_dim != exp_a_dim:
            raise ValueError(f"轨迹 #{old_ep_idx} 的状态/动作维度 ({s_dim}/{a_dim}) 与首条 ({exp_s_dim}/{exp_a_dim}) 不一致")
        if media_kind == "frames":
            provs = cached.get("frame_providers") or {}
            for cam in cameras:
                prov = provs.get(cam)
                if prov is None or int(prov.frame_count) <= t_out:
                    avail = int(prov.frame_count) if prov is not None else 0
                    raise ValueError(f"轨迹 #{old_ep_idx} 相机 {cam} 可用帧数 ({avail}) 不足终点帧 {t_out}")
        else:
            cam_paths = cached.get("camera_paths") or {}
            for cam in cameras:
                vp = Path(cam_paths[cam]).resolve() if cam in cam_paths else None
                if vp is None or not vp.is_file():
                    raise ValueError(f"轨迹 #{old_ep_idx} 缺少相机 {cam} 视频文件，请先剔除该坏片")

    return kept_plan, skipped_short


def _short_cam_name(cam: str) -> str:
    tail = cam.split(".")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", tail).strip("_")
    return cleaned or "cam"


def _unique_cam_names(cameras: list[str]) -> dict[str, str]:
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for cam in cameras:
        base = _short_cam_name(cam)
        cand = base
        suffix = 1
        while cand in used:
            cand = f"{base}_{suffix}"
            suffix += 1
        used.add(cand)
        mapping[cam] = cand
    return mapping


def _cleanup_partial_output(target: Path, *, created_target: bool) -> None:
    if created_target and target.exists():
        shutil.rmtree(target, ignore_errors=True)
        return
    if not target.is_dir():
        return
    for child in ("meta", "data", "videos", "QUALITY_REPORT.json", "QUALITY_REPORT.md", "QUALITY_REPORT.html"):
        p = target / child
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink(missing_ok=True)
    for ep_h5 in target.glob("episode_*.hdf5"):
        ep_h5.unlink(missing_ok=True)


def export_dataset_multiformat(
    *,
    source_root: Path,
    output_dir: Path,
    session_meta: dict[str, Any],
    episodes_summary: list[dict[str, Any]],
    episodes_data: dict[int, dict[str, Any]],
    recipe: dict[str, Any],
    export_format: str = "lerobot_v3",
    mode: str = "logical",
    subtask_mode: str = "split_episodes",
    min_frames: int | None = None,
    skip_short: bool = True,
    val_ratio: float = 0.0,
    accel_mode: str | None = None,
    video_preset: str | None = None,
    video_crf: int | None = None,
    transforms: dict[str, Any] | None = None,
    auto_save_html: bool | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Unified export supporting LeRobot v3.0, LeRobot v2.1, ALOHA HDF5, and Transform Toolbox."""
    fmt = str(export_format or "lerobot_v3").strip().lower()
    if fmt not in VALID_EXPORT_FORMATS:
        raise ValueError("export_format 必须是 lerobot_v3、lerobot_v21 或 aloha_hdf5")
    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("subtask_mode 必须是 split_episodes 或 dense_task_index")
    if not math.isfinite(float(val_ratio)) or val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集切分比例 val_ratio 必须在 [0.0, 0.5) 之间")
    spec = normalize_transform_spec(transforms)
    src_fps = float(session_meta.get("fps") or 30.0)
    saved_cfg = load_settings(sync_env=False)
    eff_min_frames = max(1, int(min_frames if min_frames is not None else saved_cfg.get("default_min_frames") or 16))
    target = normalize_user_path(output_dir)
    hf_cmd = build_hf_upload_command(target, saved_cfg.get("hf_endpoint", ""))

    # Fast path: standard LeRobot v3.0 with no transforms delegates to battle-tested high-speed exporter
    if fmt == "lerobot_v3" and not has_any_transform(spec, src_fps):
        res = export_clean_lerobot_v3(
            session_meta, episodes_data, episodes_summary, recipe,
            output_dir=target, mode=mode, subtask_mode=subtask_mode,
            min_frames=eff_min_frames, skip_short=skip_short, val_ratio=val_ratio,
            accel_mode=accel_mode, video_preset=video_preset, video_crf=video_crf,
            auto_save_html=auto_save_html, progress_cb=progress_cb,
        )
        res["export_format"] = "lerobot_v3"
        res["transforms"] = spec
        res["hf_upload_command"] = hf_cmd
        return res

    started = time.perf_counter()
    src_resolved = Path(source_root).expanduser().resolve()
    if target == src_resolved or src_resolved in target.parents or target in src_resolved.parents:
        raise ValueError("导出目标目录不能与原始数据集相同或互相包含，以保护原始数据 100% 只读")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"导出路径已存在且不是目录：{target}")
        if any(target.iterdir()):
            raise ValueError(f"导出目录非空，为防误覆盖请指定新的空目录：{target}")

    info = session_meta.get("info") or {}
    cameras: list[str] = list(session_meta.get("cameras") or [])
    media_kind = str(session_meta.get("media_kind") or "video")
    kept_plan, skipped_short = _plan_kept_segments(
        episodes_summary=episodes_summary, episodes_data=episodes_data, recipe=recipe,
        src_fps=src_fps, target_fps=spec.get("target_fps"), subtask_mode=subtask_mode,
        min_frames=eff_min_frames, skip_short=skip_short, cameras=cameras, media_kind=media_kind,
    )

    export_fps = float(spec["target_fps"]) if spec.get("target_fps") else float(max(1, int(round(src_fps))))
    eff_preset = effective_video_preset(video_preset, fallback_preset=resolve_video_preset())
    eff_crf = max(18, min(28, int(video_crf if video_crf is not None else saved_cfg.get("video_crf") or 23)))
    resolved_accel = normalize_accel_mode(accel_mode if accel_mode is not None else saved_cfg.get("accel_mode", "auto"))
    save_html = bool(saved_cfg.get("auto_save_html_report", True) if auto_save_html is None else auto_save_html)
    spike_repairs_map = recipe.get("spike_repairs", {})

    base_dims = resolve_physical_camera_dims(info, episodes_data[kept_plan[0][0]], cameras) if cameras else {}
    out_dims = {
        cam: (int(spec["resize_width"]), int(spec["resize_height"]))
        if spec.get("resize_width") and spec.get("resize_height")
        else base_dims[cam]
        for cam in cameras
    }
    total_steps = len(kept_plan)
    total_planned_frames = sum(int(pick.size) for _, _, _, pick, _, _ in kept_plan)
    exec_plan = select_export_execution_plan(
        accel_mode=resolved_accel, effective_mode="physical", media_kind=media_kind,
        cameras=[] if fmt == "aloha_hdf5" else cameras, total_frames=total_planned_frames,
        dims_by_cam=out_dims, export_fps=export_fps, has_compressed_hdf5_frames=False,
    )
    if fmt == "aloha_hdf5":
        exec_plan = {**exec_plan, "preview_label_zh": "ALOHA HDF5 流式写入", "preview_label_en": "ALOHA HDF5 streaming write"}
    cpu_count = int(exec_plan["cpu_count"])
    x264_threads = max(1, cpu_count // max(1, len(cameras)))
    pref_codecs = exec_plan.get("preferred_codecs") or {}
    pref_opts = exec_plan.get("preferred_opts") or {}
    active_accel_zh = str(exec_plan["preview_label_zh"])
    active_accel_en = str(exec_plan["preview_label_en"])
    runtime_fallback: str | None = None
    last_progress_emit = 0.0

    def _emit(stage: str, *, eps_done: int, frames_done: int, episode_index: int | None = None, detail: str = "", force: bool = False) -> None:
        nonlocal last_progress_emit
        if progress_cb is None:
            return
        now = time.perf_counter()
        if not force and (now - last_progress_emit) < 0.15:
            return
        last_progress_emit = now
        elapsed_s = max(1e-3, now - started)
        cur_fps = round(frames_done / elapsed_s, 1) if frames_done > 0 else 0.0
        rem = max(0, total_planned_frames - frames_done)
        eta = round(rem / cur_fps, 1) if cur_fps > 0.1 and rem > 0 else 0.0
        payload: dict[str, Any] = {
            "stage": stage, "completed": eps_done, "total": total_steps,
            "completed_frames": frames_done, "total_frames": total_planned_frames,
            "fps": cur_fps, "eta_seconds": eta, "detail": detail,
            "accel_label": active_accel_zh, "accel_label_en": active_accel_en,
        }
        if episode_index is not None:
            payload["episode_index"] = episode_index
        progress_cb(payload)

    created_target = not target.exists()
    export_failed = False
    v3_containers: dict[str, av.container.OutputContainer] = {}
    v3_streams: dict[str, av.video.stream.VideoStream] = {}
    v3_stats: dict[str, OnlineRgbStatsAccumulator] = {}
    actual_codecs: dict[str, str] = {}
    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    ep_idx_parts: list[np.ndarray] = []
    frame_idx_parts: list[np.ndarray] = []
    index_parts: list[np.ndarray] = []
    ts_parts: list[np.ndarray] = []
    task_idx_parts: list[np.ndarray] = []
    state_parts: list[np.ndarray] = []
    action_parts: list[np.ndarray] = []
    new_episode_rows: list[dict[str, Any]] = []
    v21_ep_stats: list[dict[str, Any]] = []
    cam_slug_map = _unique_cam_names(cameras)
    state_dim = 0
    action_dim = 0
    global_frame = 0

    try:
        target.mkdir(parents=True, exist_ok=True)
        if fmt == "lerobot_v3":
            (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
            (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
            for cam in cameras:
                (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)
                w, h = out_dims[cam]
                c, s, used = open_h264_output_stream(
                    target / "videos" / cam / "chunk-000" / "file-000.mp4",
                    width=w, height=h, export_fps=export_fps, preset=eff_preset,
                    x264_threads=x264_threads, video_crf=eff_crf,
                    preferred_codec=str(pref_codecs.get(cam) or "libx264"), preferred_opts=pref_opts.get(cam),
                )
                v3_containers[cam], v3_streams[cam], actual_codecs[cam] = c, s, used
                v3_stats[cam] = OnlineRgbStatsAccumulator(max_samples=48, total_expected_frames=total_planned_frames)
        elif fmt == "lerobot_v21":
            (target / "meta").mkdir(parents=True, exist_ok=True)

        for new_ep_idx, (old_ep_idx, t_in, t_out, pick, frame_tasks, _ep_sum) in enumerate(kept_plan):
            _emit("exporting", eps_done=new_ep_idx, frames_done=global_frame, episode_index=old_ep_idx, detail=f"ep #{old_ep_idx} ({fmt})", force=(new_ep_idx == 0))
            cached = episodes_data[old_ep_idx]
            st_raw, ac_raw, _ = apply_spike_repairs_to_matrices(
                cached["state"], cached["action"], spike_repairs_map.get(str(old_ep_idx)),
            )
            out_len = int(pick.size)
            st_seg, ac_seg = transform_tabular_arrays(
                st_raw[t_in : t_out + 1], ac_raw[t_in : t_out + 1], spec, pick_indices=pick,
            )
            state_dim, action_dim = int(st_seg.shape[1]), int(ac_seg.shape[1])
            picked_tasks = [frame_tasks[int(i)] for i in pick.tolist()]
            ep_unique_tasks: list[str] = []
            ep_task_arr = np.empty(out_len, dtype=np.int64)
            for lf, task_text in enumerate(picked_tasks):
                ti = task_to_idx.get(task_text)
                if ti is None:
                    ti = len(tasks_list)
                    task_to_idx[task_text] = ti
                    tasks_list.append(task_text)
                if task_text not in ep_unique_tasks:
                    ep_unique_tasks.append(task_text)
                ep_task_arr[lf] = ti

            ep_rel_ts = np.round(np.arange(out_len, dtype=np.float64) / export_fps, 6).astype(np.float32)
            ep_idx_arr = np.full(out_len, new_ep_idx, dtype=np.int64)
            fr_idx_arr = np.arange(out_len, dtype=np.int64)
            gl_idx_arr = np.arange(global_frame, global_frame + out_len, dtype=np.int64)

            if fmt == "lerobot_v3":
                ep_idx_parts.append(ep_idx_arr)
                frame_idx_parts.append(fr_idx_arr)
                index_parts.append(gl_idx_arr)
                ts_parts.append(ep_rel_ts)
                task_idx_parts.append(ep_task_arr)
                state_parts.append(st_seg)
                action_parts.append(ac_seg)

            ep_row: dict[str, Any] = {
                "episode_index": new_ep_idx, "tasks": ep_unique_tasks, "length": out_len,
                "dataset_from_index": global_frame, "dataset_to_index": global_frame + out_len,
                "data/chunk_index": 0 if fmt == "lerobot_v3" else (new_ep_idx // 1000), "data/file_index": 0,
            }

            if fmt == "lerobot_v3":
                new_from = round(global_frame / export_fps, 6)
                new_to = round((global_frame + out_len) / export_fps, 6)
                for cam in cameras:
                    w, h = out_dims[cam]
                    for lf, rgb in enumerate(iter_episode_rgb_frames(
                        cached=cached, media_kind=media_kind, cam=cam,
                        t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
                    )):
                        if v3_stats[cam].should_sample(global_frame + lf):
                            v3_stats[cam].add_rgb(rgb)
                        vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                        if actual_codecs.get(cam) != "libx264":
                            vf = vf.reformat(format="yuv420p")
                        vf.pts = global_frame + lf
                        try:
                            for pkt in v3_streams[cam].encode(vf):
                                v3_containers[cam].mux(pkt)
                        except Exception as enc_exc:
                            if global_frame + lf == 0 and actual_codecs.get(cam) != "libx264":
                                v3_containers[cam].close()
                                out_p = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                                out_p.unlink(missing_ok=True)
                                c2, s2, _ = open_h264_output_stream(
                                    out_p, width=w, height=h, export_fps=export_fps, preset=eff_preset,
                                    x264_threads=x264_threads, video_crf=eff_crf, preferred_codec="libx264",
                                )
                                v3_containers[cam], v3_streams[cam], actual_codecs[cam] = c2, s2, "libx264"
                                runtime_fallback = f"{pref_codecs.get(cam) or 'hw'} 帧编码回退 libx264 ({type(enc_exc).__name__})"
                                active_accel_zh = "CPU 多线程 (libx264 · GPU 回退)"
                                active_accel_en = "CPU multithread (libx264 · GPU fallback)"
                                vf2 = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                                vf2.pts = 0
                                for pkt in s2.encode(vf2):
                                    c2.mux(pkt)
                            else:
                                raise
                    ep_row[f"videos/{cam}/chunk_index"] = 0
                    ep_row[f"videos/{cam}/file_index"] = 0
                    ep_row[f"videos/{cam}/from_timestamp"] = new_from
                    ep_row[f"videos/{cam}/to_timestamp"] = new_to
            elif fmt == "lerobot_v21":
                chunk_idx = new_ep_idx // 1000
                chunk_dir = target / "data" / f"chunk-{chunk_idx:03d}"
                chunk_dir.mkdir(parents=True, exist_ok=True)
                ep_tbl = pa.table({
                    "episode_index": pa.array(ep_idx_arr, type=pa.int64()),
                    "frame_index": pa.array(fr_idx_arr, type=pa.int64()),
                    "index": pa.array(gl_idx_arr, type=pa.int64()),
                    "timestamp": pa.array(ep_rel_ts, type=pa.float32()),
                    "task_index": pa.array(ep_task_arr, type=pa.int64()),
                    "observation.state": numpy_2d_to_arrow_list(st_seg),
                    "action": numpy_2d_to_arrow_list(ac_seg),
                })
                pq.write_table(ep_tbl, chunk_dir / f"episode_{new_ep_idx:06d}.parquet")
                st_stats, _ = _compute_vector_stats(st_seg)
                ac_stats, _ = _compute_vector_stats(ac_seg)
                ep_stats_entry: dict[str, Any] = {
                    "observation.state": st_stats,
                    "action": ac_stats,
                    "timestamp": _compute_scalar_stats(ep_rel_ts),
                    "frame_index": _compute_scalar_stats(fr_idx_arr),
                    "episode_index": _compute_scalar_stats(ep_idx_arr),
                    "index": _compute_scalar_stats(gl_idx_arr),
                    "task_index": _compute_scalar_stats(ep_task_arr),
                }
                for cam in cameras:
                    w, h = out_dims[cam]
                    v_out = target / "videos" / f"chunk-{chunk_idx:03d}" / cam / f"episode_{new_ep_idx:06d}.mp4"
                    v_out.parent.mkdir(parents=True, exist_ok=True)
                    acc = OnlineRgbStatsAccumulator(max_samples=24, total_expected_frames=out_len)
                    c_out, s_out, used = open_h264_output_stream(
                        v_out, width=w, height=h, export_fps=export_fps, preset=eff_preset,
                        x264_threads=x264_threads, video_crf=eff_crf,
                        preferred_codec=str(pref_codecs.get(cam) or "libx264"), preferred_opts=pref_opts.get(cam),
                    )
                    try:
                        for pts, rgb in enumerate(iter_episode_rgb_frames(
                            cached=cached, media_kind=media_kind, cam=cam,
                            t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
                        )):
                            if acc.should_sample(pts):
                                acc.add_rgb(rgb)
                            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                            if used != "libx264":
                                vf = vf.reformat(format="yuv420p")
                            vf.pts = pts
                            try:
                                for pkt in s_out.encode(vf):
                                    c_out.mux(pkt)
                            except Exception as enc_exc:
                                if pts == 0 and used != "libx264":
                                    c_out.close()
                                    v_out.unlink(missing_ok=True)
                                    c_out, s_out, used = open_h264_output_stream(
                                        v_out, width=w, height=h, export_fps=export_fps, preset=eff_preset,
                                        x264_threads=x264_threads, video_crf=eff_crf, preferred_codec="libx264",
                                    )
                                    pref_codecs = {**pref_codecs, cam: "libx264"}
                                    runtime_fallback = f"{used} 帧编码回退 libx264 ({type(enc_exc).__name__})"
                                    active_accel_zh = "CPU 多线程 (libx264 · GPU 回退)"
                                    active_accel_en = "CPU multithread (libx264 · GPU fallback)"
                                    vf2 = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                                    vf2.pts = 0
                                    for pkt in s_out.encode(vf2):
                                        c_out.mux(pkt)
                                else:
                                    raise
                        for pkt in s_out.encode():
                            c_out.mux(pkt)
                    finally:
                        c_out.close()
                    actual_codecs[cam] = used
                    if acc.sampled > 0:
                        ep_stats_entry[cam] = acc.finalize()
                v21_ep_stats.append({"episode_index": new_ep_idx, "stats": ep_stats_entry})
            else:  # aloha_hdf5 (O(1) RAM streaming write per frame)
                h5py = _get_h5py()
                ep_h5 = target / f"episode_{new_ep_idx}.hdf5"
                with h5py.File(ep_h5, "w") as hf:
                    hf.attrs["sim"] = False
                    hf.attrs["compress"] = False
                    hf.attrs["fps"] = float(export_fps)
                    hf.attrs["task"] = ep_unique_tasks[0] if ep_unique_tasks else "robot demonstration"
                    hf.create_dataset("action", data=ac_seg, dtype="float32")
                    hf.create_dataset("timestamps", data=ep_rel_ts, dtype="float32")
                    obs = hf.create_group("observations")
                    obs.create_dataset("qpos", data=st_seg, dtype="float32")
                    if cameras:
                        img_grp = obs.create_group("images")
                        for cam in cameras:
                            w, h = out_dims[cam]
                            dset = img_grp.create_dataset(
                                cam_slug_map[cam], shape=(out_len, h, w, 3), dtype="uint8",
                                chunks=(1, h, w, 3), compression="gzip", compression_opts=1,
                            )
                            for fi, rgb in enumerate(iter_episode_rgb_frames(
                                cached=cached, media_kind=media_kind, cam=cam,
                                t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
                            )):
                                dset[fi] = rgb
                            actual_codecs[cam] = "hdf5_rgb"

            new_episode_rows.append(ep_row)
            global_frame += out_len

        for cam, container in list(v3_containers.items()):
            for pkt in v3_streams[cam].encode():
                container.mux(pkt)
            container.close()
        v3_containers.clear()

        splits = compute_splits_dict(len(new_episode_rows), val_ratio)
        src_features = info.get("features") or {}
        stats_warnings: list[dict[str, Any]] = []
        ts_verify: dict[str, Any] = {"ok": True, "checked_segments": 0, "max_duration_drift_s": 0.0, "skipped_format": fmt}

        _emit("writing_parquet", eps_done=total_steps, frames_done=global_frame, detail="metadata", force=True)
        if fmt == "lerobot_v3":
            all_ep_arr = np.concatenate(ep_idx_parts)
            all_frame_arr = np.concatenate(frame_idx_parts)
            all_index_arr = np.concatenate(index_parts)
            all_ts_arr = np.concatenate(ts_parts)
            all_task_arr = np.concatenate(task_idx_parts)
            state_all = np.ascontiguousarray(np.concatenate(state_parts, axis=0), dtype=np.float32)
            action_all = np.ascontiguousarray(np.concatenate(action_parts, axis=0), dtype=np.float32)
            pq.write_table(pa.table({
                "episode_index": pa.array(all_ep_arr, type=pa.int64()),
                "frame_index": pa.array(all_frame_arr, type=pa.int64()),
                "index": pa.array(all_index_arr, type=pa.int64()),
                "timestamp": pa.array(all_ts_arr, type=pa.float32()),
                "task_index": pa.array(all_task_arr, type=pa.int64()),
                "observation.state": numpy_2d_to_arrow_list(state_all),
                "action": numpy_2d_to_arrow_list(action_all),
            }), target / "data" / "chunk-000" / "file-000.parquet")
            pq.write_table(pa.Table.from_pylist(new_episode_rows), target / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
            write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", tasks_list)
            new_features = build_lerobot_v3_features(
                src_features=src_features, first_ep_meta=episodes_data[kept_plan[0][0]],
                cameras=cameras, effective_mode="physical", phys_dims=out_dims,
                export_fps=export_fps, state_dim=state_dim, action_dim=action_dim,
            )
            new_info: dict[str, Any] = {
                "codebase_version": "v3.0",
                "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
                "total_episodes": len(new_episode_rows), "total_frames": global_frame,
                "total_tasks": len(tasks_list), "chunks_size": 1000, "fps": export_fps, "splits": splits,
                "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
                "features": new_features,
            }
            if cameras:
                new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
            (target / "meta" / "info.json").write_text(json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            _emit("computing_stats", eps_done=total_steps, frames_done=global_frame, detail="stats.json")
            pre_stats = {c: acc.finalize() for c, acc in v3_stats.items() if acc.sampled > 0}
            stats_payload, stats_warnings = compute_lerobot_stats(
                target_root=target, cameras=cameras, all_state=state_all, all_action=action_all,
                all_ts=all_ts_arr, all_frame_idx=all_frame_arr, all_ep_idx=all_ep_arr,
                all_index=all_index_arr, all_task_idx=all_task_arr,
                state_names=_extract_channel_names(src_features, "observation.state"),
                action_names=_extract_channel_names(src_features, "action"),
                precomputed_camera_stats=pre_stats,
            )
            (target / "meta" / "stats.json").write_text(json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            _emit("verifying", eps_done=total_steps, frames_done=global_frame, detail="PTS")
            ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
        elif fmt == "lerobot_v21":
            new_features = build_lerobot_v3_features(
                src_features=src_features, first_ep_meta=episodes_data[kept_plan[0][0]],
                cameras=cameras, effective_mode="physical", phys_dims=out_dims,
                export_fps=export_fps, state_dim=state_dim, action_dim=action_dim,
                video_info_key="video_info",
            )
            total_chunks = max(1, math.ceil(len(new_episode_rows) / 1000))
            v21_info: dict[str, Any] = {
                "codebase_version": "v2.1",
                "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
                "total_episodes": len(new_episode_rows), "total_frames": global_frame,
                "total_tasks": len(tasks_list), "total_videos": len(new_episode_rows) * len(cameras),
                "total_chunks": total_chunks, "chunks_size": 1000, "fps": export_fps, "splits": splits,
                "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
                "features": new_features,
            }
            if cameras:
                v21_info["video_path"] = "videos/chunk-{episode_chunk:03d}/{video_key}/episode_{episode_index:06d}.mp4"
            (target / "meta" / "info.json").write_text(json.dumps(v21_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            (target / "meta" / "tasks.jsonl").write_text(
                "\n".join(json.dumps({"task_index": i, "task": t}, ensure_ascii=False, allow_nan=False) for i, t in enumerate(tasks_list)) + "\n",
                encoding="utf-8",
            )
            (target / "meta" / "episodes.jsonl").write_text(
                "\n".join(
                    json.dumps({"episode_index": r["episode_index"], "tasks": r["tasks"], "length": r["length"]}, ensure_ascii=False, allow_nan=False)
                    for r in new_episode_rows
                ) + "\n",
                encoding="utf-8",
            )
            (target / "meta" / "episodes_stats.jsonl").write_text(
                "\n".join(json.dumps(item, ensure_ascii=False, allow_nan=False) for item in v21_ep_stats) + "\n",
                encoding="utf-8",
            )

        accel_summary = build_acceleration_summary(
            plan=exec_plan, effective_mode="physical", actual_codecs=actual_codecs,
            process_worker_count=0, runtime_fallback=runtime_fallback,
        )
        summary = compute_before_after_summary(episodes_summary, recipe, repo_or_path=str(source_root))
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
        write_export_quality_reports(
            target, effective_mode=f"physical:{fmt}", subtask_mode=subtask_mode, accel_summary=accel_summary,
            min_frames=eff_min_frames, skipped_short=skipped_short, splits=splits, link_modes={"encode"},
            elapsed_ms=elapsed_ms, stats_warnings=stats_warnings, ts_verify=ts_verify, summary=summary,
            recipe={**recipe, "export_format": fmt, "transforms": spec},
            exported_episodes=len(new_episode_rows), global_frame=global_frame, tasks_count=len(tasks_list),
        )
        if save_html:
            write_export_html_report(
                target, effective_mode=f"physical:{fmt}", accel_label=accel_summary["label_zh"],
                elapsed_ms=elapsed_ms, exported_episodes=len(new_episode_rows),
                global_frame=global_frame, summary=summary, ts_verify=ts_verify,
            )
        _emit("done", eps_done=total_steps, frames_done=global_frame, detail="done", force=True)
    except BaseException:
        export_failed = True
        raise
    finally:
        for container in v3_containers.values():
            try:
                container.close()
            except Exception:
                pass
        v3_containers.clear()
        if export_failed:
            _cleanup_partial_output(target, created_target=created_target)

    return {
        "output_dir": str(target),
        "export_format": fmt,
        "transforms": spec,
        "mode": "physical",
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
        "video_link_modes": ["encode"],
        "cross_device_copy": False,
        "repaired_spike_episodes": summary["repaired_spike_episodes"],
        "repaired_spike_count": summary["repaired_spike_count"],
        "summary": summary,
        "hf_upload_command": hf_cmd,
    }
