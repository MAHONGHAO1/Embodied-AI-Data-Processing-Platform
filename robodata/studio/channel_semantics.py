"""Semantic channel classification and geometry-aware interpolation for robotics trajectories.

Handles SO(3) quaternions (hemisphere sign alignment + SLERP), Euler angles
(phase unwrapping across +-pi + shortest-arc midpoint), and binary/discrete
channels (no fabricated half-open linear midpoints).
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

_QUAT_AXIS_RE = re.compile(r"(?:^|[._/\-])(?:q|quat[._\-]?|rot[._\-]?)?([xyzw])$", re.IGNORECASE)
_QUAT_GROUP_HINT_RE = re.compile(r"(?:quat|orientation|rot)", re.IGNORECASE)
_EULER_RE = re.compile(r"(?:^|[._/\-])(roll|pitch|yaw|rx|ry|rz|euler[._\-]?[xyz0-2]?)(?:$|[._/\-])", re.IGNORECASE)
_DISCRETE_NAME_RE = re.compile(r"(?:gripper|finger|jaw|claw|button|switch|flag|binary|open|close)", re.IGNORECASE)


def wrap_to_pi(angle: np.ndarray | float) -> np.ndarray | float:
    """Wrap radian angle(s) into (-pi, pi]."""
    return (angle + np.pi) % (2.0 * np.pi) - np.pi


def slerp_midpoint(q0: np.ndarray, q1: np.ndarray) -> np.ndarray | None:
    """Compute unit-norm shortest-path SO(3) spherical linear interpolation midpoint."""
    a = np.asarray(q0, dtype=np.float64)
    b = np.asarray(q1, dtype=np.float64)
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if not (math.isfinite(na) and math.isfinite(nb)) or na < 1e-6 or nb < 1e-6:
        return None
    a = a / na
    b = b / nb
    dot = float(np.dot(a, b))
    if dot < 0.0:
        b = -b
        dot = -dot
    dot = max(-1.0, min(1.0, dot))
    if dot > 0.9995:
        mid = a + b
        nm = float(np.linalg.norm(mid))
        return (mid / nm) if nm > 1e-8 else a
    theta = math.acos(dot)
    sin_t = math.sin(theta)
    if abs(sin_t) < 1e-8:
        return a
    w = math.sin(0.5 * theta) / sin_t
    mid = w * a + w * b
    nm = float(np.linalg.norm(mid))
    return (mid / nm) if nm > 1e-8 else a


def _is_quat_quad(names: list[str], start: int, mat: np.ndarray) -> bool:
    if start + 4 > mat.shape[1] or start + 4 > len(names):
        return False
    slice_names = [str(names[start + k]).strip() for k in range(4)]
    axes: list[str] = []
    has_quat_hint = False
    for nm in slice_names:
        m = _QUAT_AXIS_RE.search(nm)
        if m:
            axes.append(m.group(1).lower())
        if _QUAT_GROUP_HINT_RE.search(nm):
            has_quat_hint = True
    is_named_quat = (axes in (["x", "y", "z", "w"], ["w", "x", "y", "z"])) or (
        has_quat_hint and len(axes) == 4 and set(axes) == {"x", "y", "z", "w"}
    )
    if not is_named_quat:
        return False
    norms = np.linalg.norm(mat[:, start : start + 4].astype(np.float64), axis=1)
    finite_norms = norms[np.isfinite(norms)]
    if finite_norms.size == 0:
        return False
    med_norm = float(np.median(finite_norms))
    return 0.85 <= med_norm <= 1.15


def classify_channels(
    matrix: np.ndarray,
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Classify trajectory columns into quaternion 4-tuples, Euler angles, and discrete/binary dims."""
    n_rows, n_dims = (int(matrix.shape[0]), int(matrix.shape[1])) if matrix.ndim == 2 else (0, 0)
    names = [str(x) for x in (feature_names or [])]
    quat_groups: list[tuple[int, int, int, int]] = []
    quat_dims: set[int] = set()
    euler_dims: set[int] = set()
    discrete_dims: set[int] = set()

    if n_rows < 3 or n_dims <= 0:
        return {"quat_groups": quat_groups, "quat_dims": quat_dims, "euler_dims": euler_dims, "discrete_dims": discrete_dims}

    # 1. Detect unit quaternion 4-tuples
    i = 0
    while i + 4 <= n_dims:
        if names and _is_quat_quad(names, i, matrix):
            group = (i, i + 1, i + 2, i + 3)
            quat_groups.append(group)
            quat_dims.update(group)
            i += 4
        else:
            i += 1

    # 2. Detect Euler radian channels and binary/discrete channels
    for d in range(n_dims):
        if d in quat_dims:
            continue
        col = matrix[:, d].astype(np.float64, copy=False)
        finite = col[np.isfinite(col)]
        if finite.size < 3:
            continue
        name = names[d] if d < len(names) else ""
        if name and _EULER_RE.search(name):
            if float(np.min(finite)) >= -(2.0 * np.pi + 0.25) and float(np.max(finite)) <= (2.0 * np.pi + 0.25):
                euler_dims.add(d)
                continue
        if n_rows >= 5:
            uniq = np.unique(np.round(finite, 4))
            if uniq.size == 2 and (not name or _DISCRETE_NAME_RE.search(name) or set(uniq.tolist()).issubset({0.0, 1.0, -1.0})):
                discrete_dims.add(d)

    return {
        "quat_groups": quat_groups,
        "quat_dims": quat_dims,
        "euler_dims": euler_dims,
        "discrete_dims": discrete_dims,
    }


def align_quaternion_signs(q_seq: np.ndarray) -> np.ndarray:
    """Align consecutive quaternion hemisphere signs so q and -q double-cover flips don't look like jumps."""
    out = np.array(q_seq, dtype=np.float64, copy=True)
    for t in range(1, out.shape[0]):
        if float(np.dot(out[t], out[t - 1])) < 0.0:
            out[t] = -out[t]
    return out


def compute_semantic_diffs_and_bridge(
    matrix: np.ndarray,
    semantics: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """Compute step diffs (n-1, D) and 2-step bridge (n-2, D) respecting SO(3) & +-pi topology."""
    mat64 = np.asarray(matrix, dtype=np.float64)
    diffs = np.abs(np.diff(mat64, axis=0))
    bridge = np.abs(mat64[2:] - mat64[:-2])

    for group in semantics.get("quat_groups") or ():
        idx = list(group)
        aligned = align_quaternion_signs(mat64[:, idx])
        diffs[:, idx] = np.abs(np.diff(aligned, axis=0))
        bridge[:, idx] = np.abs(aligned[2:] - aligned[:-2])

    for d in semantics.get("euler_dims") or ():
        col = mat64[:, d]
        diffs[:, d] = np.abs(wrap_to_pi(np.diff(col)))
        bridge[:, d] = np.abs(wrap_to_pi(col[2:] - col[:-2]))

    return diffs, bridge


def interpolate_semantic_frame(
    orig: np.ndarray,
    frame: int,
    dims: list[int],
    semantics: dict[str, Any],
) -> dict[int, float]:
    """Compute geometry-safe repaired values at `frame` for the requested channel indices."""
    out: dict[int, float] = {}
    dim_set = {d for d in dims if 0 <= d < orig.shape[1]}
    if not dim_set or frame <= 0 or frame >= orig.shape[0] - 1:
        return out

    handled: set[int] = set()
    for group in semantics.get("quat_groups") or ():
        if any(g in dim_set for g in group):
            idx = list(group)
            mid_q = slerp_midpoint(orig[frame - 1, idx], orig[frame + 1, idx])
            if mid_q is not None:
                for k, d in enumerate(group):
                    out[d] = float(mid_q[k])
            handled.update(group)

    euler_dims: set[int] = semantics.get("euler_dims") or set()
    discrete_dims: set[int] = semantics.get("discrete_dims") or set()

    for d in sorted(dim_set - handled):
        prev_v = float(orig[frame - 1, d])
        next_v = float(orig[frame + 1, d])
        if not (math.isfinite(prev_v) and math.isfinite(next_v)):
            continue
        if d in discrete_dims:
            # Only snap isolated glitches when both neighbors agree; never invent half-open states!
            if abs(prev_v - next_v) <= 1e-4:
                out[d] = prev_v
            continue
        if d in euler_dims:
            delta = float(wrap_to_pi(next_v - prev_v))
            out[d] = float(wrap_to_pi(prev_v + 0.5 * delta))
            continue
        out[d] = 0.5 * (prev_v + next_v)

    return out
