"""Per-camera video decode, frame-count, and PTS mapping checks for robodata.quality."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .errors import error_details, explain_error
from .quality_checks import CheckContext
from .video import episode_camera, episode_video_segment


def _check_single_camera_timestamps(
    ctx: CheckContext,
    camera_name: str,
    camera_report: dict[str, Any],
    decoded: dict[str, Any],
    timestamps: np.ndarray | None,
) -> None:
    table_len = len(ctx.episode.table)
    pts = ctx.finite_vector(decoded.get("pts_times", []))
    fps = ctx.episode.fps
    if (
        timestamps is None
        or pts is None
        or pts.ndim != 1
        or len(pts) != table_len
        or not table_len
        or not math.isfinite(fps)
        or fps <= 0
    ):
        camera_report["timestamp_mapping_check"] = "unavailable"
        return
    tolerance = max(
        ctx.options["timestamp_absolute_tolerance"],
        ctx.options["video_timestamp_tolerance_frames"] / fps,
    )
    errors = np.abs(pts - timestamps)
    range_epsilon = max(1e-5, 0.001 / (decoded.get("fps") or 30))
    outside_range = (timestamps < pts[0] - range_epsilon) | (timestamps > pts[-1] + range_epsilon)
    camera_report["timestamp_mapping_check"] = "performed"
    camera_report["mapping_max_error_seconds"] = float(errors.max())
    camera_report["mapping_tolerance_seconds"] = tolerance
    camera_report["readable_range_seconds"] = [float(pts[0]), float(pts[-1])]
    camera_report["readable_range_epsilon_seconds"] = range_epsilon
    camera_report["sample_references"] = [
        {
            "row_index": row,
            "frame_index": ctx.frame_at(ctx.episode, row),
            "timestamp": float(timestamps[row]),
            "pts_time": float(pts[row]),
            "error_seconds": float(errors[row]),
        }
        for row in sorted({0, table_len // 2, table_len - 1})
    ]
    for row in np.flatnonzero((errors > tolerance) | outside_range):
        reasons = []
        if errors[row] > tolerance:
            reasons.append("same_index_time_error")
        if outside_range[row]:
            reasons.append("outside_readable_video_range")
        ctx.issue(
            "video_timestamp_mapping",
            "相机视频帧与样本时间差超出容差，或样本时间超出视频可读取范围",
            {
                "camera": camera_name,
                "timestamp": timestamps[row],
                "pts_time": pts[row],
                "error_seconds": errors[row],
                "tolerance_seconds": tolerance,
                "reasons": reasons,
                "video_first_pts": pts[0],
                "video_last_pts": pts[-1],
                "readable_range_epsilon_seconds": range_epsilon,
            },
            int(row),
        )
        camera_report["status"] = "failed"


def _inspect_single_camera(
    ctx: CheckContext,
    camera_name: str,
    camera_path: Path,
    total_cameras: int,
    timestamps: np.ndarray | None,
    inspect_video_fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    camera_report: dict[str, Any] = {"camera": camera_name, "path": str(camera_path)}
    ctx.stage("video_decode", "started", input_path=str(camera_path), camera=camera_name)
    try:
        if not camera_path.is_file():
            raise FileNotFoundError(f"相机视频不存在：{camera_name}")
        selected_episode = episode_camera(ctx.episode, camera_name)
        decoded = episode_video_segment(inspect_video_fn(selected_episode.video_path), selected_episode)
        camera_report.update({k: ctx.json_safe(v) for k, v in decoded.items() if k != "pts_times"})
        camera_report["status"] = "passed"
        camera_report["decode_check"] = "performed"
        ctx.stage("video_decode", "completed", camera=camera_name)
    except Exception as exc:
        prefix = "读取主相机视频失败" if total_cameras == 1 else f"读取相机视频失败（{camera_name}）"
        err_msg = f"{prefix}：{explain_error(exc, f'读取相机 {camera_name}')}"
        diag = error_details(exc, include_traceback=True)
        camera_report.update(
            status="failed",
            error=err_msg,
            diagnostics=diag,
            decode_check="unavailable",
            frame_count_check="unavailable",
            timestamp_mapping_check="unavailable",
        )
        ctx.issue(
            "video_decode",
            err_msg,
            {"camera": camera_name, "path": str(camera_path), "error": err_msg, "diagnostics": diag},
            category="load_failure",
        )
        ctx.stage("video_decode", "failed", camera=camera_name, message=err_msg, diagnostics=diag)
        return camera_report

    ctx.stage("video_checks", "started", input_path=str(camera_path), camera=camera_name)
    camera_report["frame_count_check"] = "performed"
    table_len = len(ctx.episode.table)
    if decoded["frame_count"] != table_len:
        ctx.issue(
            "video_frame_count",
            "相机视频帧数与样本行数不一致",
            {"camera": camera_name, "video_frames": decoded["frame_count"], "table_rows": table_len},
        )
        camera_report["status"] = "failed"
    _check_single_camera_timestamps(ctx, camera_name, camera_report, decoded, timestamps)
    ctx.stage("video_checks", "completed", camera=camera_name)
    return camera_report


def check_episode_videos(
    ctx: CheckContext,
    check_video: bool,
    timestamps: np.ndarray | None,
    inspect_video_fn: Callable[[Path], dict[str, Any]],
) -> None:
    if not check_video:
        for rule in ("video_decode", "video_frame_count", "video_timestamp_mapping"):
            ctx.skipped(rule, "此次运行未启用视频检查")
        ctx.stage("video_decode", "skipped", message="此次运行未启用视频检查")
        ctx.stage("video_checks", "skipped", message="此次运行未启用视频检查")
        return

    has_explicit_no_camera = ("camera" in ctx.episode.source and not ctx.episode.source.get("camera"))
    if ctx.episode.camera_paths:
        camera_paths = ctx.episode.camera_paths
    elif has_explicit_no_camera and not ctx.episode.video_path.is_file():
        camera_paths = {}
    else:
        camera_paths = {ctx.episode.source.get("camera") or "camera": ctx.episode.video_path}
    if not camera_paths:
        for rule in ("video_decode", "video_frame_count", "video_timestamp_mapping"):
            ctx.skipped(rule, "数据源未声明任何视频相机通道")
        ctx.stage("video_decode", "skipped", message="数据源未声明任何视频相机通道")
        ctx.stage("video_checks", "skipped", message="数据源未声明任何视频相机通道")
        return
    camera_reports: dict[str, dict[str, Any]] = {}
    for camera_name, camera_path in camera_paths.items():
        camera_reports[camera_name] = _inspect_single_camera(
            ctx, camera_name, camera_path, len(camera_paths), timestamps, inspect_video_fn
        )

    camera_names = list(camera_reports)
    for rule, status_key in (
        ("video_decode", "decode_check"),
        ("video_frame_count", "frame_count_check"),
        ("video_timestamp_mapping", "timestamp_mapping_check"),
    ):
        statuses = [item.get(status_key, "unavailable") for item in camera_reports.values()]
        overall = "performed" if statuses and all(s == "performed" for s in statuses) else "unavailable"
        detail = "; ".join(f"{name}: {camera_reports[name].get(status_key, 'unavailable')}" for name in camera_names)
        ctx.coverage.append({"rule": rule, "status": overall, "detail": f"逐相机检查（{len(camera_names)} 路）：{detail}"})
        if overall != "performed":
            ctx.issue(
                rule,
                f"未能完成所有相机的{ctx.rule_labels.get(rule, rule)}检查",
                {"cameras": {name: camera_reports[name].get(status_key, "unavailable") for name in camera_names}},
                category="not_checked",
                severity="info",
            )
    first_report = camera_reports[camera_names[0]] if camera_names else {"status": "failed"}
    all_passed = bool(camera_names) and all(item.get("status") == "passed" for item in camera_reports.values())
    ctx.video = {
        **first_report,
        "status": "passed" if all_passed else "failed",
        "camera_count": len(camera_reports),
        "cameras": camera_reports,
        "synchronization_claim": "每路相机独立检查；文件时间对应不证明硬件同步",
    }
