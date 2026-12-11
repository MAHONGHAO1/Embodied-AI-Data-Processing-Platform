"""Single-episode robotics physics & control QC (100% local, pure NumPy, zero SciPy).

Detects three high-signal control anomalies while guarding against false positives:
  1. `state_action_lag`: Sustained multi-frame delay between commanded `action` and
     measured `observation.state` (auto-distinguishes absolute position vs delta/velocity
     action spaces and tolerates normal 0–1 frame servo follow delay).
  2. `action_tracking_stall`: Sustained command divergence while physical joints stall
     (collision / jam / disabled motor).
  3. `joint_limit_saturation`: Zero-config empirical boundary clipping (flat-top pinning
     while action pushes outward) plus optional explicit robot-profile limit/velocity checks.

Also computes duration-invariant motion smoothness telemetry:
  - SPARC (Spectral Arc Length via `np.fft.rfft`, Balasubramanian et al.)
  - LDJ (Log Dimensionless Jerk)
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .channel_semantics import classify_channels
from .robot_profiles import resolve_robot_profile


def _select_continuous_dims(
    mat: np.ndarray,
    feature_names: list[str] | None,
) -> list[int]:
    """Return active non-discrete, non-quaternion channel indices suitable for kinematics."""
    if mat.ndim != 2 or mat.shape[0] < 4 or mat.shape[1] == 0:
        return []
    sem = classify_channels(mat, feature_names)
    skip = set(sem.get("discrete_dims") or ()) | set(sem.get("quat_dims") or ())
    dims: list[int] = []
    for d in range(mat.shape[1]):
        if d in skip:
            continue
        col = mat[:, d]
        if np.isfinite(col).all() and float(np.ptp(col)) > 1e-4:
            dims.append(d)
    return dims


def _mean_channel_corr(a: np.ndarray, b: np.ndarray) -> float:
    """Compute mean Pearson correlation across active columns of equal-length 2D arrays."""
    if a.shape[0] < 6 or a.shape != b.shape:
        return 0.0
    a_c = a - np.mean(a, axis=0, keepdims=True)
    b_c = b - np.mean(b, axis=0, keepdims=True)
    denom = np.sqrt(np.sum(a_c * a_c, axis=0) * np.sum(b_c * b_c, axis=0))
    valid = denom > 1e-8
    if not valid.any():
        return 0.0
    corrs = np.sum(a_c[:, valid] * b_c[:, valid], axis=0) / denom[valid]
    return float(np.mean(corrs))


def _classify_action_space(
    state: np.ndarray,
    action: np.ndarray,
    dims: list[int],
) -> str:
    """Auto-distinguish absolute target-position actions from delta/velocity actions."""
    n = min(state.shape[0], action.shape[0])
    if n < 12 or not dims:
        return "position"
    s = state[:n, dims].astype(np.float64, copy=False)
    a = action[:n, dims].astype(np.float64, copy=False)
    ds = np.diff(s, axis=0)
    r_pos = max(_mean_channel_corr(a[:-1], s[:-1]), _mean_channel_corr(a[:-1], s[1:]))
    r_vel = _mean_channel_corr(a[:-1], ds)

    s_span = np.maximum(np.ptp(s, axis=0), 1e-4)
    a_mag = np.percentile(np.abs(a), 90, axis=0)
    scale_ratio = float(np.median(a_mag / s_span))
    if r_vel > r_pos + 0.15 or (scale_ratio < 0.15 and r_pos < 0.45):
        return "delta"
    return "position"


def _shifted_corr(cmd: np.ndarray, meas: np.ndarray, lag: int) -> float:
    """Correlation when `meas[t + lag]` tracks `cmd[t]` (positive lag = meas trails cmd)."""
    n = min(cmd.shape[0], meas.shape[0])
    if lag == 0:
        return _mean_channel_corr(cmd[:n], meas[:n])
    if lag > 0:
        if n - lag < 8:
            return 0.0
        return _mean_channel_corr(cmd[: n - lag], meas[lag:n])
    shift = -lag
    if n - shift < 8:
        return 0.0
    return _mean_channel_corr(cmd[shift:n], meas[: n - shift])


def detect_state_action_lag_and_stall(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
    profile: str = "balanced",
) -> dict[str, Any]:
    """Detect sustained state-action control lag and command-vs-motion stalls."""
    empty = {
        "action_space": "unknown",
        "lag_frames": 0,
        "lag_ms": 0.0,
        "lag_corr_zero": 0.0,
        "lag_corr_best": 0.0,
        "lag_flagged": False,
        "suggested_lag_shift": 0,
        "tracking_nrmse": 0.0,
        "stall_runs": [],
        "stall_flagged": False,
    }
    if (
        state is None
        or action is None
        or state.ndim != 2
        or action.ndim != 2
        or state.shape[0] < 20
        or action.shape[0] < 20
        or state.shape[1] != action.shape[1]
        or not (np.isfinite(state).all() and np.isfinite(action).all())
    ):
        return empty

    n = min(state.shape[0], action.shape[0])
    dims = _select_continuous_dims(state[:n], feature_names)
    if not dims:
        return empty

    space = _classify_action_space(state[:n], action[:n], dims)
    s64 = state[:n, dims].astype(np.float64, copy=False)
    a64 = action[:n, dims].astype(np.float64, copy=False)
    # Use velocity cross-correlation in position space so smooth low-frequency trajectories have sharp lag peaks
    cmd, meas = (a64[:-1], np.diff(s64, axis=0)) if space == "delta" else (np.diff(a64, axis=0), np.diff(s64, axis=0))

    lags = list(range(-6, 9))
    corrs = {k: _shifted_corr(cmd, meas, k) for k in lags}
    r0 = corrs[0]
    r1 = corrs[1]
    best_lag = max(lags, key=lambda k: (round(corrs[k], 6), -abs(k)))
    r_best = corrs[best_lag]

    prof = str(profile or "balanced").strip().lower()
    min_abs_lag = 2 if prof == "strict" else (4 if prof == "relaxed" else 3)
    min_best_r = 0.75 if prof == "strict" else (0.85 if prof == "relaxed" else 0.80)
    baseline_r = max(r0, r1) if best_lag > 0 else r0
    # Use residual-error ratio sqrt(1 - r) because Pearson r saturates nonlinearly near 1.0
    res_best = math.sqrt(max(0.0, 1.0 - min(1.0, r_best)))
    res_zero = math.sqrt(max(1e-6, 1.0 - min(1.0, r0)))
    res_base = math.sqrt(max(1e-6, 1.0 - min(1.0, baseline_r)))
    max_err_ratio = 0.65 if prof == "strict" else (0.45 if prof == "relaxed" else 0.55)
    lag_flagged = (
        abs(best_lag) >= min_abs_lag
        and r_best >= min_best_r
        and (r_best - r0) >= 0.015
        and (res_best / res_zero) <= max_err_ratio
        and (res_best / res_base) <= min(0.75, max_err_ratio + 0.15)
    )

    safe_fps = max(1.0, float(fps or 30.0))
    lag_ms = round((best_lag / safe_fps) * 1000.0, 1)

    # Position-space tracking NRMSE & sustained stall under command
    tracking_nrmse = 0.0
    stall_runs: list[dict[str, int]] = []
    if space == "position":
        span = np.maximum(np.percentile(s64, 98, axis=0) - np.percentile(s64, 2, axis=0), 1e-3)
        diff_norm = np.abs(a64 - s64) / span
        tracking_nrmse = round(float(np.sqrt(np.mean(diff_norm * diff_norm))), 4)

        step_norm = np.abs(np.diff(s64, axis=0)) / span
        cmd_err_step = diff_norm[:-1].max(axis=1)
        vel_step = step_norm.max(axis=1)
        err_thresh = 0.18 if prof == "strict" else (0.30 if prof == "relaxed" else 0.24)
        min_run = max(10, int(round(safe_fps * 0.45)))
        stalled_mask = (cmd_err_step >= err_thresh) & (vel_step <= 0.008)
        stall_runs = _extract_contiguous_runs(stalled_mask, min_run=min_run)

    return {
        "action_space": space,
        "lag_frames": int(best_lag) if lag_flagged else 0,
        "raw_best_lag": int(best_lag),
        "lag_ms": lag_ms if lag_flagged else 0.0,
        "lag_corr_zero": round(r0, 4),
        "lag_corr_best": round(r_best, 4),
        "lag_flagged": bool(lag_flagged),
        "suggested_lag_shift": int(best_lag) if lag_flagged else 0,
        "tracking_nrmse": tracking_nrmse,
        "stall_runs": stall_runs,
        "stall_flagged": bool(stall_runs),
    }


def _extract_contiguous_runs(mask: np.ndarray, *, min_run: int) -> list[dict[str, int]]:
    runs: list[dict[str, int]] = []
    if mask.size < min_run or not mask.any():
        return runs
    start: int | None = None
    for i, flag in enumerate(mask.tolist()):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start >= min_run:
                runs.append({"start_frame": start, "end_frame": i - 1, "length": i - start})
            start = None
    if start is not None and mask.size - start >= min_run:
        runs.append({"start_frame": start, "end_frame": int(mask.size - 1), "length": int(mask.size - start)})
    return runs


def _check_explicit_profile_limits(
    s64: np.ndarray,
    fps: float,
    dims: list[int],
    profile_cfg: dict[str, Any],
    min_run: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sat_hits: list[dict[str, Any]] = []
    vel_hits: list[dict[str, Any]] = []
    limits = profile_cfg.get("joint_limits")
    max_vel = profile_cfg.get("max_vel")
    n_dims = s64.shape[1]

    if isinstance(limits, list) and len(limits) >= n_dims:
        # Auto-guard unit mismatch (e.g. deg profile applied to rad data)
        prof_span = float(np.median([hi - lo for lo, hi in limits[:n_dims]]))
        data_max = float(np.max(np.abs(s64[:, dims]))) if dims else 0.0
        unit_ok = not (prof_span > 60.0 and data_max <= 6.6)
        if unit_ok:
            for d in dims:
                lo, hi = float(limits[d][0]), float(limits[d][1])
                margin = 0.02 * (hi - lo)
                near_bound = (s64[:, d] <= lo + margin) | (s64[:, d] >= hi - margin)
                runs = _extract_contiguous_runs(near_bound, min_run=min_run)
                if runs:
                    sat_hits.append({"dim": d, "mode": "profile_limit", "frame": runs[0]["start_frame"], "length": runs[0]["length"]})

    if isinstance(max_vel, list) and len(max_vel) >= n_dims and s64.shape[0] >= 3:
        vel_abs = np.abs(np.diff(s64, axis=0)) * max(1.0, fps)
        for d in dims:
            lim_v = float(max_vel[d])
            exceed = np.flatnonzero(vel_abs[:, d] > lim_v * 1.15)
            if exceed.size >= 2:
                vel_hits.append({
                    "dim": d,
                    "frame": int(exceed[0] + 1),
                    "peak_vel": round(float(vel_abs[exceed, d].max()), 3),
                    "limit_vel": round(lim_v, 3),
                })
    return sat_hits, vel_hits


def detect_joint_limit_saturation(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
    robot_profile_spec: str = "auto",
    profile: str = "balanced",
) -> dict[str, Any]:
    """Detect empirical flat-top joint clipping and optional profile limit/velocity violations."""
    empty = {
        "profile_id": "auto",
        "saturation_hits": [],
        "velocity_hits": [],
        "flagged": False,
    }
    if state is None or state.ndim != 2 or state.shape[0] < 16 or not np.isfinite(state).all():
        return empty

    dims = _select_continuous_dims(state, feature_names)
    if not dims:
        return empty

    s64 = state.astype(np.float64, copy=False)
    safe_fps = max(1.0, float(fps or 30.0))
    prof_mode = str(profile or "balanced").strip().lower()
    min_run = max(8, int(round(safe_fps * (0.35 if prof_mode == "strict" else 0.50))))
    robot_cfg = resolve_robot_profile(robot_profile_spec)

    sat_hits: list[dict[str, Any]] = []
    vel_hits: list[dict[str, Any]] = []
    if robot_cfg.get("id") != "auto":
        sat_hits, vel_hits = _check_explicit_profile_limits(s64, safe_fps, dims, robot_cfg, min_run)

    # Zero-config empirical clipping: flat-top pinned at extreme while action keeps pushing outward
    has_pos_action = (
        action is not None
        and action.shape == state.shape
        and np.isfinite(action).all()
        and _classify_action_space(state, action, dims) == "position"
    )
    a64 = action.astype(np.float64, copy=False) if has_pos_action else None
    seen_dims = {h["dim"] for h in sat_hits}

    for d in dims:
        if d in seen_dims:
            continue
        col = s64[:, d]
        lo, hi = float(np.min(col)), float(np.max(col))
        span = hi - lo
        if span <= 1e-3:
            continue
        vel = np.abs(np.diff(col))
        pinned_hi = (col[:-1] >= hi - 0.012 * span) & (vel <= 1e-4 * span)
        pinned_lo = (col[:-1] <= lo + 0.012 * span) & (vel <= 1e-4 * span)
        if a64 is not None:
            acol = a64[:-1, d]
            # Require substantial outward push (>= 10% span) beyond flat ceiling so normal 2-3% servo offset never FPs
            pushed_hi = pinned_hi & (acol >= hi + 0.10 * span)
            pushed_lo = pinned_lo & (acol <= lo - 0.10 * span)
            clip_mask = pushed_hi | pushed_lo
        else:
            clip_mask = np.zeros_like(pinned_hi, dtype=bool)
        runs = _extract_contiguous_runs(clip_mask, min_run=min_run)
        if runs:
            sat_hits.append({
                "dim": d,
                "mode": "empirical_clipping",
                "frame": runs[0]["start_frame"],
                "length": runs[0]["length"],
            })

    return {
        "profile_id": str(robot_cfg.get("id") or "auto"),
        "saturation_hits": sat_hits[:8],
        "velocity_hits": vel_hits[:8],
        "flagged": bool(sat_hits or vel_hits),
    }


def compute_sparc_and_ldj(
    mat: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Compute duration-invariant SPARC (Spectral Arc Length) and Log Dimensionless Jerk."""
    empty = {"sparc_score": None, "ldj_score": None}
    if mat is None or mat.ndim != 2 or mat.shape[0] < 12 or not np.isfinite(mat).all():
        return empty

    dims = _select_continuous_dims(mat, feature_names)
    if not dims:
        return empty

    safe_fps = max(1.0, float(fps or 30.0))
    dt = 1.0 / safe_fps
    sub = mat[:, dims].astype(np.float64, copy=False)
    span = np.maximum(np.percentile(sub, 95, axis=0) - np.percentile(sub, 5, axis=0), 1e-4)
    norm_pos = sub / span

    vel_vec = np.diff(norm_pos, axis=0) / dt
    speed = np.linalg.norm(vel_vec, axis=1) / math.sqrt(len(dims))
    v_peak = float(np.max(speed))
    if not math.isfinite(v_peak) or v_peak <= 1e-6:
        return empty

    # SPARC via zero-padded real FFT (Balasubramanian et al., amp_threshold=0.05, fc<=10Hz)
    n_fft = 1 << max(8, int(math.ceil(math.log2(max(16, speed.size)))) + 2)
    spec = np.abs(np.fft.rfft(speed, n=n_fft))
    spec_max = float(np.max(spec))
    if spec_max <= 1e-12:
        return empty
    spec_norm = spec / spec_max
    freqs = np.fft.rfftfreq(n_fft, d=dt)
    fc_limit = min(10.0, safe_fps * 0.49)
    in_band = freqs <= fc_limit
    f_band = freqs[in_band]
    s_band = spec_norm[in_band]
    above = np.flatnonzero(s_band >= 0.05)
    if above.size < 2:
        sparc_val = -1.0
    else:
        cut_idx = int(above[-1])
        f_sel = f_band[: cut_idx + 1]
        s_sel = s_band[: cut_idx + 1]
        f_span = max(float(f_sel[-1]), 1e-6)
        df = np.diff(f_sel) / f_span
        ds = np.diff(s_sel)
        sparc_val = -float(np.sum(np.sqrt(df * df + ds * ds)))

    # Log Dimensionless Jerk (LDJ)
    ldj_val: float | None = None
    if vel_vec.shape[0] >= 4:
        acc = np.diff(vel_vec, axis=0) / dt
        jerk = np.diff(acc, axis=0) / dt
        duration = float(speed.size) * dt
        jerk_sq_int = float(np.sum(np.sum(jerk * jerk, axis=1)) * dt)
        dimless = (duration ** 5 / max(v_peak * v_peak, 1e-12)) * jerk_sq_int / max(1, len(dims))
        if math.isfinite(dimless) and dimless > 1e-12:
            ldj_val = round(-math.log(dimless), 3)

    return {
        "sparc_score": round(sparc_val, 3) if math.isfinite(sparc_val) else None,
        "ldj_score": ldj_val,
    }


def analyze_episode_physics_qc(
    state_mat: np.ndarray | None,
    action_mat: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
    inspect_profile: str = "balanced",
    robot_profile: str = "auto",
) -> dict[str, Any]:
    """Run all v2.2 single-episode physics & control checks and return structured metrics + issues."""
    lag_res = detect_state_action_lag_and_stall(
        state_mat, action_mat, fps, feature_names=feature_names, profile=inspect_profile
    )
    sat_res = detect_joint_limit_saturation(
        state_mat, action_mat, fps,
        feature_names=feature_names, robot_profile_spec=robot_profile, profile=inspect_profile,
    )
    smooth_mat = action_mat if (action_mat is not None and np.isfinite(action_mat).all()) else state_mat
    sparc_res = compute_sparc_and_ldj(smooth_mat, fps, feature_names=feature_names)

    return {
        "lag": lag_res,
        "saturation": sat_res,
        "smoothness": sparc_res,
    }
