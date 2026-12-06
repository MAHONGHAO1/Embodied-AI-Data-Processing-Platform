"""Deterministic, explainable checks on raw demonstration records.

Video timestamps establish file-level sample correspondence only. They do not
establish hardware synchronization, action causality, or motion correctness.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import APP_VERSION, CAMERA, DEFAULT_RULE_PARAMS, EPISODES, REPO_ID, REVISION, RULE_VERSION
from .errors import error_details, explain_error
from .models import Episode
from .video import episode_camera, episode_video_segment, inspect_video

REQUIRED_FIELDS = ("episode_index", "frame_index", "timestamp", "observation.state", "action")
RULES = (
    "required_fields", "row_count", "episode_identity", "vector_shape", "numeric_finite",
    "frame_index", "timestamp_monotonic", "timestamp_interval",
    "signal_non_static", "signal_step_spike",
    "video_decode", "video_frame_count", "video_timestamp_mapping",
)
RULE_LABELS = {
    "required_fields": "必需字段", "row_count": "任务长度", "episode_identity": "任务编号",
    "vector_shape": "状态与动作维度", "numeric_finite": "数值有效性", "frame_index": "帧索引连续性",
    "timestamp_monotonic": "时间单调性", "timestamp_interval": "采样时间间隔",
    "signal_non_static": "状态与动作非死锁", "signal_step_spike": "单帧信号毛刺与突变",
    "video_decode": "视频完整解码", "video_frame_count": "视频帧数",
    "video_timestamp_mapping": "视频与样本时间对应", "episode_load": "任务读取",
    "table_checks": "表格质检执行", "video_checks": "视频关联检查执行",
    "image_shape": "原始图像形状", "image_frame_count": "图像与记录数量", "image_read": "原始图像读取",
    "candidate_nonempty": "候选集非空", "selection_confirmed": "筛选已确认",
    "basic_coverage": "基础检查完整性", "basic_result": "基础数据检查结论",
    "task_text": "任务描述完整性", "outcome": "执行结果标注", "tags": "标签格式",
    "review_approved": "人工审核状态", "mapping_count": "候选映射与数量",
}


def json_safe(value: Any) -> Any:
    """Keep strict JSON, including evidence about NaN and infinities."""
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, Path):
        return value.name
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def normalize_params(params: dict | None = None) -> dict[str, float]:
    defaults = {**DEFAULT_RULE_PARAMS, "video_timestamp_tolerance_frames": 0.5}
    supplied = params or {}
    unknown = set(supplied) - set(defaults)
    if unknown:
        raise ValueError(f"未知质检参数：{', '.join(sorted(unknown))}")
    try:
        normalized = {key: float(supplied.get(key, value)) for key, value in defaults.items()}
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("质检容差必须是有限且不小于零的数值") from exc
    if any(not math.isfinite(value) or value < 0 for value in normalized.values()):
        raise ValueError("质检容差必须是有限且不小于零的数值")
    return normalized


def _frame_at(episode: Episode, row_index: int | None) -> int | None:
    if row_index is None or "frame_index" not in episode.table:
        return None
    try:
        value = float(episode.table.iloc[row_index]["frame_index"])
        return int(value) if math.isfinite(value) and value.is_integer() else None
    except (TypeError, ValueError, OverflowError):
        return None


def _as_array(value: Any) -> np.ndarray | None:
    try:
        if isinstance(value, np.ndarray) and value.dtype == object:
            value = value.tolist()
        return np.asarray(value)
    except (TypeError, ValueError):
        return None


def _finite_vector(value: Any) -> np.ndarray | None:
    try:
        if isinstance(value, np.ndarray) and value.dtype == object:
            value = value.tolist()
        array = np.asarray(value, dtype=float)
        return array if np.isfinite(array).all() else None
    except (TypeError, ValueError, OverflowError):
        return None


def run_checks(episode: Episode, params: dict | None = None, check_video: bool = True,
               stage_callback=None) -> dict:
    """Check one episode without changing its data. Positions are zero-based."""
    options = normalize_params(params)
    table = episode.table
    issues: list[dict] = []
    coverage: list[dict] = []
    video: dict = {"status": "not_checked"}

    def issue(rule: str, message: str, evidence: Any = None, row: int | None = None,
              category: str = "data_issue", severity: str = "error") -> None:
        issues.append({"episode_index": episode.episode_index, "row_index": row,
                       "frame_index": _frame_at(episode, row), "rule": rule, "severity": severity,
                       "category": category, "message": message, "evidence": json_safe(evidence or {}),
                       "node_id": "video_decode" if rule == "video_decode" else
                                  "video_checks" if rule.startswith("video_") else "table_checks"})

    def covered(rule: str, detail: str = "") -> None:
        coverage.append({"rule": rule, "status": "performed", "detail": detail})

    def skipped(rule: str, reason: str, report_issue: bool = True) -> None:
        coverage.append({"rule": rule, "status": "unavailable", "detail": reason})
        if report_issue:
            issue(rule, reason, category="not_checked", severity="info")

    def snapshot() -> dict:
        performed = {item["rule"] for item in coverage if item["status"] == "performed"}
        status = "incomplete" if len(performed) != len(RULES) else "issues" if issues else "passed"
        return json_safe({"episode_index": episode.episode_index, "row_count": len(table),
                          "expected_length": episode.expected_length, "status": status,
                          "issues": issues, "coverage": coverage, "video": video})

    def stage(name: str, event: str, **details) -> None:
        if stage_callback:
            stage_callback(name, event, {"result": snapshot(), **details})

    stage("table_checks", "started", input_path=str(episode.data_path))
    missing = [field for field in REQUIRED_FIELDS if field not in table]
    covered("required_fields")
    if missing:
        issue("required_fields", "缺少必需字段", {"missing_fields": missing})
    covered("row_count")
    if len(table) != episode.expected_length:
        issue("row_count", "任务实际长度与源元数据不一致",
              {"expected": episode.expected_length, "actual": len(table)})
    if len(table) == 0:
        issue("row_count", "任务没有可检查的样本", {"actual": 0})

    # Validate scalars independently from time/frame continuity checks.
    numeric_columns = [field for field in REQUIRED_FIELDS if field in table]
    if numeric_columns and len(table):
        covered("numeric_finite")
        for field in numeric_columns:
            for row, value in enumerate(table[field]):
                array = _finite_vector(value)
                scalar = field in ("episode_index", "frame_index", "timestamp")
                if array is None or (scalar and array.ndim != 0):
                    issue("numeric_finite", "字段含非数值、非有限值或无效标量",
                          {"field": field, "value": value}, row)
    else:
        skipped("numeric_finite", "没有可读取的数值字段或样本")

    if "episode_index" in table and len(table):
        covered("episode_identity")
        for row, value in enumerate(table["episode_index"]):
            array = _finite_vector(value)
            if array is not None and array.ndim == 0 and float(array) != episode.episode_index:
                issue("episode_identity", "样本任务编号与当前任务不一致",
                      {"expected": episode.episode_index, "actual": value}, row)
    else:
        skipped("episode_identity", "缺少任务编号字段或样本")

    vector_fields = [field for field in ("observation.state", "action") if field in table]
    if vector_fields and len(table):
        covered("vector_shape", "按来源 features.shape 检查；缺失时使用约定的 6 维")
        features = episode.metadata.get("info", {}).get("features", {})
        for field in vector_fields:
            expected_shape = tuple(features.get(field, {}).get("shape", [6]))
            for row, value in enumerate(table[field]):
                arr = _as_array(value)
                shape = arr.shape if arr is not None else None
                if shape != expected_shape:
                    issue("vector_shape", "字段维度与声明不一致",
                          {"field": field, "expected_shape": expected_shape, "actual_shape": shape}, row)
    else:
        skipped("vector_shape", "缺少状态和动作字段或样本")

    def scalar_column(name: str) -> np.ndarray | None:
        if name not in table or not len(table):
            return None
        values = [_finite_vector(value) for value in table[name]]
        if any(value is None or value.ndim != 0 for value in values):
            return None
        return np.array([float(value) for value in values], dtype=float)

    frames = scalar_column("frame_index")
    if frames is None:
        skipped("frame_index", "缺少有限的标量帧索引；参见字段和数值检查")
    else:
        covered("frame_index", "每条任务从 0 开始、以 1 连续递增")
        for row, value in enumerate(frames):
            if value != row:
                issue("frame_index", "帧索引不符合任务内连续序列",
                      {"expected": row, "actual": value}, row)

    timestamps = scalar_column("timestamp")
    if timestamps is None:
        skipped("timestamp_monotonic", "缺少有限的标量时间值；参见字段和数值检查")
        skipped("timestamp_interval", "缺少有限的标量时间值；参见字段和数值检查")
    else:
        covered("timestamp_monotonic", "时间必须非负，仅比较同一任务内相邻样本")
        for row in np.flatnonzero(timestamps < 0):
            issue("timestamp_monotonic", "任务时间值为负，无法作为浏览时间",
                  {"current": timestamps[row], "minimum_seconds": 0}, int(row))
        deltas = np.diff(timestamps)
        for row in np.flatnonzero(deltas <= 0) + 1:
            issue("timestamp_monotonic", "时间值重复或倒退",
                  {"previous": timestamps[row - 1], "current": timestamps[row]}, int(row))
        if not math.isfinite(episode.fps) or episode.fps <= 0:
            skipped("timestamp_interval", "来源未提供有效采样频率")
        else:
            expected = 1.0 / episode.fps
            tolerance = expected * options["interval_relative_tolerance"] + options["timestamp_absolute_tolerance"]
            covered("timestamp_interval", f"期望间隔 {expected:.8g} 秒，容差 {tolerance:.8g} 秒")
            for row in np.flatnonzero((deltas > 0) & (np.abs(deltas - expected) > tolerance)) + 1:
                issue("timestamp_interval", "相邻样本时间间隔超出容差",
                      {"expected_seconds": expected, "actual_seconds": deltas[row - 1],
                       "tolerance_seconds": tolerance}, int(row))

    features_meta = episode.metadata.get("info", {}).get("features", {})

    def valid_vector_segments(name: str) -> tuple[np.ndarray, list[tuple[list[int], np.ndarray]]] | None:
        if name not in table or not len(table):
            return None
        feat_spec = features_meta.get(name) if isinstance(features_meta.get(name), dict) else {}
        has_declared_shape = "shape" in feat_spec and feat_spec["shape"] is not None
        declared_shape: tuple[int, ...] | None = None
        expected_dim: int | None = None
        if has_declared_shape:
            try:
                declared_shape = tuple(int(dim) for dim in feat_spec["shape"])
            except (TypeError, ValueError):
                return None
            if any(dim <= 0 for dim in declared_shape):
                return None
            expected_dim = int(np.prod(declared_shape, dtype=int))
            if expected_dim <= 0:
                return None
        raw_vecs = [_finite_vector(value) for value in table[name]]
        if expected_dim is None:
            dims = [vec.size for vec in raw_vecs if vec is not None and vec.size > 0]
            if not dims:
                return None
            expected_dim = max(set(dims), key=dims.count)
        valid_pairs = [
            (idx, vec.reshape(-1).astype(float))
            for idx, vec in enumerate(raw_vecs)
            if vec is not None
            and vec.size > 0
            and (vec.shape == declared_shape if declared_shape is not None else vec.size == expected_dim)
        ]
        if not valid_pairs:
            return None
        all_valid = np.vstack([vec for _, vec in valid_pairs])
        segments: list[tuple[list[int], np.ndarray]] = []
        cur_rows: list[int] = [valid_pairs[0][0]]
        cur_vecs: list[np.ndarray] = [valid_pairs[0][1]]
        for idx, vec in valid_pairs[1:]:
            if idx == cur_rows[-1] + 1:
                cur_rows.append(idx)
                cur_vecs.append(vec)
            else:
                segments.append((cur_rows, np.vstack(cur_vecs)))
                cur_rows = [idx]
                cur_vecs = [vec]
        segments.append((cur_rows, np.vstack(cur_vecs)))
        return all_valid, segments

    state_info = valid_vector_segments("observation.state")
    action_info = valid_vector_segments("action")
    min_static_rows = max(2, int(round(options["static_min_frames"])))
    if state_info is None and action_info is None:
        skipped("signal_non_static", "缺少有限状态与动作向量序列；参见字段、维度与数值检查")
    else:
        checkable = [
            (field_name, info[0])
            for field_name, info in (("observation.state", state_info), ("action", action_info))
            if info is not None and len(info[0]) >= min_static_rows
        ]
        if not checkable:
            covered("signal_non_static", f"有效样本数少于最小死锁判定窗口 {min_static_rows} 帧")
        else:
            checked_names = "、".join(field_name for field_name, _ in checkable)
            covered(
                "signal_non_static",
                f"窗口 >= {min_static_rows} 帧，极差上限阈值 {options['static_epsilon']:.2g}（检查字段：{checked_names}）",
            )
            for field_name, mat in checkable:
                max_ptp = float(np.ptp(mat, axis=0).max())
                if max_ptp <= options["static_epsilon"]:
                    issue("signal_non_static", "整条任务状态或动作信号完全静止（疑似编码器卡死或空录）",
                          {"field": field_name, "row_count": len(mat),
                           "max_peak_to_peak": max_ptp, "static_epsilon": options["static_epsilon"]}, 0)

    if state_info is None:
        skipped("signal_step_spike", "缺少有限状态向量序列；参见字段、维度与数值检查")
    else:
        state_names = list(episode.state_names or episode.field_names or [])
        covered("signal_step_spike",
                f"单帧毛刺幅度 >= {options['spike_min_abs']:.4g} 且突跳比 >= {options['spike_ratio']:.4g}"
                + (f"，绝对步长上限 {options['max_step_delta']:.4g}" if options["max_step_delta"] > 0 else ""))
        for seg_rows, seg_mat in state_info[1]:
            reported_pairs: set[tuple[int, int]] = set()
            use_state_names = len(state_names) == seg_mat.shape[1]
            if options["max_step_delta"] > 0 and len(seg_mat) >= 2:
                step_diffs = np.abs(np.diff(seg_mat, axis=0))
                step_rows, step_dims = np.nonzero(step_diffs > options["max_step_delta"])
                for r_idx, d_idx in zip(step_rows, step_dims):
                    row_i = int(seg_rows[int(r_idx) + 1])
                    dim_i = int(d_idx)
                    reported_pairs.add((row_i, dim_i))
                    dim_label = state_names[dim_i] if use_state_names else f"dim_{dim_i}"
                    issue("signal_step_spike", "相邻帧状态跳变超出物理上限",
                          {"field": "observation.state", "dim": dim_i, "field_name": dim_label,
                           "previous_value": float(seg_mat[r_idx, dim_i]),
                           "current_value": float(seg_mat[r_idx + 1, dim_i]),
                           "step_delta": float(step_diffs[r_idx, dim_i]),
                           "max_step_delta": options["max_step_delta"]}, row_i)
            if len(seg_mat) >= 5 and options["spike_min_abs"] > 0 and options["spike_ratio"] > 0:
                prev_d = seg_mat[1:-1] - seg_mat[:-2]
                next_d = seg_mat[1:-1] - seg_mat[2:]
                same_sign = (prev_d * next_d) > 0
                excursion = np.where(same_sign, np.minimum(np.abs(prev_d), np.abs(next_d)), 0.0)
                bridge = np.abs(seg_mat[2:] - seg_mat[:-2])
                candidate_impulse = (
                    same_sign
                    & (excursion >= options["spike_min_abs"])
                    & (excursion > 2.0 * bridge)
                )
                left_flank = np.zeros_like(bridge)
                right_flank = np.zeros_like(bridge)
                left_flank[1:] = np.abs(seg_mat[1:-2] - seg_mat[:-3])
                right_flank[:-1] = np.abs(seg_mat[3:] - seg_mat[2:-1])
                if len(candidate_impulse) > 2:
                    left_flank[2:] = np.where(candidate_impulse[:-2], 0.0, left_flank[2:])
                    right_flank[:-2] = np.where(candidate_impulse[2:], 0.0, right_flank[:-2])
                flank = np.maximum(left_flank, right_flank)
                abs_diffs = np.abs(np.diff(seg_mat, axis=0))
                impulse_edge = np.zeros_like(abs_diffs, dtype=bool)
                impulse_edge[:-1] |= candidate_impulse
                impulse_edge[1:] |= candidate_impulse
                ref_cols = np.empty(seg_mat.shape[1], dtype=float)
                for col_i in range(seg_mat.shape[1]):
                    clean_diffs = abs_diffs[~impulse_edge[:, col_i], col_i]
                    if len(clean_diffs) >= 3:
                        c_p95 = float(np.percentile(clean_diffs, 95))
                        c_third = float(np.sort(clean_diffs)[-3])
                        ref_cols[col_i] = min(c_p95, c_third)
                    elif len(clean_diffs) >= 1:
                        ref_cols[col_i] = float(np.median(clean_diffs))
                    else:
                        ref_cols[col_i] = float(np.percentile(abs_diffs[:, col_i], 50))
                ref_step = ref_cols[None, :]
                scale = np.maximum(np.maximum(bridge, flank), np.maximum(ref_step, 1e-3))
                ratio = excursion / scale
                spike_rows, spike_dims = np.nonzero(
                    (excursion >= options["spike_min_abs"]) & (ratio >= options["spike_ratio"])
                )
                for r_idx, d_idx in zip(spike_rows, spike_dims):
                    local_i = int(r_idx) + 1
                    row_i = int(seg_rows[local_i])
                    dim_i = int(d_idx)
                    if (row_i, dim_i) in reported_pairs:
                        continue
                    dim_label = state_names[dim_i] if use_state_names else f"dim_{dim_i}"
                    win_lo = max(0, local_i - 2)
                    win_hi = min(len(seg_mat), local_i + 3)
                    issue("signal_step_spike", "状态通道出现单帧孤立毛刺回跳（疑似总线错包或传感器瞬态跳变）",
                          {"field": "observation.state", "dim": dim_i, "field_name": dim_label,
                           "window": [float(v) for v in seg_mat[win_lo:win_hi, dim_i]],
                           "excursion": float(excursion[r_idx, dim_i]),
                           "spike_ratio": round(float(ratio[r_idx, dim_i]), 3),
                           "threshold_abs": options["spike_min_abs"],
                           "threshold_ratio": options["spike_ratio"]}, row_i)

    stage("table_checks", "completed")
    if not check_video:
        for rule in ("video_decode", "video_frame_count", "video_timestamp_mapping"):
            skipped(rule, "此次运行未启用视频检查")
        stage("video_decode", "skipped", message="此次运行未启用视频检查")
        stage("video_checks", "skipped", message="此次运行未启用视频检查")
    else:
        camera_paths = episode.camera_paths or {episode.source.get("camera", "camera"): episode.video_path}
        camera_reports: dict[str, dict] = {}
        for camera_name, camera_path in camera_paths.items():
            camera_report = {"camera": camera_name, "path": str(camera_path)}
            stage("video_decode", "started", input_path=str(camera_path), camera=camera_name)
            try:
                if not camera_path.is_file():
                    raise FileNotFoundError(f"相机视频不存在：{camera_name}")
                selected_episode = episode_camera(episode, camera_name)
                decoded = episode_video_segment(
                    inspect_video(selected_episode.video_path), selected_episode
                )
                camera_report.update({key: json_safe(value) for key, value in decoded.items() if key != "pts_times"})
                camera_report["status"] = "passed"
                camera_report["decode_check"] = "performed"
                stage("video_decode", "completed", camera=camera_name)
            except Exception as exc:
                error_prefix = ("读取主相机视频失败" if len(camera_paths) == 1
                                else f"读取相机视频失败（{camera_name}）")
                camera_report.update(status="failed", error=f"{error_prefix}：{explain_error(exc, f'读取相机 {camera_name}')}",
                                     diagnostics=error_details(exc, include_traceback=True))
                issue("video_decode", camera_report["error"],
                      {"camera": camera_name, "path": str(camera_path), "error": camera_report["error"],
                       "diagnostics": camera_report["diagnostics"]}, category="load_failure")
                camera_report.update(decode_check="unavailable", frame_count_check="unavailable",
                                     timestamp_mapping_check="unavailable")
                stage("video_decode", "failed", camera=camera_name, message=camera_report["error"],
                      diagnostics=camera_report["diagnostics"])
                camera_reports[camera_name] = camera_report
                continue

            stage("video_checks", "started", input_path=str(camera_path), camera=camera_name)
            camera_report["frame_count_check"] = "performed"
            if decoded["frame_count"] != len(table):
                issue("video_frame_count", "相机视频帧数与样本行数不一致",
                      {"camera": camera_name, "video_frames": decoded["frame_count"], "table_rows": len(table)})
                camera_report["status"] = "failed"

            pts = _finite_vector(decoded.get("pts_times", []))
            if timestamps is None or pts is None or pts.ndim != 1 or len(pts) != len(table) or not len(table):
                camera_report["timestamp_mapping_check"] = "unavailable"
            elif not math.isfinite(episode.fps) or episode.fps <= 0:
                camera_report["timestamp_mapping_check"] = "unavailable"
            else:
                tolerance = max(options["timestamp_absolute_tolerance"],
                                options["video_timestamp_tolerance_frames"] / episode.fps)
                errors = np.abs(pts - timestamps)
                range_epsilon = max(1e-5, 0.001 / (decoded.get("fps") or 30))
                outside_range = (timestamps < pts[0] - range_epsilon) | (timestamps > pts[-1] + range_epsilon)
                camera_report["timestamp_mapping_check"] = "performed"
                camera_report["mapping_max_error_seconds"] = float(errors.max())
                camera_report["mapping_tolerance_seconds"] = tolerance
                camera_report["readable_range_seconds"] = [float(pts[0]), float(pts[-1])]
                camera_report["readable_range_epsilon_seconds"] = range_epsilon
                camera_report["sample_references"] = [
                    {"row_index": row, "frame_index": _frame_at(episode, row),
                     "timestamp": float(timestamps[row]), "pts_time": float(pts[row]),
                     "error_seconds": float(errors[row])}
                    for row in sorted({0, len(table) // 2, len(table) - 1})
                ]
                for row in np.flatnonzero((errors > tolerance) | outside_range):
                    reasons = []
                    if errors[row] > tolerance:
                        reasons.append("same_index_time_error")
                    if outside_range[row]:
                        reasons.append("outside_readable_video_range")
                    issue("video_timestamp_mapping", "相机视频帧与样本时间差超出容差，或样本时间超出视频可读取范围",
                          {"camera": camera_name, "timestamp": timestamps[row], "pts_time": pts[row],
                           "error_seconds": errors[row], "tolerance_seconds": tolerance,
                           "reasons": reasons, "video_first_pts": pts[0], "video_last_pts": pts[-1],
                           "readable_range_epsilon_seconds": range_epsilon}, int(row))
                    camera_report["status"] = "failed"
            camera_reports[camera_name] = camera_report
            stage("video_checks", "completed", camera=camera_name)

        camera_names = list(camera_reports)
        for rule, status_key in (("video_decode", "decode_check"),
                                  ("video_frame_count", "frame_count_check"),
                                  ("video_timestamp_mapping", "timestamp_mapping_check")):
            statuses = [item.get(status_key, "unavailable") for item in camera_reports.values()]
            overall = "performed" if statuses and all(status == "performed" for status in statuses) else "unavailable"
            detail = "; ".join(f"{name}: {camera_reports[name].get(status_key, 'unavailable')}"
                                for name in camera_names)
            coverage.append({"rule": rule, "status": overall,
                             "detail": f"逐相机检查（{len(camera_names)} 路）：{detail}"})
            if overall != "performed":
                issue(rule, f"未能完成所有相机的{RULE_LABELS.get(rule, rule)}检查",
                      {"cameras": {name: camera_reports[name].get(status_key, "unavailable")
                                   for name in camera_names}},
                      category="not_checked", severity="info")
        first_report = camera_reports[camera_names[0]] if camera_names else {"status": "failed"}
        video = {**first_report, "status": "passed" if camera_names and all(
            item.get("status") == "passed" for item in camera_reports.values()) else "failed",
                 "camera_count": len(camera_reports), "cameras": camera_reports,
                 "synchronization_claim": "每路相机独立检查；文件时间对应不证明硬件同步"}

    return snapshot()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_batch(root: Path, episode_indices=None, params: dict | None = None,
              check_video: bool = True, source_kind: str = "original_public") -> dict:
    """Inspect episodes independently and keep provenance and failures visible."""
    from .dataset import dataset_fingerprint, load_metadata
    from . import dataset
    from .source import DEMO_MANIFEST_NAME, MANIFEST_NAME, SAMPLE_FILES

    data_root = Path(root)
    options = normalize_params(params)
    if source_kind not in {"original_public", "injected_test", "converted_public"}:
        raise ValueError("来源类型无效：仅支持公开原始样本、故障注入测试副本或已转换公开样本")
    demo_manifest = None
    if (data_root / DEMO_MANIFEST_NAME).is_file():
        from .demo import read_demo_manifest
        demo_manifest = read_demo_manifest(data_root)
        source_kind = "injected_test"
    started = datetime.now(timezone.utc).isoformat()
    try:
        metadata = load_metadata(data_root)
    except Exception:
        if episode_indices is None:
            raise
        metadata = {}
    chosen = episode_indices if episode_indices is not None else metadata.get("episode_indices", EPISODES)
    indices = tuple(int(index) for index in chosen)
    if not indices or len(indices) != len(set(indices)):
        raise ValueError("任务编号必须非空且不能重复")
    fingerprint = dataset_fingerprint(data_root)
    manifest = metadata.get("manifest", {})
    source = metadata.get("source") or {"repo_id": REPO_ID, "revision": REVISION,
              "url": f"https://huggingface.co/datasets/{REPO_ID}/tree/{REVISION}",
              "license": "Apache-2.0（来源 README 声明）", "camera": CAMERA, "format_version": "v2.0"}
    if source.get("format_version") == "v3.0" and source_kind == "original_public" and manifest.get("fetched_via") != "hf_hub":
        source_kind = "converted_public"
    manifest_files = manifest.get("files", [])
    expected_hashes = {item.get("path"): item.get("sha256") for item in manifest_files if isinstance(item, dict)} if isinstance(manifest_files, list) else {}
    input_files = []
    names = dataset.input_relative_paths(data_root, metadata) if hasattr(dataset, "input_relative_paths") else (*SAMPLE_FILES, MANIFEST_NAME, DEMO_MANIFEST_NAME)
    for name in names:
        file = data_root / name
        entry = {"path": str(name).replace("\\", "/"), "status": "present" if file.is_file() else "missing"}
        if file.is_file():
            entry.update(size_bytes=file.stat().st_size, sha256=_sha256(file))
        if name not in (MANIFEST_NAME, DEMO_MANIFEST_NAME):
            expected_hash = expected_hashes.get(str(name))
            entry["manifest_sha256"] = expected_hash
            entry["hash_matches_manifest"] = entry.get("sha256") == expected_hash if expected_hash else None
        input_files.append(entry)
    source_inputs = [item for item in input_files if item["path"] not in (MANIFEST_NAME, DEMO_MANIFEST_NAME)]
    manifest_source = manifest.get("source", manifest)
    manifest_version_matches = manifest_source.get("repo_id") == source.get("repo_id") and manifest_source.get("revision") == source.get("revision")
    if any(item["status"] == "missing" or item.get("hash_matches_manifest") is False for item in source_inputs):
        integrity_status = "differs_from_manifest"
    elif manifest_version_matches and all(item.get("hash_matches_manifest") is True for item in source_inputs):
        integrity_status = "matches_manifest"
    else:
        integrity_status = "unverified"

    return {"data_root": str(data_root), "options": options, "indices": indices,
            "check_video": check_video, "source_kind": source_kind,
            "manifest": manifest, "source": source, "input_files": input_files, "demo_manifest": demo_manifest,
            "integrity_status": integrity_status, "fingerprint": fingerprint, "started": started}


def failed_episode(index: int, exc: BaseException, stage: str = "table_read",
                   checkpoint: dict | None = None, message: str | None = None) -> dict:
    """Preserve completed rules after a process/node fails; never mark missing checks passed."""
    from copy import deepcopy
    result = deepcopy(checkpoint) if checkpoint else {
        "episode_index": index, "row_count": 0, "expected_length": None,
        "issues": [], "coverage": [], "video": {"status": "not_checked"}}
    context = {"table_read": "读取任务数据", "table_checks": "执行表格质检",
               "video_decode": "读取主相机视频", "video_checks": "执行视频关联检查"}.get(stage, "执行任务节点")
    text = message or explain_error(exc, context)
    rule = {"table_read": "episode_load", "table_checks": "table_checks",
            "video_decode": "video_decode", "video_checks": "video_checks"}.get(stage, stage)
    result["issues"].append({"episode_index": index, "row_index": None, "frame_index": None,
        "rule": rule, "node_id": stage, "severity": "error", "category": "load_failure",
        "message": text + " 其余任务继续检查。",
        "evidence": {"error": text, "diagnostics": error_details(exc, include_traceback=True)}})
    present = {item["rule"] for item in result["coverage"]}
    for item in RULES:
        if item not in present:
            result["coverage"].append({"rule": item, "status": "unavailable", "detail": text})
            if item != rule:
                result["issues"].append({"episode_index": index, "row_index": None, "frame_index": None,
                    "rule": item, "severity": "info", "category": "not_checked",
                    "message": "前置节点未完成，未执行此项检查", "evidence": {"node_id": stage}})
    result["status"] = "incomplete" if checkpoint else "load_failed"
    if stage in {"video_decode", "video_checks"}:
        result["video"]["status"] = "failed"
    return json_safe(result)


def run_batch(root: Path, episode_indices=None, params: dict | None = None,
              check_video: bool = True, source_kind: str = "original_public") -> dict:
    """Synchronous compatibility entry point, using the same checks and report assembly."""
    from .dataset import load_episode
    context = prepare_batch(root, episode_indices, params, check_video, source_kind)
    started = time.perf_counter()
    episodes = []
    for index in context["indices"]:
        current = "table_read"
        checkpoint = None
        def callback(stage, event, details):
            nonlocal current, checkpoint
            current = stage
            if event in {"completed", "failed", "skipped"}:
                checkpoint = details["result"]
        try:
            episode = load_episode(Path(root), index)
            episodes.append(run_checks(episode, context["options"], check_video, callback))
        except Exception as exc:
            episodes.append(failed_episode(index, exc, current, checkpoint))
    return assemble_report(context, episodes, runtime_seconds=time.perf_counter() - started)


def _stable_result(value):
    if isinstance(value, dict):
        return {key: _stable_result(item) for key, item in value.items()
                if key not in {"diagnostics", "traceback", "run_id", "execution", "started_at_utc", "runtime_seconds"}}
    if isinstance(value, list):
        return [_stable_result(item) for item in value]
    return value


def assemble_report(context: dict, episodes: list[dict], runtime_seconds: float = 0) -> dict:
    """Assemble only saved results; never reload or recheck any episode."""
    options, indices = context["options"], context["indices"]
    check_video, source_kind = context["check_video"], context["source_kind"]
    manifest, input_files = context["manifest"], context["input_files"]
    demo_manifest, integrity_status = context["demo_manifest"], context["integrity_status"]
    fingerprint = context["fingerprint"]
    issues = [item for episode in episodes for item in episode["issues"]]
    coverage = [item for episode in episodes for item in episode["coverage"]]
    summary = {"episode_count": len(episodes), "row_count": sum(item["row_count"] for item in episodes),
               "issue_count": len(issues),
               "data_issue_count": sum(item["category"] == "data_issue" for item in issues),
               "load_failure_count": sum(item["category"] == "load_failure" for item in issues),
               "not_checked_count": sum(item["category"] == "not_checked" for item in issues),
               "passed_episode_count": sum(item["status"] == "passed" for item in episodes),
               "coverage_performed": sum(item["status"] == "performed" for item in coverage),
               "coverage_total": len(coverage)}
    report = json_safe({"schema_version": "1.0", "app_version": APP_VERSION, "source": {**context.get("source", {}),
                        "source_kind": source_kind, "manifest": manifest, "input_files": input_files,
                        "demo_manifest": demo_manifest,
                        "integrity_status": integrity_status,
                        "integrity_note": "比较当前文件与本地下载清单；本次质检没有重新进行在线来源校验"},
                       "input_fingerprint": fingerprint, "rule_version": RULE_VERSION, "params": options,
                       "check_video": check_video, "episode_indices": indices,
                       "summary": summary, "episodes": episodes, "issues": issues,
                       "limitations": ["仅检查记录及文件内视频时间对应，不代表硬件同步或双相机同步",
                                       "未判断动作控制含义、物理安全性、任务成功率或训练适用性"]})
    digest_data = json.dumps(_stable_result(report), ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    report["result_digest"] = hashlib.sha256(digest_data.encode("utf-8")).hexdigest()
    report["started_at_utc"] = context["started"]
    report["runtime_seconds"] = round(runtime_seconds, 6)
    return report
