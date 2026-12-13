"""Semantic channel classification and geometry-aware interpolation for robotics trajectories.

Handles SO(3) quaternions (hemisphere sign alignment + SLERP), Euler angles
(phase unwrapping across +-pi + shortest-arc midpoint), and binary/discrete
channels (no fabricated half-open linear midpoints).
"""

from __future__ import annotations

from functools import lru_cache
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


def fast_percentiles_pair(arr: np.ndarray, q_lo: float, q_hi: float) -> tuple[np.ndarray, np.ndarray]:
    """Single-sort O(N log N) column percentiles matching `np.percentile(arr, (q_lo, q_hi), axis=0)` without _ureduce overhead."""
    s = np.sort(arr, axis=0)
    nm1 = s.shape[0] - 1
    v0 = (q_lo * 0.01) * nm1
    i0 = int(v0)
    f0 = v0 - i0
    p_lo = s[i0] if f0 == 0.0 else (s[i0] + f0 * (s[i0 + 1] - s[i0]))

    v1 = (q_hi * 0.01) * nm1
    i1 = int(v1)
    f1 = v1 - i1
    p_hi = s[i1] if f1 == 0.0 else (s[i1] + f1 * (s[i1 + 1] - s[i1]))
    return p_lo, p_hi


def fast_percentile_single(arr: np.ndarray, q: float) -> np.ndarray | float:
    """Single-sort percentile along axis=0 matching `np.percentile(arr, q, axis=0)`."""
    s = np.sort(arr, axis=0)
    nm1 = s.shape[0] - 1
    v = (q * 0.01) * nm1
    idx = int(v)
    frac = v - idx
    res = s[idx] if frac == 0.0 else (s[idx] + frac * (s[idx + 1] - s[idx]))
    return float(res) if arr.ndim == 1 else res


@lru_cache(maxsize=64)
def _cached_name_hints(
    names: tuple[str, ...],
    n_dims: int,
) -> tuple[tuple[int, ...], frozenset[int], frozenset[int]]:
    """Pre-parse regex hints per schema tuple once per dataset instead of per episode."""
    quat_starts: list[int] = []
    if names:
        for start in range(max(0, min(n_dims, len(names)) - 3)):
            slice_names = [names[start + k].strip() for k in range(4)]
            axes: list[str] = []
            has_hint = False
            for nm in slice_names:
                m = _QUAT_AXIS_RE.search(nm)
                if m:
                    axes.append(m.group(1).lower())
                if _QUAT_GROUP_HINT_RE.search(nm):
                    has_hint = True
            if (axes in (["x", "y", "z", "w"], ["w", "x", "y", "z"])) or (
                has_hint and len(axes) == 4 and set(axes) == {"x", "y", "z", "w"}
            ):
                quat_starts.append(start)

    euler_named = frozenset(
        d for d in range(min(n_dims, len(names))) if names[d] and _EULER_RE.search(names[d])
    )
    discrete_named = frozenset(
        d for d in range(n_dims) if d >= len(names) or not names[d] or _DISCRETE_NAME_RE.search(names[d])
    )
    return tuple(quat_starts), euler_named, discrete_named


def _classify_finite_dims(
    matrix: np.ndarray,
    n_rows: int,
    n_dims: int,
    quat_dims: set[int],
    euler_named: frozenset[int],
    discrete_named: frozenset[int],
) -> tuple[set[int], set[int]]:
    euler_dims: set[int] = set()
    discrete_dims: set[int] = set()
    for d in euler_named:
        if d not in quat_dims:
            col = matrix[:, d]
            if float(col.min()) >= -(2.0 * np.pi + 0.25) and float(col.max()) <= (2.0 * np.pi + 0.25):
                euler_dims.add(d)
    if n_rows < 5:
        return euler_dims, discrete_dims

    probe_rows = (0, 1, n_rows // 2, n_rows - 1)
    unit_set = {0.0, 1.0, -1.0}
    for d in range(n_dims):
        if d in quat_dims or d in euler_dims:
            continue
        is_named_disc = d in discrete_named
        probe_vals = {round(float(matrix[r, d]), 4) for r in probe_rows}
        if len(probe_vals) > 2 or (not is_named_disc and not probe_vals.issubset(unit_set)):
            continue
        rcol = np.round(matrix[:, d].astype(np.float64, copy=False), 4)
        v0_k = float(rcol[0])
        col_diff = rcol != v0_k
        if not bool(col_diff.any()):
            continue
        v1_k = float(rcol[int(np.argmax(col_diff))])
        if (is_named_disc or (v0_k in unit_set and v1_k in unit_set)) and bool(
            np.all((~col_diff) | (rcol == v1_k))
        ):
            discrete_dims.add(d)
    return euler_dims, discrete_dims


def _classify_nonfinite_dims(
    matrix: np.ndarray,
    n_rows: int,
    n_dims: int,
    quat_dims: set[int],
    euler_named: frozenset[int],
    discrete_named: frozenset[int],
) -> tuple[set[int], set[int]]:
    euler_dims: set[int] = set()
    discrete_dims: set[int] = set()
    for d in range(n_dims):
        if d in quat_dims:
            continue
        col = matrix[:, d].astype(np.float64, copy=False)
        finite = col[np.isfinite(col)]
        if finite.size < 3:
            continue
        if d in euler_named and float(np.min(finite)) >= -(2.0 * np.pi + 0.25) and float(np.max(finite)) <= (2.0 * np.pi + 0.25):
            euler_dims.add(d)
            continue
        if n_rows >= 5:
            rcol = np.round(finite, 4)
            v0_f = float(rcol[0])
            dmask = rcol != v0_f
            if not dmask.any():
                continue
            v1_f = float(rcol[int(np.argmax(dmask))])
            if bool(np.all((~dmask) | (rcol == v1_f))) and (d in discrete_named or {v0_f, v1_f}.issubset({0.0, 1.0, -1.0})):
                discrete_dims.add(d)
    return euler_dims, discrete_dims


def classify_channels(
    matrix: np.ndarray,
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Classify trajectory columns into quaternion 4-tuples, Euler angles, and discrete/binary dims."""
    n_rows, n_dims = (int(matrix.shape[0]), int(matrix.shape[1])) if matrix.ndim == 2 else (0, 0)
    quat_groups: list[tuple[int, int, int, int]] = []
    quat_dims: set[int] = set()
    if n_rows < 3 or n_dims <= 0:
        return {"quat_groups": quat_groups, "quat_dims": quat_dims, "euler_dims": set(), "discrete_dims": set()}

    names_tuple = tuple(str(x) for x in (feature_names or ()))
    quat_starts, euler_named, discrete_named = _cached_name_hints(names_tuple, n_dims)

    next_free = 0
    for start in quat_starts:
        if start < next_free:
            continue
        norms = np.linalg.norm(matrix[:, start : start + 4].astype(np.float64, copy=False), axis=1)
        finite_norms = norms[np.isfinite(norms)]
        if finite_norms.size > 0 and 0.85 <= float(np.median(finite_norms)) <= 1.15:
            group = (start, start + 1, start + 2, start + 3)
            quat_groups.append(group)
            quat_dims.update(group)
            next_free = start + 4

    classifier = _classify_finite_dims if bool(np.isfinite(matrix).all()) else _classify_nonfinite_dims
    euler_dims, discrete_dims = classifier(matrix, n_rows, n_dims, quat_dims, euler_named, discrete_named)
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
    diffs = np.abs(mat64[1:] - mat64[:-1])
    bridge = np.abs(mat64[2:] - mat64[:-2])

    for group in semantics.get("quat_groups") or ():
        idx = list(group)
        aligned = align_quaternion_signs(mat64[:, idx])
        diffs[:, idx] = np.abs(aligned[1:] - aligned[:-1])
        bridge[:, idx] = np.abs(aligned[2:] - aligned[:-2])

    for d in semantics.get("euler_dims") or ():
        col = mat64[:, d]
        diffs[:, d] = np.abs(wrap_to_pi(col[1:] - col[:-1]))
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
