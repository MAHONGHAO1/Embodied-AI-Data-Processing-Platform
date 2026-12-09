"""Tests for v1.6.2 cross-hardware adaptive export (multiprocess, first-tier HW probe & safe fallbacks)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import av
import h5py
import numpy as np
from PIL import Image
import pytest

from robodata.studio import export_accel, export_pipeline
from robodata.studio.engine import StudioManager
from robodata.studio.exporter import export_clean_lerobot_v3
from robodata.studio.hdf5_loader import load_hdf5_dataset


def _solid_jpeg(r: int, g: int, b: int, width: int = 64, height: int = 48) -> np.ndarray:
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :, 0] = r
    arr[:, :, 1] = g
    arr[:, :, 2] = b
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=95)
    return np.frombuffer(buf.getvalue(), dtype=np.uint8)


def _make_two_cam_per_frame_ds(root: Path, n_frames: int = 16, *, corrupt_frame: int | None = None) -> dict:
    ep_dir = root / "0"
    ep_dir.mkdir(parents=True)
    for f in range(n_frames):
        with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
            hf.create_dataset("puppet/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("master/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("timestamps", data=np.float64(f * 0.05))
            if corrupt_frame is not None and f == corrupt_frame:
                hf.create_dataset("images/cam_a", data=np.frombuffer(b"\xff\xd8BROKEN", dtype=np.uint8))
            else:
                hf.create_dataset("images/cam_a", data=_solid_jpeg(20 + f * 12, 40, 60))
            hf.create_dataset("images/cam_b", data=_solid_jpeg(30, 240 - f * 10, 80))

    loaded = load_hdf5_dataset(
        root,
        {
            "state_key": "puppet/joint_position",
            "action_key": "master/joint_position",
            "camera_keys": ["images/cam_a", "images/cam_b"],
            "timestamp_key": "timestamps",
            "fps": 20.0,
        },
    )
    ep_cache = {e["episode_index"]: e for e in loaded["episodes"]}
    ep_summary = [
        {"episode_index": 0, "task": "t", "row_count": n_frames, "duration_s": n_frames / 20.0, "score": 100, "grade": "A", "issues": [], "metrics": {}}
    ]
    meta = {"root_path": str(root), "fps": 20.0, "cameras": loaded["cameras"], "media_kind": "frames", "info": {"features": {}}}
    return {"meta": meta, "cache": ep_cache, "summary": ep_summary}


def test_adaptive_planner_low_spec_thresholds_and_compat_mode(monkeypatch: pytest.MonkeyPatch):
    """Low-core, low-RAM, single-camera, small-batch, and compat mode all degrade cleanly to threads."""
    monkeypatch.setattr(export_accel, "probe_hardware_h264_encoder", lambda w, h, fps: None)
    cams = ["cam_a", "cam_b"]
    dims = {"cam_a": (640, 480), "cam_b": (640, 480)}

    # 1. Explicit compat mode
    p_compat = export_accel.select_export_execution_plan(
        accel_mode="compat", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=500, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_compat["use_multiprocess"] is False
    assert p_compat["preferred_codec"] == "libx264"
    assert p_compat["fallback_reason"] == "user_compat_mode"

    # 2. Low CPU cores (<4)
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 2)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)
    p_low_cpu = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=500, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_low_cpu["use_multiprocess"] is False
    assert p_low_cpu["fallback_reason"] == "low_cpu_cores"

    # 3. Low RAM (<4GB)
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 2.5)
    p_low_ram = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=500, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_low_ram["use_multiprocess"] is False
    assert p_low_ram["fallback_reason"] == "low_available_ram"

    # 4. Small batch (< platform threshold: 1200 on Windows, 400 on POSIX)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)
    monkeypatch.delenv("ROBODATA_MP_MIN_FRAMES", raising=False)
    p_small = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=300, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_small["use_multiprocess"] is False
    assert p_small["fallback_reason"] == "small_batch"

    # 5. High-spec + large batch -> multiprocess enabled, capped cleanly at 4
    p_high = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=["c1", "c2", "c3", "c4", "c5", "c6"], total_frames=2000,
        dims_by_cam={f"c{i}": (640, 480) for i in range(1, 7)}, export_fps=20.0,
    )
    assert p_high["use_multiprocess"] is True
    assert p_high["max_process_workers"] == 4


def test_real_multiprocess_export_preserves_order_stats_and_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Spawn per-camera multiprocess export runs end-to-end with strict ordering and acceleration report."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "8")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    ds = _make_two_cam_per_frame_ds(tmp_path / "pf_mp", n_frames=14)
    out_dir = tmp_path / "out_mp"
    events: list[dict] = []

    res = export_clean_lerobot_v3(
        ds["meta"], ds["cache"], ds["summary"], {},
        output_dir=out_dir, mode="physical", accel_mode="auto",
        progress_cb=events.append,
    )

    assert res["episodes_exported"] == 1
    assert res["frames_exported"] == 14
    assert res["timestamp_verification"]["ok"] is True
    assert res["acceleration"]["backend"] == "multiprocess"
    assert res["acceleration"]["process_workers"] == 2
    assert any(ev.get("accel_label") for ev in events)

    # Verify strict frame order across both camera MP4s
    cam_a = out_dir / "videos" / "observation.images.cam_a" / "chunk-000" / "file-000.mp4"
    cam_b = out_dir / "videos" / "observation.images.cam_b" / "chunk-000" / "file-000.mp4"
    with av.open(str(cam_a)) as ca:
        r_means = [float(f.to_ndarray(format="rgb24")[:, :, 0].mean()) for f in ca.decode(video=0)]
    with av.open(str(cam_b)) as cb:
        g_means = [float(f.to_ndarray(format="rgb24")[:, :, 1].mean()) for f in cb.decode(video=0)]
    assert len(r_means) == 14 and len(g_means) == 14
    assert r_means[-1] - r_means[0] > 120.0
    assert g_means[0] - g_means[-1] > 100.0

    # Verify stats & QUALITY_REPORT.json
    stats = json.loads((out_dir / "meta" / "stats.json").read_text(encoding="utf-8"))
    assert stats["observation.images.cam_a"]["count"][0] > 0
    report = json.loads((out_dir / "QUALITY_REPORT.json").read_text(encoding="utf-8"))
    assert report["acceleration"]["backend"] == "multiprocess"


def test_multiprocess_spawn_failure_falls_back_to_threads_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """If spawn fails (e.g. restricted container), exporter falls back to threads and still succeeds."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "4")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    def _boom_start(self):
        raise PermissionError("spawn blocked by sandbox")

    monkeypatch.setattr(export_pipeline.ProcessCameraEncoderWorker, "start", _boom_start)

    ds = _make_two_cam_per_frame_ds(tmp_path / "pf_fb", n_frames=8)
    out_dir = tmp_path / "out_fb"
    res = export_clean_lerobot_v3(
        ds["meta"], ds["cache"], ds["summary"], {},
        output_dir=out_dir, mode="physical", accel_mode="auto",
    )
    assert res["frames_exported"] == 8
    assert res["acceleration"]["backend"] == "multithread"
    assert res["acceleration"]["fallback_reason"] == "multiprocess_spawn_failed"


def test_multiprocess_corrupt_frame_aborts_cleanly_without_partial_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Corrupt frame inside a child process propagates error cleanly and wipes partial output."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "4")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    ds = _make_two_cam_per_frame_ds(tmp_path / "pf_corrupt_mp", n_frames=10, corrupt_frame=5)
    out_dir = tmp_path / "out_corrupt_mp"
    with pytest.raises(Exception):
        export_clean_lerobot_v3(
            ds["meta"], ds["cache"], ds["summary"], {},
            output_dir=out_dir, mode="physical", accel_mode="auto",
        )
    assert not out_dir.exists()


def test_per_camera_hw_session_limit_falls_back_single_stream_to_libx264(tmp_path: Path):
    """open_h264_output_stream falls back to libx264 when a HW encoder cannot open, and summary reports hybrid GPU."""
    out_mp4 = tmp_path / "single_cam.mp4"
    # Even if preferred_codec is h264_nvenc on a CPU-only machine, open_h264_output_stream must succeed via libx264
    container, stream, used = export_accel.open_h264_output_stream(
        out_mp4,
        width=64,
        height=48,
        export_fps=20.0,
        preset="veryfast",
        x264_threads=2,
        preferred_codec="h264_nvenc",
    )
    try:
        assert used in {"h264_nvenc", "libx264"}
        vf = av.VideoFrame.from_ndarray(np.zeros((48, 64, 3), dtype=np.uint8), format="rgb24").reformat(format="yuv420p")
        vf.pts = 0
        for pkt in stream.encode(vf):
            container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)
    finally:
        container.close()
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0

    # Verify hybrid GPU + libx264 partial-fallback summary formatting
    plan = {"accel_mode": "auto", "cpu_count": 16, "available_mem_gb": 32.0, "fallback_reason": None}
    summary = export_accel.build_acceleration_summary(
        plan=plan,
        effective_mode="physical",
        actual_codecs={"cam_1": "h264_nvenc", "cam_2": "h264_nvenc", "cam_3": "libx264"},
        process_worker_count=3,
    )
    assert summary["hw_accelerated"] is True
    assert summary["hw_partial_fallback"] is True
    assert "h264_nvenc×2" in summary["label_zh"]
    assert "libx264×1" in summary["label_zh"]


def test_studio_manager_compat_export_mode_returns_acceleration_info(tmp_path: Path):
    """StudioManager.export_session forwards accel_mode='compat' cleanly."""
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes", mapping_cache_root=tmp_path / "mappings")
    root = tmp_path / "pf_compat"
    _make_two_cam_per_frame_ds(root, n_frames=6)
    session = mgr.open_dataset(kind="local", path=str(root), start_deep_scan=False)
    out_dir = tmp_path / "out_compat"
    res = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical", accel_mode="compat")
    assert res["acceleration"]["accel_mode"] == "compat"
    assert res["acceleration"]["backend"] == "compat_thread"
    assert res["acceleration"]["process_workers"] == 0
