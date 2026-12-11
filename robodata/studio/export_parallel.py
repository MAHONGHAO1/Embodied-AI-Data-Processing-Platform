"""Adaptive parallel worker planners, spawn-safe descriptors, and multiformat export runners."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import multiprocessing as mp
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable

import av
import numpy as np

from .export_accel import available_memory_gb
from .export_pipeline import OnlineRgbStatsAccumulator
from .exporter_aloha import (
    encode_v3_transformed_episode_videos,
    write_aloha_hdf5_episode,
    write_v21_episode,
)
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)

_ALOHA_MP_MIN_FRAMES_WIN = 300
_ALOHA_MP_MIN_FRAMES_POSIX = 120
_ALOHA_MAX_WORKERS = 8
_V21_MAX_CPU_WORKERS = 6
_HW_SESSION_CAP = 3
_INGEST_MP_MIN_MB_WIN = 64.0
_INGEST_MP_MIN_MB_POSIX = 16.0
_INGEST_MAX_WORKERS_WIN = 4
_INGEST_MAX_WORKERS_POSIX = 8


def _parse_env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if raw:
        try:
            return max(minimum, int(raw))
        except ValueError:
            pass
    return default


def select_aloha_worker_count(
    *,
    accel_mode: str,
    n_episodes: int,
    total_frames: int,
    cpu_count: int,
    avail_mem_gb: float | None,
) -> int:
    """Choose episode-level process worker count for ALOHA HDF5 export (bypasses libhdf5 global lock)."""
    mode = str(accel_mode or "auto").strip().lower()
    if mode in {"compat", "cpu_compat"} or n_episodes < 2 or cpu_count < 2:
        return 1
    default_min = _ALOHA_MP_MIN_FRAMES_WIN if sys.platform == "win32" else _ALOHA_MP_MIN_FRAMES_POSIX
    min_frames = _parse_env_int("ROBODATA_ALOHA_MP_MIN_FRAMES", default_min, minimum=1)
    if mode != "cpu_mp":
        if cpu_count < 4 or total_frames < min_frames:
            return 1
        if avail_mem_gb is not None and avail_mem_gb < 3.0:
            return 1
    ram_cap = _ALOHA_MAX_WORKERS
    if avail_mem_gb is not None:
        ram_cap = max(1, int((avail_mem_gb - 1.5) // 0.55))
    return max(1, min(n_episodes, _ALOHA_MAX_WORKERS, ram_cap, max(2, cpu_count // 2)))


def select_v21_worker_plan(
    *,
    accel_mode: str,
    n_episodes: int,
    n_cameras: int,
    has_hw_codec: bool,
    cpu_count: int,
    avail_mem_gb: float | None,
) -> tuple[int, int, int]:
    """Choose (episode_workers, x264_threads_per_stream, hw_session_cap) for LeRobot v2.1 export."""
    mode = str(accel_mode or "auto").strip().lower()
    cams = max(1, int(n_cameras))
    if mode in {"compat", "cpu_compat"} or n_episodes < 2 or cpu_count < 2:
        return 1, max(1, cpu_count // cams), 1
    if avail_mem_gb is not None and avail_mem_gb < 2.5:
        return 1, max(1, cpu_count // cams), 1
    if has_hw_codec:
        ep_workers = min(n_episodes, max(2, min(4, cpu_count // 3)))
        return ep_workers, max(1, cpu_count // max(1, ep_workers)), _HW_SESSION_CAP
    ep_workers = min(n_episodes, _V21_MAX_CPU_WORKERS, max(2, cpu_count // 2))
    return ep_workers, max(1, cpu_count // max(1, ep_workers)), _HW_SESSION_CAP


def select_v3_transform_cam_workers(
    *,
    accel_mode: str,
    n_cameras: int,
    cpu_count: int,
) -> int:
    """Choose per-episode camera thread count for transformed LeRobot v3.0 encoding."""
    mode = str(accel_mode or "auto").strip().lower()
    if mode in {"compat", "cpu_compat"} or n_cameras < 2 or cpu_count < 2:
        return 1
    return min(n_cameras, max(2, min(4, cpu_count)))


def select_ingest_process_workers(file_paths: list[Path], *, min_files: int = 4) -> int:
    """Choose process worker count for multi-file MCAP / ROS1 .bag / RLDS ingest (size-gated)."""
    if os.getenv("ROBODATA_DISABLE_INGEST_MP", "").strip().lower() in {"1", "true", "yes"}:
        return 1
    if os.getenv("ROBODATA_ACCEL_MODE", "").strip().lower() in {"compat", "cpu_compat"}:
        return 1
    n_files = len(file_paths)
    cpu_count = max(1, int(os.cpu_count() or 1))
    if n_files < min_files or cpu_count < 4:
        return 1
    avail_mem = available_memory_gb()
    if avail_mem is not None and avail_mem < 3.0:
        return 1
    default_mb = _INGEST_MP_MIN_MB_WIN if sys.platform == "win32" else _INGEST_MP_MIN_MB_POSIX
    raw_mb = os.getenv("ROBODATA_INGEST_MP_MIN_MB", "").strip()
    min_mb = default_mb
    if raw_mb:
        try:
            min_mb = max(0.0, float(raw_mb))
        except ValueError:
            pass
    total_bytes = 0
    for fp in file_paths:
        try:
            total_bytes += fp.stat().st_size
        except OSError:
            continue
    if (total_bytes / (1024.0 * 1024.0)) < min_mb:
        return 1
    max_w = _INGEST_MAX_WORKERS_WIN if sys.platform == "win32" else _INGEST_MAX_WORKERS_POSIX
    return max(1, min(n_files, max_w, max(2, cpu_count // 2)))


def _describe_single_provider(prov: Any) -> tuple[str, tuple[Any, ...]] | None:
    from .hdf5_loader import Hdf5FrameProvider
    from .hdf5_per_frame import PerFrameHdf5FrameProvider
    from .mcap_loader import McapFrameProvider
    from .rlds_loader import RldsFrameProvider
    from .ros1_bag_loader import Ros1BagFrameProvider

    if isinstance(prov, Hdf5FrameProvider):
        return ("hdf5", (str(prov.file_path), prov.dataset_path, prov.compressed, prov.frame_count, prov.width, prov.height))
    if isinstance(prov, PerFrameHdf5FrameProvider):
        return (
            "per_frame_hdf5",
            ([str(p) for p in prov.frame_files], prov.dataset_path, prov.compressed, prov.width, prov.height),
        )
    if isinstance(prov, McapFrameProvider):
        return ("mcap", (str(prov.file_path), prov.topic, prov.schema_name, prov.log_times, prov.width, prov.height))
    if isinstance(prov, Ros1BagFrameProvider):
        return ("rosbag", (str(prov.bag_path), prov.msg_type, prov._pointers, prov.width, prov.height))
    if isinstance(prov, RldsFrameProvider):
        return ("rlds", (prov._frames, prov.width, prov.height))
    return None


def describe_episode_media(
    cached: dict[str, Any],
    *,
    media_kind: str,
    cameras: list[str],
) -> dict[str, Any] | None:
    """Build a spawn-picklable media source descriptor, or None if any provider cannot be serialized."""
    if not cameras:
        return {"kind": "none"}
    if media_kind != "frames":
        cam_paths = cached.get("camera_paths") or {}
        cam_segments = cached.get("camera_segments") or {}
        if not all(cam in cam_paths for cam in cameras):
            return None
        return {
            "kind": "video",
            "camera_paths": {cam: str(Path(cam_paths[cam]).resolve()) for cam in cameras},
            "camera_segments": {cam: dict(cam_segments.get(cam) or {}) for cam in cameras},
        }
    provs = cached.get("frame_providers") or {}
    specs: dict[str, tuple[str, tuple[Any, ...]]] = {}
    for cam in cameras:
        desc = _describe_single_provider(provs.get(cam))
        if desc is None:
            return None
        specs[cam] = desc
    return {"kind": "frames", "specs": specs}


def _rebuild_single_provider(tag: str, args: tuple[Any, ...]) -> Any:
    from .hdf5_loader import Hdf5FrameProvider
    from .hdf5_per_frame import PerFrameHdf5FrameProvider
    from .mcap_loader import McapFrameProvider
    from .rlds_loader import RldsFrameProvider
    from .ros1_bag_loader import Ros1BagFrameProvider

    if tag == "hdf5":
        fp, dpath, comp, fcnt, w, h = args
        return Hdf5FrameProvider(Path(fp), dpath, compressed=comp, frame_count=fcnt, width=w, height=h)
    if tag == "per_frame_hdf5":
        files, dpath, comp, w, h = args
        return PerFrameHdf5FrameProvider([Path(p) for p in files], dpath, compressed=comp, width=w, height=h)
    if tag == "mcap":
        fp, topic, schema, log_times, w, h = args
        return McapFrameProvider(Path(fp), topic, schema, log_times, width=w, height=h)
    if tag == "rosbag":
        bp, mtype, ptrs, w, h = args
        return Ros1BagFrameProvider(Path(bp), mtype, ptrs, width=w, height=h)
    if tag == "rlds":
        frames, w, h = args
        return RldsFrameProvider(frames, width=w, height=h)
    raise ValueError(f"Unsupported media provider tag: {tag}")


def rebuild_episode_media(desc: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct a local episode `cached` dict inside a child worker process."""
    from .hdf5_per_frame import PerFrameHdf5FrameProvider

    kind = desc.get("kind")
    if kind == "none":
        return {}
    if kind == "video":
        return {
            "camera_paths": {cam: Path(p) for cam, p in desc["camera_paths"].items()},
            "camera_segments": desc["camera_segments"],
        }
    if kind == "frames":
        provs = {cam: _rebuild_single_provider(tag, args) for cam, (tag, args) in desc["specs"].items()}
        pf_provs = [p for p in provs.values() if isinstance(p, PerFrameHdf5FrameProvider)]
        if len(pf_provs) > 1:
            PerFrameHdf5FrameProvider.link_siblings(pf_provs)
        return {"frame_providers": provs}
    raise ValueError(f"Unsupported media descriptor kind: {kind}")


def aloha_hdf5_episode_worker(task: dict[str, Any]) -> tuple[int, int, dict[str, str]]:
    """Top-level spawn-safe worker that writes one `episode_N.hdf5` file in an isolated process."""
    cached = rebuild_episode_media(task["media_desc"])
    actual_codecs: dict[str, str] = {}
    write_aloha_hdf5_episode(
        target=Path(task["target"]),
        new_ep_idx=int(task["new_ep_idx"]),
        export_fps=float(task["export_fps"]),
        ep_unique_tasks=list(task["ep_unique_tasks"]),
        st_seg=task["st_seg"],
        ac_seg=task["ac_seg"],
        ep_rel_ts=task["ep_rel_ts"],
        cameras=list(task["cameras"]),
        cam_slug_map=dict(task["cam_slug_map"]),
        out_dims=dict(task["out_dims"]),
        cached=cached,
        media_kind=str(task["media_kind"]),
        t_in=int(task["t_in"]),
        t_out=int(task["t_out"]),
        pick=task["pick"],
        src_fps=float(task["src_fps"]),
        spec=dict(task["spec"]),
        actual_codecs=actual_codecs,
    )
    return int(task["new_ep_idx"]), int(task["pick"].size), actual_codecs


def run_v3_transformed_export(
    *,
    prepared: list[dict[str, Any]],
    episodes_data: dict[int, dict[str, Any]],
    target: Path,
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    media_kind: str,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    v3_containers: dict[str, av.container.OutputContainer],
    v3_streams: dict[str, av.video.stream.VideoStream],
    v3_stats: dict[str, OnlineRgbStatsAccumulator],
    actual_codecs: dict[str, str],
    pref_codecs: dict[str, str],
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
    cam_workers: int,
    accel_state: dict[str, Any],
    arrays: dict[str, list[np.ndarray]],
    emit: Callable[..., None],
) -> None:
    """Encode transformed LeRobot v3.0 episodes with per-camera thread parallelism."""
    pool: ThreadPoolExecutor | None = (
        ThreadPoolExecutor(max_workers=cam_workers, thread_name_prefix="robodata-v3t-cam")
        if cam_workers > 1 and len(cameras) > 1
        else None
    )
    try:
        for item in prepared:
            new_ep_idx = item["new_ep_idx"]
            old_ep_idx = item["old_ep_idx"]
            emit("exporting", eps_done=new_ep_idx, frames_done=item["global_frame"], episode_index=old_ep_idx, detail=f"ep #{old_ep_idx} (lerobot_v3)", force=(new_ep_idx == 0))
            for k, arr in (
                ("ep", item["ep_idx_arr"]), ("frame", item["fr_idx_arr"]), ("index", item["gl_idx_arr"]),
                ("ts", item["ep_rel_ts"]), ("task", item["ep_task_arr"]), ("state", item["st_seg"]), ("action", item["ac_seg"]),
            ):
                arrays[k].append(arr)
            fb_note, fb_zh, fb_en = encode_v3_transformed_episode_videos(
                target=target, cameras=cameras, out_dims=out_dims, cached=episodes_data[old_ep_idx],
                media_kind=media_kind, t_in=item["t_in"], t_out=item["t_out"], pick=item["pick"],
                src_fps=src_fps, export_fps=export_fps, spec=spec, global_frame=item["global_frame"],
                ep_row=item["ep_row"], v3_containers=v3_containers, v3_streams=v3_streams,
                v3_stats=v3_stats, actual_codecs=actual_codecs, pref_codecs=pref_codecs,
                eff_preset=eff_preset, x264_threads=x264_threads, eff_crf=eff_crf, cam_pool=pool,
            )
            if fb_note is not None:
                accel_state["fallback"] = fb_note
                accel_state["zh"] = fb_zh or accel_state["zh"]
                accel_state["en"] = fb_en or accel_state["en"]
    finally:
        if pool is not None:
            pool.shutdown(wait=True)


def run_v21_export(
    *,
    prepared: list[dict[str, Any]],
    episodes_data: dict[int, dict[str, Any]],
    target: Path,
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    media_kind: str,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    eff_preset: str,
    v21_x264_threads: int,
    eff_crf: int,
    pref_codecs: dict[str, str],
    pref_opts: dict[str, Any],
    actual_codecs: dict[str, str],
    ep_workers: int,
    hw_cap: int,
    accel_state: dict[str, Any],
    emit: Callable[..., None],
) -> list[dict[str, Any]]:
    """Run LeRobot v2.1 per-episode export across a bounded thread pool with deterministic ordering."""
    ordered_stats: list[dict[str, Any] | None] = [None] * len(prepared)
    hw_sem = threading.BoundedSemaphore(max(1, hw_cap)) if ep_workers > 1 else None
    pref_snapshot = dict(pref_codecs)

    def _run_one(item: dict[str, Any]) -> tuple[int, int, int, dict[str, Any], dict[str, str], tuple[str | None, str | None, str | None]]:
        ep_codecs: dict[str, str] = {}
        ep_stat, _upd, fb = write_v21_episode(
            target=target, new_ep_idx=item["new_ep_idx"], ep_idx_arr=item["ep_idx_arr"],
            fr_idx_arr=item["fr_idx_arr"], gl_idx_arr=item["gl_idx_arr"], ep_rel_ts=item["ep_rel_ts"],
            ep_task_arr=item["ep_task_arr"], st_seg=item["st_seg"], ac_seg=item["ac_seg"],
            cameras=cameras, out_dims=out_dims, cached=episodes_data[item["old_ep_idx"]],
            media_kind=media_kind, t_in=item["t_in"], t_out=item["t_out"], pick=item["pick"],
            src_fps=src_fps, export_fps=export_fps, spec=spec, eff_preset=eff_preset,
            x264_threads=v21_x264_threads, eff_crf=eff_crf, pref_codecs=pref_snapshot,
            pref_opts=pref_opts, actual_codecs=ep_codecs, hw_sem=hw_sem,
        )
        return item["new_ep_idx"], item["old_ep_idx"], item["out_len"], ep_stat, ep_codecs, fb

    completed_eps, completed_frames = 0, 0
    if ep_workers <= 1:
        for item in prepared:
            emit("exporting", eps_done=completed_eps, frames_done=completed_frames, episode_index=item["old_ep_idx"], detail=f"ep #{item['old_ep_idx']} (lerobot_v21)", force=(completed_eps == 0))
            idx, _old, flen, ep_stat, ep_codecs, fb = _run_one(item)
            ordered_stats[idx] = ep_stat
            actual_codecs.update(ep_codecs)
            if fb[0] is not None:
                pref_snapshot.update({c: "libx264" for c, v in ep_codecs.items() if v == "libx264"})
                accel_state["fallback"], accel_state["zh"], accel_state["en"] = fb[0], fb[1] or accel_state["zh"], fb[2] or accel_state["en"]
            completed_eps += 1
            completed_frames += flen
        return [s for s in ordered_stats if s is not None]

    emit("exporting", eps_done=0, frames_done=0, episode_index=prepared[0]["old_ep_idx"], detail=f"{ep_workers}w parallel (lerobot_v21)", force=True)
    with ThreadPoolExecutor(max_workers=ep_workers, thread_name_prefix="robodata-v21-ep") as pool:
        futs = [pool.submit(_run_one, item) for item in prepared]
        for fut in as_completed(futs):
            idx, old_id, flen, ep_stat, ep_codecs, fb = fut.result()
            ordered_stats[idx] = ep_stat
            actual_codecs.update(ep_codecs)
            if fb[0] is not None:
                accel_state["fallback"], accel_state["zh"], accel_state["en"] = fb[0], fb[1] or accel_state["zh"], fb[2] or accel_state["en"]
            completed_eps += 1
            completed_frames += flen
            emit("exporting", eps_done=completed_eps, frames_done=completed_frames, episode_index=old_id, detail=f"ep #{old_id} (lerobot_v21)")
    return [s for s in ordered_stats if s is not None]


def run_aloha_hdf5_export(
    *,
    prepared: list[dict[str, Any]],
    episodes_data: dict[int, dict[str, Any]],
    target: Path,
    cameras: list[str],
    cam_slug_map: dict[str, str],
    out_dims: dict[str, tuple[int, int]],
    media_kind: str,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    aloha_workers: int,
    actual_codecs: dict[str, str],
    accel_state: dict[str, Any],
    emit: Callable[..., None],
) -> int:
    """Run ALOHA HDF5 export across processes when eligible, falling back cleanly to serial."""
    mp_tasks: list[dict[str, Any]] | None = None
    if aloha_workers > 1:
        tasks_buf: list[dict[str, Any]] = []
        serializable = True
        for item in prepared:
            media_desc = describe_episode_media(
                episodes_data[item["old_ep_idx"]], media_kind=media_kind, cameras=cameras,
            )
            if media_desc is None:
                serializable = False
                break
            tasks_buf.append({
                "target": str(target), "new_ep_idx": item["new_ep_idx"], "export_fps": export_fps,
                "ep_unique_tasks": item["ep_unique_tasks"], "st_seg": item["st_seg"], "ac_seg": item["ac_seg"],
                "ep_rel_ts": item["ep_rel_ts"], "cameras": cameras, "cam_slug_map": cam_slug_map,
                "out_dims": out_dims, "media_kind": media_kind, "media_desc": media_desc,
                "t_in": item["t_in"], "t_out": item["t_out"], "pick": item["pick"],
                "src_fps": src_fps, "spec": spec,
            })
        if serializable:
            mp_tasks = tasks_buf

    if mp_tasks is not None:
        emit("exporting", eps_done=0, frames_done=0, episode_index=prepared[0]["old_ep_idx"], detail=f"{aloha_workers} procs (aloha_hdf5)", force=True)
        try:
            done_eps, done_frames = 0, 0
            mp_ctx = mp.get_context("spawn")
            with ProcessPoolExecutor(max_workers=aloha_workers, mp_context=mp_ctx) as pool:
                futs = {pool.submit(aloha_hdf5_episode_worker, t): t["new_ep_idx"] for t in mp_tasks}
                for fut in as_completed(futs):
                    ep_idx, flen, ep_codecs = fut.result()
                    actual_codecs.update(ep_codecs)
                    done_eps += 1
                    done_frames += flen
                    emit("exporting", eps_done=done_eps, frames_done=done_frames, episode_index=ep_idx, detail=f"ep #{ep_idx} (aloha_hdf5)")
            return aloha_workers
        except Exception as spawn_exc:
            logger.warning("ALOHA HDF5 multiprocess export failed, falling back to serial: %s", spawn_exc)
            accel_state["fallback"] = f"aloha_mp_fallback ({type(spawn_exc).__name__})"

    done_eps, done_frames = 0, 0
    for item in prepared:
        emit("exporting", eps_done=done_eps, frames_done=done_frames, episode_index=item["old_ep_idx"], detail=f"ep #{item['old_ep_idx']} (aloha_hdf5)", force=(done_eps == 0))
        write_aloha_hdf5_episode(
            target=target, new_ep_idx=item["new_ep_idx"], export_fps=export_fps,
            ep_unique_tasks=item["ep_unique_tasks"], st_seg=item["st_seg"], ac_seg=item["ac_seg"],
            ep_rel_ts=item["ep_rel_ts"], cameras=cameras, cam_slug_map=cam_slug_map,
            out_dims=out_dims, cached=episodes_data[item["old_ep_idx"]], media_kind=media_kind,
            t_in=item["t_in"], t_out=item["t_out"], pick=item["pick"],
            src_fps=src_fps, spec=spec, actual_codecs=actual_codecs,
        )
        done_eps += 1
        done_frames += item["out_len"]
    return 0
