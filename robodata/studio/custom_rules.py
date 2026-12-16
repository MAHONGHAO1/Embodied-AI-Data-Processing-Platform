"""Cohort-level servo lag calibration and declarative zero-code custom team QC rules.

1. `calibrate_cohort_servo_lag`:
   Distinguishes uniform hardware follower servo lag (e.g. consistent 2-4 frame / ~100 ms
   mechanical delay across >=60% of a batch) from genuine lag anomalies (>=6 frames or
   isolated single-episode lag drops). Hardware characteristics emit `severity="info"`
   without penalizing the 0-100 health score while keeping 1-click lag alignment available.

2. Declarative Custom Team Rules (`custom_rules` in StudioSettings):
   100% pure-data JSON configuration (never executes untrusted Python code):
     - `enabled`: master switch
     - `min_duration_s` / `max_duration_s`: episode duration bounds in seconds
     - `min_frames` / `max_frames`: episode frame-count bounds
     - `required_cameras`: camera names or short suffixes required on every episode
     - `channel_bounds`: per-joint/channel numeric `[min, max]` limits on state/action
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

DEFAULT_CUSTOM_RULES: dict[str, Any] = {
    "enabled": False,
    "min_duration_s": None,
    "max_duration_s": None,
    "min_frames": None,
    "max_frames": None,
    "required_cameras": [],
    "channel_bounds": [],
}

_MAX_CHANNEL_BOUNDS = 32
_MAX_REQUIRED_CAMERAS = 16


def _opt_finite_float(val: Any, *, lo: float, hi: float) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError("自定义规则数值必须是有效数字") from exc
    if not math.isfinite(f) or f < lo or f > hi:
        raise ValueError(f"自定义规则数值超出允许范围 [{lo}, {hi}]")
    return round(f, 4)


def _opt_bounded_int(val: Any, *, lo: int, hi: int) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError("自定义帧数规则必须是整数") from exc
    if iv < lo or iv > hi:
        raise ValueError(f"自定义帧数规则必须在 {lo} 到 {hi} 之间")
    return iv


def _sanitize_channel_bound(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    chan = str(item.get("channel") if item.get("channel") is not None else "").strip()[:80]
    if not chan:
        return None
    lo = _opt_finite_float(item.get("min"), lo=-1e6, hi=1e6)
    hi = _opt_finite_float(item.get("max"), lo=-1e6, hi=1e6)
    if lo is None and hi is None:
        return None
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"通道 {chan} 的最小值 ({lo}) 不能大于最大值 ({hi})")
    target = str(item.get("target") or "both").strip().lower()
    if target not in {"both", "state", "action"}:
        target = "both"
    return {"channel": chan, "min": lo, "max": hi, "target": target}


def validate_custom_rules(raw: Any, *, strict: bool = False) -> dict[str, Any]:
    """Validate and normalize declarative custom team QC rules."""
    if not isinstance(raw, dict):
        if strict and raw is not None:
            raise ValueError("custom_rules 必须是 JSON 对象")
        return dict(DEFAULT_CUSTOM_RULES)

    try:
        enabled = bool(raw.get("enabled", False))
        min_dur = _opt_finite_float(raw.get("min_duration_s"), lo=0.0, hi=86400.0)
        max_dur = _opt_finite_float(raw.get("max_duration_s"), lo=0.05, hi=86400.0)
        if min_dur is not None and max_dur is not None and min_dur > max_dur:
            raise ValueError("最短时长不能大于最长时长")

        min_f = _opt_bounded_int(raw.get("min_frames"), lo=1, hi=1_000_000)
        max_f = _opt_bounded_int(raw.get("max_frames"), lo=1, hi=1_000_000)
        if min_f is not None and max_f is not None and min_f > max_f:
            raise ValueError("最少帧数不能大于最多帧数")

        raw_cams = raw.get("required_cameras")
        if isinstance(raw_cams, str):
            cam_tokens = [c.strip() for c in raw_cams.split(",")]
        elif isinstance(raw_cams, list):
            cam_tokens = [str(c).strip() for c in raw_cams]
        else:
            cam_tokens = []
        req_cams: list[str] = []
        for tok in cam_tokens:
            clean = tok[:80]
            if clean and clean not in req_cams:
                req_cams.append(clean)
            if len(req_cams) >= _MAX_REQUIRED_CAMERAS:
                break

        bounds: list[dict[str, Any]] = []
        raw_bounds = raw.get("channel_bounds")
        if isinstance(raw_bounds, list):
            for entry in raw_bounds[:_MAX_CHANNEL_BOUNDS]:
                parsed = _sanitize_channel_bound(entry)
                if parsed is not None:
                    bounds.append(parsed)

        return {
            "enabled": enabled,
            "min_duration_s": min_dur,
            "max_duration_s": max_dur,
            "min_frames": min_f,
            "max_frames": max_f,
            "required_cameras": req_cams,
            "channel_bounds": bounds,
        }
    except ValueError:
        if strict:
            raise
        return dict(DEFAULT_CUSTOM_RULES)


def count_active_custom_rules(custom_rules: dict[str, Any] | None) -> int:
    """Count active custom rule constraints when `enabled` is True."""
    if not isinstance(custom_rules, dict) or not custom_rules.get("enabled"):
        return 0
    total = 0
    if custom_rules.get("min_duration_s") is not None or custom_rules.get("max_duration_s") is not None:
        total += 1
    if custom_rules.get("min_frames") is not None or custom_rules.get("max_frames") is not None:
        total += 1
    if custom_rules.get("required_cameras"):
        total += 1
    total += len(custom_rules.get("channel_bounds") or [])
    return total


def _resolve_channel_index(spec: str, n_dims: int, feature_names: list[str] | None) -> tuple[int | None, str]:
    clean = spec.strip()
    if clean.startswith("#"):
        clean = clean[1:].strip()
    names = [str(x) for x in (feature_names or [])]
    if clean.isdigit():
        idx = int(clean)
        if 0 <= idx < n_dims:
            lbl = names[idx] if idx < len(names) else f"#{idx}"
            return idx, lbl
        return None, spec
    low = clean.lower()
    # Pass 1: exact full name or exact leaf name match
    for i, nm in enumerate(names):
        if i < n_dims and (nm.lower() == low or nm.split(".")[-1].lower() == low):
            return i, nm
    # Pass 2: unambiguous substring fallback
    for i, nm in enumerate(names):
        if i < n_dims and low in nm.lower():
            return i, nm
    return None, spec


def _check_channel_bound_violations(
    bounds: list[dict[str, Any]],
    state_mat: np.ndarray | None,
    action_mat: np.ndarray | None,
    feature_names: list[str] | None,
) -> tuple[list[str], int | None]:
    reasons: list[str] = []
    first_frame: int | None = None
    for b in bounds:
        target = str(b.get("target") or "both")
        lo, hi = b.get("min"), b.get("max")
        mats: list[tuple[str, np.ndarray]] = []
        if target in {"both", "state"} and isinstance(state_mat, np.ndarray) and state_mat.ndim == 2 and state_mat.size > 0:
            mats.append(("状态", state_mat))
        if target in {"both", "action"} and isinstance(action_mat, np.ndarray) and action_mat.ndim == 2 and action_mat.size > 0:
            mats.append(("动作", action_mat))
        for kind_lbl, mat in mats:
            idx, chan_lbl = _resolve_channel_index(str(b["channel"]), mat.shape[1], feature_names)
            if idx is None:
                continue
            col = mat[:, idx]
            finite_mask = np.isfinite(col)
            if not finite_mask.any():
                continue
            finite = col[finite_mask]
            c_min, c_max = float(np.min(finite)), float(np.max(finite))
            if lo is not None and c_min < float(lo):
                hit_idx = int(np.flatnonzero(finite_mask & (col < float(lo)))[0])
                if first_frame is None:
                    first_frame = hit_idx
                reasons.append(f"{kind_lbl}通道 {chan_lbl} 最低值 {c_min:.2f} 低于下限 {lo}（第 {hit_idx} 帧）")
                break
            if hi is not None and c_max > float(hi):
                hit_idx = int(np.flatnonzero(finite_mask & (col > float(hi)))[0])
                if first_frame is None:
                    first_frame = hit_idx
                reasons.append(f"{kind_lbl}通道 {chan_lbl} 最高值 {c_max:.2f} 超过上限 {hi}（第 {hit_idx} 帧）")
                break
    return reasons, first_frame


def evaluate_episode_custom_rules(
    *,
    row_count: int,
    duration_s: float,
    present_cameras: list[str],
    state_mat: np.ndarray | None,
    action_mat: np.ndarray | None,
    timestamps: np.ndarray | None = None,
    feature_names: list[str] | None,
    custom_rules: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Evaluate zero-code custom team rules for one episode and return warning issues."""
    if count_active_custom_rules(custom_rules) == 0 or not isinstance(custom_rules, dict):
        return []

    reasons: list[str] = []
    min_dur = custom_rules.get("min_duration_s")
    max_dur = custom_rules.get("max_duration_s")
    if min_dur is not None and duration_s < float(min_dur):
        reasons.append(f"时长 {duration_s:.2f}s 短于厂规下限 {min_dur}s")
    if max_dur is not None and duration_s > float(max_dur):
        reasons.append(f"时长 {duration_s:.2f}s 超过厂规上限 {max_dur}s")

    min_f = custom_rules.get("min_frames")
    max_f = custom_rules.get("max_frames")
    if min_f is not None and row_count < int(min_f):
        reasons.append(f"总帧数 {row_count} 少于厂规下限 {min_f} 帧")
    if max_f is not None and row_count > int(max_f):
        reasons.append(f"总帧数 {row_count} 超过厂规上限 {max_f} 帧")

    req_cams = custom_rules.get("required_cameras") or []
    if req_cams:
        low_present = [c.lower() for c in present_cameras]
        short_present = [c.split(".")[-1].lower() for c in present_cameras]
        missing = [
            rc for rc in req_cams
            if rc.lower() not in low_present
            and rc.lower() not in short_present
            and not any(rc.lower() in lp for lp in low_present)
        ]
        if missing:
            reasons.append(f"缺少必含摄像头：{', '.join(missing)}")

    bound_reasons, first_frame = _check_channel_bound_violations(
        custom_rules.get("channel_bounds") or [], state_mat, action_mat, feature_names
    )
    reasons.extend(bound_reasons)
    if not reasons:
        return []

    ts_val: float | None = None
    if first_frame is not None and isinstance(timestamps, np.ndarray) and 0 <= first_frame < len(timestamps):
        raw_ts = float(timestamps[first_frame])
        ts_val = round(raw_ts, 4) if math.isfinite(raw_ts) else None

    tail_note = f"（共 {len(reasons)} 项违规）" if len(reasons) > 3 else ""
    return [{
        "rule": "custom_team_rule",
        "label": "不符合自定义厂规",
        "severity": "warning",
        "message": "自定义厂规未通过：" + "；".join(reasons[:3]) + tail_note,
        "frame_index": first_frame,
        "timestamp": ts_val,
        "evidence": {"reasons": reasons},
    }]


def calibrate_cohort_servo_lag(
    episodes_summary: dict[int, dict[str, Any]],
    *,
    fps: float,
    score_fn: Any,
) -> None:
    """Downgrade uniform 2-4f cohort servo lag to info and calibrate excess lag shift on anomalous outliers."""
    eps = list(episodes_summary.values())
    if len(eps) < 3:
        return
    # Exclude unrepaired spike-error episodes and any corrupted episode whose velocity cross-correlation collapsed to 0,
    # while keeping clean 0-lag episodes and intact-correlation episodes in the baseline servo-lag denominator.
    _corrupted_lag_rules = {
        "signal_non_static",
        "camera_blackout_or_freeze",
        "action_tracking_stall",
        "joint_limit_saturation",
        "high_action_jerk",
        "visual_occlusion_or_flash",
        "visual_blur",
        "gripper_chatter",
    }
    active_eps = []
    for ep in eps:
        ep_rules = {iss.get("rule") for iss in (ep.get("issues") or [])}
        if "signal_step_spike" in ep_rules:
            continue
        ep_lag_raw = int((ep.get("metrics") or {}).get("raw_best_lag") or (ep.get("metrics") or {}).get("lag_frames") or 0)
        if ep_lag_raw == 0 and (ep_rules & _corrupted_lag_rules):
            continue
        active_eps.append(ep)
    denom_eps = active_eps if len(active_eps) >= 3 else eps
    min_ratio = 1.0 if len(denom_eps) == 3 else (0.75 if len(denom_eps) == 4 else 0.60)
    lags = [
        int((ep.get("metrics") or {}).get("raw_best_lag") or (ep.get("metrics") or {}).get("lag_frames") or 0)
        for ep in denom_eps
    ]
    gentle = [lg for lg in lags if 2 <= lg <= 4]
    if len(gentle) / len(denom_eps) < min_ratio:
        return
    med_lag = float(np.median(gentle))
    consistent = [lg for lg in gentle if abs(lg - med_lag) <= 1.0]
    if len(consistent) / len(denom_eps) < min_ratio:
        return

    med_int = int(round(med_lag))
    safe_fps = max(1.0, float(fps or 30.0))
    for ep in eps:
        old_m = ep.get("metrics") or {}
        ep_lag = int(old_m.get("raw_best_lag") or old_m.get("lag_frames") or 0)
        if 2 <= ep_lag <= 4 and abs(ep_lag - med_lag) <= 1.0:
            lag_ms = old_m.get("lag_ms") or round((ep_lag / safe_fps) * 1000.0, 1)
            new_metrics = {
                **old_m,
                "cohort_servo_lag": med_int,
                "lag_frames": ep_lag,
                "lag_ms": lag_ms,
                "suggested_lag_shift": int(old_m.get("suggested_lag_shift") or ep_lag),
                "lag_is_hardware_characteristic": True,
                "lag_flagged": False,
            }
            new_issues: list[dict[str, Any]] = []
            for iss in ep.get("issues") or []:
                if iss.get("rule") == "state_action_lag":
                    new_issues.append({
                        **iss,
                        "severity": "info",
                        "message": (
                            f"检测到该机型固有 ~{ep_lag} 帧 ({lag_ms} ms) 马达跟随延迟（不扣健康分，训练前可一键对齐补偿）"
                        ),
                    })
                else:
                    new_issues.append(iss)
            ep["metrics"] = new_metrics
            ep["issues"] = new_issues
            ep["score"], ep["grade"] = score_fn(new_issues, new_metrics)
        elif old_m.get("lag_flagged") and ep_lag > med_int + 1:
            excess_shift = int(ep_lag - med_int)
            ep["metrics"] = {
                **old_m,
                "cohort_servo_lag": med_int,
                "excess_lag_frames": excess_shift,
                "suggested_lag_shift": excess_shift,
            }
        else:
            ep["metrics"] = {
                **old_m,
                "cohort_servo_lag": med_int,
            }


def apply_custom_rules_to_episodes(
    episodes_summary: dict[int, dict[str, Any]],
    episodes_cache: dict[int, dict[str, Any]],
    *,
    cameras: list[str],
    feature_names: list[str] | None,
    custom_rules: dict[str, Any] | None,
    score_fn: Any,
) -> None:
    """Evaluate (or clear) declarative custom team rules across all episodes without shared-dict mutation."""
    for ep_idx, ep in episodes_summary.items():
        cached = episodes_cache.get(ep_idx) or {}
        cmeta = cached.get("camera_meta") or {}
        present_cams = [c for c in cameras if not (cmeta.get(c) or {}).get("missing", False)]
        base_issues = [it for it in (ep.get("issues") or []) if it.get("rule") != "custom_team_rule"]
        custom_issues = evaluate_episode_custom_rules(
            row_count=int(ep.get("row_count") or 0),
            duration_s=float(ep.get("duration_s") or 0.0),
            present_cameras=present_cams,
            state_mat=cached.get("state"),
            action_mat=cached.get("action"),
            timestamps=cached.get("timestamps"),
            feature_names=feature_names,
            custom_rules=custom_rules,
        )
        merged_issues = base_issues + custom_issues
        new_metrics = {
            **(ep.get("metrics") or {}),
            "custom_rule_violations": len(custom_issues[0]["evidence"]["reasons"]) if custom_issues else 0,
        }
        ep["issues"] = merged_issues
        ep["metrics"] = new_metrics
        ep["score"], ep["grade"] = score_fn(merged_issues, new_metrics)
