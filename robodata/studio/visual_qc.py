"""Pure-NumPy visual usability QC (blur, exposure, occlusion/flash) and on-demand deep visual scan.

Zero OpenCV dependency: operates directly on 320x180 grayscale arrays extracted during
Stage-2 keyframe sampling (or sequential 1.5-2 fps PyAV decoding in on-demand deep mode).
"""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

import av
import numpy as np
from PIL import Image

from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)

VISUAL_RULE_LABELS: dict[str, str] = {
    "visual_blur": "画面运动模糊或失焦",
    "visual_exposure": "画面严重过曝或欠曝",
    "visual_occlusion_or_flash": "镜头遮挡或光照骤变",
}

_VISUAL_WIDTH = 320
_VISUAL_HEIGHT = 180


def downsample_gray_64x36(gray: np.ndarray) -> np.ndarray:
    """Fast area-like stride downsample of a 2D float32 gray image to ~64x36 for freeze/blackout."""
    h, w = gray.shape[:2]
    if h <= 40 and w <= 72:
        return gray
    y_idx = np.linspace(0, h - 1, 36).astype(int)
    x_idx = np.linspace(0, w - 1, 64).astype(int)
    return gray[np.ix_(y_idx, x_idx)]


def compute_frame_visual_metrics(gray: np.ndarray) -> dict[str, float | bool]:
    """Compute Laplacian sharpness, exposure ratios, and luminance stats on a 2D gray float32 frame."""
    arr = gray.astype(np.float32, copy=False)
    mean_luma = float(np.mean(arr))
    std_luma = float(np.std(arr))
    is_blackout = mean_luma < 6.0 and std_luma < 3.0
    over_ratio = float(np.mean(arr >= 248.0))
    under_ratio = float(np.mean(arr <= 10.0))

    if arr.shape[0] >= 3 and arr.shape[1] >= 3:
        lap = (
            -4.0 * arr[1:-1, 1:-1]
            + arr[:-2, 1:-1]
            + arr[2:, 1:-1]
            + arr[1:-1, :-2]
            + arr[1:-1, 2:]
        )
        sharpness = float(np.var(lap))
    else:
        sharpness = 0.0

    return {
        "mean_luma": round(mean_luma, 2),
        "std_luma": round(std_luma, 2),
        "sharpness": round(sharpness, 2),
        "over_ratio": round(over_ratio, 4),
        "under_ratio": round(under_ratio, 4),
        "is_blackout": is_blackout,
    }


def _profile_visual_thresholds(profile: str) -> dict[str, float]:
    prof = str(profile or "balanced").strip().lower()
    if prof == "strict":
        return {"abs_blur": 22.0, "rel_blur": 0.28, "over": 0.32, "under": 0.55, "luma_jump": 45.0}
    if prof == "relaxed":
        return {"abs_blur": 8.0, "rel_blur": 0.16, "over": 0.52, "under": 0.75, "luma_jump": 68.0}
    return {"abs_blur": 14.0, "rel_blur": 0.22, "over": 0.42, "under": 0.65, "luma_jump": 55.0}


def evaluate_visual_sequence(
    sampled: list[tuple[int, np.ndarray]],
    *,
    camera_name: str,
    fps: float,
    profile: str = "balanced",
) -> dict[str, Any]:
    """Evaluate blur, exposure, and occlusion/flash over a sequence of (frame_idx, gray_320x180)."""
    empty = {
        "issues": [],
        "blur_frames": [],
        "exposure_frames": [],
        "occlusion_frames": [],
        "sharpness_median": None,
        "timeline": [],
    }
    if not sampled:
        return empty

    th = _profile_visual_thresholds(profile)
    safe_fps = max(1.0, float(fps or 30.0))
    timeline: list[dict[str, Any]] = []
    for f_idx, gray in sampled:
        m = compute_frame_visual_metrics(gray)
        timeline.append({
            "frame_index": int(f_idx),
            "timestamp": round(float(f_idx / safe_fps), 3),
            **m,
            "flags": [],
        })

    non_black = [row for row in timeline if not row["is_blackout"]]
    if not non_black:
        return {**empty, "timeline": timeline}

    sharp_vals = np.asarray([float(r["sharpness"]) for r in non_black], dtype=np.float64)
    std_vals = np.asarray([float(r["std_luma"]) for r in non_black], dtype=np.float64)
    med_sharp = float(np.median(sharp_vals))
    p75_sharp = float(np.percentile(sharp_vals, 75))
    med_std = float(np.median(std_vals))

    blur_frames: list[int] = []
    sudden_blur_frames: list[int] = []
    exposure_frames: list[int] = []
    occlusion_frames: list[int] = []

    for i, row in enumerate(non_black):
        f_idx = int(row["frame_index"])
        sh = float(row["sharpness"])
        ov = float(row["over_ratio"])
        un = float(row["under_ratio"])
        luma = float(row["mean_luma"])
        std_l = float(row["std_luma"])

        if std_l >= 8.0 and sh < th["abs_blur"]:
            blur_frames.append(f_idx)
            row["flags"].append("blur")
        elif p75_sharp >= 35.0 and sh < p75_sharp * th["rel_blur"]:
            sudden_blur_frames.append(f_idx)
            row["flags"].append("blur")

        if ov >= th["over"] or (un >= th["under"] and luma < 32.0):
            exposure_frames.append(f_idx)
            row["flags"].append("overexposed" if ov >= th["over"] else "underexposed")

        if i > 0:
            prev = non_black[i - 1]
            luma_delta = abs(luma - float(prev["mean_luma"]))
            sharp_collapsed = med_sharp >= 40.0 and sh < med_sharp * 0.25 and std_l < med_std * 0.45
            if luma_delta >= th["luma_jump"] or (sharp_collapsed and luma_delta >= 20.0):
                occlusion_frames.append(f_idx)
                row["flags"].append("occlusion_or_flash")

    issues: list[dict[str, Any]] = []
    min_persist = max(2, int(len(non_black) * 0.35))
    all_blur = sorted(set(blur_frames + sudden_blur_frames))
    if len(blur_frames) >= min_persist or len(sudden_blur_frames) >= 2:
        first_f = all_blur[0]
        issues.append({
            "rule": "visual_blur",
            "label": VISUAL_RULE_LABELS["visual_blur"],
            "severity": "warning",
            "message": f"相机 {camera_name} 检测到画面模糊/失焦（命中 {len(all_blur)}/{len(non_black)} 帧，中位锐度 {med_sharp:.1f}）",
            "frame_index": first_f,
            "timestamp": round(float(first_f / safe_fps), 4),
            "evidence": {"camera": camera_name, "frames": all_blur[:16], "sharpness_median": round(med_sharp, 2)},
        })
    else:
        all_blur = []

    if len(exposure_frames) >= min_persist:
        first_e = exposure_frames[0]
        issues.append({
            "rule": "visual_exposure",
            "label": VISUAL_RULE_LABELS["visual_exposure"],
            "severity": "warning",
            "message": f"相机 {camera_name} 存在严重过曝或欠曝（命中 {len(exposure_frames)}/{len(non_black)} 帧，首个在第 {first_e} 帧）",
            "frame_index": first_e,
            "timestamp": round(float(first_e / safe_fps), 4),
            "evidence": {"camera": camera_name, "frames": exposure_frames[:16]},
        })
    else:
        exposure_frames = []

    if occlusion_frames:
        first_o = occlusion_frames[0]
        issues.append({
            "rule": "visual_occlusion_or_flash",
            "label": VISUAL_RULE_LABELS["visual_occlusion_or_flash"],
            "severity": "warning",
            "message": f"相机 {camera_name} 疑似瞬间镜头遮挡或光照骤变（命中 {len(occlusion_frames)} 处，首个在第 {first_o} 帧）",
            "frame_index": first_o,
            "timestamp": round(float(first_o / safe_fps), 4),
            "evidence": {"camera": camera_name, "frames": occlusion_frames[:16]},
        })

    return {
        "issues": issues,
        "blur_frames": all_blur,
        "exposure_frames": exposure_frames,
        "occlusion_frames": occlusion_frames,
        "sharpness_median": round(med_sharp, 2),
        "timeline": timeline,
    }


def _decode_video_dense_gray(
    video_path: Path,
    *,
    fps: float,
    segment_start: float,
    segment_end: float | None,
    expected_frames: int,
    sample_fps: float,
    max_samples: int,
) -> list[tuple[int, np.ndarray]]:
    """Sequentially decode one episode video segment at `sample_fps` (much faster than seeking)."""
    resolved = Path(video_path).resolve()
    if not resolved.is_file():
        return []
    safe_fps = max(1.0, float(fps or 30.0))
    step_s = 1.0 / max(0.5, float(sample_fps))
    sampled: list[tuple[int, np.ndarray]] = []
    next_ts = segment_start
    end_limit = segment_end if (segment_end is not None and segment_end > segment_start) else None
    try:
        with av.open(str(resolved)) as container:
            if not container.streams.video:
                return []
            stream = container.streams.video[0]
            tb = float(stream.time_base) if stream.time_base else (1.0 / safe_fps)
            if segment_start > 0.1:
                try:
                    container.seek(int(max(0.0, segment_start - 0.1) / tb), stream=stream, backward=True, any_frame=False)
                except av.error.FFmpegError:
                    container.seek(0, stream=stream)
            for frame in container.decode(stream):
                pts_s = float(frame.pts * stream.time_base) if (frame.pts is not None and stream.time_base) else next_ts
                if pts_s < segment_start - 1e-3:
                    continue
                if end_limit is not None and pts_s > end_limit + 1e-3:
                    break
                if pts_s + 1e-4 < next_ts:
                    continue
                rel_f = int(round((pts_s - segment_start) * safe_fps))
                if expected_frames > 0:
                    rel_f = max(0, min(expected_frames - 1, rel_f))
                gray = frame.reformat(width=_VISUAL_WIDTH, height=_VISUAL_HEIGHT, format="gray").to_ndarray()
                sampled.append((rel_f, gray.astype(np.float32)))
                next_ts = pts_s + step_s
                if len(sampled) >= max_samples:
                    break
    except av.error.FFmpegError:
        return sampled
    return sampled


def _sample_provider_dense_gray(
    provider: Any,
    *,
    fps: float,
    sample_fps: float,
    max_samples: int,
) -> list[tuple[int, np.ndarray]]:
    total = int(getattr(provider, "frame_count", 0) or 0)
    if total <= 0:
        return []
    safe_fps = max(1.0, float(fps or 30.0))
    stride = max(1, int(round(safe_fps / max(0.5, float(sample_fps)))))
    indices = list(range(0, total, stride))
    if len(indices) > max_samples:
        indices = np.linspace(0, total - 1, max_samples, dtype=int).tolist()
    sampled: list[tuple[int, np.ndarray]] = []
    for idx in indices:
        try:
            rgb = provider.get_rgb(int(idx))
            gray = np.asarray(
                Image.fromarray(rgb, mode="RGB").resize((_VISUAL_WIDTH, _VISUAL_HEIGHT)).convert("L"),
                dtype=np.float32,
            )
            sampled.append((int(idx), gray))
        except Exception as exc:
            logger.debug("Dense visual frame decode skipped at %s: %s", idx, exc)
            continue
    return sampled


def run_deep_visual_audit_episode(
    *,
    cameras: list[str],
    media_kind: str,
    cam_paths: dict[str, Path],
    cam_segments: dict[str, dict[str, Any]],
    frame_providers: dict[str, Any],
    expected_frames: int,
    fps: float,
    sample_fps: float = 2.0,
    max_samples_per_cam: int = 120,
    profile: str = "balanced",
) -> dict[str, Any]:
    """Run on-demand 1-2 fps dense visual audit across all cameras of a single episode."""
    t0 = time.perf_counter()
    per_camera: dict[str, Any] = {}
    all_issues: list[dict[str, Any]] = []
    all_blur: list[int] = []
    all_exposure: list[int] = []
    all_occlusion: list[int] = []
    sharpness_vals: list[float] = []

    for cam in cameras:
        if media_kind == "frames":
            provider = frame_providers.get(cam)
            sampled = (
                _sample_provider_dense_gray(provider, fps=fps, sample_fps=sample_fps, max_samples=max_samples_per_cam)
                if provider is not None
                else []
            )
        else:
            vpath = cam_paths.get(cam)
            seg = cam_segments.get(cam) or {}
            sampled = (
                _decode_video_dense_gray(
                    vpath,
                    fps=fps,
                    segment_start=float(seg.get("from_timestamp") or 0.0),
                    segment_end=float(seg["to_timestamp"]) if seg.get("to_timestamp") is not None else None,
                    expected_frames=expected_frames,
                    sample_fps=sample_fps,
                    max_samples=max_samples_per_cam,
                )
                if vpath is not None
                else []
            )
        res = evaluate_visual_sequence(sampled, camera_name=cam, fps=fps, profile=profile)
        per_camera[cam] = {
            "sampled_frames": len(sampled),
            "sharpness_median": res["sharpness_median"],
            "blur_frames": res["blur_frames"],
            "exposure_frames": res["exposure_frames"],
            "occlusion_frames": res["occlusion_frames"],
            "timeline": res["timeline"],
        }
        all_issues.extend(res["issues"])
        all_blur.extend(res["blur_frames"])
        all_exposure.extend(res["exposure_frames"])
        all_occlusion.extend(res["occlusion_frames"])
        if res["sharpness_median"] is not None:
            sharpness_vals.append(float(res["sharpness_median"]))

    return {
        "sample_fps": float(sample_fps),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "issues": all_issues,
        "blur_frames": sorted(set(all_blur)),
        "exposure_frames": sorted(set(all_exposure)),
        "occlusion_frames": sorted(set(all_occlusion)),
        "sharpness_median": round(float(np.median(sharpness_vals)), 2) if sharpness_vals else None,
        "cameras": per_camera,
    }
