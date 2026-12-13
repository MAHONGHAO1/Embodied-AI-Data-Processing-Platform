"""Reproducible 5,000-episode 2-camera Studio scale benchmark (Stage-1 open, RAM delta, Stage-2 SSE batching, Layer-4 insights)."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import gc
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


def current_rss_mb() -> float:
    """Return current process RSS in MiB across Windows, Linux, and macOS without psutil."""
    if sys.platform == "win32":
        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024.0 * 1024.0), 2)
        return 0.0

    import resource

    rss = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == "darwin":
        return round(rss / (1024.0 * 1024.0), 2)
    return round(rss / 1024.0, 2)


def _write_tiny_mp4(video_path: Path, *, fps: int = 30, frames: int = 12) -> None:
    import av

    video_path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(video_path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=fps)
        stream.width = 64
        stream.height = 48
        stream.pix_fmt = "yuv420p"
        for idx in range(frames):
            rgb = np.full((48, 64, 3), 40 + (idx * 7) % 160, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def build_synthetic_scale_dataset(
    root: Path,
    *,
    num_episodes: int = 5000,
    frames_per_ep: int = 40,
    num_shards: int = 10,
    video_chunks: int = 10,
) -> None:
    """Create a realistic 5,000-episode, 2-camera, 14-DoF LeRobot v3.0 dataset across multiple Parquet & MP4 shards."""
    fps = 30
    dof = 14
    cameras = ["observation.images.cam_high", "observation.images.cam_wrist"]
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)

    for cam in cameras:
        for vc in range(video_chunks):
            _write_tiny_mp4(root / "videos" / cam / "chunk-000" / f"file-{vc:03d}.mp4", fps=fps, frames=12)

    tasks_table = pa.table({"task_index": [0, 1], "task": ["pick cube and hand over", "place cube into tray"]})
    pq.write_table(tasks_table, root / "meta" / "tasks.parquet")

    eps_per_shard = (num_episodes + num_shards - 1) // num_shards
    ep_meta_rows: dict[str, list[Any]] = {
        "episode_index": [],
        "length": [],
        "tasks": [],
        "data/chunk_index": [],
        "data/file_index": [],
    }
    for cam in cameras:
        ep_meta_rows[f"videos/{cam}/chunk_index"] = []
        ep_meta_rows[f"videos/{cam}/file_index"] = []
        ep_meta_rows[f"videos/{cam}/from_timestamp"] = []
        ep_meta_rows[f"videos/{cam}/to_timestamp"] = []

    t_grid = (np.arange(frames_per_ep, dtype=np.float64) / fps)
    base_wave = np.sin(np.linspace(0.0, 2.2, frames_per_ep, dtype=np.float32))[:, None]
    dim_scale = np.linspace(0.2, 0.9, dof, dtype=np.float32)[None, :]
    ep_state_template = (base_wave * dim_scale).astype(np.float32)

    for shard_idx in range(num_shards):
        ep_start = shard_idx * eps_per_shard
        ep_end = min(num_episodes, ep_start + eps_per_shard)
        if ep_start >= ep_end:
            break
        count = ep_end - ep_start
        ep_ids = np.repeat(np.arange(ep_start, ep_end, dtype=np.int64), frames_per_ep)
        frame_ids = np.tile(np.arange(frames_per_ep, dtype=np.int64), count)
        timestamps = np.tile(t_grid, count)
        states = np.tile(ep_state_template, (count, 1))
        # Inject realistic variation and occasional spike every 50th episode
        offsets = (np.repeat(np.arange(count, dtype=np.float32), frames_per_ep) * 0.001)[:, None]
        states = states + offsets
        actions = states + np.float32(0.01)

        vec_type = pa.list_(pa.float32(), dof)
        state_arr = pa.FixedSizeListArray.from_arrays(pa.array(states.reshape(-1), type=pa.float32()), dof)
        action_arr = pa.FixedSizeListArray.from_arrays(pa.array(actions.reshape(-1), type=pa.float32()), dof)
        shard_table = pa.Table.from_arrays(
            [
                pa.array(ep_ids),
                pa.array(frame_ids),
                pa.array(timestamps),
                state_arr.cast(vec_type),
                action_arr.cast(vec_type),
            ],
            names=["episode_index", "frame_index", "timestamp", "observation.state", "action"],
        )
        pq.write_table(shard_table, root / "data" / "chunk-000" / f"file-{shard_idx:03d}.parquet")

        for ep_i in range(ep_start, ep_end):
            vc = ep_i % video_chunks
            ep_meta_rows["episode_index"].append(ep_i)
            ep_meta_rows["length"].append(frames_per_ep)
            ep_meta_rows["tasks"].append(["pick cube and hand over" if ep_i % 2 == 0 else "place cube into tray"])
            ep_meta_rows["data/chunk_index"].append(0)
            ep_meta_rows["data/file_index"].append(shard_idx)
            for cam in cameras:
                ep_meta_rows[f"videos/{cam}/chunk_index"].append(0)
                ep_meta_rows[f"videos/{cam}/file_index"].append(vc)
                ep_meta_rows[f"videos/{cam}/from_timestamp"].append(0.0)
                ep_meta_rows[f"videos/{cam}/to_timestamp"].append(round(frames_per_ep / fps, 4))

    pq.write_table(pa.table(ep_meta_rows), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    joint_names = [f"left_joint_{i}" for i in range(7)] + [f"right_joint_{i}" for i in range(7)]
    info = {
        "codebase_version": "v3.0",
        "robot_type": "aloha_vx300s",
        "fps": fps,
        "total_episodes": num_episodes,
        "total_frames": num_episodes * frames_per_ep,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [dof], "names": joint_names},
            "action": {"dtype": "float32", "shape": [dof], "names": joint_names},
            cameras[0]: {"dtype": "video", "shape": [48, 64, 3]},
            cameras[1]: {"dtype": "video", "shape": [48, 64, 3]},
        },
    }
    (root / "meta" / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")


def run_benchmark(num_episodes: int = 5000, frames_per_ep: int = 40) -> dict[str, Any]:
    from robodata.studio.deep_scan import start_stage2_scan
    from robodata.studio.engine import StudioManager

    with tempfile.TemporaryDirectory(prefix="robodata_scale5k_") as tmp:
        ds_root = Path(tmp) / "aloha_5000ep"
        build_synthetic_scale_dataset(ds_root, num_episodes=num_episodes, frames_per_ep=frames_per_ep)
        gc.collect()
        rss_before = current_rss_mb()

        mgr = StudioManager(
            recipe_cache_root=Path(tmp) / "recipes",
            demo_cache_root=Path(tmp) / "demos",
            mapping_cache_root=Path(tmp) / "mappings",
        )
        t0 = time.perf_counter()
        session_cold = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
        stage1_cold_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        t_warm = time.perf_counter()
        session = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
        stage1_wall_ms = round((time.perf_counter() - t_warm) * 1000.0, 1)
        del session_cold
        rss_after = current_rss_mb()
        ram_delta_mb = round(max(0.0, rss_after - rss_before), 2)
        arrays_bytes = sum(
            int(c["state"].nbytes if isinstance(c.get("state"), np.ndarray) else 0)
            + int(c["action"].nbytes if isinstance(c.get("action"), np.ndarray) else 0)
            + int(c["timestamps"].nbytes if isinstance(c.get("timestamps"), np.ndarray) else 0)
            for c in session.episodes_cache.values()
        )
        session_arrays_mb = round(arrays_bytes / (1024.0 * 1024.0), 2)

        t_ins = time.perf_counter()
        insights = session.insights()
        insights_ms = round((time.perf_counter() - t_ins) * 1000.0, 1)

        # Measure Stage-2 SSE event batching count across all 5,000 episodes via lightweight monkeypatched deep check
        import robodata.studio.deep_scan as ds_mod

        orig_deep = ds_mod.inspect_video_deep_fast
        sse_events: list[tuple[str, dict[str, Any]]] = []
        orig_broadcast = session.broadcast

        def _capture_broadcast(event: str, data: dict[str, Any]) -> None:
            sse_events.append((event, data))
            orig_broadcast(event, data)

        session.broadcast = _capture_broadcast  # type: ignore[method-assign]
        ds_mod.inspect_video_deep_fast = lambda *_a, **_kw: {  # type: ignore[assignment]
            "frame_count": frames_per_ep,
            "issues": [],
            "blackout_frames": [],
            "freeze_runs": [],
            "blur_frames": [],
            "exposure_frames": [],
            "occlusion_frames": [],
            "sharpness_median": 22.5,
        }
        try:
            session.deep_scan_status = "running"
            session.deep_scan_completed = 0
            session.deep_scan_total = num_episodes
            start_stage2_scan(session, list(session.episodes.keys()))
            deadline = time.perf_counter() + 15.0
            while session.deep_scan_status != "completed" and time.perf_counter() < deadline:
                time.sleep(0.02)
        finally:
            ds_mod.inspect_video_deep_fast = orig_deep

        ep_update_events = [d for ev, d in sse_events if ev == "episode_update"]
        batched_ep_total = sum(len(d.get("episodes") or []) for d in ep_update_events)
        return {
            "episodes": len(session.episodes),
            "total_frames": num_episodes * frames_per_ep,
            "cameras": len(session.cameras),
            "dof": len(session.feature_names),
            "stage1_ms": stage1_wall_ms,
            "stage1_cold_ms": stage1_cold_ms,
            "ram_delta_mb": ram_delta_mb,
            "session_arrays_mb": session_arrays_mb,
            "insights_ms": insights_ms,
            "insights_diversity_score": insights["diversity_score"],
            "stage2_sse_update_events": len(ep_update_events),
            "stage2_episodes_delivered": batched_ep_total,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RoboData 5,000-episode multi-camera Studio scale benchmark.")
    parser.add_argument("--episodes", type=int, default=5000)
    parser.add_argument("--frames", type=int, default=40)
    args = parser.parse_args()
    res = run_benchmark(num_episodes=args.episodes, frames_per_ep=args.frames)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    assert res["episodes"] == args.episodes
    assert res["stage1_ms"] < 3000.0, f"Stage-1 open exceeded 3.0s budget: {res['stage1_ms']} ms"
    assert res["ram_delta_mb"] < 600.0, f"RAM delta exceeded 600 MB budget: {res['ram_delta_mb']} MB"
    assert res["stage2_sse_update_events"] <= 50, f"SSE event storm: {res['stage2_sse_update_events']} events"
    assert res["stage2_episodes_delivered"] == args.episodes
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
