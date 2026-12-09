"""Tests for v1.6.2 cross-hardware adaptive export (multiprocess, first-tier HW probe & safe fallbacks)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import av
from fastapi.testclient import TestClient
import h5py
import numpy as np
from PIL import Image
import pytest

from robodata.studio import export_accel, export_pipeline
from robodata.studio.engine import StudioManager, get_studio_manager
from robodata.studio.exporter import export_clean_lerobot_v3
from robodata.studio.hdf5_loader import load_hdf5_dataset
from robodata.web import create_app


def _solid_jpeg(r: int, g: int, b: int, width: int = 64, height: int = 48) -> np.ndarray:
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :, 0] = r
    arr[:, :, 1] = g
    arr[:, :, 2] = b
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=95)
    return np.frombuffer(buf.getvalue(), dtype=np.uint8)


def _make_per_frame_ds(
    root: Path,
    n_frames: int = 40,
    *,
    cam_keys: list[str] | None = None,
    corrupt_frame: int | None = None,
) -> dict:
    cams = cam_keys or ["images/cam_a", "images/cam_b"]
    ep_dir = root / "0"
    ep_dir.mkdir(parents=True)
    for f in range(n_frames):
        with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
            hf.create_dataset("puppet/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("master/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("timestamps", data=np.float64(f * 0.05))
            for ci, ckey in enumerate(cams):
                if corrupt_frame is not None and f == corrupt_frame and ci == 0:
                    hf.create_dataset(ckey, data=np.frombuffer(b"\xff\xd8BROKEN", dtype=np.uint8))
                elif ci == 0:
                    hf.create_dataset(ckey, data=_solid_jpeg(min(250, 15 + f * 5), 40, 60))
                elif ci == 1:
                    hf.create_dataset(ckey, data=_solid_jpeg(30, max(10, 245 - f * 5), 80))
                else:
                    hf.create_dataset(ckey, data=_solid_jpeg(50, 80, min(250, 20 + f * 5)))

    loaded = load_hdf5_dataset(
        root,
        {
            "state_key": "puppet/joint_position",
            "action_key": "master/joint_position",
            "camera_keys": cams,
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


def test_adaptive_planner_all_branches_and_heterogeneous_resolutions(monkeypatch: pytest.MonkeyPatch):
    """Planner covers compat, low CPU/RAM, small batch, single cam, 0 cam, video, raw frames, and mixed-res GPU."""
    monkeypatch.setattr(export_accel, "probe_hardware_h264_config", lambda w, h, fps: None)
    cams = ["cam_a", "cam_b"]
    dims = {"cam_a": (640, 480), "cam_b": (640, 480)}

    with pytest.raises(ValueError, match="accel_mode"):
        export_accel.select_export_execution_plan(
            accel_mode="turbo", effective_mode="physical", media_kind="frames",
            cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
        )

    # 1. Explicit compat mode
    p_compat = export_accel.select_export_execution_plan(
        accel_mode="compat", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_compat["use_multiprocess"] is False
    assert p_compat["fallback_reason"] == "user_compat_mode"

    # 2. Zero-camera tabular export
    p_nocam = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=[], total_frames=2000, dims_by_cam={}, export_fps=20.0,
    )
    assert p_nocam["preview_label_zh"] == "纯表格导出"
    nocam_summary = export_accel.build_acceleration_summary(
        plan=p_nocam, effective_mode="physical", actual_codecs={}, process_worker_count=0,
    )
    assert nocam_summary["backend"] == "tabular"
    assert nocam_summary["label_zh"] == "纯表格导出"

    # 3. Single camera
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)
    p_single = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=["cam_a"], total_frames=2000, dims_by_cam={"cam_a": (640, 480)}, export_fps=20.0,
    )
    assert p_single["use_multiprocess"] is False
    assert p_single["fallback_reason"] == "single_camera"

    # 4. Uncompressed / predecoded frames skip multiprocess to avoid GB-scale IPC bloat
    p_raw = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
        has_compressed_hdf5_frames=False,
    )
    assert p_raw["use_multiprocess"] is False
    assert p_raw["fallback_reason"] == "uncompressed_or_predecoded"

    # 5. Video source physical recut uses threads
    p_vid = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="video",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_vid["use_multiprocess"] is False
    assert p_vid["fallback_reason"] == "video_source_threads"

    # 6. Low CPU cores (<4), low RAM (<4GB), and small batch
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 2)
    assert export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
    )["fallback_reason"] == "low_cpu_cores"

    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 2.5)
    assert export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
    )["fallback_reason"] == "low_available_ram"

    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)
    monkeypatch.delenv("ROBODATA_MP_MIN_FRAMES", raising=False)
    assert export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=300, dims_by_cam=dims, export_fps=20.0,
    )["fallback_reason"] == "small_batch"

    # 7. Heterogeneous camera resolutions: probe per camera so cam_small stays libx264 while cam_hd gets NVENC
    monkeypatch.setattr(
        export_accel,
        "probe_hardware_h264_config",
        lambda w, h, fps: ("h264_nvenc", {"preset": "p4", "cq": "23"}) if w >= 320 else None,
    )
    p_mixed_res = export_accel.select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=["cam_hd", "cam_tiny"], total_frames=2000,
        dims_by_cam={"cam_hd": (640, 480), "cam_tiny": (128, 96)}, export_fps=20.0,
    )
    assert p_mixed_res["preferred_codecs"] == {"cam_hd": "h264_nvenc", "cam_tiny": "libx264"}
    assert p_mixed_res["preferred_opts"] == {"cam_hd": {"preset": "p4", "cq": "23"}}
    assert p_mixed_res["use_multiprocess"] is True
    assert p_mixed_res["max_process_workers"] == 2


def test_real_multiprocess_multi_batch_and_mixed_proc_thread_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exercise >=2 full IPC batches (40 frames > 16) AND mixed 2-process + 1-thread (3 cameras, max_procs=2)."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "10")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 4)  # max_procs = min(3, 4, max(2, 2)) = 2
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    ds = _make_per_frame_ds(
        tmp_path / "pf_mp_mixed",
        n_frames=40,
        cam_keys=["images/cam_a", "images/cam_b", "images/cam_c"],
    )
    out_dir = tmp_path / "out_mp_mixed"
    events: list[dict] = []

    res = export_clean_lerobot_v3(
        ds["meta"], ds["cache"], ds["summary"], {},
        output_dir=out_dir, mode="physical", accel_mode="auto",
        progress_cb=events.append,
    )

    assert res["episodes_exported"] == 1
    assert res["frames_exported"] == 40
    assert res["timestamp_verification"]["ok"] is True
    assert res["acceleration"]["backend"] == "multiprocess"
    assert res["acceleration"]["process_workers"] == 2  # 2 spawn processes + 1 thread worker
    assert any(ev.get("accel_label") for ev in events)

    # Verify strict frame order across all 3 cameras (both process workers AND the 3rd thread worker)
    cam_a = out_dir / "videos" / "observation.images.cam_a" / "chunk-000" / "file-000.mp4"
    cam_b = out_dir / "videos" / "observation.images.cam_b" / "chunk-000" / "file-000.mp4"
    cam_c = out_dir / "videos" / "observation.images.cam_c" / "chunk-000" / "file-000.mp4"
    with av.open(str(cam_a)) as ca:
        r_means = [float(f.to_ndarray(format="rgb24")[:, :, 0].mean()) for f in ca.decode(video=0)]
    with av.open(str(cam_b)) as cb:
        g_means = [float(f.to_ndarray(format="rgb24")[:, :, 1].mean()) for f in cb.decode(video=0)]
    with av.open(str(cam_c)) as cc:
        b_means = [float(f.to_ndarray(format="rgb24")[:, :, 2].mean()) for f in cc.decode(video=0)]
    assert len(r_means) == 40 and len(g_means) == 40 and len(b_means) == 40
    assert r_means[-1] - r_means[0] > 160.0
    assert g_means[0] - g_means[-1] > 160.0
    assert b_means[-1] - b_means[0] > 160.0

    report = json.loads((out_dir / "QUALITY_REPORT.json").read_text(encoding="utf-8"))
    assert report["acceleration"]["backend"] == "multiprocess"
    assert report["acceleration"]["process_workers"] == 2


def test_partial_spawn_failure_on_second_camera_cleans_up_and_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """If camera #1 starts fine and camera #2 fails spawn, camera #1 is cleaned up and export succeeds via threads."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "4")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    real_start = export_pipeline.ProcessCameraEncoderWorker.start
    call_count = {"n": 0}

    def _fail_second_start(self):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise PermissionError("second spawn blocked")
        return real_start(self)

    monkeypatch.setattr(export_pipeline.ProcessCameraEncoderWorker, "start", _fail_second_start)

    ds = _make_per_frame_ds(tmp_path / "pf_partial_fb", n_frames=10)
    out_dir = tmp_path / "out_partial_fb"
    res = export_clean_lerobot_v3(
        ds["meta"], ds["cache"], ds["summary"], {},
        output_dir=out_dir, mode="physical", accel_mode="auto",
    )
    assert call_count["n"] == 2
    assert res["frames_exported"] == 10
    assert res["acceleration"]["backend"] == "multithread"
    assert res["acceleration"]["fallback_reason"] == "multiprocess_spawn_failed"


def test_multiprocess_corrupt_frame_reports_root_cause_through_http_422(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mid-stream corrupt frame in multi-batch multiprocess export surfaces cam_a error cleanly via HTTP 422."""
    monkeypatch.setenv("ROBODATA_MP_MIN_FRAMES", "10")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)

    root = tmp_path / "pf_corrupt_http"
    _make_per_frame_ds(root, n_frames=40, corrupt_frame=25)

    app = create_app()
    client = TestClient(app)
    open_resp = client.post("/api/studio/open", json={"kind": "local", "path": str(root)})
    assert open_resp.status_code == 200
    session_id = open_resp.json()["session_id"]

    out_dir = tmp_path / "out_corrupt_http"
    exp_resp = client.post(
        f"/api/studio/sessions/{session_id}/export",
        json={"output_dir": str(out_dir), "mode": "physical", "accel_mode": "auto"},
    )
    assert exp_resp.status_code == 422
    detail = exp_resp.json()["detail"]
    # Root cause must identify cam_a and NOT be replaced by generic fallback text or sibling abort
    assert "cam_a" in detail
    assert "操作未完成" not in detail
    assert not out_dir.exists()

    prog = get_studio_manager().get_export_progress(session_id)
    assert prog["active"] is False
    assert prog["stage"] == "error"


def test_first_frame_hw_encode_failure_falls_back_to_libx264_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """If a HW encoder opens but fails on frame 0 encode(), worker unlinks partial file and finishes via libx264."""
    real_open = export_accel.open_h264_output_stream

    class _FlakyHwStream:
        def encode(self, frame=None):
            raise RuntimeError("NVENC session limit hit on frame 0")

    class _FlakyHwContainer:
        def __init__(self, path: Path):
            path.write_bytes(b"partial-hw-header")
            self.closed = False

        def mux(self, pkt):
            pass

        def close(self):
            self.closed = True

    def _fake_open(out_mp4: Path, **kwargs):
        if kwargs.get("preferred_codec") == "h264_nvenc":
            return _FlakyHwContainer(out_mp4), _FlakyHwStream(), "h264_nvenc"
        return real_open(out_mp4, **kwargs)

    monkeypatch.setattr(export_pipeline, "open_h264_output_stream", _fake_open)

    import queue
    import threading

    q: queue.Queue = queue.Queue()
    for i in range(6):
        q.put((i, "rgb", np.full((48, 64, 3), 40 + i * 20, dtype=np.uint8), "", f"{i}.hdf5"))
    q.put(None)

    out_mp4 = tmp_path / "hw_fb.mp4"
    actual_codec, stats = export_pipeline._encode_loop_core(
        out_mp4=out_mp4,
        width=64,
        height=48,
        export_fps=20.0,
        preset="veryfast",
        x264_threads=2,
        preferred_codec="h264_nvenc",
        preferred_opts={"preset": "p4"},
        total_expected_frames=6,
        in_queue=q,
        abort_event=threading.Event(),
    )
    assert actual_codec == "libx264"
    assert stats is not None and stats["count"][0] == 6
    with av.open(str(out_mp4)) as c:
        decoded = list(c.decode(video=0))
    assert len(decoded) == 6


def test_studio_manager_compat_export_mode_returns_acceleration_info(tmp_path: Path):
    """StudioManager.export_session forwards accel_mode='compat' cleanly."""
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes", mapping_cache_root=tmp_path / "mappings")
    root = tmp_path / "pf_compat"
    _make_per_frame_ds(root, n_frames=6)
    session = mgr.open_dataset(kind="local", path=str(root), start_deep_scan=False)
    out_dir = tmp_path / "out_compat"
    res = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical", accel_mode="compat")
    assert res["acceleration"]["accel_mode"] == "compat"
    assert res["acceleration"]["backend"] == "compat_thread"
    assert res["acceleration"]["process_workers"] == 0
