"""Per-episode deterministic table & signal rule evaluators for robodata.quality."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Callable

import numpy as np

from .models import Episode


@dataclass
class CheckContext:
    episode: Episode
    options: dict[str, float]
    required_fields: tuple[str, ...]
    rules: tuple[str, ...]
    rule_labels: dict[str, str]
    json_safe: Callable[[Any], Any]
    frame_at: Callable[[Episode, int | None], int | None]
    as_array: Callable[[Any], np.ndarray | None]
    finite_vector: Callable[[Any], np.ndarray | None]
    stage_callback: Callable[..., Any] | None = None
    issues: list[dict[str, Any]] = field(default_factory=list)
    coverage: list[dict[str, Any]] = field(default_factory=list)
    video: dict[str, Any] = field(default_factory=lambda: {"status": "not_checked"})

    def issue(
        self,
        rule: str,
        message: str,
        evidence: Any = None,
        row: int | None = None,
        category: str = "data_issue",
        severity: str = "error",
    ) -> None:
        node_id = (
            "video_decode"
            if rule == "video_decode"
            else "video_checks"
            if rule.startswith("video_")
            else "table_checks"
        )
        self.issues.append(
            {
                "episode_index": self.episode.episode_index,
                "row_index": row,
                "frame_index": self.frame_at(self.episode, row),
                "rule": rule,
                "severity": severity,
                "category": category,
                "message": message,
                "evidence": self.json_safe(evidence or {}),
                "node_id": node_id,
            }
        )

    def covered(self, rule: str, detail: str = "") -> None:
        self.coverage.append({"rule": rule, "status": "performed", "detail": detail})

    def skipped(self, rule: str, reason: str, report_issue: bool = True) -> None:
        self.coverage.append({"rule": rule, "status": "unavailable", "detail": reason})
        if report_issue:
            self.issue(rule, reason, category="not_checked", severity="info")

    def snapshot(self) -> dict[str, Any]:
        performed = {item["rule"] for item in self.coverage if item["status"] == "performed"}
        status = (
            "incomplete"
            if len(performed) != len(self.rules)
            else "issues"
            if self.issues
            else "passed"
        )
        return self.json_safe(
            {
                "episode_index": self.episode.episode_index,
                "row_count": len(self.episode.table),
                "expected_length": self.episode.expected_length,
                "status": status,
                "issues": self.issues,
                "coverage": self.coverage,
                "video": self.video,
            }
        )

    def stage(self, name: str, event: str, **details: Any) -> None:
        if self.stage_callback:
            self.stage_callback(name, event, {"result": self.snapshot(), **details})


def check_structure_and_scalars(ctx: CheckContext) -> None:
    table = ctx.episode.table
    missing = [f for f in ctx.required_fields if f not in table]
    ctx.covered("required_fields")
    if missing:
        ctx.issue("required_fields", "缺少必需字段", {"missing_fields": missing})
    ctx.covered("row_count")
    if len(table) != ctx.episode.expected_length:
        ctx.issue(
            "row_count",
            "任务实际长度与源元数据不一致",
            {"expected": ctx.episode.expected_length, "actual": len(table)},
        )
    if len(table) == 0:
        ctx.issue("row_count", "任务没有可检查的样本", {"actual": 0})

    numeric_columns = [f for f in ctx.required_fields if f in table]
    if numeric_columns and len(table):
        ctx.covered("numeric_finite")
        for col in numeric_columns:
            scalar = col in ("episode_index", "frame_index", "timestamp")
            for row, value in enumerate(table[col]):
                array = ctx.finite_vector(value)
                if array is None or (scalar and array.ndim != 0):
                    ctx.issue(
                        "numeric_finite",
                        "字段含非数值、非有限值或无效标量",
                        {"field": col, "value": value},
                        row,
                    )
    else:
        ctx.skipped("numeric_finite", "没有可读取的数值字段或样本")

    if "episode_index" in table and len(table):
        ctx.covered("episode_identity")
        for row, value in enumerate(table["episode_index"]):
            array = ctx.finite_vector(value)
            if array is not None and array.ndim == 0 and float(array) != ctx.episode.episode_index:
                ctx.issue(
                    "episode_identity",
                    "样本任务编号与当前任务不一致",
                    {"expected": ctx.episode.episode_index, "actual": value},
                    row,
                )
    else:
        ctx.skipped("episode_identity", "缺少任务编号字段或样本")

    check_vector_shapes(ctx)


def check_vector_shapes(ctx: CheckContext) -> None:
    table = ctx.episode.table
    vector_fields = [f for f in ("observation.state", "action") if f in table]
    if not (vector_fields and len(table)):
        ctx.skipped("vector_shape", "缺少状态和动作字段或样本")
        return
    ctx.covered("vector_shape", "按来源 features.shape 检查；缺失时使用约定的 6 维")
    features = ctx.episode.metadata.get("info", {}).get("features", {})
    for col in vector_fields:
        expected_shape = tuple(features.get(col, {}).get("shape", [6]))
        for row, value in enumerate(table[col]):
            arr = ctx.as_array(value)
            shape = arr.shape if arr is not None else None
            if shape != expected_shape:
                ctx.issue(
                    "vector_shape",
                    "字段维度与声明不一致",
                    {"field": col, "expected_shape": expected_shape, "actual_shape": shape},
                    row,
                )


def _scalar_column(ctx: CheckContext, name: str) -> np.ndarray | None:
    table = ctx.episode.table
    if name not in table or not len(table):
        return None
    values = [ctx.finite_vector(value) for value in table[name]]
    if any(value is None or value.ndim != 0 for value in values):
        return None
    return np.array([float(value) for value in values], dtype=float)


def check_frame_and_timestamps(ctx: CheckContext) -> np.ndarray | None:
    frames = _scalar_column(ctx, "frame_index")
    if frames is None:
        ctx.skipped("frame_index", "缺少有限的标量帧索引；参见字段和数值检查")
    else:
        ctx.covered("frame_index", "每条任务从 0 开始、以 1 连续递增")
        for row, value in enumerate(frames):
            if value != row:
                ctx.issue("frame_index", "帧索引不符合任务内连续序列", {"expected": row, "actual": value}, row)

    timestamps = _scalar_column(ctx, "timestamp")
    if timestamps is None:
        ctx.skipped("timestamp_monotonic", "缺少有限的标量时间值；参见字段和数值检查")
        ctx.skipped("timestamp_interval", "缺少有限的标量时间值；参见字段和数值检查")
        return None

    ctx.covered("timestamp_monotonic", "时间必须非负，仅比较同一任务内相邻样本")
    for row in np.flatnonzero(timestamps < 0):
        ctx.issue(
            "timestamp_monotonic",
            "任务时间值为负，无法作为浏览时间",
            {"current": timestamps[row], "minimum_seconds": 0},
            int(row),
        )
    deltas = np.diff(timestamps)
    for row in np.flatnonzero(deltas <= 0) + 1:
        ctx.issue(
            "timestamp_monotonic",
            "时间值重复或倒退",
            {"previous": timestamps[row - 1], "current": timestamps[row]},
            int(row),
        )
    fps = ctx.episode.fps
    if not math.isfinite(fps) or fps <= 0:
        ctx.skipped("timestamp_interval", "来源未提供有效采样频率")
    else:
        expected = 1.0 / fps
        tol = expected * ctx.options["interval_relative_tolerance"] + ctx.options["timestamp_absolute_tolerance"]
        ctx.covered("timestamp_interval", f"期望间隔 {expected:.8g} 秒，容差 {tol:.8g} 秒")
        for row in np.flatnonzero((deltas > 0) & (np.abs(deltas - expected) > tol)) + 1:
            ctx.issue(
                "timestamp_interval",
                "相邻样本时间间隔超出容差",
                {"expected_seconds": expected, "actual_seconds": deltas[row - 1], "tolerance_seconds": tol},
                int(row),
            )
    return timestamps


def _declared_shape_and_dim(feat_spec: dict[str, Any]) -> tuple[tuple[int, ...] | None, int | None, bool]:
    if "shape" not in feat_spec or feat_spec["shape"] is None:
        return None, None, True
    try:
        declared_shape = tuple(int(dim) for dim in feat_spec["shape"])
    except (TypeError, ValueError):
        return None, None, False
    if any(dim <= 0 for dim in declared_shape):
        return None, None, False
    expected_dim = int(np.prod(declared_shape, dtype=int))
    return (declared_shape, expected_dim, expected_dim > 0)


def valid_vector_segments(
    ctx: CheckContext, name: str
) -> tuple[np.ndarray, list[tuple[list[int], np.ndarray]]] | None:
    table = ctx.episode.table
    if name not in table or not len(table):
        return None
    features_meta = ctx.episode.metadata.get("info", {}).get("features", {})
    raw_spec = features_meta.get(name)
    feat_spec = raw_spec if isinstance(raw_spec, dict) else {}
    declared_shape, expected_dim, ok = _declared_shape_and_dim(feat_spec)
    if not ok:
        return None
    raw_vecs = [ctx.finite_vector(value) for value in table[name]]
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


def check_signal_non_static(
    ctx: CheckContext,
    state_info: tuple[np.ndarray, list[tuple[list[int], np.ndarray]]] | None,
    action_info: tuple[np.ndarray, list[tuple[list[int], np.ndarray]]] | None,
) -> None:
    min_static_rows = max(2, int(round(ctx.options["static_min_frames"])))
    if state_info is None and action_info is None:
        ctx.skipped("signal_non_static", "缺少有限状态与动作向量序列；参见字段、维度与数值检查")
        return
    checkable = [
        (field_name, info[0])
        for field_name, info in (("observation.state", state_info), ("action", action_info))
        if info is not None and len(info[0]) >= min_static_rows
    ]
    if not checkable:
        ctx.covered("signal_non_static", f"有效样本数少于最小死锁判定窗口 {min_static_rows} 帧")
        return
    checked_names = "、".join(field_name for field_name, _ in checkable)
    ctx.covered(
        "signal_non_static",
        f"窗口 >= {min_static_rows} 帧，极差上限阈值 {ctx.options['static_epsilon']:.2g}（检查字段：{checked_names}）",
    )
    for field_name, mat in checkable:
        max_ptp = float(np.ptp(mat, axis=0).max())
        if max_ptp <= ctx.options["static_epsilon"]:
            ctx.issue(
                "signal_non_static",
                "整条任务状态或动作信号完全静止（疑似编码器卡死或空录）",
                {
                    "field": field_name,
                    "row_count": len(mat),
                    "max_peak_to_peak": max_ptp,
                    "static_epsilon": ctx.options["static_epsilon"],
                },
                0,
            )


def _reference_step_per_column(abs_diffs: np.ndarray, impulse_edge: np.ndarray) -> np.ndarray:
    ref_cols = np.empty(abs_diffs.shape[1], dtype=float)
    for col_i in range(abs_diffs.shape[1]):
        clean_diffs = abs_diffs[~impulse_edge[:, col_i], col_i]
        if len(clean_diffs) >= 3:
            ref_cols[col_i] = min(float(np.percentile(clean_diffs, 95)), float(np.sort(clean_diffs)[-3]))
        elif len(clean_diffs) >= 1:
            ref_cols[col_i] = float(np.median(clean_diffs))
        else:
            ref_cols[col_i] = float(np.percentile(abs_diffs[:, col_i], 50))
    return ref_cols[None, :]


def _check_segment_impulses(
    ctx: CheckContext,
    seg_rows: list[int],
    seg_mat: np.ndarray,
    state_names: list[str],
    reported_pairs: set[tuple[int, int]],
) -> None:
    use_names = len(state_names) == seg_mat.shape[1]
    prev_d = seg_mat[1:-1] - seg_mat[:-2]
    next_d = seg_mat[1:-1] - seg_mat[2:]
    same_sign = (prev_d * next_d) > 0
    excursion = np.where(same_sign, np.minimum(np.abs(prev_d), np.abs(next_d)), 0.0)
    bridge = np.abs(seg_mat[2:] - seg_mat[:-2])
    candidate_impulse = same_sign & (excursion >= ctx.options["spike_min_abs"]) & (excursion > 2.0 * bridge)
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
    ref_step = _reference_step_per_column(abs_diffs, impulse_edge)
    scale = np.maximum(np.maximum(bridge, flank), np.maximum(ref_step, 1e-3))
    ratio = excursion / scale
    spike_rows, spike_dims = np.nonzero(
        (excursion >= ctx.options["spike_min_abs"]) & (ratio >= ctx.options["spike_ratio"])
    )
    for r_idx, d_idx in zip(spike_rows, spike_dims):
        local_i = int(r_idx) + 1
        row_i = int(seg_rows[local_i])
        dim_i = int(d_idx)
        if (row_i, dim_i) in reported_pairs:
            continue
        dim_label = state_names[dim_i] if use_names else f"dim_{dim_i}"
        win_lo = max(0, local_i - 2)
        win_hi = min(len(seg_mat), local_i + 3)
        ctx.issue(
            "signal_step_spike",
            "状态通道出现单帧孤立毛刺回跳（疑似总线错包或传感器瞬态跳变）",
            {
                "field": "observation.state",
                "dim": dim_i,
                "field_name": dim_label,
                "window": [float(v) for v in seg_mat[win_lo:win_hi, dim_i]],
                "excursion": float(excursion[r_idx, dim_i]),
                "spike_ratio": round(float(ratio[r_idx, dim_i]), 3),
                "threshold_abs": ctx.options["spike_min_abs"],
                "threshold_ratio": ctx.options["spike_ratio"],
            },
            row_i,
        )


def check_signal_step_spike(
    ctx: CheckContext,
    state_info: tuple[np.ndarray, list[tuple[list[int], np.ndarray]]] | None,
) -> None:
    if state_info is None:
        ctx.skipped("signal_step_spike", "缺少有限状态向量序列；参见字段、维度与数值检查")
        return
    state_names = list(ctx.episode.state_names or ctx.episode.field_names or [])
    extra_cap = f"，绝对步长上限 {ctx.options['max_step_delta']:.4g}" if ctx.options["max_step_delta"] > 0 else ""
    ctx.covered(
        "signal_step_spike",
        f"单帧毛刺幅度 >= {ctx.options['spike_min_abs']:.4g} 且突跳比 >= {ctx.options['spike_ratio']:.4g}" + extra_cap,
    )
    for seg_rows, seg_mat in state_info[1]:
        reported_pairs: set[tuple[int, int]] = set()
        use_names = len(state_names) == seg_mat.shape[1]
        if ctx.options["max_step_delta"] > 0 and len(seg_mat) >= 2:
            step_diffs = np.abs(np.diff(seg_mat, axis=0))
            step_rows, step_dims = np.nonzero(step_diffs > ctx.options["max_step_delta"])
            for r_idx, d_idx in zip(step_rows, step_dims):
                row_i = int(seg_rows[int(r_idx) + 1])
                dim_i = int(d_idx)
                reported_pairs.add((row_i, dim_i))
                dim_label = state_names[dim_i] if use_names else f"dim_{dim_i}"
                ctx.issue(
                    "signal_step_spike",
                    "相邻帧状态跳变超出物理上限",
                    {
                        "field": "observation.state",
                        "dim": dim_i,
                        "field_name": dim_label,
                        "previous_value": float(seg_mat[r_idx, dim_i]),
                        "current_value": float(seg_mat[r_idx + 1, dim_i]),
                        "step_delta": float(step_diffs[r_idx, dim_i]),
                        "max_step_delta": ctx.options["max_step_delta"],
                    },
                    row_i,
                )
        if len(seg_mat) >= 5 and ctx.options["spike_min_abs"] > 0 and ctx.options["spike_ratio"] > 0:
            _check_segment_impulses(ctx, seg_rows, seg_mat, state_names, reported_pairs)
