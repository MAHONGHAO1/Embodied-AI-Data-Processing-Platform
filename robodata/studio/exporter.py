"""Non-destructive logical hardlink and parallel physical H.264 LeRobot v3.0 dataset exporter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
from typing import Any, Callable

import av
import numpy as np

from .export_accel import (
    build_acceleration_summary,
    format_accel_labels,
    open_h264_output_stream,
    resolve_physical_camera_dims,
    select_export_execution_plan,
)
from .export_pipeline import (
    dispatch_episode_frames,
    finalize_frame_encoder_workers,
    has_compressed_hdf5_providers,
    resolve_video_preset,
    resolve_worker_error,
    start_frame_encoder_workers,
)
from .exporter_meta import (
    build_episode_relative_timestamps,
    cleanup_failed_export_dir,
    plan_kept_export_segments,
    validate_export_args_and_paths,
    validate_plan_dimensions_and_media,
    write_v3_tables_and_reports,
)
from .lerobot_stats import (
    OnlineRgbStatsAccumulator,
    _encode_trimmed_video_segment,
    _finite_float_or,
    _link_or_copy,
)
from .logging_utils import get_studio_logger
from .settings import effective_video_preset, load_settings
from .signal_remedies import apply_all_signal_remedies
from .transforms import build_hf_upload_command

logger = get_studio_logger(__name__)


@dataclass
class _V3MediaRuntime:
    cameras: list[str]
    target: Path
    effective_mode: str
    media_kind: str
    fps: float
    export_fps: float
    eff_preset: str
    eff_crf: int
    x264_threads: int
    total_planned_frames: int
    phys_dims: dict[str, tuple[int, int]] = field(default_factory=dict)
    logical_cam_map: dict[str, dict[Path, int]] = field(default_factory=dict)
    phys_containers: dict[str, av.container.OutputContainer] = field(default_factory=dict)
    phys_streams: dict[str, av.video.stream.VideoStream] = field(default_factory=dict)
    phys_video_stats: dict[str, OnlineRgbStatsAccumulator] = field(default_factory=dict)
    actual_codecs: dict[str, str] = field(default_factory=dict)
    frame_enc_workers: dict[str, Any] = field(default_factory=dict)
    abort_event: Any = field(default_factory=threading.Event)
    runtime_fallback: str | None = None
    process_worker_count: int = 0
    link_modes: set[str] = field(default_factory=set)
    active_accel_zh: str = ""
    active_accel_en: str = ""


class _ProgressEmitter:
    def __init__(
        self,
        cb: Callable[[dict[str, Any]], None] | None,
        *,
        started: float,
        total_steps: int,
        total_frames: int,
        rt: _V3MediaRuntime,
    ) -> None:
        self._cb = cb
        self._started = started
        self._total_steps = total_steps
        self._total_frames = total_frames
        self._rt = rt
        self._last = 0.0

    def __call__(
        self,
        stage: str,
        *,
        completed_eps: int,
        completed_frames: int,
        episode_index: int | None = None,
        detail: str = "",
        force: bool = False,
    ) -> None:
        if self._cb is None:
            return
        now = time.perf_counter()
        if not force and (now - self._last) < 0.15:
            return
        self._last = now
        elapsed_s = max(1e-3, now - self._started)
        cur_fps = round(completed_frames / elapsed_s, 1) if completed_frames > 0 else 0.0
        rem_frames = max(0, self._total_frames - completed_frames)
        eta_s = round(rem_frames / cur_fps, 1) if cur_fps > 0.1 and rem_frames > 0 else 0.0
        payload: dict[str, Any] = {
            "stage": stage,
            "completed": completed_eps,
            "total": self._total_steps,
            "completed_frames": completed_frames,
            "total_frames": self._total_frames,
            "fps": cur_fps,
            "eta_seconds": eta_s,
            "detail": detail,
            "accel_label": self._rt.active_accel_zh,
            "accel_label_en": self._rt.active_accel_en,
        }
        if episode_index is not None:
            payload["episode_index"] = episode_index
        self._cb(payload)


def _init_physical_encoders(rt: _V3MediaRuntime, *, exec_plan: dict[str, Any], resolved_accel: str) -> None:
    if rt.effective_mode != "physical" or not rt.cameras:
        return
    if rt.media_kind == "frames":
        rt.frame_enc_workers, rt.abort_event, rt.runtime_fallback = start_frame_encoder_workers(
            cameras=rt.cameras, phys_dims=rt.phys_dims, target=rt.target, export_fps=rt.export_fps,
            video_preset=rt.eff_preset, x264_threads=rt.x264_threads, video_crf=rt.eff_crf,
            total_planned_frames=rt.total_planned_frames, plan=exec_plan,
        )
        rt.process_worker_count = sum(1 for w in rt.frame_enc_workers.values() if getattr(w, "is_process", False))
        if rt.runtime_fallback:
            rt.active_accel_zh, rt.active_accel_en, _, _ = format_accel_labels(
                accel_mode=resolved_accel, effective_mode=rt.effective_mode,
                codecs=exec_plan.get("preferred_codecs") or {c: "libx264" for c in rt.cameras},
                process_worker_count=0, fallback_suffix=True,
            )
        return

    pref_codecs = exec_plan.get("preferred_codecs") or {}
    pref_opts = exec_plan.get("preferred_opts") or {}
    for cam in rt.cameras:
        w, h = rt.phys_dims[cam]
        out_mp4 = rt.target / "videos" / cam / "chunk-000" / "file-000.mp4"
        container, stream, used_codec = open_h264_output_stream(
            out_mp4, width=w, height=h, export_fps=rt.export_fps,
            preset=rt.eff_preset, x264_threads=rt.x264_threads, video_crf=rt.eff_crf,
            preferred_codec=str(pref_codecs.get(cam) or "libx264"),
            preferred_opts=pref_opts.get(cam),
        )
        rt.phys_containers[cam] = container
        rt.phys_streams[cam] = stream
        rt.actual_codecs[cam] = used_codec
        rt.phys_video_stats[cam] = OnlineRgbStatsAccumulator(
            max_samples=48, total_expected_frames=rt.total_planned_frames
        )
    rt.active_accel_zh, rt.active_accel_en, _, _ = format_accel_labels(
        accel_mode=resolved_accel, effective_mode=rt.effective_mode,
        codecs=rt.actual_codecs, process_worker_count=0,
    )


def _recut_single_camera_segment(
    rt: _V3MediaRuntime,
    *,
    cam: str,
    old_ep_idx: int,
    cam_paths: dict[str, Path],
    cam_segments: dict[str, dict[str, float | None]],
    t_in: int,
    t_out: int,
    seg_len: int,
    global_frame: int,
) -> None:
    src_mp4 = Path(cam_paths[cam]).resolve()
    seg = cam_segments.get(cam) or {}
    old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
    old_to = _finite_float_or(seg.get("to_timestamp"), -1.0)
    w, h = rt.phys_dims[cam]
    try:
        written = _encode_trimmed_video_segment(
            src_mp4, container=rt.phys_containers[cam], out_stream=rt.phys_streams[cam],
            fps=rt.fps, src_from_ts=old_from, src_to_ts=old_to if old_to > old_from else None,
            trim_in=t_in, trim_out=t_out, global_frame_offset=global_frame,
            target_width=w, target_height=h, stats_acc=rt.phys_video_stats.get(cam),
        )
    except Exception:
        if global_frame != 0 or rt.actual_codecs.get(cam) == "libx264":
            raise
        out_mp4 = rt.target / "videos" / cam / "chunk-000" / "file-000.mp4"
        try:
            rt.phys_containers[cam].close()
        except Exception as close_exc:
            logger.debug("HW fallback close ignored for %s: %s", cam, close_exc)
        out_mp4.unlink(missing_ok=True)
        c_fb, s_fb, used_fb = open_h264_output_stream(
            out_mp4, width=w, height=h, export_fps=rt.export_fps,
            preset=rt.eff_preset, x264_threads=rt.x264_threads, video_crf=rt.eff_crf,
            preferred_codec="libx264",
        )
        rt.phys_containers[cam], rt.phys_streams[cam], rt.actual_codecs[cam] = c_fb, s_fb, used_fb
        rt.phys_video_stats[cam] = OnlineRgbStatsAccumulator(
            max_samples=48, total_expected_frames=rt.total_planned_frames
        )
        written = _encode_trimmed_video_segment(
            src_mp4, container=c_fb, out_stream=s_fb,
            fps=rt.fps, src_from_ts=old_from, src_to_ts=old_to if old_to > old_from else None,
            trim_in=t_in, trim_out=t_out, global_frame_offset=global_frame,
            target_width=w, target_height=h, stats_acc=rt.phys_video_stats.get(cam),
        )
    if written != seg_len:
        raise RuntimeError(
            f"物理裁剪编码相机 {cam}（轨迹 {old_ep_idx}）帧数不匹配：期望 {seg_len} 帧，实际 {written} 帧"
        )


def _export_episode_media(
    rt: _V3MediaRuntime,
    *,
    ep_row: dict[str, Any],
    cached: dict[str, Any],
    old_ep_idx: int,
    new_ep_idx: int,
    t_in: int,
    t_out: int,
    seg_len: int,
    global_frame: int,
    io_pool: ThreadPoolExecutor | None,
    io_workers: int,
    emit: _ProgressEmitter,
) -> None:
    if rt.media_kind == "frames":
        frame_providers = cached.get("frame_providers") or {}
        for cam in rt.cameras:
            if frame_providers.get(cam) is None:
                raise RuntimeError(f"轨迹 {old_ep_idx} 缺少相机 {cam} 的帧数据源")

        def _check_err() -> None:
            root_err = resolve_worker_error(rt.frame_enc_workers)
            if root_err is not None:
                raise root_err

        dispatch_episode_frames(
            cameras=rt.cameras, frame_providers=frame_providers, workers=rt.frame_enc_workers,
            io_pool=io_pool, t_in=t_in, seg_len=seg_len, global_frame=global_frame,
            batch_size=min(32, max(8, io_workers * 2)), check_errors=_check_err,
            on_batch_done=lambda done_f, ei=new_ep_idx, oei=old_ep_idx: emit(
                "exporting", completed_eps=ei, completed_frames=done_f, episode_index=oei, detail=f"ep #{oei}",
            ),
        )
        _set_phys_video_meta(ep_row, rt.cameras, global_frame, seg_len, rt.export_fps)
        return

    cam_paths: dict[str, Path] = cached["camera_paths"]
    cam_segments: dict[str, dict[str, float | None]] = cached["camera_segments"]
    if rt.effective_mode == "logical":
        for cam in rt.cameras:
            src_mp4 = Path(cam_paths[cam]).resolve()
            file_map = rt.logical_cam_map[cam]
            if src_mp4 not in file_map:
                file_idx = len(file_map)
                file_map[src_mp4] = file_idx
                dst_mp4 = rt.target / "videos" / cam / "chunk-000" / f"file-{file_idx:03d}.mp4"
                rt.link_modes.add(_link_or_copy(src_mp4, dst_mp4))
            else:
                file_idx = file_map[src_mp4]
            seg = cam_segments.get(cam) or {}
            old_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
            ep_row[f"videos/{cam}/chunk_index"] = 0
            ep_row[f"videos/{cam}/file_index"] = file_idx
            ep_row[f"videos/{cam}/from_timestamp"] = round(old_from + (t_in / max(rt.fps, 1.0)), 6)
            ep_row[f"videos/{cam}/to_timestamp"] = round(old_from + ((t_out + 1) / max(rt.fps, 1.0)), 6)
        return

    def _run_cam(c: str) -> None:
        _recut_single_camera_segment(
            rt, cam=c, old_ep_idx=old_ep_idx, cam_paths=cam_paths, cam_segments=cam_segments,
            t_in=t_in, t_out=t_out, seg_len=seg_len, global_frame=global_frame,
        )

    if io_pool is not None and len(rt.cameras) > 1:
        for fut in [io_pool.submit(_run_cam, cam) for cam in rt.cameras]:
            fut.result()
    else:
        for cam in rt.cameras:
            _run_cam(cam)
    _set_phys_video_meta(ep_row, rt.cameras, global_frame, seg_len, rt.export_fps)


def _set_phys_video_meta(ep_row: dict[str, Any], cameras: list[str], global_frame: int, seg_len: int, export_fps: float) -> None:
    new_from = round(global_frame / export_fps, 6)
    new_to = round((global_frame + seg_len) / export_fps, 6)
    for cam in cameras:
        ep_row[f"videos/{cam}/chunk_index"] = 0
        ep_row[f"videos/{cam}/file_index"] = 0
        ep_row[f"videos/{cam}/from_timestamp"] = new_from
        ep_row[f"videos/{cam}/to_timestamp"] = new_to


def _finalize_physical_encoders(rt: _V3MediaRuntime) -> dict[str, dict[str, Any]]:
    precomputed: dict[str, dict[str, Any]] = {}
    if rt.effective_mode != "physical":
        return precomputed
    if rt.frame_enc_workers:
        rt.actual_codecs, precomputed = finalize_frame_encoder_workers(rt.frame_enc_workers)
        return precomputed
    for cam in rt.cameras:
        for pkt in rt.phys_streams[cam].encode():
            rt.phys_containers[cam].mux(pkt)
    for container in rt.phys_containers.values():
        container.close()
    rt.phys_containers.clear()
    for cam, acc in rt.phys_video_stats.items():
        if acc.sampled > 0:
            precomputed[cam] = acc.finalize()
    return precomputed


def _register_frame_tasks(frame_tasks: list[str], tasks_list: list[str], task_to_idx: dict[str, int]) -> tuple[np.ndarray, list[str]]:
    ep_unique: list[str] = []
    ep_task_indices = np.empty(len(frame_tasks), dtype=np.int64)
    for local_f, task_text in enumerate(frame_tasks):
        t_idx = task_to_idx.get(task_text)
        if t_idx is None:
            t_idx = len(tasks_list)
            task_to_idx[task_text] = t_idx
            tasks_list.append(task_text)
        if task_text not in ep_unique:
            ep_unique.append(task_text)
        ep_task_indices[local_f] = t_idx
    return ep_task_indices, ep_unique


def _release_runtime_resources(rt: _V3MediaRuntime, *, export_failed: bool, created_target: bool) -> None:
    if rt.frame_enc_workers:
        rt.abort_event.set()
        for worker in rt.frame_enc_workers.values():
            worker.join(timeout=5.0)
            worker.cleanup()
        rt.frame_enc_workers.clear()
    for container in rt.phys_containers.values():
        try:
            container.close()
        except Exception as close_exc:
            logger.debug("Export container close ignored: %s", close_exc)
    if export_failed:
        cleanup_failed_export_dir(rt.target, created_target=created_target)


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
    accel_mode: str | None = None,
    video_preset: str | None = None,
    video_crf: int | None = None,
    auto_save_html: bool | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Export curated, relabeled, trimmed & segmented dataset into clean LeRobot v3.0."""
    saved_cfg = load_settings()
    resolved_accel = str(accel_mode if accel_mode is not None else saved_cfg.get("accel_mode") or "auto").strip().lower()
    min_frames = max(1, int(min_frames))
    source_root, target = validate_export_args_and_paths(
        session_meta, output_dir, mode=mode, subtask_mode=subtask_mode,
        resolved_accel=resolved_accel, val_ratio=val_ratio,
    )

    started = time.perf_counter()
    info = session_meta["info"]
    fps = float(session_meta["fps"])
    cameras: list[str] = list(session_meta["cameras"])
    media_kind = str(session_meta.get("media_kind") or "video")
    effective_mode = "physical" if media_kind == "frames" else mode
    kept_plan, skipped_short = plan_kept_export_segments(
        episodes_summary, recipe, subtask_mode=subtask_mode, min_frames=min_frames, skip_short=skip_short,
    )
    state_dim, action_dim = validate_plan_dimensions_and_media(
        kept_plan, episodes_data, cameras=cameras, media_kind=media_kind,
    )

    export_fps = float(max(1, int(round(fps)))) if effective_mode == "physical" else fps
    eff_preset = effective_video_preset(video_preset, fallback_preset=resolve_video_preset())
    eff_crf = max(18, min(28, int(video_crf if video_crf is not None else saved_cfg.get("video_crf") or 23)))
    save_html = bool(saved_cfg.get("auto_save_html_report", True) if auto_save_html is None else auto_save_html)
    total_planned_frames = sum(t_out - t_in + 1 for _ep_i, t_in, t_out, _ft, _ep in kept_plan)
    phys_dims = resolve_physical_camera_dims(info, episodes_data[kept_plan[0][0]], cameras) if (effective_mode == "physical" and cameras) else {}

    exec_plan = select_export_execution_plan(
        accel_mode=resolved_accel, effective_mode=effective_mode, media_kind=media_kind,
        cameras=cameras, total_frames=total_planned_frames, dims_by_cam=phys_dims,
        export_fps=export_fps, has_compressed_hdf5_frames=has_compressed_hdf5_providers(episodes_data, kept_plan, cameras),
    )
    cpu_count = int(exec_plan["cpu_count"])
    rt = _V3MediaRuntime(
        cameras=cameras, target=target, effective_mode=effective_mode, media_kind=media_kind,
        fps=fps, export_fps=export_fps, eff_preset=eff_preset, eff_crf=eff_crf,
        x264_threads=max(1, cpu_count // max(1, len(cameras))),
        total_planned_frames=total_planned_frames, phys_dims=phys_dims,
        logical_cam_map={cam: {} for cam in cameras},
        active_accel_zh=str(exec_plan["preview_label_zh"]), active_accel_en=str(exec_plan["preview_label_en"]),
    )
    emit = _ProgressEmitter(progress_cb, started=started, total_steps=len(kept_plan), total_frames=total_planned_frames, rt=rt)

    created_target = not target.exists()
    arrays: dict[str, list[np.ndarray]] = {k: [] for k in ("ep", "frame", "index", "ts", "task", "state", "action")}
    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    new_episode_rows: list[dict[str, Any]] = []
    spike_repairs_map = recipe.get("spike_repairs") or {}
    lag_shifts_map = recipe.get("lag_shifts") or {}
    smooth_configs_map = recipe.get("smooth_configs") or {}
    raw_meta_fnames = session_meta.get("feature_names")
    if isinstance(raw_meta_fnames, (list, tuple)) and raw_meta_fnames:
        src_feat_names = [str(n) for n in raw_meta_fnames]
    else:
        from .session import _extract_feature_names

        src_feat_names = _extract_feature_names(info)
    global_frame = 0
    export_failed = False

    try:
        (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
        (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
        for cam in cameras:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

        _init_physical_encoders(rt, exec_plan=exec_plan, resolved_accel=resolved_accel)
        io_workers = min(8, cpu_count)
        io_pool = ThreadPoolExecutor(max_workers=io_workers) if (effective_mode == "physical" and cameras and io_workers > 1) else None
        try:
            for new_ep_idx, (old_ep_idx, t_in, t_out, frame_tasks, _ep_summary) in enumerate(kept_plan):
                emit("exporting", completed_eps=new_ep_idx, completed_frames=global_frame, episode_index=old_ep_idx, detail=f"ep #{old_ep_idx}", force=True)
                cached = episodes_data[old_ep_idx]
                ep_key = str(old_ep_idx)
                state_mat, action_mat, _ = apply_all_signal_remedies(
                    cached["state"],
                    cached["action"],
                    spike_repairs=spike_repairs_map.get(ep_key),
                    lag_shift=int(lag_shifts_map.get(ep_key) or 0),
                    smooth_config=smooth_configs_map.get(ep_key),
                    feature_names=src_feat_names,
                )
                seg_len = t_out - t_in + 1
                ep_task_indices, ep_unique_tasks = _register_frame_tasks(frame_tasks, tasks_list, task_to_idx)
                ep_rel_ts = build_episode_relative_timestamps(
                    cached["timestamps"], t_in=t_in, seg_len=seg_len, fps=fps, export_fps=export_fps, effective_mode=effective_mode,
                )
                arrays["ep"].append(np.full(seg_len, new_ep_idx, dtype=np.int64))
                arrays["frame"].append(np.arange(seg_len, dtype=np.int64))
                arrays["index"].append(np.arange(global_frame, global_frame + seg_len, dtype=np.int64))
                arrays["ts"].append(ep_rel_ts)
                arrays["task"].append(ep_task_indices)
                arrays["state"].append(np.ascontiguousarray(state_mat[t_in : t_out + 1], dtype=np.float32))
                arrays["action"].append(np.ascontiguousarray(action_mat[t_in : t_out + 1], dtype=np.float32))

                ep_row: dict[str, Any] = {
                    "episode_index": new_ep_idx, "tasks": ep_unique_tasks, "length": seg_len,
                    "dataset_from_index": global_frame, "dataset_to_index": global_frame + seg_len,
                    "data/chunk_index": 0, "data/file_index": 0,
                }
                _export_episode_media(
                    rt, ep_row=ep_row, cached=cached, old_ep_idx=old_ep_idx, new_ep_idx=new_ep_idx,
                    t_in=t_in, t_out=t_out, seg_len=seg_len, global_frame=global_frame,
                    io_pool=io_pool, io_workers=io_workers, emit=emit,
                )
                new_episode_rows.append(ep_row)
                global_frame += seg_len
        finally:
            if io_pool is not None:
                io_pool.shutdown(wait=True, cancel_futures=True)

        precomputed_cam_stats = _finalize_physical_encoders(rt)
        accel_summary = build_acceleration_summary(
            plan=exec_plan, effective_mode=effective_mode, actual_codecs=rt.actual_codecs,
            process_worker_count=rt.process_worker_count, runtime_fallback=rt.runtime_fallback,
        )
        rt.active_accel_zh, rt.active_accel_en = str(accel_summary["label_zh"]), str(accel_summary["label_en"])
        kept_episode_pairs = [(int(item[0]), idx) for idx, item in enumerate(kept_plan)]
        meta_out = write_v3_tables_and_reports(
            target, session_meta=session_meta, source_root=source_root, info=info,
            first_ep_meta=episodes_data[kept_plan[0][0]], cameras=cameras, effective_mode=effective_mode,
            subtask_mode=subtask_mode, phys_dims=phys_dims, export_fps=export_fps,
            state_dim=state_dim, action_dim=action_dim, val_ratio=val_ratio, min_frames=min_frames,
            skipped_short=skipped_short, link_modes=rt.link_modes, tasks_list=tasks_list,
            new_episode_rows=new_episode_rows, arrays=arrays, precomputed_cam_stats=precomputed_cam_stats,
            accel_summary=accel_summary, episodes_summary=episodes_summary, recipe=recipe,
            started=started, save_html=save_html, emit_progress=emit,
            kept_episode_pairs=kept_episode_pairs,
        )
    except BaseException as exc:
        export_failed = True
        rt.abort_event.set()
        if rt.frame_enc_workers:
            for worker in rt.frame_enc_workers.values():
                worker.join(timeout=2.0)
            root_err = resolve_worker_error(rt.frame_enc_workers, exc)
            if root_err is not None and root_err is not exc:
                raise root_err from exc
        raise
    finally:
        _release_runtime_resources(rt, export_failed=export_failed, created_target=created_target)

    emit("done", completed_eps=len(kept_plan), completed_frames=global_frame, detail="done", force=True)
    summary = meta_out["summary"]
    logger.info("Exported LeRobot v3 dataset to %s (%d episodes, %d frames, %.1f ms)", target, len(new_episode_rows), global_frame, meta_out["elapsed_ms"])
    return {
        "output_dir": str(target),
        "mode": effective_mode,
        "subtask_mode": subtask_mode,
        "acceleration": accel_summary,
        "elapsed_ms": meta_out["elapsed_ms"],
        "episodes_exported": len(new_episode_rows),
        "frames_exported": global_frame,
        "tasks_exported": len(tasks_list),
        "splits": meta_out["splits"],
        "skipped_short": skipped_short,
        "stats_warnings": meta_out["stats_warnings"],
        "timestamp_verification": meta_out["ts_verify"],
        "video_link_modes": sorted(rt.link_modes),
        "cross_device_copy": "copy" in rt.link_modes,
        "repaired_spike_episodes": summary["repaired_spike_episodes"],
        "repaired_spike_count": summary["repaired_spike_count"],
        "summary": summary,
        "export_format": "lerobot_v3",
        "hf_upload_command": build_hf_upload_command(target, saved_cfg.get("hf_endpoint", "")),
    }
