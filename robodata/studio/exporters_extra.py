"""Multi-format & transformed exporters: LeRobot v3.0 (transformed), LeRobot v2.1, and ALOHA HDF5."""

from __future__ import annotations

import math
from pathlib import Path
import time
from typing import Any, Callable

import av
import numpy as np

from .curation import compute_before_after_summary, normalize_segments
from .export_accel import (
    build_acceleration_summary,
    open_h264_output_stream,
    resolve_physical_camera_dims,
    select_export_execution_plan,
    write_export_quality_reports,
)
from .export_parallel import (
    run_aloha_hdf5_export,
    run_v21_export,
    run_v3_transformed_export,
    select_aloha_worker_count,
    select_v21_worker_plan,
    select_v3_transform_cam_workers,
)
from .export_pipeline import OnlineRgbStatsAccumulator, resolve_video_preset
from .exporter import export_clean_lerobot_v3
from .exporter_aloha import (
    cleanup_partial_output,
    unique_cam_names,
    write_multiformat_v21_metadata,
    write_multiformat_v3_metadata,
)
from .fs import normalize_user_path
from .lerobot_stats import compute_splits_dict
from .logging_utils import get_studio_logger
from .settings import effective_video_preset, load_settings, normalize_accel_mode, write_export_html_report
from .signal_remedies import apply_all_signal_remedies
from .transforms import (
    VALID_EXPORT_FORMATS,
    build_hf_upload_command,
    has_any_transform,
    normalize_transform_spec,
    resample_indices,
    transform_tabular_arrays,
)

logger = get_studio_logger(__name__)


def _build_episode_candidates(
    ep_idx: int,
    t_in: int,
    t_out: int,
    base_task: str,
    raw_segs: list[dict[str, Any]],
    subtask_mode: str,
) -> list[tuple[int, int, list[str], str]]:
    clipped = [
        {"start": max(t_in, s["start"]), "end": min(t_out, s["end"]), "task": s["task"]}
        for s in raw_segs
        if min(t_out, s["end"]) >= max(t_in, s["start"])
    ]
    if clipped and subtask_mode == "split_episodes":
        return [
            (seg["start"], seg["end"], [seg["task"]] * (seg["end"] - seg["start"] + 1), f"ep#{ep_idx}.seg{si}")
            for si, seg in enumerate(clipped)
        ]
    if clipped:
        c_in, c_out = clipped[0]["start"], clipped[-1]["end"]
        frame_tasks = [clipped[0]["task"]] * (c_out - c_in + 1)
        prev_task, prev_end = clipped[0]["task"], c_in - 1
        for seg in clipped:
            for gf in range(prev_end + 1, seg["start"]):
                frame_tasks[gf - c_in] = prev_task
            for f in range(seg["start"], seg["end"] + 1):
                frame_tasks[f - c_in] = seg["task"]
            prev_task, prev_end = seg["task"], seg["end"]
        return [(c_in, c_out, frame_tasks, f"ep#{ep_idx}")]
    return [(t_in, t_out, [base_task] * (t_out - t_in + 1), f"ep#{ep_idx}")]


def _preflight_multiformat_plan(
    kept_plan: list[tuple[int, int, int, np.ndarray, list[str], dict[str, Any]]],
    episodes_data: dict[int, dict[str, Any]],
    *,
    cameras: list[str],
    media_kind: str,
) -> None:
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

    for ep in sorted(episodes_summary, key=lambda item: int(item["episode_index"])):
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
        for c_in, c_out, f_tasks, label in _build_episode_candidates(ep_idx, t_in, t_out, base_task, raw_segs, subtask_mode):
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
    _preflight_multiformat_plan(kept_plan, episodes_data, cameras=cameras, media_kind=media_kind)
    return kept_plan, skipped_short


def _validate_multiformat_params(
    *,
    export_format: str,
    mode: str,
    subtask_mode: str,
    val_ratio: float,
) -> str:
    fmt = str(export_format or "lerobot_v3").strip().lower()
    if fmt not in VALID_EXPORT_FORMATS:
        raise ValueError("export_format 必须是 lerobot_v3、lerobot_v21 或 aloha_hdf5")
    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("subtask_mode 必须是 split_episodes 或 dense_task_index")
    if not math.isfinite(float(val_ratio)) or val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集切分比例 val_ratio 必须在 [0.0, 0.5) 之间")
    return fmt


def _validate_multiformat_target(source_root: Path, target: Path) -> None:
    src_resolved = Path(source_root).expanduser().resolve()
    if target == src_resolved or src_resolved in target.parents or target in src_resolved.parents:
        raise ValueError("导出目标目录不能与原始数据集相同或互相包含，以保护原始数据 100% 只读")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"导出路径已存在且不是目录：{target}")
        if any(target.iterdir()):
            raise ValueError(f"导出目录非空，为防误覆盖请指定新的空目录：{target}")


def _map_picked_tasks(
    picked_tasks: list[str],
    tasks_list: list[str],
    task_to_idx: dict[str, int],
) -> tuple[np.ndarray, list[str]]:
    ep_unique_tasks: list[str] = []
    ep_task_arr = np.empty(len(picked_tasks), dtype=np.int64)
    for lf, task_text in enumerate(picked_tasks):
        ti = task_to_idx.get(task_text)
        if ti is None:
            ti = len(tasks_list)
            task_to_idx[task_text] = ti
            tasks_list.append(task_text)
        if task_text not in ep_unique_tasks:
            ep_unique_tasks.append(task_text)
        ep_task_arr[lf] = ti
    return ep_task_arr, ep_unique_tasks


def _init_v3_containers(
    *,
    target: Path,
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    export_fps: float,
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
    pref_codecs: dict[str, str],
    pref_opts: dict[str, Any],
    total_planned_frames: int,
) -> tuple[dict[str, av.container.OutputContainer], dict[str, av.video.stream.VideoStream], dict[str, OnlineRgbStatsAccumulator], dict[str, str]]:
    (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    containers: dict[str, av.container.OutputContainer] = {}
    streams: dict[str, av.video.stream.VideoStream] = {}
    stats: dict[str, OnlineRgbStatsAccumulator] = {}
    codecs: dict[str, str] = {}
    try:
        for cam in cameras:
            (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)
            w, h = out_dims[cam]
            c, s, used = open_h264_output_stream(
                target / "videos" / cam / "chunk-000" / "file-000.mp4",
                width=w, height=h, export_fps=export_fps, preset=eff_preset,
                x264_threads=x264_threads, video_crf=eff_crf,
                preferred_codec=str(pref_codecs.get(cam) or "libx264"), preferred_opts=pref_opts.get(cam),
            )
            containers[cam], streams[cam], codecs[cam] = c, s, used
            stats[cam] = OnlineRgbStatsAccumulator(max_samples=48, total_expected_frames=total_planned_frames)
    except Exception:
        _close_v3_containers(containers, streams, flush=False)
        raise
    return containers, streams, stats, codecs


def _make_multiformat_emitter(
    progress_cb: Callable[[dict[str, Any]], None] | None,
    *,
    started: float,
    total_steps: int,
    total_planned_frames: int,
    accel_state: dict[str, Any],
) -> Callable[..., None]:
    last_emit = [0.0]

    def _emit(
        stage: str,
        *,
        eps_done: int,
        frames_done: int,
        episode_index: int | None = None,
        detail: str = "",
        force: bool = False,
    ) -> None:
        if progress_cb is None:
            return
        now = time.perf_counter()
        if not force and (now - last_emit[0]) < 0.15:
            return
        last_emit[0] = now
        cur_fps = round(frames_done / max(1e-3, now - started), 1) if frames_done > 0 else 0.0
        rem = max(0, total_planned_frames - frames_done)
        eta = round(rem / cur_fps, 1) if cur_fps > 0.1 and rem > 0 else 0.0
        payload: dict[str, Any] = {
            "stage": stage, "completed": eps_done, "total": total_steps,
            "completed_frames": frames_done, "total_frames": total_planned_frames,
            "fps": cur_fps, "eta_seconds": eta, "detail": detail,
            "accel_label": accel_state["zh"], "accel_label_en": accel_state["en"],
        }
        if episode_index is not None:
            payload["episode_index"] = episode_index
        progress_cb(payload)

    return _emit


def _close_v3_containers(
    v3_containers: dict[str, av.container.OutputContainer],
    v3_streams: dict[str, av.video.stream.VideoStream],
    *,
    flush: bool,
) -> None:
    if flush:
        for cam, container in list(v3_containers.items()):
            for pkt in v3_streams[cam].encode():
                container.mux(pkt)
            container.close()
        v3_containers.clear()
        return
    for container in v3_containers.values():
        try:
            container.close()
        except Exception as close_exc:
            logger.debug("Multiformat container close ignored: %s", close_exc)
    v3_containers.clear()


def _prepare_multiformat_episodes(
    *,
    kept_plan: list[tuple[int, int, int, np.ndarray, list[str], dict[str, Any]]],
    episodes_data: dict[int, dict[str, Any]],
    spike_repairs_map: dict[str, Any],
    lag_shifts_map: dict[str, Any] | None = None,
    smooth_configs_map: dict[str, Any] | None = None,
    feature_names: list[str] | None = None,
    spec: dict[str, Any],
    export_fps: float,
    fmt: str,
) -> tuple[list[dict[str, Any]], list[str], int, int, int]:
    """Pre-compute deterministic tabular arrays, task indices, and global frame offsets in O(N)."""
    prepared: list[dict[str, Any]] = []
    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    state_dim, action_dim, global_frame = 0, 0, 0
    lags = lag_shifts_map or {}
    smooths = smooth_configs_map or {}

    for new_ep_idx, (old_ep_idx, t_in, t_out, pick, frame_tasks, _ep_sum) in enumerate(kept_plan):
        cached = episodes_data[old_ep_idx]
        ep_key = str(old_ep_idx)
        st_raw, ac_raw, _ = apply_all_signal_remedies(
            cached["state"],
            cached["action"],
            spike_repairs=spike_repairs_map.get(ep_key),
            lag_shift=int(lags.get(ep_key) or 0),
            smooth_config=smooths.get(ep_key),
            feature_names=feature_names,
        )
        out_len = int(pick.size)
        st_seg, ac_seg = transform_tabular_arrays(st_raw[t_in : t_out + 1], ac_raw[t_in : t_out + 1], spec, pick_indices=pick)
        state_dim, action_dim = int(st_seg.shape[1]), int(ac_seg.shape[1])
        ep_task_arr, ep_unique_tasks = _map_picked_tasks([frame_tasks[int(i)] for i in pick.tolist()], tasks_list, task_to_idx)
        ep_rel_ts = np.round(np.arange(out_len, dtype=np.float64) / export_fps, 6).astype(np.float32)
        ep_row: dict[str, Any] = {
            "episode_index": new_ep_idx, "tasks": ep_unique_tasks, "length": out_len,
            "dataset_from_index": global_frame, "dataset_to_index": global_frame + out_len,
            "data/chunk_index": 0 if fmt == "lerobot_v3" else (new_ep_idx // 1000), "data/file_index": 0,
        }
        prepared.append({
            "new_ep_idx": new_ep_idx, "old_ep_idx": old_ep_idx, "t_in": t_in, "t_out": t_out,
            "pick": pick, "out_len": out_len, "global_frame": global_frame,
            "st_seg": st_seg, "ac_seg": ac_seg, "ep_rel_ts": ep_rel_ts,
            "ep_task_arr": ep_task_arr, "ep_unique_tasks": ep_unique_tasks,
            "ep_idx_arr": np.full(out_len, new_ep_idx, dtype=np.int64),
            "fr_idx_arr": np.arange(out_len, dtype=np.int64),
            "gl_idx_arr": np.arange(global_frame, global_frame + out_len, dtype=np.int64),
            "ep_row": ep_row,
        })
        global_frame += out_len
    return prepared, tasks_list, state_dim, action_dim, global_frame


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
    fmt = _validate_multiformat_params(export_format=export_format, mode=mode, subtask_mode=subtask_mode, val_ratio=val_ratio)
    spec = normalize_transform_spec(transforms)
    src_fps = float(session_meta.get("fps") or 30.0)
    saved_cfg = load_settings(sync_env=False)
    eff_min_frames = max(1, int(min_frames if min_frames is not None else saved_cfg.get("default_min_frames") or 16))
    target = normalize_user_path(output_dir)
    hf_cmd = build_hf_upload_command(target, saved_cfg.get("hf_endpoint", ""))

    if fmt == "lerobot_v3" and not has_any_transform(spec, src_fps):
        res = export_clean_lerobot_v3(
            session_meta, episodes_data, episodes_summary, recipe,
            output_dir=target, mode=mode, subtask_mode=subtask_mode,
            min_frames=eff_min_frames, skip_short=skip_short, val_ratio=val_ratio,
            accel_mode=accel_mode, video_preset=video_preset, video_crf=video_crf,
            auto_save_html=auto_save_html, progress_cb=progress_cb,
        )
        res["export_format"], res["transforms"], res["hf_upload_command"] = "lerobot_v3", spec, hf_cmd
        return res

    started = time.perf_counter()
    _validate_multiformat_target(source_root, target)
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
    base_dims = resolve_physical_camera_dims(info, episodes_data[kept_plan[0][0]], cameras) if cameras else {}
    out_dims = {
        cam: (int(spec["resize_width"]), int(spec["resize_height"]))
        if spec.get("resize_width") and spec.get("resize_height") else base_dims[cam]
        for cam in cameras
    }
    total_steps = len(kept_plan)
    total_planned_frames = sum(int(pick.size) for _, _, _, pick, _, _ in kept_plan)
    exec_plan = select_export_execution_plan(
        accel_mode=resolved_accel, effective_mode="physical", media_kind=media_kind,
        cameras=[] if fmt == "aloha_hdf5" else cameras, total_frames=total_planned_frames,
        dims_by_cam=out_dims, export_fps=export_fps, has_compressed_hdf5_frames=False,
    )
    cpu_cnt = int(exec_plan["cpu_count"])
    avail_ram = exec_plan.get("available_mem_gb")
    aloha_workers = (
        select_aloha_worker_count(
            accel_mode=resolved_accel, n_episodes=total_steps,
            total_frames=total_planned_frames, cpu_count=cpu_cnt, avail_mem_gb=avail_ram,
        )
        if fmt == "aloha_hdf5"
        else 1
    )
    pref_codecs: dict[str, str] = dict(exec_plan.get("preferred_codecs") or {})
    pref_opts: dict[str, Any] = dict(exec_plan.get("preferred_opts") or {})
    has_hw_codec = any(c in {"h264_nvenc", "h264_videotoolbox"} for c in pref_codecs.values())
    v21_workers, v21_x264_threads, v21_hw_cap = select_v21_worker_plan(
        accel_mode=resolved_accel, n_episodes=total_steps, n_cameras=len(cameras),
        has_hw_codec=has_hw_codec, cpu_count=cpu_cnt, avail_mem_gb=avail_ram,
    )
    v3t_cam_workers = select_v3_transform_cam_workers(
        accel_mode=resolved_accel, n_cameras=len(cameras), cpu_count=cpu_cnt,
    )
    if fmt == "aloha_hdf5":
        preview_zh = f"ALOHA HDF5 多进程写入 ({aloha_workers} 进程)" if aloha_workers > 1 else "ALOHA HDF5 流式写入"
        preview_en = f"ALOHA HDF5 multiprocess ({aloha_workers} procs)" if aloha_workers > 1 else "ALOHA HDF5 streaming write"
        exec_plan = {**exec_plan, "preview_label_zh": preview_zh, "preview_label_en": preview_en}
    x264_threads = max(1, cpu_cnt // max(1, len(cameras)))
    accel_state = {"zh": str(exec_plan["preview_label_zh"]), "en": str(exec_plan["preview_label_en"]), "fallback": None}
    _emit = _make_multiformat_emitter(
        progress_cb, started=started, total_steps=total_steps,
        total_planned_frames=total_planned_frames, accel_state=accel_state,
    )

    created_target = not target.exists()
    export_failed = False
    v3_containers: dict[str, av.container.OutputContainer] = {}
    v3_streams: dict[str, av.video.stream.VideoStream] = {}
    v3_stats: dict[str, OnlineRgbStatsAccumulator] = {}
    actual_codecs: dict[str, str] = {}
    arrays: dict[str, list[np.ndarray]] = {k: [] for k in ("ep", "frame", "index", "ts", "task", "state", "action")}
    v21_ep_stats: list[dict[str, Any]] = []
    cam_slug_map = unique_cam_names(cameras)
    raw_fnames = session_meta.get("feature_names")
    if isinstance(raw_fnames, dict):
        feat_names = list(raw_fnames.get("state") or raw_fnames.get("action") or []) or None
    elif isinstance(raw_fnames, (list, tuple)) and raw_fnames:
        feat_names = [str(x) for x in raw_fnames]
    else:
        from .session import _extract_feature_names

        feat_names = _extract_feature_names(info) or None
    prepared, tasks_list, state_dim, action_dim, global_frame = _prepare_multiformat_episodes(
        kept_plan=kept_plan, episodes_data=episodes_data,
        spike_repairs_map=recipe.get("spike_repairs", {}),
        lag_shifts_map=recipe.get("lag_shifts", {}),
        smooth_configs_map=recipe.get("smooth_configs", {}),
        feature_names=feat_names,
        spec=spec, export_fps=export_fps, fmt=fmt,
    )
    new_episode_rows = [item["ep_row"] for item in prepared]
    used_process_workers = 0

    try:
        target.mkdir(parents=True, exist_ok=True)
        if fmt == "lerobot_v3":
            v3_containers, v3_streams, v3_stats, actual_codecs = _init_v3_containers(
                target=target, cameras=cameras, out_dims=out_dims, export_fps=export_fps,
                eff_preset=eff_preset, x264_threads=x264_threads, eff_crf=eff_crf,
                pref_codecs=pref_codecs, pref_opts=pref_opts, total_planned_frames=total_planned_frames,
            )
            run_v3_transformed_export(
                prepared=prepared, episodes_data=episodes_data, target=target, cameras=cameras,
                out_dims=out_dims, media_kind=media_kind, src_fps=src_fps, export_fps=export_fps,
                spec=spec, v3_containers=v3_containers, v3_streams=v3_streams, v3_stats=v3_stats,
                actual_codecs=actual_codecs, pref_codecs=pref_codecs, eff_preset=eff_preset,
                x264_threads=x264_threads, eff_crf=eff_crf, cam_workers=v3t_cam_workers,
                accel_state=accel_state, arrays=arrays, emit=_emit,
            )
        elif fmt == "lerobot_v21":
            (target / "meta").mkdir(parents=True, exist_ok=True)
            v21_ep_stats = run_v21_export(
                prepared=prepared, episodes_data=episodes_data, target=target, cameras=cameras,
                out_dims=out_dims, media_kind=media_kind, src_fps=src_fps, export_fps=export_fps,
                spec=spec, eff_preset=eff_preset, v21_x264_threads=v21_x264_threads, eff_crf=eff_crf,
                pref_codecs=pref_codecs, pref_opts=pref_opts, actual_codecs=actual_codecs,
                ep_workers=v21_workers, hw_cap=v21_hw_cap, accel_state=accel_state, emit=_emit,
            )
        else:
            used_process_workers = run_aloha_hdf5_export(
                prepared=prepared, episodes_data=episodes_data, target=target, cameras=cameras,
                cam_slug_map=cam_slug_map, out_dims=out_dims, media_kind=media_kind,
                src_fps=src_fps, export_fps=export_fps, spec=spec, aloha_workers=aloha_workers,
                actual_codecs=actual_codecs, accel_state=accel_state, emit=_emit,
            )

        _close_v3_containers(v3_containers, v3_streams, flush=True)
        splits = compute_splits_dict(len(new_episode_rows), val_ratio)
        stats_warnings: list[dict[str, Any]] = []
        ts_verify: dict[str, Any] = {"ok": True, "checked_segments": 0, "max_duration_drift_s": 0.0, "skipped_format": fmt}
        _emit("writing_parquet", eps_done=total_steps, frames_done=global_frame, detail="metadata", force=True)
        if fmt == "lerobot_v3":
            stats_warnings, ts_verify = write_multiformat_v3_metadata(
                target=target, info=info, session_meta=session_meta, first_ep_meta=episodes_data[kept_plan[0][0]],
                cameras=cameras, out_dims=out_dims, export_fps=export_fps, state_dim=state_dim, action_dim=action_dim,
                splits=splits, tasks_list=tasks_list, new_episode_rows=new_episode_rows, arrays=arrays,
                v3_stats=v3_stats, emit=_emit,
            )
        elif fmt == "lerobot_v21":
            write_multiformat_v21_metadata(
                target=target, info=info, session_meta=session_meta, first_ep_meta=episodes_data[kept_plan[0][0]],
                cameras=cameras, out_dims=out_dims, export_fps=export_fps, state_dim=state_dim, action_dim=action_dim,
                splits=splits, tasks_list=tasks_list, new_episode_rows=new_episode_rows,
                global_frame=global_frame, v21_ep_stats=v21_ep_stats,
            )

        accel_summary = build_acceleration_summary(
            plan=exec_plan, effective_mode="physical", actual_codecs=actual_codecs,
            process_worker_count=used_process_workers, runtime_fallback=accel_state["fallback"],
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
                global_frame=global_frame, summary=summary, ts_verify=ts_verify, skipped_short=skipped_short,
            )
        _emit("done", eps_done=total_steps, frames_done=global_frame, detail="done", force=True)
    except BaseException:
        export_failed = True
        raise
    finally:
        _close_v3_containers(v3_containers, v3_streams, flush=False)
        if export_failed:
            cleanup_partial_output(target, created_target=created_target)

    logger.info("Multiformat export (%s) finished at %s (%d eps, %d frames)", fmt, target, len(new_episode_rows), global_frame)
    return {
        "output_dir": str(target), "export_format": fmt, "transforms": spec, "mode": "physical",
        "subtask_mode": subtask_mode, "acceleration": accel_summary, "elapsed_ms": elapsed_ms,
        "episodes_exported": len(new_episode_rows), "frames_exported": global_frame, "tasks_exported": len(tasks_list),
        "splits": splits, "skipped_short": skipped_short, "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify, "video_link_modes": ["encode"], "cross_device_copy": False,
        "repaired_spike_episodes": summary["repaired_spike_episodes"],
        "repaired_spike_count": summary["repaired_spike_count"],
        "summary": summary, "hf_upload_command": hf_cmd,
    }
