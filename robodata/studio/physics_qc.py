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

from functools import lru_cache
import math
import re
from typing import Any

import numpy as np

from .channel_semantics import classify_channels, fast_percentile_single, fast_percentiles_pair
from .robot_profiles import resolve_robot_profile

_GRIPPER_LAG_SKIP_RE = re.compile(r"(?:gripper|jaw|claw)", re.IGNORECASE)


def _select_continuous_dims(
    mat: np.ndarray,
    feature_names: list[str] | None,
) -> list[int]:
    """Return active non-discrete, non-quaternion channel indices suitable for kinematics."""
    if mat.ndim != 2 or mat.shape[0] < 4 or mat.shape[1] == 0:
        return []
    sem = classify_channels(mat, feature_names)
    skip = set(sem.get("discrete_dims") or ()) | set(sem.get("quat_dims") or ())
    if not bool(np.isfinite(mat).all()):
        return [
            d for d in range(mat.shape[1])
            if d not in skip and np.isfinite(mat[:, d]).all() and float(mat[:, d].max() - mat[:, d].min()) > 1e-4
        ]
    spans = mat.max(axis=0) - mat.min(axis=0)
    return [d for d in range(mat.shape[1]) if d not in skip and float(spans[d]) > 1e-4]


def _mean_channel_corr(a: np.ndarray, b: np.ndarray) -> float:
    """Compute mean Pearson correlation across active columns of equal-length 2D arrays."""
    length = a.shape[0]
    if length < 6 or a.shape != b.shape:
        return 0.0
    ac = a - a.mean(axis=0, keepdims=True)
    bc = b - b.mean(axis=0, keepdims=True)
    var_a = np.einsum("ij,ij->j", ac, ac)
    var_b = np.einsum("ij,ij->j", bc, bc)
    denom = np.sqrt(var_a * var_b)
    valid = denom > 1e-8
    if not bool(valid.any()):
        return 0.0
    cov = np.einsum("ij,ij->j", ac[:, valid], bc[:, valid])
    return float((cov / denom[valid]).mean())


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
    ds = s[1:] - s[:-1]
    r_pos = max(_mean_channel_corr(a[:-1], s[:-1]), _mean_channel_corr(a[:-1], s[1:]))
    r_vel = _mean_channel_corr(a[:-1], ds)

    s_span = np.maximum(s.max(axis=0) - s.min(axis=0), 1e-4)
    a_mag = fast_percentile_single(np.abs(a), 90.0)
    scale_ratio = float(np.median(a_mag / s_span))
    if r_vel > r_pos + 0.15 or (scale_ratio < 0.15 and r_pos < 0.45):
        return "delta"
    return "position"


def _compute_lag_correlations(
    cmd: np.ndarray,
    meas: np.ndarray,
    lags: list[int],
    weights: np.ndarray | None = None,
) -> dict[int, float]:
    """Batched 2D cumulative-sum Pearson correlations across all candidate lags (optionally motion-SNR weighted)."""
    cmd = cmd - cmd.mean(axis=0, keepdims=True)
    meas = meas - meas.mean(axis=0, keepdims=True)
    m, d = cmd.shape
    z = np.zeros((1, d), dtype=np.float64)
    cs_a = np.vstack((z, np.cumsum(cmd, axis=0)))
    cs_a2 = np.vstack((z, np.cumsum(cmd * cmd, axis=0)))
    cs_b = np.vstack((z, np.cumsum(meas, axis=0)))
    cs_b2 = np.vstack((z, np.cumsum(meas * meas, axis=0)))

    k_count = len(lags)
    sa0_arr = np.empty(k_count, dtype=np.intp)
    sa1_arr = np.empty(k_count, dtype=np.intp)
    sb0_arr = np.empty(k_count, dtype=np.intp)
    sb1_arr = np.empty(k_count, dtype=np.intp)
    len_arr = np.empty(k_count, dtype=np.intp)
    ab_dots = np.zeros((k_count, d), dtype=np.float64)

    for idx_k, lag in enumerate(lags):
        if lag >= 0:
            length = max(0, m - lag)
            sa0, sa1, sb0, sb1 = 0, length, min(m, lag), min(m, lag + length)
        else:
            shift = -lag
            length = max(0, m - shift)
            sa0, sa1, sb0, sb1 = min(m, shift), min(m, shift + length), 0, length
        sa0_arr[idx_k], sa1_arr[idx_k], sb0_arr[idx_k], sb1_arr[idx_k] = sa0, sa1, sb0, sb1
        min_req = 6 if lag == 0 else 8
        if length >= min_req:
            len_arr[idx_k] = length
            ab_dots[idx_k] = np.einsum("ij,ij->j", cmd[sa0:sa1], meas[sb0:sb1])
        else:
            len_arr[idx_k] = 0

    safe_len = np.maximum(len_arr, 1)[:, None]
    inv_l = 1.0 / safe_len
    sum_a = cs_a[sa1_arr] - cs_a[sa0_arr]
    sum_b = cs_b[sb1_arr] - cs_b[sb0_arr]
    var_a = np.maximum(0.0, (cs_a2[sa1_arr] - cs_a2[sa0_arr]) - (sum_a * sum_a) * inv_l)
    var_b = np.maximum(0.0, (cs_b2[sb1_arr] - cs_b2[sb0_arr]) - (sum_b * sum_b) * inv_l)
    denom = np.sqrt(var_a * var_b)
    cov = ab_dots - (sum_a * sum_b) * inv_l

    valid = (denom > 1e-8) & (len_arr[:, None] > 0)
    ratios = np.where(valid, cov / np.where(valid, denom, 1.0), 0.0)
    if weights is not None and weights.shape == (d,) and float(weights.sum()) > 1e-12:
        w_mat = np.where(valid, weights[None, :], 0.0)
        w_sum = w_mat.sum(axis=1)
        means = np.where(w_sum > 1e-12, (ratios * w_mat).sum(axis=1) / np.where(w_sum > 1e-12, w_sum, 1.0), 0.0)
    else:
        counts = valid.sum(axis=1)
        means = np.where(counts > 0, ratios.sum(axis=1) / np.maximum(counts, 1), 0.0)
    return {lag: float(means[idx_k]) for idx_k, lag in enumerate(lags)}


def detect_state_action_lag_and_stall(
    state: np.ndarray | None,
    action: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
    profile: str = "balanced",
    _precomputed_dims: list[int] | None = None,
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
    dims = _precomputed_dims if _precomputed_dims is not None else _select_continuous_dims(state[:n], feature_names)
    if not dims:
        return empty

    space = _classify_action_space(state[:n], action[:n], dims)
    s64 = state[:n, dims].astype(np.float64, copy=False)
    a64 = action[:n, dims].astype(np.float64, copy=False)
    safe_fps = max(1.0, float(fps or 30.0))

    # Exclude parallel-jaw gripper channels from arm kinematic phase-lag estimation when >=2 non-gripper joints exist,
    # because compliant object-contact closure stalls gripper state behind gripper command by 4-6 frames legitimately.
    lag_dims = dims
    if feature_names:
        non_grip = [
            d for d in dims
            if not (d < len(feature_names) and feature_names[d] and _GRIPPER_LAG_SKIP_RE.search(str(feature_names[d])))
        ]
        if len(non_grip) >= 2:
            lag_dims = non_grip

    s_lag = state[:n, lag_dims].astype(np.float64, copy=False) if lag_dims != dims else s64
    a_lag = action[:n, lag_dims].astype(np.float64, copy=False) if lag_dims != dims else a64

    if space == "delta":
        cmd, meas = a_lag[:-1], s_lag[1:] - s_lag[:-1]
        chan_weights = None
    else:
        if safe_fps >= 40.0 and n >= 24:
            # Zero-phase 3-tap Pascal pre-filter [1,2,1]/4 suppresses 62.5% white encoder quantization
            # variance with identically zero phase shift before finite-difference velocity correlation.
            s_pad = np.pad(s_lag, ((1, 1), (0, 0)), mode="edge")
            a_pad = np.pad(a_lag, ((1, 1), (0, 0)), mode="edge")
            s_filt = 0.25 * s_pad[:-2] + 0.5 * s_pad[1:-1] + 0.25 * s_pad[2:]
            a_filt = 0.25 * a_pad[:-2] + 0.5 * a_pad[1:-1] + 0.25 * a_pad[2:]
            cmd = a_filt[1:] - a_filt[:-1]
            meas = s_filt[1:] - s_filt[:-1]
        else:
            cmd = a_lag[1:] - a_lag[:-1]
            meas = s_lag[1:] - s_lag[:-1]

        if s_lag.shape[1] > 1:
            p5_l, p95_l = fast_percentiles_pair(s_lag, 5.0, 95.0)
            spans_l = np.maximum(p95_l - p5_l, 0.0)
            p75_span = float(fast_percentile_single(spans_l, 75.0))
            w_raw = np.minimum(spans_l, 2.5 * max(p75_span, 1e-6))
            chan_weights = w_raw if float(w_raw.sum()) > 1e-12 else None
        else:
            chan_weights = None

    lags = list(range(-6, 10))
    corrs = _compute_lag_correlations(cmd, meas, lags, weights=chan_weights)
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

    lag_ms = round((best_lag / safe_fps) * 1000.0, 1)

    # Position-space tracking NRMSE & sustained stall under command
    tracking_nrmse = 0.0
    stall_runs: list[dict[str, int]] = []
    if space == "position":
        p2, p98 = fast_percentiles_pair(s64, 2.0, 98.0)
        span = np.maximum(p98 - p2, 1e-3)
        diff_norm = np.abs(a64 - s64) / span
        tracking_nrmse = round(float(np.sqrt(np.mean(diff_norm * diff_norm))), 4)

        step_norm = np.abs(s64[1:] - s64[:-1]) / span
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
    _precomputed_dims: list[int] | None = None,
    _precomputed_space: str | None = None,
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

    dims = _precomputed_dims if _precomputed_dims is not None else _select_continuous_dims(state, feature_names)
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
        and (
            _precomputed_space == "position"
            if _precomputed_space in {"position", "delta"}
            else (_classify_action_space(state, action, dims) == "position")
        )
    )
    a64 = action.astype(np.float64, copy=False) if has_pos_action else None
    seen_dims = {h["dim"] for h in sat_hits}
    rem_dims = [d for d in dims if d not in seen_dims]
    if a64 is not None and rem_dims:
        sub = s64[:, rem_dims]
        lo_v = sub.min(axis=0)
        hi_v = sub.max(axis=0)
        span_v = hi_v - lo_v
        asub = a64[:-1, rem_dims]
        push_hi = asub >= (hi_v + 0.10 * span_v)
        push_lo = asub <= (lo_v - 0.10 * span_v)
        cand_cols = np.flatnonzero((span_v > 1e-3) & (((push_hi.sum(axis=0)) >= min_run) | ((push_lo.sum(axis=0)) >= min_run)))
        for idx_c in cand_cols.tolist():
            d = rem_dims[idx_c]
            col = sub[:, idx_c]
            lo, hi, span = float(lo_v[idx_c]), float(hi_v[idx_c]), float(span_v[idx_c])
            vel = np.abs(np.diff(col))
            pinned_hi = (col[:-1] >= hi - 0.012 * span) & (vel <= 1e-4 * span)
            pinned_lo = (col[:-1] <= lo + 0.012 * span) & (vel <= 1e-4 * span)
            clip_mask = (pinned_hi & push_hi[:, idx_c]) | (pinned_lo & push_lo[:, idx_c])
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


@lru_cache(maxsize=32)
def _cached_rfft_band(n_fft: int, dt: float, safe_fps: float) -> tuple[np.ndarray, np.ndarray]:
    freqs = np.fft.rfftfreq(n_fft, d=dt)
    fc_limit = min(10.0, safe_fps * 0.49)
    in_band = freqs <= fc_limit
    return in_band, freqs[in_band]


def compute_sparc_and_ldj(
    mat: np.ndarray | None,
    fps: float,
    *,
    feature_names: list[str] | None = None,
    _precomputed_dims: list[int] | None = None,
) -> dict[str, Any]:
    """Compute duration-invariant SPARC (Spectral Arc Length) and Log Dimensionless Jerk."""
    empty = {"sparc_score": None, "ldj_score": None}
    if mat is None or mat.ndim != 2 or mat.shape[0] < 12 or not np.isfinite(mat).all():
        return empty

    dims = _precomputed_dims if _precomputed_dims is not None else _select_continuous_dims(mat, feature_names)
    if not dims:
        return empty

    safe_fps = max(1.0, float(fps or 30.0))
    dt = 1.0 / safe_fps
    sub = mat[:, dims].astype(np.float64, copy=False)
    p5, p95 = fast_percentiles_pair(sub, 5.0, 95.0)
    span = np.maximum(p95 - p5, 1e-4)
    norm_pos = sub / span

    vel_vec = (norm_pos[1:] - norm_pos[:-1]) / dt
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
    in_band, f_band = _cached_rfft_band(n_fft, round(dt, 8), round(safe_fps, 4))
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
        acc = (vel_vec[1:] - vel_vec[:-1]) / dt
        jerk = (acc[1:] - acc[:-1]) / dt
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
    state_dims = (
        _select_continuous_dims(state_mat, feature_names)
        if (state_mat is not None and state_mat.ndim == 2 and np.isfinite(state_mat).all())
        else None
    )
    same_row_len = action_mat is None or (state_mat is not None and state_mat.shape[0] == action_mat.shape[0])
    lag_dims = state_dims if same_row_len else None
    lag_res = detect_state_action_lag_and_stall(
        state_mat, action_mat, fps,
        feature_names=feature_names, profile=inspect_profile, _precomputed_dims=lag_dims,
    )
    sat_res = detect_joint_limit_saturation(
        state_mat, action_mat, fps,
        feature_names=feature_names, robot_profile_spec=robot_profile, profile=inspect_profile,
        _precomputed_dims=lag_dims, _precomputed_space=lag_res["action_space"],
    )
    use_action = action_mat is not None and np.isfinite(action_mat).all()
    smooth_mat = action_mat if use_action else state_mat
    smooth_dims = state_dims if not use_action else None
    sparc_res = compute_sparc_and_ldj(
        smooth_mat, fps, feature_names=feature_names, _precomputed_dims=smooth_dims
    )

    return {
        "lag": lag_res,
        "saturation": sat_res,
        "smoothness": sparc_res,
    }
