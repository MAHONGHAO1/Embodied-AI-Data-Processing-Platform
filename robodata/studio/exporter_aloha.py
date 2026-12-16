"""Format-specific writers (ALOHA HDF5, LeRobot v2.1, transformed LeRobot v3.0) for multiformat export."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import shutil
import threading
from typing import Any

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .calibration_sync import copy_calibration_sync_sidecars
from .export_accel import build_lerobot_v3_features, open_h264_output_stream
from .export_pipeline import OnlineRgbStatsAccumulator, numpy_2d_to_arrow_list
from .formats_common import _get_h5py
from .lerobot_stats import (
    _compute_scalar_stats,
    _compute_vector_stats,
    _extract_channel_names,
    compute_lerobot_stats,
    verify_exported_timestamps,
    write_lerobot_v3_tasks_parquet,
)
from .logging_utils import get_studio_logger
from .transforms import iter_episode_rgb_frames

logger = get_studio_logger(__name__)


def _short_cam_name(cam: str) -> str:
    tail = cam.split(".")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", tail).strip("_")
    return cleaned or "cam"


def unique_cam_names(cameras: list[str]) -> dict[str, str]:
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for cam in cameras:
        base = _short_cam_name(cam)
        cand = base
        suffix = 1
        while cand in used:
            cand = f"{base}_{suffix}"
            suffix += 1
        used.add(cand)
        mapping[cam] = cand
    return mapping


def cleanup_partial_output(target: Path, *, created_target: bool) -> None:
    if created_target and target.exists():
        shutil.rmtree(target, ignore_errors=True)
        return
    if not target.is_dir():
        return
    for child in ("meta", "data", "videos", "QUALITY_REPORT.json", "QUALITY_REPORT.md", "QUALITY_REPORT.html"):
        p = target / child
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink(missing_ok=True)
    for ep_h5 in target.glob("episode_*.hdf5"):
        ep_h5.unlink(missing_ok=True)


def write_aloha_hdf5_episode(
    *,
    target: Path,
    new_ep_idx: int,
    export_fps: float,
    ep_unique_tasks: list[str],
    st_seg: np.ndarray,
    ac_seg: np.ndarray,
    ep_rel_ts: np.ndarray,
    cameras: list[str],
    cam_slug_map: dict[str, str],
    out_dims: dict[str, tuple[int, int]],
    cached: dict[str, Any],
    media_kind: str,
    t_in: int,
    t_out: int,
    pick: np.ndarray,
    src_fps: float,
    spec: dict[str, Any],
    actual_codecs: dict[str, str],
) -> None:
    h5py = _get_h5py()
    ep_h5 = target / f"episode_{new_ep_idx}.hdf5"
    out_len = int(pick.size)
    with h5py.File(ep_h5, "w") as hf:
        hf.attrs["sim"] = False
        hf.attrs["compress"] = False
        hf.attrs["fps"] = float(export_fps)
        hf.attrs["task"] = ep_unique_tasks[0] if ep_unique_tasks else "robot demonstration"
        hf.create_dataset("action", data=ac_seg, dtype="float32")
        hf.create_dataset("timestamps", data=ep_rel_ts, dtype="float32")
        obs = hf.create_group("observations")
        obs.create_dataset("qpos", data=st_seg, dtype="float32")
        if cameras:
            img_grp = obs.create_group("images")
            for cam in cameras:
                w, h = out_dims[cam]
                dset = img_grp.create_dataset(
                    cam_slug_map[cam],
                    shape=(out_len, h, w, 3),
                    dtype="uint8",
                    chunks=(1, h, w, 3),
                    compression="gzip",
                    compression_opts=1,
                )
                for fi, rgb in enumerate(
                    iter_episode_rgb_frames(
                        cached=cached, media_kind=media_kind, cam=cam,
                        t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
                    )
                ):
                    dset[fi] = rgb
                actual_codecs[cam] = "hdf5_rgb"


def _encode_v3_transformed_single_camera(
    *,
    target: Path,
    cam: str,
    dims: tuple[int, int],
    cached: dict[str, Any],
    media_kind: str,
    t_in: int,
    t_out: int,
    pick: np.ndarray,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    global_frame: int,
    v3_containers: dict[str, av.container.OutputContainer],
    v3_streams: dict[str, av.video.stream.VideoStream],
    v3_stats: dict[str, OnlineRgbStatsAccumulator],
    cur_codec: str,
    pref_codec: str,
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
) -> tuple[str, str, tuple[str | None, str | None, str | None]]:
    w, h = dims
    used_codec = cur_codec
    fallback: tuple[str | None, str | None, str | None] = (None, None, None)
    for lf, rgb in enumerate(
        iter_episode_rgb_frames(
            cached=cached, media_kind=media_kind, cam=cam,
            t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
        )
    ):
        if v3_stats[cam].should_sample(global_frame + lf):
            v3_stats[cam].add_rgb(rgb)
        vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
        if used_codec != "libx264":
            vf = vf.reformat(format="yuv420p")
        vf.pts = global_frame + lf
        try:
            for pkt in v3_streams[cam].encode(vf):
                v3_containers[cam].mux(pkt)
        except Exception as enc_exc:
            if global_frame + lf != 0 or used_codec == "libx264":
                raise
            v3_containers[cam].close()
            out_p = target / "videos" / cam / "chunk-000" / "file-000.mp4"
            out_p.unlink(missing_ok=True)
            c2, s2, _ = open_h264_output_stream(
                out_p, width=w, height=h, export_fps=export_fps, preset=eff_preset,
                x264_threads=x264_threads, video_crf=eff_crf, preferred_codec="libx264",
            )
            v3_containers[cam], v3_streams[cam] = c2, s2
            used_codec = "libx264"
            fallback = (
                f"{pref_codec or 'hw'} 帧编码回退 libx264 ({type(enc_exc).__name__})",
                "CPU 多线程 (libx264 · GPU 回退)",
                "CPU multithread (libx264 · GPU fallback)",
            )
            vf2 = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            vf2.pts = 0
            for pkt in s2.encode(vf2):
                c2.mux(pkt)
    return cam, used_codec, fallback


def encode_v3_transformed_episode_videos(
    *,
    target: Path,
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    cached: dict[str, Any],
    media_kind: str,
    t_in: int,
    t_out: int,
    pick: np.ndarray,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    global_frame: int,
    ep_row: dict[str, Any],
    v3_containers: dict[str, av.container.OutputContainer],
    v3_streams: dict[str, av.video.stream.VideoStream],
    v3_stats: dict[str, OnlineRgbStatsAccumulator],
    actual_codecs: dict[str, str],
    pref_codecs: dict[str, str],
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
    cam_pool: ThreadPoolExecutor | None = None,
) -> tuple[str | None, str | None, str | None]:
    out_len = int(pick.size)
    new_from = round(global_frame / export_fps, 6)
    new_to = round((global_frame + out_len) / export_fps, 6)
    fallback_note: str | None = None
    fallback_zh: str | None = None
    fallback_en: str | None = None

    def _run_cam(cam: str) -> tuple[str, str, tuple[str | None, str | None, str | None]]:
        return _encode_v3_transformed_single_camera(
            target=target, cam=cam, dims=out_dims[cam], cached=cached, media_kind=media_kind,
            t_in=t_in, t_out=t_out, pick=pick, src_fps=src_fps, export_fps=export_fps, spec=spec,
            global_frame=global_frame, v3_containers=v3_containers, v3_streams=v3_streams,
            v3_stats=v3_stats, cur_codec=str(actual_codecs.get(cam) or "libx264"),
            pref_codec=str(pref_codecs.get(cam) or "libx264"),
            eff_preset=eff_preset, x264_threads=x264_threads, eff_crf=eff_crf,
        )

    if cam_pool is not None and len(cameras) > 1:
        results = [fut.result() for fut in [cam_pool.submit(_run_cam, cam) for cam in cameras]]
    else:
        results = [_run_cam(cam) for cam in cameras]

    for cam, used_codec, fb in results:
        actual_codecs[cam] = used_codec
        if fb[0] is not None:
            fallback_note, fallback_zh, fallback_en = fb
        ep_row[f"videos/{cam}/chunk_index"] = 0
        ep_row[f"videos/{cam}/file_index"] = 0
        ep_row[f"videos/{cam}/from_timestamp"] = new_from
        ep_row[f"videos/{cam}/to_timestamp"] = new_to
    return fallback_note, fallback_zh, fallback_en


def write_v21_episode(
    *,
    target: Path,
    new_ep_idx: int,
    ep_idx_arr: np.ndarray,
    fr_idx_arr: np.ndarray,
    gl_idx_arr: np.ndarray,
    ep_rel_ts: np.ndarray,
    ep_task_arr: np.ndarray,
    st_seg: np.ndarray,
    ac_seg: np.ndarray,
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    cached: dict[str, Any],
    media_kind: str,
    t_in: int,
    t_out: int,
    pick: np.ndarray,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
    pref_codecs: dict[str, str],
    pref_opts: dict[str, Any],
    actual_codecs: dict[str, str],
    hw_sem: threading.BoundedSemaphore | None = None,
) -> tuple[dict[str, Any], dict[str, str], tuple[str | None, str | None, str | None]]:
    chunk_idx = new_ep_idx // 1000
    chunk_dir = target / "data" / f"chunk-{chunk_idx:03d}"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    ep_tbl = pa.table({
        "episode_index": pa.array(ep_idx_arr, type=pa.int64()),
        "frame_index": pa.array(fr_idx_arr, type=pa.int64()),
        "index": pa.array(gl_idx_arr, type=pa.int64()),
        "timestamp": pa.array(ep_rel_ts, type=pa.float32()),
        "task_index": pa.array(ep_task_arr, type=pa.int64()),
        "observation.state": numpy_2d_to_arrow_list(st_seg),
        "action": numpy_2d_to_arrow_list(ac_seg),
    })
    pq.write_table(ep_tbl, chunk_dir / f"episode_{new_ep_idx:06d}.parquet")
    st_stats, _ = _compute_vector_stats(st_seg)
    ac_stats, _ = _compute_vector_stats(ac_seg)
    ep_stats_entry: dict[str, Any] = {
        "observation.state": st_stats,
        "action": ac_stats,
        "timestamp": _compute_scalar_stats(ep_rel_ts),
        "frame_index": _compute_scalar_stats(fr_idx_arr),
        "episode_index": _compute_scalar_stats(ep_idx_arr),
        "index": _compute_scalar_stats(gl_idx_arr),
        "task_index": _compute_scalar_stats(ep_task_arr),
    }
    fallback: tuple[str | None, str | None, str | None] = (None, None, None)
    updated_prefs = dict(pref_codecs)
    for cam in cameras:
        cam_stats, used_c, cam_fb = _encode_v21_camera(
            target=target, chunk_idx=chunk_idx, new_ep_idx=new_ep_idx, cam=cam,
            dims=out_dims[cam], cached=cached, media_kind=media_kind, t_in=t_in, t_out=t_out,
            pick=pick, src_fps=src_fps, export_fps=export_fps, spec=spec,
            eff_preset=eff_preset, x264_threads=x264_threads, eff_crf=eff_crf,
            pref_codec=str(updated_prefs.get(cam) or "libx264"), pref_opt=pref_opts.get(cam),
            hw_sem=hw_sem,
        )
        actual_codecs[cam] = used_c
        if cam_fb[0] is not None:
            updated_prefs[cam] = "libx264"
            fallback = cam_fb
        if cam_stats is not None:
            ep_stats_entry[cam] = cam_stats
    return {"episode_index": new_ep_idx, "stats": ep_stats_entry}, updated_prefs, fallback


def _encode_v21_camera(
    *,
    target: Path,
    chunk_idx: int,
    new_ep_idx: int,
    cam: str,
    dims: tuple[int, int],
    cached: dict[str, Any],
    media_kind: str,
    t_in: int,
    t_out: int,
    pick: np.ndarray,
    src_fps: float,
    export_fps: float,
    spec: dict[str, Any],
    eff_preset: str,
    x264_threads: int,
    eff_crf: int,
    pref_codec: str,
    pref_opt: Any,
    hw_sem: threading.BoundedSemaphore | None = None,
) -> tuple[dict[str, Any] | None, str, tuple[str | None, str | None, str | None]]:
    w, h = dims
    v_out = target / "videos" / f"chunk-{chunk_idx:03d}" / cam / f"episode_{new_ep_idx:06d}.mp4"
    v_out.parent.mkdir(parents=True, exist_ok=True)
    acc = OnlineRgbStatsAccumulator(max_samples=24, total_expected_frames=int(pick.size))
    wants_hw = pref_codec in {"h264_nvenc", "h264_videotoolbox"}
    sem_held = False
    if wants_hw and hw_sem is not None:
        hw_sem.acquire()
        sem_held = True
    c_out: av.container.OutputContainer | None = None
    fallback: tuple[str | None, str | None, str | None] = (None, None, None)
    try:
        c_out, s_out, used = open_h264_output_stream(
            v_out, width=w, height=h, export_fps=export_fps, preset=eff_preset,
            x264_threads=x264_threads, video_crf=eff_crf,
            preferred_codec=pref_codec, preferred_opts=pref_opt,
        )
        if sem_held and used == "libx264":
            hw_sem.release()  # type: ignore[union-attr]
            sem_held = False
        for pts, rgb in enumerate(
            iter_episode_rgb_frames(
                cached=cached, media_kind=media_kind, cam=cam,
                t_in=t_in, t_out=t_out, pick_idx=pick, src_fps=src_fps, spec=spec, target_dims=(w, h),
            )
        ):
            if acc.should_sample(pts):
                acc.add_rgb(rgb)
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            if used != "libx264":
                vf = vf.reformat(format="yuv420p")
            vf.pts = pts
            try:
                for pkt in s_out.encode(vf):
                    c_out.mux(pkt)
            except Exception as enc_exc:
                if pts != 0 or used == "libx264":
                    raise
                prev_codec = used
                c_out.close()
                c_out = None
                if sem_held:
                    hw_sem.release()  # type: ignore[union-attr]
                    sem_held = False
                v_out.unlink(missing_ok=True)
                c_out, s_out, used = open_h264_output_stream(
                    v_out, width=w, height=h, export_fps=export_fps, preset=eff_preset,
                    x264_threads=x264_threads, video_crf=eff_crf, preferred_codec="libx264",
                )
                fallback = (
                    f"{prev_codec} 帧编码回退 libx264 ({type(enc_exc).__name__})",
                    "CPU 多线程 (libx264 · GPU 回退)",
                    "CPU multithread (libx264 · GPU fallback)",
                )
                vf2 = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                vf2.pts = 0
                for pkt in s_out.encode(vf2):
                    c_out.mux(pkt)
        for pkt in s_out.encode():
            c_out.mux(pkt)
    finally:
        if c_out is not None:
            c_out.close()
        if sem_held and hw_sem is not None:
            hw_sem.release()
    return (acc.finalize() if acc.sampled > 0 else None), used, fallback


def write_multiformat_v3_metadata(
    *,
    target: Path,
    info: dict[str, Any],
    session_meta: dict[str, Any],
    first_ep_meta: dict[str, Any],
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    export_fps: float,
    state_dim: int,
    action_dim: int,
    splits: dict[str, str],
    tasks_list: list[str],
    new_episode_rows: list[dict[str, Any]],
    arrays: dict[str, list[np.ndarray]],
    v3_stats: dict[str, OnlineRgbStatsAccumulator],
    emit: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    src_features = info.get("features") or {}
    all_ep_arr = np.concatenate(arrays["ep"])
    all_frame_arr = np.concatenate(arrays["frame"])
    all_index_arr = np.concatenate(arrays["index"])
    all_ts_arr = np.concatenate(arrays["ts"])
    all_task_arr = np.concatenate(arrays["task"])
    state_all = np.ascontiguousarray(np.concatenate(arrays["state"], axis=0), dtype=np.float32)
    action_all = np.ascontiguousarray(np.concatenate(arrays["action"], axis=0), dtype=np.float32)
    global_frame = len(all_ep_arr)

    pq.write_table(
        pa.table({
            "episode_index": pa.array(all_ep_arr, type=pa.int64()),
            "frame_index": pa.array(all_frame_arr, type=pa.int64()),
            "index": pa.array(all_index_arr, type=pa.int64()),
            "timestamp": pa.array(all_ts_arr, type=pa.float32()),
            "task_index": pa.array(all_task_arr, type=pa.int64()),
            "observation.state": numpy_2d_to_arrow_list(state_all),
            "action": numpy_2d_to_arrow_list(action_all),
        }),
        target / "data" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(pa.Table.from_pylist(new_episode_rows), target / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    write_lerobot_v3_tasks_parquet(target / "meta" / "tasks.parquet", tasks_list)
    new_features = build_lerobot_v3_features(
        src_features=src_features, first_ep_meta=first_ep_meta, cameras=cameras,
        effective_mode="physical", phys_dims=out_dims, export_fps=export_fps,
        state_dim=state_dim, action_dim=action_dim,
    )
    new_info: dict[str, Any] = {
        "codebase_version": "v3.0",
        "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
        "total_episodes": len(new_episode_rows), "total_frames": global_frame,
        "total_tasks": len(tasks_list), "chunks_size": 1000, "fps": export_fps, "splits": splits,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "features": new_features,
    }
    if cameras:
        new_info["video_path"] = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
    (target / "meta" / "info.json").write_text(json.dumps(new_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")

    emit("computing_stats", eps_done=len(new_episode_rows), frames_done=global_frame, detail="stats.json")
    pre_stats = {c: acc.finalize() for c, acc in v3_stats.items() if acc.sampled > 0}
    stats_payload, stats_warnings = compute_lerobot_stats(
        target_root=target, cameras=cameras, all_state=state_all, all_action=action_all,
        all_ts=all_ts_arr, all_frame_idx=all_frame_arr, all_ep_idx=all_ep_arr,
        all_index=all_index_arr, all_task_idx=all_task_arr,
        state_names=_extract_channel_names(src_features, "observation.state"),
        action_names=_extract_channel_names(src_features, "action"),
        precomputed_camera_stats=pre_stats,
    )
    (target / "meta" / "stats.json").write_text(json.dumps(stats_payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    src_root = Path(str(session_meta["root_path"])) if session_meta.get("root_path") else None
    copy_calibration_sync_sidecars(src_root, target)
    emit("verifying", eps_done=len(new_episode_rows), frames_done=global_frame, detail="PTS")
    ts_verify = verify_exported_timestamps(target, new_episode_rows, cameras, export_fps)
    return stats_warnings, ts_verify


def write_multiformat_v21_metadata(
    *,
    target: Path,
    info: dict[str, Any],
    session_meta: dict[str, Any],
    first_ep_meta: dict[str, Any],
    cameras: list[str],
    out_dims: dict[str, tuple[int, int]],
    export_fps: float,
    state_dim: int,
    action_dim: int,
    splits: dict[str, str],
    tasks_list: list[str],
    new_episode_rows: list[dict[str, Any]],
    global_frame: int,
    v21_ep_stats: list[dict[str, Any]],
) -> None:
    src_features = info.get("features") or {}
    new_features = build_lerobot_v3_features(
        src_features=src_features, first_ep_meta=first_ep_meta, cameras=cameras,
        effective_mode="physical", phys_dims=out_dims, export_fps=export_fps,
        state_dim=state_dim, action_dim=action_dim, video_info_key="video_info",
    )
    total_chunks = max(1, math.ceil(len(new_episode_rows) / 1000))
    v21_info: dict[str, Any] = {
        "codebase_version": "v2.1",
        "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
        "total_episodes": len(new_episode_rows), "total_frames": global_frame,
        "total_tasks": len(tasks_list), "total_videos": len(new_episode_rows) * len(cameras),
        "total_chunks": total_chunks, "chunks_size": 1000, "fps": export_fps, "splits": splits,
        "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
        "features": new_features,
    }
    if cameras:
        v21_info["video_path"] = "videos/chunk-{episode_chunk:03d}/{video_key}/episode_{episode_index:06d}.mp4"
    (target / "meta" / "info.json").write_text(json.dumps(v21_info, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (target / "meta" / "tasks.jsonl").write_text(
        "\n".join(json.dumps({"task_index": i, "task": t}, ensure_ascii=False, allow_nan=False) for i, t in enumerate(tasks_list)) + "\n",
        encoding="utf-8",
    )
    (target / "meta" / "episodes.jsonl").write_text(
        "\n".join(
            json.dumps({"episode_index": r["episode_index"], "tasks": r["tasks"], "length": r["length"]}, ensure_ascii=False, allow_nan=False)
            for r in new_episode_rows
        ) + "\n",
        encoding="utf-8",
    )
    (target / "meta" / "episodes_stats.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False, allow_nan=False) for item in v21_ep_stats) + "\n",
        encoding="utf-8",
    )
    src_root = Path(str(session_meta["root_path"])) if session_meta.get("root_path") else None
    copy_calibration_sync_sidecars(src_root, target)
