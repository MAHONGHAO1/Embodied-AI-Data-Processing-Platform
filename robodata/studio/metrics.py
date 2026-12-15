"""Vectorized 23-rule embodied AI quality scoring and fast video header/deep inspection.

Stage 1 (sub-millisecond per episode):
  Pure-NumPy / PyArrow table integrity (10 rules) + 3 teleoperation soft metrics:
    - head_tail_idle   (auto-suggests [suggested_trim_in, suggested_trim_out])
    - high_action_jerk (sustained high-frequency jitter / hand tremor)
    - gripper_chatter  (rapid bistable gripper hesitation oscillations)

Stage 2 (background thread pool, streamed via SSE):
  Fast packet-only demux PTS check (no full pixel decode, no full-file SHA-256)
  + sparse 8-keyframe seek decode for camera_blackout_or_freeze detection.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .metrics_rules import (
    _detect_action_jerk,
    _detect_gripper_chatter,
    _detect_head_tail_idle,
    _to_2d_float_matrix,
    _validate_motion_and_spikes,
    _validate_timestamps,
    _validate_vector_columns,
)
from .physics_qc import analyze_episode_physics_qc
from .signal_remedies import select_adaptive_smooth_config
from .spike_repair import (
    _detect_signal_spikes,
    apply_spike_repairs_to_matrices,
    are_episode_spikes_resolved,
    detect_all_spike_targets,
    detect_repairable_spikes,
    effective_episode_score_and_grade,
    episode_min_stream_frames,
    is_episode_tail_mismatch_resolved,
)

if TYPE_CHECKING:
    from .video_probe import (
        _cached_packet_pts,
        _cached_video_header,
        inspect_video_deep_fast,
        inspect_video_header_fast,
    )

_VIDEO_PROBE_EXPORTS = frozenset({
    "_cached_packet_pts",
    "_cached_video_header",
    "inspect_video_deep_fast",
    "inspect_video_header_fast",
})


def __getattr__(name: str) -> Any:
    if name in _VIDEO_PROBE_EXPORTS:
        from . import video_probe

        return getattr(video_probe, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, Path):
        return value.name
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)

__all__ = [
    "REQUIRED_TABLE_COLUMNS",
    "STUDIO_RULE_LABELS",
    "_cached_packet_pts",
    "_cached_video_header",
    "_detect_action_jerk",
    "_detect_gripper_chatter",
    "_detect_head_tail_idle",
    "_detect_signal_spikes",
    "_to_2d_float_matrix",
    "analyze_episode_table",
    "apply_spike_repairs_to_matrices",
    "are_episode_spikes_resolved",
    "compute_quality_score",
    "detect_all_spike_targets",
    "detect_repairable_spikes",
    "effective_episode_score_and_grade",
    "episode_min_stream_frames",
    "inspect_video_deep_fast",
    "inspect_video_header_fast",
    "is_episode_tail_mismatch_resolved",
]

STUDIO_RULE_LABELS: dict[str, str] = {
    "required_fields": "必需字段",
    "row_count": "任务长度",
    "episode_identity": "任务编号",
    "vector_shape": "状态与动作维度",
    "numeric_finite": "数值有效性",
    "frame_index": "帧索引连续性",
    "timestamp_monotonic": "时间单调性",
    "timestamp_interval": "采样时间间隔",
    "signal_non_static": "状态与动作非死锁",
    "signal_step_spike": "单帧信号毛刺与突变",
    "video_decode": "视频完整解码",
    "video_frame_count": "视频帧数",
    "video_timestamp_mapping": "视频与样本时间对应",
    "head_tail_idle": "首尾静止死区",
    "high_action_jerk": "动作高频抖动 (Jerk)",
    "gripper_chatter": "夹爪反复犹豫抽搐",
    "camera_blackout_or_freeze": "相机黑屏或画面冻结",
    "state_action_lag": "状态-动作控制滞后",
    "action_tracking_stall": "指令发出但机械臂卡停",
    "joint_limit_saturation": "关节限位饱和或超速",
    "visual_blur": "画面运动模糊或失焦",
    "visual_exposure": "画面严重过曝或欠曝",
    "visual_occlusion_or_flash": "镜头遮挡或光照骤变",
    "custom_team_rule": "不符合自定义厂规",
}

REQUIRED_TABLE_COLUMNS = ("episode_index", "frame_index", "timestamp", "observation.state", "action")


def _empty_metrics() -> dict[str, Any]:
    """Always return complete zero-initialized metric keys even for 0-row episodes."""
    return {
        "idle_head_frames": 0,
        "idle_tail_frames": 0,
        "idle_ratio": 0.0,
        "suggested_trim_in": None,
        "suggested_trim_out": None,
        "head_tail_idle_flagged": False,
        "jerk_index": 0.0,
        "jerk_reversal_rate": 0.0,
        "jerk_peak_frames": [],
        "high_action_jerk_flagged": False,
        "recommended_smooth_config": None,
        "gripper_reversals": 0,
        "gripper_window_reversals": 0,
        "gripper_chatter_flagged": False,
        "spike_frames": [],
        "camera_blackout_frames": [],
        "camera_freeze_runs": [],
        "action_space": "unknown",
        "lag_frames": 0,
        "raw_best_lag": 0,
        "lag_ms": 0.0,
        "lag_flagged": False,
        "suggested_lag_shift": 0,
        "tracking_nrmse": 0.0,
        "stall_runs": [],
        "stall_flagged": False,
        "joint_limit_flagged": False,
        "saturation_hits": [],
        "velocity_hits": [],
        "sparc_score": None,
        "ldj_score": None,
        "visual_blur_frames": [],
        "visual_exposure_frames": [],
        "visual_occlusion_frames": [],
        "visual_sharpness_median": None,
        "lag_is_hardware_characteristic": False,
        "custom_rule_violations": 0,
    }


def compute_quality_score(
    issues: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> tuple[int, str]:
    """Compute a deterministic 0-100 quality score and grade ('error' | 'warn' | 'good')."""
    score = 100.0
    hard_rules = sorted({item["rule"] for item in issues if item.get("severity") == "error"})
    if hard_rules:
        score -= 35.0 + max(0, len(hard_rules) - 1) * 15.0

    if metrics.get("head_tail_idle_flagged"):
        score -= min(22.0, max(6.0, float(metrics.get("idle_ratio", 0.0)) * 45.0))
    if metrics.get("high_action_jerk_flagged"):
        jerk_idx = float(metrics.get("jerk_index", 0.0))
        score -= min(25.0, max(10.0, jerk_idx * 6.0))
    if metrics.get("gripper_chatter_flagged"):
        revs = int(metrics.get("gripper_reversals", 0))
        score -= min(18.0, 8.0 + revs * 1.5)
    if metrics.get("camera_blackout_frames"):
        score -= 28.0
    elif metrics.get("camera_freeze_runs"):
        score -= 22.0
    if metrics.get("lag_flagged"):
        score -= min(16.0, 8.0 + abs(int(metrics.get("lag_frames") or 0)) * 2.0)
    if metrics.get("stall_flagged"):
        score -= 15.0
    if metrics.get("joint_limit_flagged"):
        score -= 12.0
    if metrics.get("visual_blur_frames"):
        score -= 14.0
    if metrics.get("visual_exposure_frames"):
        score -= 10.0
    if metrics.get("visual_occlusion_frames"):
        score -= 12.0
    custom_v = int(metrics.get("custom_rule_violations") or 0)
    if custom_v > 0 or any(item.get("rule") == "custom_team_rule" for item in issues):
        score -= min(30.0, 15.0 * max(1, custom_v))

    final_score = max(0, min(100, int(round(score))))
    if hard_rules:
        grade = "error"
    elif any(item.get("severity") == "warning" for item in issues) or final_score < 80:
        grade = "warn"
    else:
        grade = "good"
    return final_score, grade


def _parse_numeric_column(columns: dict[str, Any], key: str, rule: str, msg: str, add_issue: Any) -> np.ndarray | None:
    if key not in columns:
        return None
    try:
        return np.asarray(columns[key], dtype=np.float64)
    except (TypeError, ValueError):
        add_issue(rule, msg)
        return None


def _resolve_inspect_profiles(
    inspect_profile: str | None,
    idle_trim_sensitivity: str | None,
    robot_profile: str | None = None,
) -> tuple[str, str, str]:
    if idle_trim_sensitivity is None or inspect_profile is None or robot_profile is None:
        from .settings import load_settings
        cfg = load_settings(sync_env=False)
        return (
            str(inspect_profile or cfg.get("inspect_profile") or "balanced"),
            str(idle_trim_sensitivity or cfg.get("idle_trim_sensitivity") or "normal"),
            str(robot_profile or cfg.get("robot_profile") or "auto"),
        )
    return str(inspect_profile), str(idle_trim_sensitivity), str(robot_profile)


def _first_column_row_count(columns: dict[str, Any]) -> int:
    for val in columns.values():
        try:
            return len(val)
        except TypeError:
            continue
    return 0


def analyze_episode_table(
    episode_index: int,
    columns: dict[str, Any],
    *,
    fps: float = 30.0,
    feature_names: list[str] | None = None,
    max_step_delta: float = 0.0,
    expected_length: int | None = None,
    inspect_profile: str | None = None,
    idle_trim_sensitivity: str | None = None,
    robot_profile: str | None = None,
) -> dict[str, Any]:
    """Run all 10 table integrity rules + 3 teleoperation soft metrics in milliseconds."""
    issues: list[dict[str, Any]] = []

    def add_issue(
        rule: str,
        message: str,
        *,
        severity: str = "error",
        frame_index: int | None = None,
        timestamp: float | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        issues.append({
            "rule": rule,
            "label": STUDIO_RULE_LABELS.get(rule, rule),
            "severity": severity,
            "message": message,
            "frame_index": frame_index,
            "timestamp": round(float(timestamp), 4) if timestamp is not None and math.isfinite(timestamp) else None,
            "evidence": _json_safe(evidence or {}),
        })

    missing = [col for col in REQUIRED_TABLE_COLUMNS if col not in columns]
    if missing:
        add_issue("required_fields", f"缺少必需字段：{', '.join(missing)}", evidence={"missing": missing})

    row_count = _first_column_row_count(columns)
    if row_count <= 0:
        add_issue("row_count", "轨迹不包含任何采样帧")
        empty_m = _empty_metrics()
        score, grade = compute_quality_score(issues, empty_m)
        return {
            "episode_index": episode_index,
            "row_count": 0,
            "duration_s": 0.0,
            "score": score,
            "grade": grade,
            "issues": issues,
            "metrics": empty_m,
            "has_motion": False,
        }
    if expected_length is not None and row_count != int(expected_length):
        add_issue(
            "row_count",
            f"实际表格行数 ({row_count}) 与元数据声明长度 ({int(expected_length)}) 不一致",
            frame_index=max(0, row_count - 1),
            evidence={"actual_rows": row_count, "expected_length": int(expected_length)},
        )

    ts_arr = _parse_numeric_column(columns, "timestamp", "numeric_finite", "timestamp 列包含非数值项", add_issue)
    fi_arr = _parse_numeric_column(columns, "frame_index", "frame_index", "frame_index 列包含非数值项", add_issue)

    def ts_at(row: int | None) -> float | None:
        if row is None or ts_arr is None or row < 0 or row >= len(ts_arr):
            return None
        v = float(ts_arr[row])
        return v if math.isfinite(v) else None

    ep_arr = _parse_numeric_column(columns, "episode_index", "episode_identity", "episode_index 列格式无效", add_issue)
    if ep_arr is not None:
        bad_ep = np.flatnonzero(~np.isfinite(ep_arr) | (ep_arr != episode_index))
        if bad_ep.size > 0:
            r = int(bad_ep[0])
            add_issue(
                "episode_identity",
                f"第 {r} 帧的 episode_index 与当前轨迹编号 {episode_index} 不一致",
                frame_index=r, timestamp=ts_at(r), evidence={"count": int(bad_ep.size)},
            )

    if fi_arr is not None:
        bad_fi = np.flatnonzero(~np.isfinite(fi_arr) | (fi_arr != np.arange(row_count, dtype=np.float64)))
        if bad_fi.size > 0:
            r = int(bad_fi[0])
            add_issue(
                "frame_index",
                f"帧索引在第 {r} 帧处不连续（发现 {int(bad_fi.size)} 处异常）",
                frame_index=r, timestamp=ts_at(r), evidence={"bad_count": int(bad_fi.size)},
            )

    duration_s = _validate_timestamps(ts_arr, row_count, fps, add_issue, ts_at)
    state_mat, action_mat = _validate_vector_columns(columns, add_issue, ts_at)
    has_motion, spike_frames = _validate_motion_and_spikes(
        state_mat, action_mat, max_step_delta, add_issue, ts_at, feature_names=feature_names
    )
    if spike_frames:
        spike_targets = detect_all_spike_targets(
            state_mat, action_mat, max_step_delta=max_step_delta, feature_names=feature_names
        )
        repairable_spikes = detect_repairable_spikes(
            state_mat, action_mat, max_step_delta=max_step_delta, feature_names=feature_names
        )
    else:
        spike_targets = []
        repairable_spikes = []

    inspect_prof, idle_sens, rob_prof = _resolve_inspect_profiles(
        inspect_profile, idle_trim_sensitivity, robot_profile
    )
    idle = _detect_head_tail_idle(state_mat, action_mat, fps, sensitivity=idle_sens)
    if idle["flagged"]:
        add_issue(
            "head_tail_idle",
            f"首尾静止死区占比 {idle['idle_ratio'] * 100:.1f}%（头 {idle['idle_head_frames']} 帧 / 尾 {idle['idle_tail_frames']} 帧），"
            f"建议裁剪至 [{idle['suggested_trim_in']}, {idle['suggested_trim_out']}]",
            severity="warning", frame_index=idle["suggested_trim_in"] or 0,
            timestamp=ts_at(idle["suggested_trim_in"] or 0), evidence=idle,
        )

    jerk = _detect_action_jerk(action_mat, state_mat, profile=inspect_prof)
    recommended_smooth_config: dict[str, Any] | None = None
    if jerk["flagged"]:
        recommended_smooth_config = select_adaptive_smooth_config(
            action_mat, state_mat, feature_names=feature_names, profile=inspect_prof
        )
        first_peak = jerk["peak_frames"][0] if jerk["peak_frames"] else 0
        add_issue(
            "high_action_jerk",
            f"动作存在持续高频抖动/手抖（Jerk 指数 {jerk['jerk_index']}，反转率 {jerk['reversal_rate'] * 100:.0f}%）",
            severity="warning", frame_index=first_peak, timestamp=ts_at(first_peak), evidence=jerk,
        )

    chatter = _detect_gripper_chatter(action_mat, state_mat, feature_names, fps, profile=inspect_prof)
    if chatter["flagged"]:
        first_chatter = chatter["chatter_frames"][0] if chatter["chatter_frames"] else 0
        add_issue(
            "gripper_chatter",
            f"夹爪短时间内反复开合犹豫（2秒窗内 {chatter['window_max_reversals']} 次，全段 {chatter['reversals']} 次）",
            severity="warning", frame_index=first_chatter, timestamp=ts_at(first_chatter), evidence=chatter,
        )

    phys = analyze_episode_physics_qc(
        state_mat, action_mat, fps,
        feature_names=feature_names, inspect_profile=inspect_prof, robot_profile=rob_prof,
    )
    lag_res, sat_res, sparc_res = phys["lag"], phys["saturation"], phys["smoothness"]
    if lag_res["lag_flagged"]:
        add_issue(
            "state_action_lag",
            f"状态相对动作存在 {lag_res['lag_frames']} 帧控制滞后（约 {lag_res['lag_ms']} ms，相关性 {lag_res['lag_corr_zero']} → {lag_res['lag_corr_best']}）",
            severity="warning", frame_index=0, timestamp=ts_at(0), evidence=lag_res,
        )
    if sat_res["flagged"]:
        first_hit = (sat_res["saturation_hits"] or sat_res["velocity_hits"])[0]
        hit_f = int(first_hit.get("frame", 0))
        add_issue(
            "joint_limit_saturation",
            f"关节触及限位饱和或速度包络异常（饱和 {len(sat_res['saturation_hits'])} 处，超速 {len(sat_res['velocity_hits'])} 处）",
            severity="warning", frame_index=hit_f, timestamp=ts_at(hit_f), evidence=sat_res,
        )
    if lag_res["stall_flagged"]:
        first_stall = lag_res["stall_runs"][0]
        sf = int(first_stall["start_frame"])
        add_issue(
            "action_tracking_stall",
            f"动作指令显著偏离但机械臂持续静止（第 {sf} 帧起连续 {first_stall['length']} 帧疑似卡停/顶死）",
            severity="warning", frame_index=sf, timestamp=ts_at(sf),
            evidence={"tracking_nrmse": lag_res["tracking_nrmse"], "stall_runs": lag_res["stall_runs"]},
        )

    metrics = {
        "idle_head_frames": idle["idle_head_frames"],
        "idle_tail_frames": idle["idle_tail_frames"],
        "idle_ratio": idle["idle_ratio"],
        "suggested_trim_in": idle["suggested_trim_in"],
        "suggested_trim_out": idle["suggested_trim_out"],
        "head_tail_idle_flagged": idle["flagged"],
        "jerk_index": jerk["jerk_index"],
        "jerk_reversal_rate": jerk["reversal_rate"],
        "jerk_peak_frames": jerk["peak_frames"],
        "high_action_jerk_flagged": jerk["flagged"],
        "recommended_smooth_config": recommended_smooth_config,
        "gripper_reversals": chatter["reversals"],
        "gripper_window_reversals": chatter["window_max_reversals"],
        "gripper_chatter_flagged": chatter["flagged"],
        "spike_frames": sorted(set(spike_frames)),
        "spike_targets": spike_targets,
        "repairable_spikes": repairable_spikes,
        "repairable_spike_count": len(repairable_spikes),
        "camera_blackout_frames": [],
        "camera_freeze_runs": [],
        "action_space": lag_res["action_space"],
        "lag_frames": lag_res["lag_frames"],
        "raw_best_lag": (
            int(lag_res["raw_best_lag"])
            if (
                lag_res["action_space"] == "position"
                and float(lag_res.get("lag_corr_best") or 0.0) >= 0.78
                and (float(lag_res.get("lag_corr_best") or 0.0) - float(lag_res.get("lag_corr_zero") or 0.0)) >= 0.015
            )
            else 0
        ),
        "lag_ms": lag_res["lag_ms"],
        "lag_flagged": lag_res["lag_flagged"],
        "suggested_lag_shift": lag_res["suggested_lag_shift"],
        "tracking_nrmse": lag_res["tracking_nrmse"],
        "stall_runs": lag_res["stall_runs"],
        "stall_flagged": lag_res["stall_flagged"],
        "joint_limit_flagged": sat_res["flagged"],
        "saturation_hits": sat_res["saturation_hits"],
        "velocity_hits": sat_res["velocity_hits"],
        "robot_profile_used": sat_res["profile_id"],
        "sparc_score": sparc_res["sparc_score"],
        "ldj_score": sparc_res["ldj_score"],
        "visual_blur_frames": [],
        "visual_exposure_frames": [],
        "visual_occlusion_frames": [],
        "visual_sharpness_median": None,
        "lag_is_hardware_characteristic": False,
        "custom_rule_violations": 0,
    }
    score, grade = compute_quality_score(issues, metrics)
    return {
        "episode_index": episode_index,
        "row_count": int(row_count),
        "duration_s": round(duration_s, 3) if math.isfinite(duration_s) else 0.0,
        "score": score,
        "grade": grade,
        "issues": issues,
        "metrics": metrics,
        "has_motion": has_motion,
    }
