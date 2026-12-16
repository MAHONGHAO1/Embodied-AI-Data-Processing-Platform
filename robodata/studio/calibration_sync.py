"""Read-only calibration & multi-stream time-sync sidecar inspection, 3D frustums, and export preservation."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
from typing import Any

import numpy as np


def load_calibration_json(root_path: Path | None) -> dict[str, Any] | None:
    """Read optional meta/calibration.json without mutating source dataset files."""
    if root_path is None:
        return None
    cal_path = Path(root_path) / "meta" / "calibration.json"
    if not cal_path.is_file():
        return None
    try:
        data = json.loads(cal_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load_sync_audit_map(root_path: Path | None) -> dict[int, dict[str, Any]]:
    """Read optional meta/sync_audit.jsonl keyed by episode_index."""
    if root_path is None:
        return {}
    audit_path = Path(root_path) / "meta" / "sync_audit.jsonl"
    if not audit_path.is_file():
        return {}
    result: dict[int, dict[str, Any]] = {}
    try:
        for line in audit_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if isinstance(item, dict) and "episode_index" in item:
                result[int(item["episode_index"])] = item
    except (OSError, ValueError, TypeError):
        return result
    return result


def summarize_calibration_and_sync(root_path: Path | None) -> dict[str, Any]:
    """Build compact dataset-level calibration and time-sync audit summary."""
    cal = load_calibration_json(root_path)
    sync_map = load_sync_audit_map(root_path)

    cam_rows: list[dict[str, Any]] = []
    if isinstance(cal, dict) and isinstance(cal.get("cameras"), dict):
        for cam_key, spec in cal["cameras"].items():
            if not isinstance(spec, dict):
                continue
            cam_rows.append({
                "camera": str(cam_key),
                "short_name": str(cam_key).split(".")[-1],
                "mount_type": str(spec.get("mount_type") or "eye_to_hand"),
                "parent_frame": str(spec.get("parent_frame") or "base"),
                "width": int(spec.get("width") or 0),
                "height": int(spec.get("height") or 0),
                "reprojection_error_px": round(float(spec.get("reprojection_error_px") or 0.0), 4),
            })

    degraded_eps: list[int] = []
    stale_eps: list[int] = []
    max_skew: float | None = None
    for ep_idx, row in sorted(sync_map.items()):
        skew = float(row.get("max_skew_ms") or 0.0)
        if math.isfinite(skew):
            max_skew = skew if max_skew is None else max(max_skew, skew)
        if int(row.get("degraded_frames") or 0) > 0:
            degraded_eps.append(ep_idx)
        if int(row.get("stale_frames") or 0) > 0:
            stale_eps.append(ep_idx)

    source = str(cal.get("source") or "") if isinstance(cal, dict) else None
    return {
        "has_calibration": bool(cal is not None and len(cam_rows) > 0),
        "calibration_source": source or None,
        "robot_type": str(cal.get("robot_type") or "") if isinstance(cal, dict) else None,
        "camera_count": len(cam_rows),
        "cameras": cam_rows,
        "has_sync_audit": len(sync_map) > 0,
        "sync_episodes_audited": len(sync_map),
        "max_skew_ms": round(max_skew, 3) if max_skew is not None else None,
        "degraded_episode_indices": degraded_eps,
        "stale_episode_indices": stale_eps,
    }


def _mj_to_three_xyz(pt: np.ndarray) -> list[float]:
    return [round(float(pt[0]), 4), round(float(pt[2]), 4), round(float(-pt[1]), 4)]


def build_camera_frustums_3d(cal_dict: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Build normalized Three.js frustum wireframes (apex + 4 far-plane corners) from calibration.json."""
    if not isinstance(cal_dict, dict):
        return []
    cameras = cal_dict.get("cameras")
    if not isinstance(cameras, dict) or not cameras:
        return []

    raw_items: list[tuple[str, dict[str, Any], np.ndarray, list[np.ndarray]]] = []
    all_pts: list[np.ndarray] = []

    for cam_key, spec in cameras.items():
        if not isinstance(spec, dict):
            continue
        t_mat = np.asarray(spec.get("extrinsics_4x4", []), dtype=np.float64)
        if t_mat.shape != (4, 4) or not np.all(np.isfinite(t_mat)):
            continue
        mount = str(spec.get("mount_type") or "eye_to_hand")
        fovy_deg = float(spec.get("fovy_deg") or 48.0)
        w = max(1.0, float(spec.get("width") or 320.0))
        h = max(1.0, float(spec.get("height") or 240.0))
        depth = 0.16 if mount == "eye_in_hand" else 0.26
        half_h = math.tan(math.radians(max(15.0, min(110.0, fovy_deg)) * 0.5)) * depth
        half_w = half_h * (w / h)

        rot = t_mat[:3, :3]
        trans = t_mat[:3, 3]
        if mount == "eye_in_hand":
            # Place eye-in-hand nominal preview above origin offset by T_ee_cam translation
            apex = np.array([0.35 + trans[0], trans[1], 0.32 + abs(trans[2]) * 0.5], dtype=np.float64)
            corners = [
                apex + np.array([-half_w, -half_h, -depth]),
                apex + np.array([half_w, -half_h, -depth]),
                apex + np.array([half_w, half_h, -depth]),
                apex + np.array([-half_w, half_h, -depth]),
            ]
        else:
            apex = trans.copy()
            cv_corners = [
                np.array([-half_w, -half_h, depth]),
                np.array([half_w, -half_h, depth]),
                np.array([half_w, half_h, depth]),
                np.array([-half_w, half_h, depth]),
            ]
            corners = [rot @ c + trans for c in cv_corners]
        raw_items.append((str(cam_key), spec, apex, corners))
        all_pts.append(apex)
        all_pts.extend(corners)

    if not raw_items:
        return []

    stacked = np.vstack(all_pts)
    center = stacked.mean(axis=0)
    span = float(np.max(np.abs(stacked - center)))
    scale = 0.85 / max(span, 0.35)

    out: list[dict[str, Any]] = []
    for cam_key, spec, apex, corners in raw_items:
        apex_n = (apex - center) * scale
        corners_n = [(c - center) * scale for c in corners]
        out.append({
            "camera": cam_key,
            "short_name": cam_key.split(".")[-1],
            "mount_type": str(spec.get("mount_type") or "eye_to_hand"),
            "parent_frame": str(spec.get("parent_frame") or "base"),
            "reprojection_error_px": round(float(spec.get("reprojection_error_px") or 0.0), 4),
            "apex": _mj_to_three_xyz(apex_n),
            "corners": [_mj_to_three_xyz(c) for c in corners_n],
        })
    return out


def copy_calibration_sync_sidecars(
    source_root: Path | None,
    target_root: Path,
    kept_episode_pairs: list[tuple[int, int]] | None = None,
) -> dict[str, bool]:
    """Preserve meta/calibration.json and remapped meta/sync_audit.jsonl during dataset export."""
    preserved = {"calibration": False, "sync_audit": False}
    if source_root is None:
        return preserved
    src_meta = Path(source_root) / "meta"
    dst_meta = Path(target_root) / "meta"
    dst_meta.mkdir(parents=True, exist_ok=True)

    src_cal = src_meta / "calibration.json"
    if src_cal.is_file():
        shutil.copy2(src_cal, dst_meta / "calibration.json")
        preserved["calibration"] = True

    sync_map = load_sync_audit_map(source_root)
    if sync_map:
        rows: list[dict[str, Any]] = []
        if kept_episode_pairs is not None:
            for old_idx, new_idx in kept_episode_pairs:
                if old_idx in sync_map:
                    entry = dict(sync_map[old_idx])
                    if old_idx != new_idx:
                        entry["source_episode_index"] = old_idx
                    entry["episode_index"] = new_idx
                    rows.append(entry)
        else:
            for ep_idx in sorted(sync_map):
                rows.append(dict(sync_map[ep_idx]))
        if rows:
            (dst_meta / "sync_audit.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False, allow_nan=False) for r in rows) + "\n",
                encoding="utf-8",
            )
            preserved["sync_audit"] = True
    return preserved
