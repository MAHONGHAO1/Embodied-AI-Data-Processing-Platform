"""Parallel camera worker orchestration and zero-contention HDF5/generic frame dispatch."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
from pathlib import Path
import threading
from typing import Any, Callable

import numpy as np

from .export_accel import (
    format_export_progress,
    idle_export_progress,
    numpy_2d_to_arrow_list,
    open_h264_output_stream,
    resolve_video_preset,
)
from .export_video_jobs import CameraEncoderWorker, ProcessCameraEncoderWorker, _encode_loop_core
from .formats_common import _get_h5py
from .hdf5_loader import Hdf5FrameProvider
from .hdf5_per_frame import PerFrameHdf5FrameProvider
from .lerobot_stats import OnlineRgbStatsAccumulator
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)

__all__ = [
    "CameraEncoderWorker",
    "OnlineRgbStatsAccumulator",
    "ProcessCameraEncoderWorker",
    "_encode_loop_core",
    "dispatch_episode_frames",
    "finalize_frame_encoder_workers",
    "format_export_progress",
    "has_compressed_hdf5_providers",
    "idle_export_progress",
    "numpy_2d_to_arrow_list",
    "open_h264_output_stream",
    "resolve_video_preset",
    "resolve_worker_error",
    "start_frame_encoder_workers",
]


def has_compressed_hdf5_providers(
    episodes_data: dict[int, dict[str, Any]],
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]],
    cameras: list[str],
) -> bool:
    """True when frame providers are compressed HDF5 streams (where child processes offload GIL JPEG decode)."""
    if not kept_plan or not cameras:
        return False
    first_ep = episodes_data.get(kept_plan[0][0]) or {}
    providers = first_ep.get("frame_providers") or {}
    return any(
        isinstance(providers.get(cam), (PerFrameHdf5FrameProvider, Hdf5FrameProvider))
        and bool(getattr(providers.get(cam), "compressed", False))
        for cam in cameras
    )


def resolve_worker_error(workers: dict[str, Any], fallback_exc: BaseException | None = None) -> BaseException | None:
    """Poll all workers so root-cause child errors are never masked by a sibling's abort_event error."""
    for worker in workers.values():
        err = worker.poll_error()
        if err is not None:
            return err
    return fallback_exc


def start_frame_encoder_workers(
    *,
    cameras: list[str],
    phys_dims: dict[str, tuple[int, int]],
    target: Path,
    export_fps: float,
    video_preset: str,
    x264_threads: int,
    video_crf: int = 23,
    total_planned_frames: int,
    plan: dict[str, Any],
) -> tuple[dict[str, Any], Any, str | None]:
    """Start adaptive multiprocess (or thread) camera workers, falling back cleanly to threads on spawn error."""
    pref_codecs = plan.get("preferred_codecs") or {}
    pref_opts_map = plan.get("preferred_opts") or {}
    default_codec = str(plan.get("preferred_codec") or "libx264")
    use_mp = bool(plan.get("use_multiprocess"))
    max_procs = int(plan.get("max_process_workers") or 0)

    if use_mp and max_procs > 0:
        mp_ctx = mp.get_context("spawn")
        mp_abort = mp_ctx.Event()
        workers: dict[str, Any] = {}
        try:
            for idx, cam in enumerate(cameras):
                w, h = phys_dims[cam]
                out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                cam_codec = str(pref_codecs.get(cam) or default_codec)
                cam_opts = pref_opts_map.get(cam)
                if idx < max_procs:
                    worker: Any = ProcessCameraEncoderWorker(
                        cam, out_mp4, mp_ctx=mp_ctx, width=w, height=h, export_fps=export_fps,
                        preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                        preferred_codec=cam_codec, preferred_opts=cam_opts,
                        total_expected_frames=total_planned_frames, abort_event=mp_abort,
                    )
                else:
                    worker = CameraEncoderWorker(
                        cam, out_mp4, width=w, height=h, export_fps=export_fps,
                        preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                        preferred_codec=cam_codec, preferred_opts=cam_opts,
                        total_expected_frames=total_planned_frames, abort_event=mp_abort,
                    )
                workers[cam] = worker
                worker.start()
            return workers, mp_abort, None
        except Exception as spawn_exc:
            logger.warning("Multiprocess camera spawn failed, falling back to threads: %s", spawn_exc)
            mp_abort.set()
            for w_obj in workers.values():
                try:
                    w_obj.join(timeout=2.0)
                except Exception as join_exc:
                    logger.debug("Thread worker join ignored: %s", join_exc)
                w_obj.cleanup()
            workers.clear()
            runtime_fallback: str | None = "multiprocess_spawn_failed"
    else:
        runtime_fallback = None

    thread_abort = threading.Event()
    workers = {}
    try:
        for cam in cameras:
            w, h = phys_dims[cam]
            out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
            worker = CameraEncoderWorker(
                cam, out_mp4, width=w, height=h, export_fps=export_fps,
                preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                preferred_codec=str(pref_codecs.get(cam) or default_codec),
                preferred_opts=pref_opts_map.get(cam),
                total_expected_frames=total_planned_frames,
                abort_event=thread_abort,
            )
            workers[cam] = worker
            worker.start()
    except Exception:
        thread_abort.set()
        for w_obj in workers.values():
            w_obj.join(timeout=2.0)
        raise
    return workers, thread_abort, runtime_fallback


def finalize_frame_encoder_workers(
    workers: dict[str, Any],
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Signal EOF, join all frame workers cleanly, raise root-cause error if any, and collect codecs+stats."""
    for worker in workers.values():
        worker.finish_signal()
    for worker in workers.values():
        worker.join()
    root_err = resolve_worker_error(workers)
    if root_err is not None:
        raise root_err
    actual_codecs: dict[str, str] = {}
    precomputed_stats: dict[str, dict[str, Any]] = {}
    for cam, worker in workers.items():
        actual_codecs[cam] = str(getattr(worker, "actual_codec", "libx264"))
        st = worker.finalized_stats()
        if st is not None:
            precomputed_stats[cam] = st
        worker.cleanup()
    workers.clear()
    return actual_codecs, precomputed_stats


def _can_use_per_frame_batch(providers: dict[str, Any], cameras: list[str]) -> bool:
    if not cameras:
        return False
    first = providers.get(cameras[0])
    if not isinstance(first, PerFrameHdf5FrameProvider):
        return False
    ref_files = first.frame_files
    return all(
        isinstance(providers.get(c), PerFrameHdf5FrameProvider)
        and (providers[c].frame_files is ref_files or providers[c].frame_files == ref_files)
        for c in cameras[1:]
    )


def _can_use_multi_frame_hdf5_batch(providers: dict[str, Any], cameras: list[str]) -> bool:
    if not cameras:
        return False
    first = providers.get(cameras[0])
    if not isinstance(first, Hdf5FrameProvider):
        return False
    ref_path = first.file_path
    return all(
        isinstance(providers.get(c), Hdf5FrameProvider) and providers[c].file_path == ref_path
        for c in cameras[1:]
    )


def _dispatch_per_frame_hdf5(
    cameras: list[str],
    frame_providers: dict[str, Any],
    workers: dict[str, Any],
    *,
    t_in: int,
    seg_len: int,
    global_frame: int,
    check_errors: Callable[[], None],
    on_batch_done: Callable[[int], None],
) -> None:
    h5py = _get_h5py()
    ref_files = frame_providers[cameras[0]].frame_files
    cam_specs = [
        (
            cam,
            frame_providers[cam].dataset_path,
            bool(frame_providers[cam].compressed),
            "pf_compressed" if frame_providers[cam].compressed else "pf_raw",
        )
        for cam in cameras
    ]
    for local_f in range(seg_len):
        check_errors()
        fpath = ref_files[t_in + local_f]
        raw_items: list[tuple[str, str, str, Any]] = []
        with h5py.File(fpath, "r") as hf:
            for cam, dpath, compressed, kind in cam_specs:
                if dpath not in hf:
                    raise ValueError(f"帧文件 {fpath.name} 缺少相机字段 {dpath}")
                ds = hf[dpath]
                if ds.ndim == 0:
                    item = ds[()]
                elif ds.ndim >= 1 and ds.shape[0] == 1 and (compressed or ds.ndim == 4):
                    item = ds[0]
                else:
                    item = ds[:]
                raw_items.append((cam, dpath, kind, item))
        pts = global_frame + local_f
        for cam, dpath, kind, item in raw_items:
            workers[cam].submit(pts, item, kind=kind, dataset_path=dpath, frame_label=fpath.name)
        if (local_f + 1) % 8 == 0 or (local_f + 1) == seg_len:
            on_batch_done(global_frame + local_f + 1)


def _dispatch_multi_frame_hdf5(
    cameras: list[str],
    frame_providers: dict[str, Any],
    workers: dict[str, Any],
    *,
    t_in: int,
    seg_len: int,
    global_frame: int,
    check_errors: Callable[[], None],
    on_batch_done: Callable[[int], None],
) -> None:
    h5py = _get_h5py()
    ep_file = frame_providers[cameras[0]].file_path
    cam_specs_mf = [
        (cam, frame_providers[cam].dataset_path, "mf_compressed" if frame_providers[cam].compressed else "mf_raw")
        for cam in cameras
    ]
    with h5py.File(ep_file, "r") as hf:
        dsets = {cam: (hf[dpath], dpath, kind) for cam, dpath, kind in cam_specs_mf}
        for local_f in range(seg_len):
            check_errors()
            src_f = t_in + local_f
            pts = global_frame + local_f
            for cam in cameras:
                ds, dpath, kind = dsets[cam]
                workers[cam].submit(pts, ds[src_f], kind=kind, dataset_path=dpath, frame_label=ep_file.name)
            if (local_f + 1) % 8 == 0 or (local_f + 1) == seg_len:
                on_batch_done(global_frame + local_f + 1)


def dispatch_episode_frames(
    *,
    cameras: list[str],
    frame_providers: dict[str, Any],
    workers: dict[str, Any],
    io_pool: ThreadPoolExecutor | None,
    t_in: int,
    seg_len: int,
    global_frame: int,
    batch_size: int,
    check_errors: Callable[[], None],
    on_batch_done: Callable[[int], None],
) -> None:
    """Feed camera encoder workers without HDF5 lock contention while decoding+encoding in parallel."""
    if not cameras or seg_len <= 0:
        return
    if _can_use_per_frame_batch(frame_providers, cameras):
        _dispatch_per_frame_hdf5(
            cameras, frame_providers, workers, t_in=t_in, seg_len=seg_len,
            global_frame=global_frame, check_errors=check_errors, on_batch_done=on_batch_done,
        )
        return
    if _can_use_multi_frame_hdf5_batch(frame_providers, cameras):
        _dispatch_multi_frame_hdf5(
            cameras, frame_providers, workers, t_in=t_in, seg_len=seg_len,
            global_frame=global_frame, check_errors=check_errors, on_batch_done=on_batch_done,
        )
        return

    def _read_generic(args: tuple[str, int]) -> np.ndarray:
        return frame_providers[args[0]].get_rgb(args[1])

    n_cams = len(cameras)
    for b_start in range(0, seg_len, batch_size):
        check_errors()
        b_end = min(seg_len, b_start + batch_size)
        read_tasks = [(cam, t_in + local_f) for local_f in range(b_start, b_end) for cam in cameras]
        decoded_flat = (
            list(io_pool.map(_read_generic, read_tasks))
            if (io_pool is not None and len(read_tasks) > 1)
            else [_read_generic(t) for t in read_tasks]
        )
        for offset in range(b_end - b_start):
            pts = global_frame + b_start + offset
            base = offset * n_cams
            for ci, cam in enumerate(cameras):
                workers[cam].submit(pts, decoded_flat[base + ci], kind="rgb")
        on_batch_done(global_frame + b_end)
