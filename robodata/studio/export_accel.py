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

_HW_PROBE_LOCK = threading.Lock()
_HW_PROBE_CACHE: dict[tuple[str, int, int, int], str | None] = {}

_DEFAULT_MP_MIN_FRAMES_WIN = 1200
_DEFAULT_MP_MIN_FRAMES_POSIX = 400
_DEFAULT_MP_MIN_CORES = 4
_DEFAULT_MP_MIN_RAM_GB = 4.0
_MAX_CAMERA_PROCESSES = 4


def available_memory_gb() -> float | None:
    """Return currently available physical RAM in GiB using stdlib only, or None if unavailable."""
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
                    return round(kb / (1024.0 ** 2), 2)
            return None

        if sys.platform == "darwin":
            if hasattr(os, "sysconf"):
                pages = int(os.sysconf("SC_PHYS_PAGES"))
                page_size = int(os.sysconf("SC_PAGE_SIZE"))
                if pages > 0 and page_size > 0:
                    # Conservative estimate when exact purgeable/free pages aren't queried
                    return round((pages * page_size * 0.5) / (1024.0 ** 3), 2)
    except Exception:
        return None
    return None


def _first_tier_hw_candidates() -> tuple[str, ...]:
    """Only first-tier high-reliability hardware H.264 encoders (no fragmented QSV/AMF/MF)."""
    if sys.platform == "darwin":
        return ("h264_videotoolbox",)
    return ("h264_nvenc",)


def _hw_codec_option_variants(codec: str, export_fps: float) -> list[dict[str, str]]:
    gop = str(max(1, int(round(export_fps))))
    if codec == "h264_nvenc":
        return [
            {"preset": "p4", "rc": "vbr", "cq": "23", "g": gop},
            {"g": gop},
        ]
    if codec == "h264_videotoolbox":
        return [
            {"q:v": "65", "g": gop},
            {"g": gop},
        ]
    return [{}]


def _dry_run_hw_codec(codec: str, width: int, height: int, export_fps: float) -> bool:
    """Verify a hardware H.264 encoder can truly open, encode 1 frame, and mux in-memory."""
    w = max(16, int(width) - (int(width) % 2))
    h = max(16, int(height) - (int(height) % 2))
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
                return True
        except Exception:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            continue
    return False


def probe_hardware_h264_encoder(width: int, height: int, export_fps: float) -> str | None:
    """Probe and cache the best first-tier hardware H.264 encoder for (width, height, fps)."""
    if os.getenv("ROBODATA_DISABLE_HW_ENCODER", "").strip().lower() in {"1", "true", "yes"}:
        return None
    w = max(16, int(width) - (int(width) % 2))
    h = max(16, int(height) - (int(height) % 2))
    rate = max(1, int(round(export_fps)))
    cache_key = (sys.platform, w, h, rate)
    with _HW_PROBE_LOCK:
        if cache_key in _HW_PROBE_CACHE:
            return _HW_PROBE_CACHE[cache_key]

    found: str | None = None
    for cand in _first_tier_hw_candidates():
        if _dry_run_hw_codec(cand, w, h, export_fps):
            found = cand
            break

    with _HW_PROBE_LOCK:
        _HW_PROBE_CACHE[cache_key] = found
    return found


def open_h264_output_stream(
    out_mp4: Path,
    *,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    preferred_codec: str = "libx264",
) -> tuple[av.container.OutputContainer, av.video.stream.VideoStream, str]:
    """Open an H.264 MP4 output stream, seamlessly falling back to libx264 if HW session fails."""
    rate = max(1, int(round(export_fps)))
    if preferred_codec in {"h264_nvenc", "h264_videotoolbox"}:
        for opts in _hw_codec_option_variants(preferred_codec, export_fps):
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
                    except Exception:
                        pass
                continue

    container = av.open(str(out_mp4), mode="w")
    stream = container.add_stream("h264", rate=rate)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    stream.options = {
        "preset": preset,
        "crf": "23",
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


def select_export_execution_plan(
    *,
    accel_mode: str,
    effective_mode: str,
    media_kind: str,
    cameras: list[str],
    total_frames: int,
    dims_by_cam: dict[str, tuple[int, int]],
    export_fps: float,
) -> dict[str, Any]:
    """Select adaptive execution plan (multiprocess vs multithread, GPU vs libx264) safely."""
    if accel_mode not in {"auto", "compat"}:
        raise ValueError("加速模式 accel_mode 必须是 auto 或 compat")

    cpu_count = max(1, int(os.cpu_count() or 1))
    avail_ram = available_memory_gb()

    if effective_mode == "logical" or not cameras:
        return {
            "accel_mode": accel_mode,
            "use_multiprocess": False,
            "max_process_workers": 0,
            "preferred_codec": "copy" if effective_mode == "logical" else "none",
            "cpu_count": cpu_count,
            "available_mem_gb": avail_ram,
            "fallback_reason": None,
            "preview_label_zh": "零拷贝硬链接" if effective_mode == "logical" else "纯表格导出",
            "preview_label_en": "Zero-copy hardlink" if effective_mode == "logical" else "Tabular only",
        }

    if accel_mode == "compat":
        return {
            "accel_mode": "compat",
            "use_multiprocess": False,
            "max_process_workers": 0,
            "preferred_codec": "libx264",
            "cpu_count": cpu_count,
            "available_mem_gb": avail_ram,
            "fallback_reason": "user_compat_mode",
            "preview_label_zh": "CPU 兼容线程 (libx264)",
            "preview_label_en": "CPU Compat Threads (libx264)",
        }

    # Auto mode: probe first-tier GPU encoder on primary camera resolution
    first_w, first_h = dims_by_cam.get(cameras[0], (640, 480))
    hw_codec = probe_hardware_h264_encoder(first_w, first_h, export_fps)
    preferred_codec = hw_codec or "libx264"

    mp_min_frames = _mp_min_frames_threshold()
    use_mp = False
    max_procs = 0
    mp_skip_reason: str | None = None

    if media_kind == "frames":
        if len(cameras) < 2:
            mp_skip_reason = "single_camera"
        elif cpu_count < _DEFAULT_MP_MIN_CORES:
            mp_skip_reason = "low_cpu_cores"
        elif avail_ram is not None and avail_ram < _DEFAULT_MP_MIN_RAM_GB:
            mp_skip_reason = "low_available_ram"
        elif total_frames < mp_min_frames:
            mp_skip_reason = "small_batch"
        else:
            use_mp = True
            max_procs = min(len(cameras), _MAX_CAMERA_PROCESSES, max(2, cpu_count // 2))
    else:
        mp_skip_reason = "video_source_threads"

    if hw_codec:
        if use_mp:
            zh = f"GPU 硬编 ({hw_codec}) · {max_procs} 进程并行"
            en = f"GPU ({hw_codec}) · {max_procs} processes"
        else:
            zh = f"GPU 硬编 ({hw_codec}) · 多线程"
            en = f"GPU ({hw_codec}) · threads"
    else:
        if use_mp:
            zh = f"CPU 多进程并行 (libx264 · {max_procs} 进程)"
            en = f"CPU Multiprocess (libx264 · {max_procs} procs)"
        else:
            zh = "CPU 多线程 (libx264)"
            en = "CPU Multithread (libx264)"

    return {
        "accel_mode": "auto",
        "use_multiprocess": use_mp,
        "max_process_workers": max_procs,
        "preferred_codec": preferred_codec,
        "cpu_count": cpu_count,
        "available_mem_gb": avail_ram,
        "fallback_reason": mp_skip_reason,
        "preview_label_zh": zh,
        "preview_label_en": en,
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
    if effective_mode == "logical":
        return {
            "accel_mode": plan["accel_mode"],
            "backend": "logical",
            "hw_accelerated": False,
            "hw_partial_fallback": False,
            "process_workers": 0,
            "codecs": {},
            "cpu_count": plan["cpu_count"],
            "available_mem_gb": plan["available_mem_gb"],
            "fallback_reason": None,
            "label_zh": "零拷贝硬链接",
            "label_en": "Zero-copy hardlink",
        }

    codec_values = list(actual_codecs.values())
    hw_codecs = sorted({c for c in codec_values if c in {"h264_nvenc", "h264_videotoolbox"}})
    hw_used = len(hw_codecs) > 0
    partial_hw_fallback = hw_used and ("libx264" in codec_values)
    backend = "multiprocess" if process_worker_count > 0 else ("compat_thread" if plan["accel_mode"] == "compat" else "multithread")

    if hw_used:
        hw_name = hw_codecs[0]
        if partial_hw_fallback:
            n_hw = sum(1 for c in codec_values if c == hw_name)
            n_cpu = sum(1 for c in codec_values if c == "libx264")
            zh = f"GPU 混合加速 ({hw_name}×{n_hw} + libx264×{n_cpu})"
            en = f"Hybrid GPU ({hw_name}×{n_hw} + libx264×{n_cpu})"
        elif process_worker_count > 0:
            zh = f"GPU 硬编 ({hw_name}) · {process_worker_count} 进程"
            en = f"GPU ({hw_name}) · {process_worker_count} procs"
        else:
            zh = f"GPU 硬编 ({hw_name})"
            en = f"GPU ({hw_name})"
    elif process_worker_count > 0:
        zh = f"CPU 多进程 (libx264 · {process_worker_count} 进程)"
        en = f"CPU Multiprocess (libx264 · {process_worker_count} procs)"
    elif plan["accel_mode"] == "compat":
        zh = "CPU 兼容线程 (libx264)"
        en = "CPU Compat Threads (libx264)"
    else:
        zh = "CPU 多线程 (libx264)"
        en = "CPU Multithread (libx264)"

    return {
        "accel_mode": plan["accel_mode"],
        "backend": backend,
        "hw_accelerated": hw_used,
        "hw_partial_fallback": partial_hw_fallback,
        "process_workers": process_worker_count,
        "codecs": dict(actual_codecs),
        "cpu_count": plan["cpu_count"],
        "available_mem_gb": plan["available_mem_gb"],
        "fallback_reason": runtime_fallback or plan.get("fallback_reason"),
        "label_zh": zh,
        "label_en": en,
    }
