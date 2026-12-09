"""Lightweight 3D end-effector/PCA trajectory extraction and pure-NumPy depth pseudo-color LUTs."""

from __future__ import annotations

import io
import math
from typing import Any

import numpy as np
from PIL import Image

VALID_COLORMAPS = {"none", "turbo", "inferno"}
_NON_POS_TOKENS = ("quat", "rot", "ori", "vel", "acc", "force", "torque", "ang", "omega", "euler")


def _build_lut(stops: list[tuple[float, int, int, int]]) -> np.ndarray:
    xs = np.linspace(0.0, 1.0, 256, dtype=np.float64)
    pos = np.array([s[0] for s in stops], dtype=np.float64)
    r = np.interp(xs, pos, [s[1] for s in stops])
    g = np.interp(xs, pos, [s[2] for s in stops])
    b = np.interp(xs, pos, [s[3] for s in stops])
    return np.clip(np.round(np.stack([r, g, b], axis=-1)), 0, 255).astype(np.uint8)


_TURBO_LUT = _build_lut([
    (0.00, 48, 18, 59),
    (0.15, 70, 107, 227),
    (0.30, 40, 188, 235),
    (0.45, 50, 242, 152),
    (0.60, 164, 252, 60),
    (0.75, 238, 207, 58),
    (0.88, 251, 126, 33),
    (1.00, 122, 4, 3),
])

_INFERNO_LUT = _build_lut([
    (0.00, 0, 0, 4),
    (0.20, 40, 11, 84),
    (0.40, 101, 21, 110),
    (0.58, 159, 42, 99),
    (0.75, 212, 72, 66),
    (0.88, 245, 125, 21),
    (1.00, 252, 255, 164),
])


def apply_depth_colormap_jpeg(raw_image_bytes: bytes, colormap: str = "turbo") -> bytes:
    """Apply a fast perceptual pseudo-color LUT (turbo/inferno) via O(N) histogram stretch on the 256-entry LUT."""
    cmap = str(colormap or "none").strip().lower()
    if cmap not in VALID_COLORMAPS:
        raise ValueError("colormap 必须是 none、turbo 或 inferno")
    if cmap == "none":
        return raw_image_bytes
    lut = _TURBO_LUT if cmap == "turbo" else _INFERNO_LUT
    with Image.open(io.BytesIO(raw_image_bytes)) as img:
        gray = np.asarray(img.convert("L"), dtype=np.uint8)
    # Fast 256-bin histogram p2..p98 stretch folded directly into the 256-entry LUT (zero float32 full-frame copy)
    if gray.size > 0:
        cdf = np.bincount(gray.ravel(), minlength=256).cumsum()
        n = int(cdf[-1])
        lo = int(np.searchsorted(cdf, max(1, int(n * 0.02))))
        hi = int(np.searchsorted(cdf, max(1, int(n * 0.98))))
        if hi - lo > 4:
            idx_map = np.clip(np.round((np.arange(256, dtype=np.float32) - lo) * (255.0 / (hi - lo))), 0, 255).astype(np.uint8)
            stretched_lut = lut[idx_map]
        else:
            stretched_lut = lut
    else:
        stretched_lut = lut
    colored = stretched_lut[gray]
    buf = io.BytesIO()
    Image.fromarray(colored, mode="RGB").save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def _detect_xyz_dims(names: list[str], dim: int) -> list[int] | None:
    if dim < 3 or not names:
        return None
    lower = [str(n).lower() for n in names[:dim]]

    def _is_non_pos(nm: str) -> bool:
        return any(tok in nm for tok in _NON_POS_TOKENS)

    # Pass 1: explicit end-effector position prefixes (never confuse quat_x / vel_x with eef_x)
    explicit_prefixes = ("eef_", "ee_", "tcp_", "pos_", "xyz_", "position_", "end_effector_")
    for pref in explicit_prefixes:
        found = [None, None, None]
        for idx, nm in enumerate(lower):
            if _is_non_pos(nm):
                continue
            for ai, ax in enumerate(("x", "y", "z")):
                if found[ai] is None and (nm == f"{pref}{ax}" or nm.endswith(f"{pref}{ax}")):
                    found[ai] = idx
        if all(v is not None for v in found) and len(set(found)) == 3:
            return [int(v) for v in found if v is not None]

    # Pass 2: generic x/y/z suffixes excluding quaternion/velocity/force channels
    generic: list[int | None] = [None, None, None]
    for ai, ax in enumerate(("x", "y", "z")):
        for idx, nm in enumerate(lower):
            if _is_non_pos(nm):
                continue
            if nm == ax or nm.endswith((f".{ax}", f"_{ax}", f" {ax}")):
                generic[ai] = idx
                break
    if all(v is not None for v in generic) and len(set(generic)) == 3:
        return [int(v) for v in generic if v is not None]
    return None


def _detect_gripper_dim(names: list[str], dim: int) -> int | None:
    if dim <= 0:
        return None
    lower = [str(n).lower() for n in names[:dim]]
    for idx, nm in enumerate(lower):
        if any(k in nm for k in ("grip", "claw", "jaw", "hand", "finger")):
            return idx
    return dim - 1 if dim >= 4 else None


def extract_episode_trajectory_3d(
    state: np.ndarray | None,
    action: np.ndarray | None,
    *,
    feature_names: list[str] | None = None,
    spike_frames: list[int] | None = None,
    dims: list[int] | None = None,
    source: str = "state",
    max_points: int = 500,
) -> dict[str, Any]:
    """Extract normalized 3D trajectory points (XYZ channels or 3D PCA fallback) + gripper aperture."""
    src = str(source or "state").strip().lower()
    if src not in {"state", "action"}:
        raise ValueError("source 必须是 state 或 action")
    def _valid(m: np.ndarray | None) -> bool:
        return m is not None and m.ndim == 2 and m.shape[0] > 0 and m.shape[1] > 0

    if src == "state" and _valid(state):
        mat = state
    elif src == "action" and _valid(action):
        mat = action
    elif _valid(state):
        mat = state
        src = "state"
    elif _valid(action):
        mat = action
        src = "action"
    else:
        mat = None

    if mat is None or mat.ndim != 2 or mat.shape[0] == 0 or mat.shape[1] == 0:
        return {
            "source": src,
            "mode": "empty",
            "total_frames": 0,
            "dims": [],
            "channel_names": [],
            "gripper_dim": None,
            "frame_indices": [],
            "points": [],
            "gripper": [],
            "jump_frames": [],
            "bounds": {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0]},
        }

    t_len, dim = int(mat.shape[0]), int(mat.shape[1])
    names = list(feature_names or [])
    while len(names) < dim:
        names.append(f"dim_{len(names)}")

    arr = np.nan_to_num(np.asarray(mat, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    # Clamp extreme finite floats (~1e308) to prevent subtraction overflow in bounds/SVD
    arr = np.clip(arr, -1e12, 1e12)
    mode = "pca"
    selected_dims: list[int] = []

    if dims is not None:
        if len(dims) != 3 or any(d < 0 or d >= dim for d in dims):
            raise ValueError(f"dims 必须包含 3 个在 [0, {dim - 1}] 范围内的维度下标")
        selected_dims = [int(d) for d in dims]
        raw_xyz = arr[:, selected_dims]
        mode = "custom"
    else:
        auto_xyz = _detect_xyz_dims(names, dim)
        if auto_xyz is not None:
            selected_dims = auto_xyz
            raw_xyz = arr[:, auto_xyz]
            mode = "xyz"
        elif dim <= 3:
            selected_dims = list(range(dim))
            raw_xyz = np.zeros((t_len, 3), dtype=np.float64)
            raw_xyz[:, :dim] = arr
            mode = "xyz"
        else:
            centered = arr - np.mean(arr, axis=0, keepdims=True)
            try:
                sample = centered[:: max(1, t_len // 2000)] if t_len > 4000 else centered
                _u, _s, vt = np.linalg.svd(sample, full_matrices=False)
                proj = centered @ vt[:3].T
                raw_xyz = np.zeros((t_len, 3), dtype=np.float64)
                raw_xyz[:, : proj.shape[1]] = proj
            except np.linalg.LinAlgError:
                raw_xyz = arr[:, :3]
            selected_dims = []
            mode = "pca"

    mins = raw_xyz.min(axis=0)
    maxs = raw_xyz.max(axis=0)
    span = maxs - mins
    center = mins + 0.5 * span
    half_extent = float(np.max(span)) * 0.5
    if not math.isfinite(half_extent) or half_extent < 1e-8:
        norm_xyz = np.zeros_like(raw_xyz)
    else:
        norm_xyz = np.nan_to_num((raw_xyz - center) / half_extent, nan=0.0, posinf=0.0, neginf=0.0)

    grip_dim = _detect_gripper_dim(names, dim)
    if grip_dim is not None and grip_dim < dim:
        g_col = arr[:, grip_dim]
        g_min, g_max = float(np.min(g_col)), float(np.max(g_col))
        if math.isfinite(g_max - g_min) and (g_max - g_min) > 1e-6:
            grip_norm = np.clip((g_col - g_min) / (g_max - g_min), 0.0, 1.0)
        else:
            grip_norm = np.full(t_len, 0.5, dtype=np.float64)
    else:
        grip_norm = np.full(t_len, 0.5, dtype=np.float64)

    jump_set: set[int] = set(int(f) for f in (spike_frames or [])[:48] if 0 <= int(f) < t_len)
    if t_len >= 4:
        steps = np.linalg.norm(np.diff(norm_xyz, axis=0), axis=1)
        med = float(np.median(steps))
        p90 = float(np.percentile(steps, 90))
        thresh = max(0.25, max(med, p90) * 3.5)
        for fi in np.flatnonzero(steps > thresh).tolist()[:24]:
            jump_set.add(int(fi + 1))

    cap = max(32, min(1500, int(max_points)))
    if t_len <= cap:
        pick = np.arange(t_len, dtype=np.int64)
    else:
        capped_jumps = sorted(jump_set)[:64]
        base_budget = max(16, cap - len(capped_jumps))
        base = set(np.linspace(0, t_len - 1, base_budget, dtype=np.int64).tolist())
        base.update(capped_jumps)
        pick = np.array(sorted(base), dtype=np.int64)

    points = [[round(float(x), 4), round(float(y), 4), round(float(z), 4)] for x, y, z in norm_xyz[pick]]
    grip_list = [round(float(v), 3) for v in grip_norm[pick]]

    return {
        "source": src,
        "mode": mode,
        "total_frames": t_len,
        "dims": selected_dims,
        "channel_names": names[:dim],
        "gripper_dim": grip_dim,
        "frame_indices": [int(i) for i in pick.tolist()],
        "points": points,
        "gripper": grip_list,
        "jump_frames": sorted(jump_set),
        "bounds": {
            "min": [round(float(v), 4) for v in mins.tolist()],
            "max": [round(float(v), 4) for v in maxs.tolist()],
        },
    }
