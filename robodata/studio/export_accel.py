"""Cross-hardware adaptive export planner: RAM/CPU/GPU probing, first-tier HW H.264 & safe fallback."""

from __future__ import annotations

import ctypes
import io
import os
from pathlib import Path
import sys
import threading
from typing import Any

import av
import numpy as np
import pyarrow as pa

from .export_reports import build_lerobot_v3_features, write_export_quality_reports
from .logging_utils import get_studio_logger

__all__ = [
    "available_memory_gb",
    "build_acceleration_summary",
    "build_lerobot_v3_features",
    "format_accel_labels",
    "format_export_progress",
    "idle_export_progress",
    "numpy_2d_to_arrow_list",
    "open_h264_output_stream",
    "probe_hardware_h264_config",
    "resolve_physical_camera_dims",
    "resolve_video_preset",
    "select_export_execution_plan",
    "write_export_quality_reports",
]

logger = get_studio_logger(__name__)
_VALID_X264_PRESETS = {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium"}


def idle_export_progress() -> dict[str, Any]:
    return {
        "active": False, "stage": "idle", "completed": 0, "total": 0,
        "completed_frames": 0, "total_frames": 0, "fps": 0.0, "eta_seconds": 0.0,
        "detail": "", "accel_label": "", "accel_label_en": "",
    }


def format_export_progress(prog: dict[str, Any]) -> dict[str, Any]:
    return {
        "active": prog.get("stage") not in {"done", "error"},
        "stage": str(prog.get("stage") or "exporting"),
        "completed": int(prog.get("completed") or 0),
        "total": int(prog.get("total") or 0),
        "completed_frames": int(prog.get("completed_frames") or 0),
        "total_frames": int(prog.get("total_frames") or 0),
        "fps": float(prog.get("fps") or 0.0),
        "eta_seconds": float(prog.get("eta_seconds") or 0.0),
        "detail": str(prog.get("detail") or ""),
        "accel_label": str(prog.get("accel_label") or ""),
        "accel_label_en": str(prog.get("accel_label_en") or ""),
    }


def resolve_video_preset() -> str:
    """Resolve H.264 x264 preset from ROBODATA_VIDEO_PRESET (default: veryfast)."""
    raw = os.getenv("ROBODATA_VIDEO_PRESET", "veryfast").strip().lower()
    return raw if raw in _VALID_X264_PRESETS else "veryfast"


def numpy_2d_to_arrow_list(mat: np.ndarray) -> pa.Array:
    """Zero-Python-loop conversion of (N, D) float32 ndarray to Arrow list<float32>."""
    arr = np.ascontiguousarray(mat, dtype=np.float32)
    if arr.ndim != 2:
        arr = arr.reshape(arr.shape[0], -1) if arr.ndim >= 1 else np.zeros((0, 0), dtype=np.float32)
    n_rows, dim = int(arr.shape[0]), int(arr.shape[1])
    if n_rows == 0:
        return pa.array([], type=pa.list_(pa.float32()))
    offsets = np.arange(n_rows + 1, dtype=np.int32) * dim
    values = pa.array(arr.reshape(-1), type=pa.float32())
    return pa.ListArray.from_arrays(pa.array(offsets, type=pa.int32()), values)


_HW_PROBE_LOCK = threading.Lock()
_HW_PROBE_CACHE: dict[tuple[str, int, int, int], tuple[str, dict[str, str]] | None] = {}

_DEFAULT_MP_MIN_FRAMES_WIN = 1200
_DEFAULT_MP_MIN_FRAMES_POSIX = 400
_DEFAULT_MP_MIN_CORES = 4
_DEFAULT_MP_MIN_RAM_GB = 4.0
_MAX_CAMERA_PROCESSES = 4


def _linux_cgroup_avail_gb() -> float | None:
    """Return available RAM within Linux cgroup v2/v1 limits if constrained."""
    try:
        v2_max = Path("/sys/fs/cgroup/memory.max")
        v2_cur = Path("/sys/fs/cgroup/memory.current")
        if v2_max.is_file() and v2_cur.is_file():
            raw_max = v2_max.read_text(encoding="utf-8").strip()
            if raw_max.isdigit():
                limit_b = int(raw_max)
                cur_b = int(v2_cur.read_text(encoding="utf-8").strip())
                if limit_b > 0:
                    return round(max(0, limit_b - cur_b) / (1024.0 ** 3), 2)
        v1_max = Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")
        v1_cur = Path("/sys/fs/cgroup/memory/memory.usage_in_bytes")
        if v1_max.is_file() and v1_cur.is_file():
            limit_b = int(v1_max.read_text(encoding="utf-8").strip())
            cur_b = int(v1_cur.read_text(encoding="utf-8").strip())
            # Ignore effectively unlimited cgroup v1 values (>= 1 PiB)
            if 0 < limit_b < (1 << 50):
                return round(max(0, limit_b - cur_b) / (1024.0 ** 3), 2)
    except Exception:
        return None
    return None


def available_memory_gb() -> float | None:
    """Return currently available physical RAM in GiB using stdlib only (Windows/Linux+cgroup/macOS)."""
    try:
        if sys.platform == "win32":
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(float(stat.ullAvailPhys) / (1024.0 ** 3), 2)
            return None

        if sys.platform.startswith("linux"):
            host_gb: float | None = None
            meminfo = Path("/proc/meminfo")
            if meminfo.is_file():
                avail_kb: int | None = None
                free_kb: int | None = None
                for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("MemAvailable:"):
                        avail_kb = int(line.split()[1])
                        break
                    if line.startswith("MemFree:"):
                        free_kb = int(line.split()[1])
                kb = avail_kb if avail_kb is not None else free_kb
                if kb is not None and kb > 0:
                    host_gb = round(kb / (1024.0 ** 2), 2)
            cg_gb = _linux_cgroup_avail_gb()
            if host_gb is not None and cg_gb is not None:
                return min(host_gb, cg_gb)
            return cg_gb if cg_gb is not None else host_gb

        if sys.platform == "darwin":
            libc = ctypes.CDLL("/usr/lib/libc.dylib")
            mem_bytes = ctypes.c_uint64(0)
            size = ctypes.c_size_t(ctypes.sizeof(mem_bytes))
            rc = libc.sysctlbyname(b"hw.memsize", ctypes.byref(mem_bytes), ctypes.byref(size), None, 0)
            if rc == 0 and mem_bytes.value > 0:
                # Conservative 50% available estimate from total physical RAM without spawning subprocesses
                return round((float(mem_bytes.value) * 0.5) / (1024.0 ** 3), 2)
    except Exception:
        return None
    return None


def _first_tier_hw_candidates() -> tuple[str, ...]:
    """Only first-tier high-reliability hardware H.264 encoders (no fragmented QSV/AMF/MF)."""
    if sys.platform == "darwin":
        return ("h264_videotoolbox",)
    return ("h264_nvenc",)


def _hw_codec_option_variants(codec: str, export_fps: float, video_crf: int = 23, preset: str = "veryfast") -> list[dict[str, str]]:
    gop = str(max(1, int(round(export_fps))))
    crf_i = max(18, min(28, int(video_crf)))
    cq = str(crf_i)
    if codec == "h264_nvenc":
        nv_preset = {"ultrafast": "p1", "superfast": "p2", "veryfast": "p4", "faster": "p4", "fast": "p5", "medium": "p5"}.get(preset, "p4")
        return [
            {"preset": nv_preset, "rc": "vbr", "cq": cq, "g": gop},
            {"g": gop},
        ]
    if codec == "h264_videotoolbox":
        vt_q = str(max(45, min(85, int(round(75 - (crf_i - 18) * 2)))))
        return [
            {"q:v": vt_q, "g": gop},
            {"g": gop},
        ]
    return [{}]


def _dry_run_hw_codec(codec: str, width: int, height: int, export_fps: float) -> dict[str, str] | None:
    """Verify a hardware H.264 encoder can open, encode 1 frame, and mux; return winning options."""
    if width < 16 or height < 16:
        return None
    w = int(width) - (int(width) % 2)
    h = int(height) - (int(height) % 2)
    rate = max(1, int(round(export_fps)))
    sample = av.VideoFrame.from_ndarray(np.zeros((h, w, 3), dtype=np.uint8), format="rgb24").reformat(format="yuv420p")
    sample.pts = 0

    for opts in _hw_codec_option_variants(codec, export_fps):
        buf = io.BytesIO()
        container: av.container.OutputContainer | None = None
        try:
            container = av.open(buf, mode="w", format="mp4")
            stream = container.add_stream(codec, rate=rate)
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            if opts:
                stream.options = dict(opts)
            stream.codec_context.open()
            for pkt in stream.encode(sample):
                container.mux(pkt)
            for pkt in stream.encode():
                container.mux(pkt)
            container.close()
            container = None
            if buf.tell() > 0:
                return dict(opts)
        except Exception:
            if container is not None:
                try:
                    container.close()
                except Exception as close_exc:
                    logger.debug("HW probe container close ignored: %s", close_exc)
            continue
    return None


def probe_hardware_h264_config(width: int, height: int, export_fps: float) -> tuple[str, dict[str, str]] | None:
    """Probe and cache the winning (codec, options) pair for (width, height, fps)."""
    if os.getenv("ROBODATA_DISABLE_HW_ENCODER", "").strip().lower() in {"1", "true", "yes"}:
        return None
    if width < 16 or height < 16:
        return None
    w = int(width) - (int(width) % 2)
    h = int(height) - (int(height) % 2)
    rate = max(1, int(round(export_fps)))
    cache_key = (sys.platform, w, h, rate)
    with _HW_PROBE_LOCK:
        if cache_key in _HW_PROBE_CACHE:
            cached = _HW_PROBE_CACHE[cache_key]
            return (cached[0], dict(cached[1])) if cached is not None else None

    found: tuple[str, dict[str, str]] | None = None
    for cand in _first_tier_hw_candidates():
        winning_opts = _dry_run_hw_codec(cand, w, h, export_fps)
        if winning_opts is not None:
            found = (cand, winning_opts)
            break

    with _HW_PROBE_LOCK:
        _HW_PROBE_CACHE[cache_key] = found
    return (found[0], dict(found[1])) if found is not None else None


def open_h264_output_stream(
    out_mp4: Path,
    *,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    video_crf: int = 23,
    preferred_codec: str = "libx264",
    preferred_opts: dict[str, str] | None = None,
) -> tuple[av.container.OutputContainer, av.video.stream.VideoStream, str]:
    """Open an H.264 MP4 output stream, seamlessly falling back to libx264 if HW session fails."""
    rate = max(1, int(round(export_fps)))
    crf_str = str(max(18, min(28, int(video_crf))))
    if preferred_codec in {"h264_nvenc", "h264_videotoolbox"} and width >= 16 and height >= 16:
        variants: list[dict[str, str]] = []
        if preferred_opts is not None:
            patched = dict(preferred_opts)
            if preferred_codec == "h264_nvenc" and "cq" in patched:
                patched["cq"] = crf_str
            variants.append(patched)
        for cand_opts in _hw_codec_option_variants(preferred_codec, export_fps, video_crf, preset):
            if cand_opts not in variants:
                variants.append(cand_opts)
        for opts in variants:
            container: av.container.OutputContainer | None = None
            try:
                container = av.open(str(out_mp4), mode="w")
                stream = container.add_stream(preferred_codec, rate=rate)
                stream.width = width
                stream.height = height
                stream.pix_fmt = "yuv420p"
                if opts:
                    stream.options = dict(opts)
                # Force real hardware session allocation now so session-limit errors fall back cleanly
                stream.codec_context.open()
                return container, stream, preferred_codec
            except Exception:
                if container is not None:
                    try:
                        container.close()
                    except Exception as close_exc:
                        logger.debug("HW encoder container close ignored: %s", close_exc)
                try:
                    out_mp4.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

    container = av.open(str(out_mp4), mode="w")
    stream = container.add_stream("h264", rate=rate)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    stream.options = {
        "preset": preset,
        "crf": crf_str,
        "g": str(rate),
        "threads": str(max(1, int(x264_threads))),
    }
    return container, stream, "libx264"


def _mp_min_frames_threshold() -> int:
    raw = os.getenv("ROBODATA_MP_MIN_FRAMES", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return _DEFAULT_MP_MIN_FRAMES_WIN if sys.platform == "win32" else _DEFAULT_MP_MIN_FRAMES_POSIX


def resolve_physical_camera_dims(
    info: dict[str, Any],
    first_ep_meta: dict[str, Any],
    cameras: list[str],
) -> dict[str, tuple[int, int]]:
    """Resolve even (width, height) dimensions for each camera in physical export mode."""
    dims: dict[str, tuple[int, int]] = {}
    features = info.get("features") or {}
    cam_meta_map = first_ep_meta.get("camera_meta") or {}
    for cam in cameras:
        feat = features.get(cam) or {}
        shape = feat.get("shape") or [240, 320, 3]
        h = int(shape[0]) if len(shape) >= 2 else 240
        w = int(shape[1]) if len(shape) >= 2 else 320
        cam_info = cam_meta_map.get(cam) or {}
        if cam_info.get("width") and cam_info.get("height"):
            w, h = int(cam_info["width"]), int(cam_info["height"])
        dims[cam] = (max(2, w - (w % 2)), max(2, h - (h % 2)))
    return dims


def format_accel_labels(
    *,
    accel_mode: str,
    effective_mode: str,
    codecs: dict[str, str],
    process_worker_count: int,
    fallback_suffix: bool = False,
) -> tuple[str, str, bool, bool]:
    """Unified bilingual acceleration label formatter for live progress and final reports."""
    if effective_mode == "logical":
        return "零拷贝硬链接", "Zero-copy hardlink", False, False
    if not codecs:
        return "纯表格导出", "Tabular only", False, False

    codec_values = list(codecs.values())
    if all(c == "hdf5_rgb" for c in codec_values):
        if process_worker_count > 1:
            zh = f"ALOHA HDF5 多进程写入 ({process_worker_count} 进程)"
            en = f"ALOHA HDF5 multiprocess ({process_worker_count} procs)"
            if fallback_suffix:
                zh = f"{zh} · 自动降级"
                en = f"{en} · fallback"
            return zh, en, False, False
        return "ALOHA HDF5 流式写入", "ALOHA HDF5 streaming write", False, False
    hw_codecs = sorted({c for c in codec_values if c in {"h264_nvenc", "h264_videotoolbox"}})
    hw_used = len(hw_codecs) > 0
    partial_hw = hw_used and ("libx264" in codec_values)

    if hw_used:
        hw_name = hw_codecs[0]
        if partial_hw:
            n_hw = sum(1 for c in codec_values if c == hw_name)
            n_cpu = sum(1 for c in codec_values if c == "libx264")
            zh = f"GPU 混合加速 ({hw_name}×{n_hw} + libx264×{n_cpu})"
            en = f"Hybrid GPU ({hw_name}×{n_hw} + libx264×{n_cpu})"
        elif process_worker_count > 0:
            zh = f"GPU 硬编 ({hw_name}) · {process_worker_count} 进程"
            en = f"GPU ({hw_name}) · {process_worker_count} procs"
        else:
            zh = f"GPU 硬编 ({hw_name}) · 多线程"
            en = f"GPU ({hw_name}) · threads"
    elif process_worker_count > 0:
        zh = f"CPU 多进程 (libx264 · {process_worker_count} 进程)"
        en = f"CPU Multiprocess (libx264 · {process_worker_count} procs)"
    elif accel_mode in {"compat", "cpu_compat"}:
        zh = "CPU 兼容线程 (libx264)"
        en = "CPU Compat Threads (libx264)"
    else:
        zh = "CPU 多线程 (libx264)"
        en = "CPU Multithread (libx264)"

    if fallback_suffix:
        zh = f"{zh} · 自动降级"
        en = f"{en} · fallback"
    return zh, en, hw_used, partial_hw


def select_export_execution_plan(
    *,
    accel_mode: str,
    effective_mode: str,
    media_kind: str,
    cameras: list[str],
    total_frames: int,
    dims_by_cam: dict[str, tuple[int, int]],
    export_fps: float,
    has_compressed_hdf5_frames: bool = True,
) -> dict[str, Any]:
    """Select adaptive execution plan supporting 4 modes: auto, gpu, cpu_mp, cpu_compat (alias compat)."""
    raw_mode = str(accel_mode or "auto").strip().lower()
    if raw_mode not in {"auto", "gpu", "cpu_mp", "cpu_compat", "compat"}:
        raise ValueError("加速模式 accel_mode 必须是 auto、gpu、cpu_mp 或 cpu_compat")
    norm_mode = "compat" if raw_mode in {"compat", "cpu_compat"} else raw_mode

    cpu_count = max(1, int(os.cpu_count() or 1))
    avail_ram = available_memory_gb()

    if effective_mode == "logical" or not cameras:
        zh, en, _, _ = format_accel_labels(
            accel_mode=raw_mode, effective_mode=effective_mode, codecs={}, process_worker_count=0,
        )
        return {
            "accel_mode": raw_mode, "use_multiprocess": False, "max_process_workers": 0,
            "preferred_codec": "copy" if effective_mode == "logical" else "none",
            "preferred_codecs": {}, "preferred_opts": {}, "cpu_count": cpu_count,
            "available_mem_gb": avail_ram, "fallback_reason": None,
            "preview_label_zh": zh, "preview_label_en": en,
        }

    if norm_mode == "compat":
        codecs = {cam: "libx264" for cam in cameras}
        zh, en, _, _ = format_accel_labels(
            accel_mode=raw_mode, effective_mode=effective_mode, codecs=codecs, process_worker_count=0,
        )
        return {
            "accel_mode": raw_mode, "use_multiprocess": False, "max_process_workers": 0,
            "preferred_codec": "libx264", "preferred_codecs": codecs, "preferred_opts": {},
            "cpu_count": cpu_count, "available_mem_gb": avail_ram,
            "fallback_reason": "user_compat_mode", "preview_label_zh": zh, "preview_label_en": en,
        }

    # Probe first-tier GPU encoder unless user explicitly chose CPU-only multiprocess (cpu_mp)
    preferred_codecs: dict[str, str] = {}
    preferred_opts: dict[str, dict[str, str]] = {}
    any_gpu = False
    for cam in cameras:
        if norm_mode == "cpu_mp":
            preferred_codecs[cam] = "libx264"
            continue
        w, h = dims_by_cam.get(cam, (640, 480))
        cfg = probe_hardware_h264_config(w, h, export_fps)
        if cfg is not None:
            preferred_codecs[cam] = cfg[0]
            preferred_opts[cam] = cfg[1]
            any_gpu = True
        else:
            preferred_codecs[cam] = "libx264"

    mp_min_frames = _mp_min_frames_threshold()
    use_mp = False
    max_procs = 0
    mp_skip_reason: str | None = None

    if norm_mode == "gpu" and not any_gpu:
        mp_skip_reason = "gpu_unavailable"

    if media_kind == "frames":
        if norm_mode == "cpu_mp":
            # User explicitly opted into CPU multiprocess: honor whenever >=2 compressed HDF5 cameras
            if not has_compressed_hdf5_frames:
                mp_skip_reason = "uncompressed_or_predecoded"
            elif len(cameras) < 2:
                mp_skip_reason = "single_camera"
            else:
                use_mp = True
                max_procs = min(len(cameras), _MAX_CAMERA_PROCESSES, max(2, cpu_count // 2))
        else:
            if not has_compressed_hdf5_frames:
                mp_skip_reason = mp_skip_reason or "uncompressed_or_predecoded"
            elif len(cameras) < 2:
                mp_skip_reason = mp_skip_reason or "single_camera"
            elif cpu_count < _DEFAULT_MP_MIN_CORES:
                mp_skip_reason = mp_skip_reason or "low_cpu_cores"
            elif avail_ram is not None and avail_ram < _DEFAULT_MP_MIN_RAM_GB:
                mp_skip_reason = mp_skip_reason or "low_available_ram"
            elif total_frames < mp_min_frames:
                mp_skip_reason = mp_skip_reason or "small_batch"
            else:
                use_mp = True
                max_procs = min(len(cameras), _MAX_CAMERA_PROCESSES, max(2, cpu_count // 2))
    else:
        mp_skip_reason = mp_skip_reason or "video_source_threads"

    zh, en, _, _ = format_accel_labels(
        accel_mode=raw_mode, effective_mode=effective_mode, codecs=preferred_codecs,
        process_worker_count=max_procs if use_mp else 0,
    )
    primary_codec = preferred_codecs.get(cameras[0], "libx264")
    return {
        "accel_mode": raw_mode, "use_multiprocess": use_mp, "max_process_workers": max_procs,
        "preferred_codec": primary_codec, "preferred_codecs": preferred_codecs,
        "preferred_opts": preferred_opts, "cpu_count": cpu_count, "available_mem_gb": avail_ram,
        "fallback_reason": mp_skip_reason, "preview_label_zh": zh, "preview_label_en": en,
    }


def build_acceleration_summary(
    *,
    plan: dict[str, Any],
    effective_mode: str,
    actual_codecs: dict[str, str],
    process_worker_count: int,
    runtime_fallback: str | None = None,
) -> dict[str, Any]:
    """Summarize actual runtime acceleration engine used for UI display and QUALITY_REPORT."""
    zh, en, hw_used, partial_hw = format_accel_labels(
        accel_mode=plan["accel_mode"],
        effective_mode=effective_mode,
        codecs=actual_codecs,
        process_worker_count=process_worker_count,
        fallback_suffix=bool(runtime_fallback),
    )
    if effective_mode == "logical":
        backend = "logical"
    elif not actual_codecs:
        backend = "tabular"
    elif all(c == "hdf5_rgb" for c in actual_codecs.values()):
        backend = "hdf5_rgb"
    elif process_worker_count > 0:
        backend = "multiprocess"
    elif plan["accel_mode"] in {"compat", "cpu_compat"}:
        backend = "compat_thread"
    else:
        backend = "multithread"

    return {
        "accel_mode": plan["accel_mode"],
        "backend": backend,
        "hw_accelerated": hw_used,
        "hw_partial_fallback": partial_hw,
        "process_workers": process_worker_count,
        "codecs": dict(actual_codecs),
        "cpu_count": plan["cpu_count"],
        "available_mem_gb": plan["available_mem_gb"],
        "fallback_reason": runtime_fallback or plan.get("fallback_reason"),
        "label_zh": zh,
        "label_en": en,
    }
