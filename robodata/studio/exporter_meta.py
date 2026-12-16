"""Export planning, validation, Parquet/metadata writing, and failure cleanup helpers for LeRobot v3.0."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .export_accel import build_lerobot_v3_features, write_export_quality_reports
from .export_pipeline import numpy_2d_to_arrow_list
from .fs import normalize_user_path
from .lerobot_stats import (
    _extract_channel_names,
    _finite_float_or,
    compute_lerobot_stats,
    compute_splits_dict,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .logging_utils import get_studio_logger
from .settings import write_export_html_report

logger = get_studio_logger(__name__)


def validate_export_args_and_paths(
    session_meta: dict[str, Any],
    output_dir: Path,
    *,
    mode: str,
    subtask_mode: str,
    resolved_accel: str,
    val_ratio: float,
) -> tuple[Path, Path]:
    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")
    if subtask_mode not in {"split_episodes", "dense_task_index"}:
        raise ValueError("子任务导出模式必须是 split_episodes 或 dense_task_index")
    if resolved_accel not in {"auto", "gpu", "cpu_mp", "cpu_compat", "compat"}:
        raise ValueError("加速模式 accel_mode 必须是 auto、gpu、cpu_mp 或 cpu_compat")
    if val_ratio < 0.0 or val_ratio >= 0.5:
        raise ValueError("验证集比例 val_ratio 必须在 [0.0, 0.5) 之间")

    source_root = normalize_user_path(session_meta["root_path"])
    target = normalize_user_path(output_dir)
    if target == source_root or target.is_relative_to(source_root) or source_root.is_relative_to(target):
        raise ValueError("导出目标目录不能与原始数据目录重合或嵌套，以确保原始数据 100% 只读安全")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"导出目标路径已存在且为普通文件，请指定目录路径：{target}")
        if any(target.iterdir()):
            raise ValueError(f"导出目录非空，请指定一个新的空目录：{target}")
    return source_root, target


def _clip_segments_to_trim(segs: list[dict[str, Any]], trim: Any, n_frames: int) -> list[dict[str, Any]]:
    if not segs or not trim or n_frames <= 0:
        return segs
    t_in_c = max(0, min(n_frames - 1, int(trim[0])))
    t_out_c = max(t_in_c, min(n_frames - 1, int(trim[1])))
    return [
        {"start": max(s["start"], t_in_c), "end": min(s["end"], t_out_c), "task": s["task"]}
        for s in segs
        if max(s["start"], t_in_c) <= min(s["end"], t_out_c)
    ]


def _build_dense_frame_tasks(segs: list[dict[str, Any]]) -> tuple[int, int, list[str]]:
    t_in, t_out = segs[0]["start"], segs[-1]["end"]
    seg_len = t_out - t_in + 1
    frame_tasks = [segs[0]["task"]] * seg_len
    prev_task, prev_end = segs[0]["task"], t_in - 1
    for seg in segs:
        for gf in range(prev_end + 1, seg["start"]):
            frame_tasks[gf - t_in] = prev_task
        for f in range(seg["start"], seg["end"] + 1):
            frame_tasks[f - t_in] = seg["task"]
        prev_task, prev_end = seg["task"], seg["end"]
    return t_in, t_out, frame_tasks


def _plan_single_episode(
    ep: dict[str, Any],
    *,
    trims: dict[str, Any],
    task_overrides: dict[str, Any],
    segments_map: dict[str, Any],
    subtask_mode: str,
    min_frames: int,
    skip_short: bool,
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]],
    skipped_short: list[str],
    too_short_errors: list[str],
) -> None:
    from .curation import normalize_segments

    ep_idx = int(ep["episode_index"])
    key = str(ep_idx)
    n_frames = int(ep["row_count"])
    if n_frames <= 0:
        return
    base_task = str(task_overrides.get(key) or ep.get("task") or "robot demonstration").strip() or "robot demonstration"
    trim = trims.get(key)
    segs = _clip_segments_to_trim(normalize_segments(segments_map.get(key), n_frames, base_task), trim, n_frames)
    bucket = skipped_short if skip_short else too_short_errors

    if segs and subtask_mode == "split_episodes":
        for seg_i, seg in enumerate(segs):
            seg_len = seg["end"] - seg["start"] + 1
            if seg_len < min_frames:
                bucket.append(f"轨迹 #{ep_idx} 第 {seg_i + 1} 段（{seg_len} 帧 < {min_frames}）")
                continue
            kept_plan.append((ep_idx, seg["start"], seg["end"], [seg["task"]] * seg_len, ep))
        return

    if segs and subtask_mode == "dense_task_index":
        t_in, t_out, frame_tasks = _build_dense_frame_tasks(segs)
        if len(frame_tasks) < min_frames:
            bucket.append(f"轨迹 #{ep_idx}（{len(frame_tasks)} 帧 < {min_frames}）")
            return
        kept_plan.append((ep_idx, t_in, t_out, frame_tasks, ep))
        return

    if trim:
        t_in = max(0, min(n_frames - 1, int(trim[0])))
        t_out = max(t_in, min(n_frames - 1, int(trim[1])))
    else:
        t_in, t_out = 0, n_frames - 1
    seg_len = t_out - t_in + 1
    if seg_len < min_frames:
        bucket.append(f"轨迹 #{ep_idx}（{seg_len} 帧 < {min_frames}）")
        return
    kept_plan.append((ep_idx, t_in, t_out, [base_task] * seg_len, ep))


def plan_kept_export_segments(
    episodes_summary: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    subtask_mode: str,
    min_frames: int,
    skip_short: bool,
) -> tuple[list[tuple[int, int, int, list[str], dict[str, Any]]], list[str]]:
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    task_overrides = recipe.get("task_overrides") or {}
    segments_map = recipe.get("segments") or {}
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]] = []
    skipped_short: list[str] = []
    too_short_errors: list[str] = []

    for ep in sorted(episodes_summary, key=lambda item: int(item["episode_index"])):
        if decisions.get(str(int(ep["episode_index"]))) == "drop":
            continue
        _plan_single_episode(
            ep,
            trims=trims,
            task_overrides=task_overrides,
            segments_map=segments_map,
            subtask_mode=subtask_mode,
            min_frames=min_frames,
            skip_short=skip_short,
            kept_plan=kept_plan,
            skipped_short=skipped_short,
            too_short_errors=too_short_errors,
        )

    if too_short_errors:
        preview = "、".join(too_short_errors[:5])
        raise ValueError(
            f"检测到 {len(too_short_errors)} 条保留轨迹/子任务短于最短长度保护（min_frames={min_frames}）：{preview}。"
            "请放宽裁剪范围、降低 min_frames，或勾选「自动跳过过短片段」后再导出。"
        )
    if not kept_plan:
        raise ValueError("没有保留任何有效轨迹，无法导出空数据集")
    return kept_plan, skipped_short


def validate_plan_dimensions_and_media(
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]],
    episodes_data: dict[int, dict[str, Any]],
    *,
    cameras: list[str],
    media_kind: str,
) -> tuple[int, int]:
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
    for old_ep_idx, _t_in, t_out, _ft, _ep in kept_plan:
        _validate_episode_media(old_ep_idx, t_out, episodes_data[old_ep_idx], cameras=cameras, media_kind=media_kind)
    return int(expected_state_dim or 0), int(expected_action_dim or 0)


def _validate_episode_media(
    old_ep_idx: int,
    t_out: int,
    cached: dict[str, Any],
    *,
    cameras: list[str],
    media_kind: str,
) -> None:
    if media_kind == "frames":
        providers = cached.get("frame_providers") or {}
        for cam in cameras:
            prov = providers.get(cam)
            if prov is None or int(prov.frame_count) <= t_out:
                avail = int(prov.frame_count) if prov is not None else 0
                raise ValueError(
                    f"轨迹 #{old_ep_idx} 相机 {cam} 可用帧数（{avail}）不足以覆盖导出终点帧 {t_out}，请裁剪或剔除后再导出"
                )
        return
    cam_paths = cached.get("camera_paths") or {}
    for cam in cameras:
        vpath = Path(cam_paths[cam]).resolve() if cam in cam_paths else None
        if vpath is None or not vpath.is_file():
            raise ValueError(f"轨迹 #{old_ep_idx} 缺少相机 {cam} 的视频文件，请先剔除该坏片再导出")


def build_episode_relative_timestamps(
    ts_arr: np.ndarray,
    *,
    t_in: int,
    seg_len: int,
    fps: float,
    export_fps: float,
    effective_mode: str,
) -> np.ndarray:
    if effective_mode == "physical":
        return np.round(np.arange(seg_len, dtype=np.float64) / export_fps, 6).astype(np.float32)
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
    return ep_ts_f64.astype(np.float32)


def write_v3_tables_and_reports(
    target: Path,
    *,
    session_meta: dict[str, Any],
    source_root: Path,
    info: dict[str, Any],
    first_ep_meta: dict[str, Any],
    cameras: list[str],
    effective_mode: str,
    subtask_mode: str,
    phys_dims: dict[str, tuple[int, int]],
    export_fps: float,
    state_dim: int,
    action_dim: int,
    val_ratio: float,
    min_frames: int,
    skipped_short: list[str],
    link_modes: set[str],
    tasks_list: list[str],
    new_episode_rows: list[dict[str, Any]],
    arrays: dict[str, list[np.ndarray]],
    precomputed_cam_stats: dict[str, dict[str, Any]],
    accel_summary: dict[str, Any],
    episodes_summary: list[dict[str, Any]],
    recipe: dict[str, Any],
    started: float,
    save_html: bool,
    emit_progress: Any,
    kept_episode_pairs: list[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    import time
    from .calibration_sync import copy_calibration_sync_sidecars
    from .curation import compute_before_after_summary

    total_steps = len(new_episode_rows)
    all_ep_arr = np.concatenate(arrays["ep"]) if arrays["ep"] else np.zeros(0, dtype=np.int64)
    all_frame_arr = np.concatenate(arrays["frame"]) if arrays["frame"] else np.zeros(0, dtype=np.int64)
    all_index_arr = np.concatenate(arrays["index"]) if arrays["index"] else np.zeros(0, dtype=np.int64)
    all_ts_arr = np.concatenate(arrays["ts"]) if arrays["ts"] else np.zeros(0, dtype=np.float32)
    all_task_arr = np.concatenate(arrays["task"]) if arrays["task"] else np.zeros(0, dtype=np.int64)
    state_all = (
        np.ascontiguousarray(np.concatenate(arrays["state"], axis=0), dtype=np.float32)
        if arrays["state"]
        else np.zeros((0, state_dim), dtype=np.float32)
    )
    action_all = (
        np.ascontiguousarray(np.concatenate(arrays["action"], axis=0), dtype=np.float32)
        if arrays["action"]
        else np.zeros((0, action_dim), dtype=np.float32)
    )
    global_frame = len(all_ep_arr)

    emit_progress("writing_parquet", completed_eps=total_steps, completed_frames=global_frame, detail="Parquet", force=True)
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
    new_features = build_lerobot_v3_features(
        src_features=src_features, first_ep_meta=first_ep_meta,
        cameras=cameras, effective_mode=effective_mode, phys_dims=phys_dims,
        export_fps=export_fps, state_dim=state_dim, action_dim=action_dim,
    )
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

    emit_progress("computing_stats", completed_eps=total_steps, completed_frames=global_frame, detail="stats.json", force=True)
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
    copy_calibration_sync_sidecars(source_root, target, kept_episode_pairs)

    emit_progress("verifying", completed_eps=total_steps, completed_frames=global_frame, detail="PTS", force=True)
    ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
    summary = compute_before_after_summary(episodes_summary, recipe, repo_or_path=str(source_root))
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    write_export_quality_reports(
        target, effective_mode=effective_mode, subtask_mode=subtask_mode, accel_summary=accel_summary,
        min_frames=min_frames, skipped_short=skipped_short, splits=splits, link_modes=link_modes,
        elapsed_ms=elapsed_ms, stats_warnings=stats_warnings, ts_verify=ts_verify, summary=summary,
        recipe=recipe, exported_episodes=len(new_episode_rows), global_frame=global_frame, tasks_count=len(tasks_list),
    )
    if save_html:
        write_export_html_report(
            target, effective_mode=effective_mode, accel_label=accel_summary["label_zh"],
            elapsed_ms=elapsed_ms, exported_episodes=len(new_episode_rows),
            global_frame=global_frame, summary=summary, ts_verify=ts_verify,
            skipped_short=skipped_short,
        )
    return {
        "splits": splits,
        "stats_warnings": stats_warnings,
        "ts_verify": ts_verify,
        "summary": summary,
        "elapsed_ms": elapsed_ms,
    }


def cleanup_failed_export_dir(target: Path, *, created_target: bool) -> None:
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
