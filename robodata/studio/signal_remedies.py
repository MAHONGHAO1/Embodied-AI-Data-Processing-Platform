"""Physically valid, reversible non-destructive signal remedies (pure NumPy, zero SciPy).

Applies in deterministic order:
  1. Geometry-aware single-frame spike repair (`spike_repair.py`)
  2. State-action lag alignment shift (`lag_shifts`)
  3. Geometry-preserving Savitzky-Golay smoothing (`smooth_configs`):
     - Skips binary/discrete gripper channels verbatim
     - Unwraps Euler radian channels before smoothing and re-wraps to (-pi, pi]
     - Hemisphere-aligns and unit-renormalizes SO(3) quaternion 4-tuples
"""

from __future__ import annotations

from functools import lru_cache
import math
from typing import Any

import numpy as np

from .channel_semantics import align_quaternion_signs, classify_channels, wrap_to_pi
from .metrics_rules import _detect_action_jerk
from .spike_repair import apply_spike_repairs_to_matrices

VALID_SMOOTH_WINDOWS = (5, 7, 9)
VALID_SMOOTH_METHODS = ("savgol", "binomial")


def normalize_lag_shifts(raw_shifts: Any) -> dict[str, int]:
    """Validate per-episode integer lag shift map clamped to [-8, 8]."""
    if not isinstance(raw_shifts, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in raw_shifts.items():
        if isinstance(v, bool) or v is None:
            continue
        try:
            iv = max(-8, min(8, int(v)))
        except (TypeError, ValueError):
            continue
        if iv != 0:
            out[str(k)] = iv
    return out


def normalize_smooth_entry(raw: Any) -> dict[str, Any] | None:
    """Validate a single episode's smoothing configuration (backward compatible with legacy recipes)."""
    if not isinstance(raw, dict):
        return None
    raw_method = str(raw.get("method") or "savgol").strip().lower()
    method = raw_method if raw_method in VALID_SMOOTH_METHODS else "savgol"
    raw_win = raw.get("window", 5)
    try:
        win = int(raw_win)
    except (TypeError, ValueError):
        win = 5
    if win not in VALID_SMOOTH_WINDOWS:
        win = min(VALID_SMOOTH_WINDOWS, key=lambda w: abs(w - win))
    try:
        poly = int(raw.get("polyorder", 2))
    except (TypeError, ValueError):
        poly = 2
    poly = max(1, min(min(2, win - 2), poly))

    raw_cols = raw.get("columns")
    if isinstance(raw_cols, list) and raw_cols:
        cols = sorted({str(c) for c in raw_cols if str(c) in {"action", "observation.state"}})
    else:
        cols = ["action"]
    if not cols:
        return None
    out: dict[str, Any] = {"method": method, "window": win, "polyorder": poly, "columns": cols}
    if isinstance(raw.get("resolved"), bool):
        out["resolved"] = raw["resolved"]
    raw_res_jerk = raw.get("residual_jerk_index")
    if isinstance(raw_res_jerk, (int, float)) and not isinstance(raw_res_jerk, bool) and math.isfinite(float(raw_res_jerk)):
        out["residual_jerk_index"] = round(float(raw_res_jerk), 3)
    return out


def normalize_smooth_configs(raw_map: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw_map.items():
        norm = normalize_smooth_entry(v)
        if norm is not None:
            out[str(k)] = norm
    return out


@lru_cache(maxsize=16)
def _savgol_weights(window: int, polyorder: int) -> np.ndarray:
    """Compute exact Savitzky-Golay center-point FIR weights via Vandermonde pseudoinverse."""
    half = window // 2
    x = np.arange(-half, half + 1, dtype=np.float64)
    vander = np.vander(x, N=polyorder + 1, increasing=True)
    pinv = np.linalg.pinv(vander)
    return pinv[0].copy()


@lru_cache(maxsize=16)
def _binomial_weights(window: int) -> np.ndarray:
    """Compute exact zero-phase Pascal/binomial FIR weights with an exact zero at Nyquist H(pi)==0."""
    n = window - 1
    coeffs = np.array([math.comb(n, k) for k in range(window)], dtype=np.float64)
    return coeffs / float(2**n)


def _smooth_1d(col: np.ndarray, window: int, polyorder: int, method: str = "savgol") -> np.ndarray:
    if col.size < window or not np.isfinite(col).all():
        return col.copy()
    weights = _binomial_weights(window) if method == "binomial" else _savgol_weights(window, polyorder)
    half = window // 2
    padded = np.pad(col.astype(np.float64, copy=False), (half, half), mode="edge")
    return np.convolve(padded, weights[::-1], mode="valid")


def apply_lag_shift_to_action(action: np.ndarray | None, lag_frames: int) -> np.ndarray | None:
    """Shift `action` by `lag_frames` to align commanded action with observed state."""
    if action is None or not isinstance(action, np.ndarray) or action.size == 0:
        return action
    k = max(-8, min(8, int(lag_frames or 0)))
    if k == 0 or action.shape[0] <= abs(k) + 1:
        return action
    out = action.copy()
    if k > 0:
        out[k:] = action[:-k]
        out[:k] = action[0]
    else:
        s = -k
        out[:-s] = action[s:]
        out[-s:] = action[-1]
    return out


def apply_geometry_safe_smooth(
    matrix: np.ndarray | None,
    *,
    window: int = 5,
    polyorder: int = 2,
    method: str = "savgol",
    feature_names: list[str] | None = None,
) -> np.ndarray | None:
    """Apply zero-phase smoothing while preserving SO(3), Euler wrap, and discrete grippers."""
    if matrix is None or not isinstance(matrix, np.ndarray) or matrix.ndim != 2:
        return matrix
    n_rows, n_dims = int(matrix.shape[0]), int(matrix.shape[1])
    if n_rows < window or n_dims == 0 or not np.isfinite(matrix).all():
        return matrix

    eff_method = method if method in VALID_SMOOTH_METHODS else "savgol"
    orig_dtype = matrix.dtype
    out = matrix.astype(np.float64, copy=True)
    sem = classify_channels(out, feature_names)
    handled: set[int] = set()

    for grp in sem.get("quat_groups") or ():
        idx = list(grp)
        aligned = align_quaternion_signs(out[:, idx])
        sm = np.column_stack([_smooth_1d(aligned[:, k], window, polyorder, eff_method) for k in range(4)])
        norms = np.linalg.norm(sm, axis=1, keepdims=True)
        valid = (norms[:, 0] > 1e-8) & np.isfinite(norms[:, 0])
        sm[valid] = sm[valid] / norms[valid]
        out[valid, idx[0] : idx[3] + 1] = sm[valid]
        handled.update(idx)

    euler_dims = set(sem.get("euler_dims") or ())
    discrete_dims = set(sem.get("discrete_dims") or ())
    for d in range(n_dims):
        if d in handled or d in discrete_dims:
            continue
        col = out[:, d]
        if d in euler_dims:
            unwrapped = np.unwrap(col)
            out[:, d] = wrap_to_pi(_smooth_1d(unwrapped, window, polyorder, eff_method))
        else:
            out[:, d] = _smooth_1d(col, window, polyorder, eff_method)

    return out.astype(orig_dtype, copy=False)


def select_adaptive_smooth_config(
    action_mat: np.ndarray | None,
    state_mat: np.ndarray | None,
    *,
    feature_names: list[str] | None = None,
    profile: str = "balanced",
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """Select the lightest geometry-safe smoother that clears residual jerk.

    Tries Savitzky-Golay (w=5, p=2) first to preserve sharp peaks, then escalates to
    zero-Nyquist binomial low-pass (w=5 -> w=7) if alternating/high-frequency tremor remains.
    """
    cols = sorted({str(c) for c in (columns or ["action"]) if str(c) in {"action", "observation.state"}}) or ["action"]
    candidates = (
        ("savgol", 5, 2),
        ("binomial", 5, 2),
        ("binomial", 7, 2),
    )
    best_cfg: dict[str, Any] | None = None
    best_jerk = float("inf")
    for method, win, poly in candidates:
        sm_a = (
            apply_geometry_safe_smooth(action_mat, window=win, polyorder=poly, method=method, feature_names=feature_names)
            if ("action" in cols and isinstance(action_mat, np.ndarray))
            else action_mat
        )
        sm_s = (
            apply_geometry_safe_smooth(state_mat, window=win, polyorder=poly, method=method, feature_names=feature_names)
            if ("observation.state" in cols and isinstance(state_mat, np.ndarray))
            else state_mat
        )
        res = _detect_action_jerk(sm_a, sm_s, profile=profile)
        res_jerk = float(res.get("jerk_index", 0.0))
        cfg = {
            "method": method,
            "window": win,
            "polyorder": poly,
            "columns": cols,
            "resolved": not bool(res.get("flagged")),
            "residual_jerk_index": round(res_jerk, 3),
        }
        if cfg["resolved"]:
            return cfg
        if res_jerk < best_jerk:
            best_jerk = res_jerk
            best_cfg = cfg
    return best_cfg or {
        "method": "binomial",
        "window": 7,
        "polyorder": 2,
        "columns": cols,
        "resolved": False,
        "residual_jerk_index": 0.0,
    }


def apply_all_signal_remedies(
    state_mat: np.ndarray | None,
    action_mat: np.ndarray | None,
    *,
    spike_repairs: list[dict[str, Any]] | None = None,
    lag_shift: int = 0,
    smooth_config: dict[str, Any] | None = None,
    feature_names: list[str] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None, dict[str, Any]]:
    """Apply spike repairs -> lag shift -> geometry-safe smoothing identically across preview & export."""
    repaired_spikes = 0
    s_cur = state_mat
    a_cur = action_mat
    if spike_repairs and isinstance(s_cur, np.ndarray) and isinstance(a_cur, np.ndarray):
        s_cur, a_cur, repaired_spikes = apply_spike_repairs_to_matrices(
            s_cur, a_cur, spike_repairs, feature_names=feature_names
        )

    eff_lag = max(-8, min(8, int(lag_shift or 0)))
    if eff_lag != 0 and isinstance(a_cur, np.ndarray):
        a_cur = apply_lag_shift_to_action(a_cur, eff_lag)

    smoothed_cols: list[str] = []
    norm_sm = normalize_smooth_entry(smooth_config)
    if norm_sm is not None:
        method, win, poly, cols = norm_sm["method"], norm_sm["window"], norm_sm["polyorder"], norm_sm["columns"]
        if "action" in cols and isinstance(a_cur, np.ndarray):
            a_cur = apply_geometry_safe_smooth(
                a_cur, window=win, polyorder=poly, method=method, feature_names=feature_names
            )
            smoothed_cols.append("action")
        if "observation.state" in cols and isinstance(s_cur, np.ndarray):
            s_cur = apply_geometry_safe_smooth(
                s_cur, window=win, polyorder=poly, method=method, feature_names=feature_names
            )
            smoothed_cols.append("observation.state")

    return s_cur, a_cur, {
        "repaired_spikes": repaired_spikes,
        "lag_shift": eff_lag,
        "smoothed_columns": smoothed_cols,
    }


def append_remedy_overlay_samples(
    overlay: list[dict[str, Any]],
    raw_mat: np.ndarray,
    eff_mat: np.ndarray,
    *,
    column: str,
    semantics: str,
    max_frames: int = 48,
) -> None:
    """Append sparse before/after diff points for lag alignment or smoothing overlays."""
    if raw_mat.ndim != 2 or eff_mat.ndim != 2 or raw_mat.shape != eff_mat.shape or raw_mat.shape[0] < 3:
        return
    n_rows, n_dims = raw_mat.shape
    pick_frames = np.unique(np.linspace(0, n_rows - 1, min(max_frames, n_rows)).round().astype(int))
    seen = {(o["column"], o["dim"], o["frame"]) for o in overlay}
    for f in pick_frames.tolist():
        for d in range(min(n_dims, 14)):
            key = (column, d, f)
            if key in seen:
                continue
            bv, av_val = float(raw_mat[f, d]), float(eff_mat[f, d])
            if not (math.isfinite(bv) and math.isfinite(av_val)) or abs(bv - av_val) <= 1e-4:
                continue
            overlay.append({
                "column": column,
                "dim": d,
                "frame": f,
                "before": round(bv, 4),
                "after": round(av_val, 4),
                "semantics": semantics,
            })
            seen.add(key)
