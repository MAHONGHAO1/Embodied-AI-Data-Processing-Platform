"""Non-destructive export transform toolbox: FPS resampling, resize/crop, unit conversion, action modes & streaming frame reader."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import shlex
from typing import Any, Iterator

import av
import numpy as np
from PIL import Image

from .lerobot_stats import _finite_float_or

VALID_CROP_MODES = {"none", "center"}
VALID_UNIT_CONVERTS = {"none", "deg2rad", "rad2deg"}
VALID_ACTION_MODES = {"keep", "abs_to_delta", "delta_to_abs"}
VALID_EXPORT_FORMATS = {"lerobot_v3", "lerobot_v21", "aloha_hdf5"}


def default_transform_spec() -> dict[str, Any]:
    return {
        "target_fps": None,
        "resize_width": None,
        "resize_height": None,
        "crop_mode": "none",
        "unit_convert": "none",
        "unit_dims": None,
        "action_mode": "keep",
    }


def _parse_optional_dim(raw: Any, name: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{name} 必须是整数")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是整数") from exc
    if val < 32 or val > 3840:
        raise ValueError(f"{name} 必须在 32 到 3840 之间")
    return val - (val % 2)


def normalize_transform_spec(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a transform specification dict."""
    spec = default_transform_spec()
    if not raw:
        return spec
    if not isinstance(raw, dict):
        raise ValueError("transforms 必须是 JSON 对象")

    raw_fps = raw.get("target_fps")
    if raw_fps is not None and raw_fps != "":
        if isinstance(raw_fps, bool):
            raise ValueError("target_fps 必须是整数帧率")
        try:
            fps_val = float(raw_fps)
        except (TypeError, ValueError) as exc:
            raise ValueError("target_fps 必须是合法数字") from exc
        if not math.isfinite(fps_val) or fps_val < 1.0 or fps_val > 240.0:
            raise ValueError("target_fps 必须在 1 到 240 Hz 之间")
        if abs(fps_val - round(fps_val)) > 1e-6:
            raise ValueError("target_fps 必须是整数帧率（1–240 Hz），以确保视频与表格 PTS 零漂移")
        spec["target_fps"] = float(int(round(fps_val)))

    rw = _parse_optional_dim(raw.get("resize_width"), "resize_width")
    rh = _parse_optional_dim(raw.get("resize_height"), "resize_height")
    if (rw is None) != (rh is None):
        raise ValueError("缩放宽度 resize_width 和高度 resize_height 必须同时填写或同时留空")
    spec["resize_width"] = rw
    spec["resize_height"] = rh

    crop_mode = str(raw.get("crop_mode") or "none").strip().lower()
    if crop_mode not in VALID_CROP_MODES:
        raise ValueError("crop_mode 必须是 none 或 center")
    spec["crop_mode"] = crop_mode if (rw is not None and rh is not None) else "none"

    unit_convert = str(raw.get("unit_convert") or "none").strip().lower()
    if unit_convert not in VALID_UNIT_CONVERTS:
        raise ValueError("unit_convert 必须是 none、deg2rad 或 rad2deg")
    spec["unit_convert"] = unit_convert

    raw_dims = raw.get("unit_dims")
    if raw_dims is not None:
        if not isinstance(raw_dims, list):
            raise ValueError("unit_dims 必须是整数下标列表")
        dims: list[int] = []
        for d in raw_dims:
            if isinstance(d, bool):
                raise ValueError("unit_dims 元素必须是非负整数")
            di = int(d)
            if di < 0:
                raise ValueError("unit_dims 元素必须是非负整数")
            if di not in dims:
                dims.append(di)
        spec["unit_dims"] = sorted(dims)

    action_mode = str(raw.get("action_mode") or "keep").strip().lower()
    if action_mode not in VALID_ACTION_MODES:
        raise ValueError("action_mode 必须是 keep、abs_to_delta 或 delta_to_abs")
    spec["action_mode"] = action_mode
    return spec


def has_video_transform(spec: dict[str, Any], src_fps: float) -> bool:
    if spec.get("resize_width") and spec.get("resize_height"):
        return True
    tfps = spec.get("target_fps")
    if tfps is not None and abs(float(tfps) - float(src_fps)) > 1e-3:
        return True
    return False


def has_any_transform(spec: dict[str, Any], src_fps: float) -> bool:
    unit_dims = spec.get("unit_dims")
    unit_active = spec.get("unit_convert", "none") != "none" and (unit_dims is None or len(unit_dims) > 0)
    return (
        has_video_transform(spec, src_fps)
        or unit_active
        or spec.get("action_mode", "keep") != "keep"
    )


def resample_indices(seg_len: int, src_fps: float, target_fps: float | None) -> np.ndarray:
    """Compute monotonic source-frame index mapping from src_fps to target_fps."""
    if seg_len <= 0:
        return np.zeros(0, dtype=np.int64)
    if target_fps is None or abs(float(target_fps) - float(src_fps)) <= 1e-3:
        return np.arange(seg_len, dtype=np.int64)
    ratio = float(src_fps) / max(float(target_fps), 1e-3)
    out_len = max(1, int(round(seg_len * (float(target_fps) / max(float(src_fps), 1e-3)))))
    idx = np.round(np.arange(out_len, dtype=np.float64) * ratio).astype(np.int64)
    return np.clip(idx, 0, seg_len - 1)


def transform_tabular_arrays(
    state: np.ndarray,
    action: np.ndarray,
    spec: dict[str, Any],
    *,
    pick_indices: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply unit conversion, delta/abs action conversion (with correct resampling order), and optional pick_indices."""
    st = np.array(state, dtype=np.float64, copy=True)
    ac = np.array(action, dtype=np.float64, copy=True)
    amode = spec.get("action_mode", "keep")

    # Integrate delta->abs BEFORE subsampling so intermediate delta steps are never dropped
    if amode == "delta_to_abs" and ac.shape[0] > 0:
        cum = np.cumsum(ac, axis=0)
        if st.shape[0] > 0 and st.shape[1] == ac.shape[1]:
            cum = cum + st[0:1, :]
        ac = cum

    if pick_indices is not None:
        st = st[pick_indices]
        ac = ac[pick_indices]

    unit = spec.get("unit_convert", "none")
    if unit in {"deg2rad", "rad2deg"}:
        factor = (math.pi / 180.0) if unit == "deg2rad" else (180.0 / math.pi)
        dims = spec.get("unit_dims")
        if dims is None:
            st *= factor
            ac *= factor
        else:
            for d in dims:
                if d < st.shape[1]:
                    st[:, d] *= factor
                if d < ac.shape[1]:
                    ac[:, d] *= factor

    # Compute abs->delta AFTER subsampling so deltas match the resampled step size
    if amode == "abs_to_delta" and ac.shape[0] > 0:
        delta = np.zeros_like(ac)
        if ac.shape[0] > 1:
            delta[1:] = ac[1:] - ac[:-1]
        ac = delta

    return np.ascontiguousarray(st, dtype=np.float32), np.ascontiguousarray(ac, dtype=np.float32)


def transform_rgb_frame(
    rgb: np.ndarray,
    spec: dict[str, Any],
    *,
    force_dims: tuple[int, int] | None = None,
) -> np.ndarray:
    """Resize and optionally center-crop an (H, W, 3) uint8 RGB frame safely."""
    rw = spec.get("resize_width")
    rh = spec.get("resize_height")
    if rw and rh:
        tw, th = int(rw), int(rh)
        crop_mode = spec.get("crop_mode", "none")
    elif force_dims is not None:
        tw, th = int(force_dims[0]), int(force_dims[1])
        crop_mode = "none"
    else:
        return rgb

    h, w = rgb.shape[:2]
    if w == tw and h == th:
        return rgb
    img = Image.fromarray(rgb, mode="RGB")
    if crop_mode == "center":
        target_ar = tw / float(th)
        src_ar = w / float(h)
        if src_ar > target_ar:
            new_w = max(1, int(round(h * target_ar)))
            left = (w - new_w) // 2
            img = img.crop((left, 0, left + new_w, h))
        elif src_ar < target_ar:
            new_h = max(1, int(round(w / target_ar)))
            top = (h - new_h) // 2
            img = img.crop((0, top, w, top + new_h))
    img = img.resize((tw, th), Image.Resampling.BILINEAR)
    return np.ascontiguousarray(np.asarray(img, dtype=np.uint8))


def _iter_provider_rgb_frames(
    cached: dict[str, Any],
    cam: str,
    t_in: int,
    pick_idx: np.ndarray,
    spec: dict[str, Any],
    target_dims: tuple[int, int] | None,
) -> Iterator[np.ndarray]:
    prov = (cached.get("frame_providers") or {}).get(cam)
    if prov is None:
        raise RuntimeError(f"缺少相机 {cam} 的帧数据源")
    for rel_i in pick_idx.tolist():
        rgb = prov.get_rgb(int(t_in + rel_i))
        yield transform_rgb_frame(rgb, spec, force_dims=target_dims)


def _resolve_video_segment_bounds(cached: dict[str, Any], cam: str) -> tuple[Path, float, float | None]:
    src_mp4 = Path(cached["camera_paths"][cam]).resolve()
    seg = (cached.get("camera_segments") or {}).get(cam) or {}
    src_from = _finite_float_or(seg.get("from_timestamp"), 0.0)
    raw_to = seg.get("to_timestamp")
    src_to: float | None = None
    if raw_to is not None:
        parsed_to = _finite_float_or(raw_to, -1.0)
        if parsed_to > src_from:
            src_to = parsed_to
    return src_mp4, src_from, src_to


def _open_and_seek_video(container: Any, start_s: float, src_fps: float) -> float:
    vstream = container.streams.video[0]
    vstream.thread_type = "AUTO"
    tb = float(vstream.time_base) if vstream.time_base else (1.0 / max(src_fps, 1.0))
    if start_s > 0.25:
        try:
            container.seek(int(start_s * 1_000_000), any_frame=False, backward=True)
        except av.error.FFmpegError:
            pass
    return tb


def _decode_video_targets(
    container: Any,
    *,
    src_mp4: Path,
    tb: float,
    src_from: float,
    src_to: float | None,
    t_in: int,
    t_out: int,
    targets: list[int],
    src_fps: float,
    spec: dict[str, Any],
    target_dims: tuple[int, int] | None,
) -> Iterator[np.ndarray]:
    max_local = max(targets)
    cursor, n_targets = 0, len(targets)
    last_rgb: np.ndarray | None = None
    last_local = -1
    for frame in container.decode(video=0):
        if frame.pts is None:
            continue
        ts = float(frame.pts) * tb
        if src_to is not None and ts > src_to + (1.5 / max(src_fps, 1.0)):
            break
        local_f = int(round((ts - src_from) * src_fps))
        if local_f < t_in - 1:
            continue
        if local_f > max_local + 2:
            break
        cur_rgb: np.ndarray | None = None
        while cursor < n_targets and targets[cursor] <= local_f:
            if cur_rgb is None:
                cur_rgb = transform_rgb_frame(frame.to_ndarray(format="rgb24"), spec, force_dims=target_dims)
            use_prev = last_rgb is not None and abs(targets[cursor] - last_local) < abs(local_f - targets[cursor])
            yield last_rgb if use_prev else cur_rgb
            cursor += 1
        if cursor >= n_targets:
            break
        if cur_rgb is None and local_f >= t_in:
            cur_rgb = transform_rgb_frame(frame.to_ndarray(format="rgb24"), spec, force_dims=target_dims)
        if cur_rgb is not None:
            last_rgb, last_local = cur_rgb, local_f

    if cursor == 0 and last_rgb is None:
        raise RuntimeError(f"无法从视频 {src_mp4.name} 解码目标区间 [{t_in}, {t_out}] 的帧")
    if cursor < n_targets:
        missing = n_targets - cursor
        if last_rgb is None or missing > 2:
            raise RuntimeError(f"视频 {src_mp4.name} 在区间 [{t_in}, {t_out}] 帧数不足（缺 {missing} 帧）")
        for _ in range(missing):
            yield last_rgb


def iter_episode_rgb_frames(
    *,
    cached: dict[str, Any],
    media_kind: str,
    cam: str,
    t_in: int,
    t_out: int,
    pick_idx: np.ndarray,
    src_fps: float,
    spec: dict[str, Any],
    target_dims: tuple[int, int] | None = None,
) -> Iterator[np.ndarray]:
    """Stream transformed RGB frames in O(1) RAM without buffering whole episodes."""
    if pick_idx.size == 0:
        return
    if media_kind == "frames":
        yield from _iter_provider_rgb_frames(cached, cam, t_in, pick_idx, spec, target_dims)
        return

    src_mp4, src_from, src_to = _resolve_video_segment_bounds(cached, cam)
    targets = [int(t_in + i) for i in pick_idx.tolist()]
    start_s = max(0.0, src_from + (t_in / max(src_fps, 1.0)) - 0.1)
    with av.open(str(src_mp4)) as container:
        tb = _open_and_seek_video(container, start_s, src_fps)
        yield from _decode_video_targets(
            container,
            src_mp4=src_mp4,
            tb=tb,
            src_from=src_from,
            src_to=src_to,
            t_in=t_in,
            t_out=t_out,
            targets=targets,
            src_fps=src_fps,
            spec=spec,
            target_dims=target_dims,
        )


def build_hf_upload_command(output_dir: Path, hf_endpoint: str = "") -> str:
    """Generate a cross-platform shell-safe HuggingFace Hub upload CLI command (never embeds HF_TOKEN)."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", output_dir.name).strip("._-") or "curated_dataset"
    ep = hf_endpoint.strip()
    path_str = str(output_dir)
    is_win_path = os.name == "nt" or bool(re.match(r"^[A-Za-z]:[\\/]", path_str))
    if is_win_path:
        safe_path = '"' + path_str.replace('"', "") + '"'
        if ep:
            safe_ep = ep.replace('"', "")
            return f'set "HF_ENDPOINT={safe_ep}" && huggingface-cli upload <your-org>/{slug} {safe_path} --repo-type dataset'
        return f"huggingface-cli upload <your-org>/{slug} {safe_path} --repo-type dataset"
    prefix = f"HF_ENDPOINT={shlex.quote(ep)} " if ep else ""
    return f"{prefix}huggingface-cli upload <your-org>/{slug} {shlex.quote(path_str)} --repo-type dataset"
