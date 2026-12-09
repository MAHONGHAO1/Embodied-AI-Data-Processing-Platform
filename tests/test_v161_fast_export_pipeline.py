"""Regression & concurrency correctness tests for v1.6.1 parallel export pipeline."""

from __future__ import annotations

import io
import json
from pathlib import Path

import av
from fastapi.testclient import TestClient
import h5py
import numpy as np
from PIL import Image
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import StudioManager
from robodata.studio.exporter import export_clean_lerobot_v3
from robodata.studio.hdf5_loader import load_hdf5_dataset
from robodata.studio.lerobot_stats import OnlineRgbStatsAccumulator, _sample_video_rgb_stats
from robodata.web import create_app


def _make_solid_jpeg(r: int, g: int, b: int, width: int = 64, height: int = 48) -> np.ndarray:
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :, 0] = r
    arr[:, :, 1] = g
    arr[:, :, 2] = b
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=95)
    return np.frombuffer(buf.getvalue(), dtype=np.uint8)


def test_per_frame_parallel_export_preserves_exact_frame_order_and_online_stats(tmp_path: Path):
    """Multi-camera parallel encoding must keep strict per-frame ordering, spike repair, and online RGB stats."""
    root = tmp_path / "pf_order_ds"
    n_eps = 2
    n_frames = 24
    cams = ["images/cam_a", "images/cam_b"]

    for ep in range(n_eps):
        ep_dir = root / str(ep)
        ep_dir.mkdir(parents=True)
        for f in range(n_frames):
            # Distinct monotonic brightness per frame & camera so any out-of-order muxing is caught immediately
            val_a = min(250, 10 + (ep * n_frames + f) * 5)
            val_b = min(250, 245 - (ep * n_frames + f) * 4)
            state = np.full(6, float(f) * 0.1, dtype=np.float32)
            if ep == 0 and f == 10:
                state[2] = 99.0  # isolated 1-frame spike to repair
            with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
                hf.create_dataset("puppet/joint_position", data=state)
                hf.create_dataset("master/joint_position", data=state.copy())
                hf.create_dataset("timestamps", data=np.float64(f * 0.05))
                hf.create_dataset(cams[0], data=_make_solid_jpeg(val_a, 40, 20))
                hf.create_dataset(cams[1], data=_make_solid_jpeg(20, val_b, 60))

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
        {
            "episode_index": e["episode_index"],
            "task": e["task"],
            "row_count": len(e["timestamps"]),
            "duration_s": len(e["timestamps"]) / 20.0,
            "score": 100,
            "grade": "A",
            "issues": [],
            "metrics": {},
        }
        for e in loaded["episodes"]
    ]
    meta = {
        "root_path": str(root),
        "fps": 20.0,
        "cameras": loaded["cameras"],
        "media_kind": "frames",
        "info": {"features": {}},
    }
    recipe = {
        "trims": {"1": [2, 19]},
        "spike_repairs": {"0": [{"column": "observation.state", "frame": 10, "dims": [2]}]},
    }
    progress_events: list[dict] = []
    out_dir = tmp_path / "exported_pf"

    res = export_clean_lerobot_v3(
        meta,
        ep_cache,
        ep_summary,
        recipe,
        output_dir=out_dir,
        mode="physical",
        progress_cb=progress_events.append,
    )

    assert res["episodes_exported"] == 2
    assert res["frames_exported"] == 24 + 18
    assert res["timestamp_verification"]["ok"] is True
    assert any(ev["stage"] == "exporting" for ev in progress_events)
    assert progress_events[-1]["stage"] == "done"
    assert progress_events[-1]["completed_frames"] == 42
    assert progress_events[-1]["total_frames"] == 42

    # Verify Parquet spike repair & vectorized Arrow list schema
    tbl = pq.read_table(out_dir / "data" / "chunk-000" / "file-000.parquet")
    assert tbl.num_rows == 42
    s_list = tbl.column("observation.state").to_pylist()
    assert abs(s_list[10][2] - 1.0) < 1e-4

    # Verify strict monotonic frame order in BOTH camera MP4s
    cam_a_mp4 = out_dir / "videos" / "observation.images.cam_a" / "chunk-000" / "file-000.mp4"
    cam_b_mp4 = out_dir / "videos" / "observation.images.cam_b" / "chunk-000" / "file-000.mp4"
    with av.open(str(cam_a_mp4)) as ca:
        r_means = [float(f.to_ndarray(format="rgb24")[:, :, 0].mean()) for f in ca.decode(video=0)]
    with av.open(str(cam_b_mp4)) as cb:
        g_means = [float(f.to_ndarray(format="rgb24")[:, :, 1].mean()) for f in cb.decode(video=0)]

    assert len(r_means) == 42
    assert len(g_means) == 42
    # Episode 0 (frames 0..23) + Episode 1 trimmed (frames 2..19 -> global 26..43): strictly increasing R, decreasing G
    assert all(r_means[i + 1] >= r_means[i] - 3.0 for i in range(len(r_means) - 1))
    assert r_means[-1] - r_means[0] > 150.0
    assert all(g_means[i + 1] <= g_means[i] + 3.0 for i in range(len(g_means) - 1))
    assert g_means[0] - g_means[-1] > 120.0

    # Verify online RGB stats match offline decoded stats closely
    stats = json.loads((out_dir / "meta" / "stats.json").read_text(encoding="utf-8"))
    for cam, mp4 in [("observation.images.cam_a", cam_a_mp4), ("observation.images.cam_b", cam_b_mp4)]:
        online_mean = [stats[cam]["mean"][c][0][0] for c in range(3)]
        offline_stats = _sample_video_rgb_stats([mp4])
        offline_mean = [offline_stats["mean"][c][0][0] for c in range(3)]
        assert stats[cam]["count"][0] > 0
        for c in range(3):
            assert abs(online_mean[c] - offline_mean[c]) < 0.08


def test_standard_multiframe_hdf5_batch_export(tmp_path: Path):
    """Standard multi-frame HDF5 episodes open each file once per episode and export cleanly."""
    root = tmp_path / "mf_ds"
    root.mkdir()
    n_frames = 15
    for ep in range(2):
        with h5py.File(root / f"episode_{ep}.hdf5", "w") as hf:
            hf.create_dataset("observations/qpos", data=np.linspace(0, 1, n_frames * 4, dtype=np.float32).reshape(n_frames, 4))
            hf.create_dataset("action", data=np.linspace(0, 1, n_frames * 4, dtype=np.float32).reshape(n_frames, 4))
            imgs = np.zeros((n_frames, 48, 64, 3), dtype=np.uint8)
            for i in range(n_frames):
                imgs[i, :, :, 0] = 20 + i * 12
            hf.create_dataset("observations/images/top", data=imgs)
            hf.create_dataset("observations/images/wrist", data=255 - imgs)

    loaded = load_hdf5_dataset(
        root,
        {
            "state_key": "observations/qpos",
            "action_key": "action",
            "camera_keys": ["observations/images/top", "observations/images/wrist"],
            "fps": 15.0,
        },
    )
    ep_cache = {e["episode_index"]: e for e in loaded["episodes"]}
    ep_summary = [
        {"episode_index": e["episode_index"], "task": e["task"], "row_count": n_frames, "duration_s": 1.0, "score": 100, "grade": "A", "issues": [], "metrics": {}}
        for e in loaded["episodes"]
    ]
    meta = {"root_path": str(root), "fps": 15.0, "cameras": loaded["cameras"], "media_kind": "frames", "info": {"features": {}}}
    out_dir = tmp_path / "exported_mf"

    res = export_clean_lerobot_v3(meta, ep_cache, ep_summary, {}, output_dir=out_dir, mode="physical")
    assert res["episodes_exported"] == 2
    assert res["frames_exported"] == 30
    assert res["timestamp_verification"]["ok"] is True


def test_parallel_export_error_cleans_up_without_deadlock(tmp_path: Path):
    """Corrupt mid-stream frame aborts all encoder threads promptly and removes partial output dir."""
    root = tmp_path / "corrupt_ds"
    ep_dir = root / "0"
    ep_dir.mkdir(parents=True)
    for f in range(12):
        with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
            hf.create_dataset("puppet/joint_position", data=np.zeros(4, dtype=np.float32))
            hf.create_dataset("master/joint_position", data=np.zeros(4, dtype=np.float32))
            hf.create_dataset("timestamps", data=np.float64(f * 0.05))
            if f == 7:
                # Corrupt JPEG payload
                hf.create_dataset("images/cam_a", data=np.frombuffer(b"\xff\xd8NOT_A_VALID_JPEG", dtype=np.uint8))
            else:
                hf.create_dataset("images/cam_a", data=_make_solid_jpeg(100, 120, 140))
            hf.create_dataset("images/cam_b", data=_make_solid_jpeg(40, 80, 120))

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
    ep_summary = [{"episode_index": 0, "task": "t", "row_count": 12, "duration_s": 0.6, "score": 100, "grade": "A", "issues": [], "metrics": {}}]
    meta = {"root_path": str(root), "fps": 20.0, "cameras": loaded["cameras"], "media_kind": "frames", "info": {"features": {}}}
    out_dir = tmp_path / "exported_corrupt"

    with pytest.raises(Exception):
        export_clean_lerobot_v3(meta, ep_cache, ep_summary, {}, output_dir=out_dir, mode="physical")

    assert not out_dir.exists()


def test_seek_video_stats_and_online_accumulator_contract(tmp_path: Path):
    """Seek-based _sample_video_rgb_stats works accurately on multi-second MP4s."""
    mp4 = tmp_path / "long_test.mp4"
    acc = OnlineRgbStatsAccumulator(max_samples=24, total_expected_frames=120)
    with av.open(str(mp4), mode="w") as c:
        s = c.add_stream("h264", rate=20)
        s.width, s.height, s.pix_fmt = 64, 48, "yuv420p"
        s.options = {"preset": "veryfast", "crf": "23", "g": "20"}
        for i in range(120):
            rgb = np.zeros((48, 64, 3), dtype=np.uint8)
            rgb[:, :, 0] = 60 + (i % 60) * 2
            rgb[:, :, 1] = 128
            rgb[:, :, 2] = 200
            if acc.should_sample(i):
                acc.add_rgb(rgb)
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            vf.pts = i
            for pkt in s.encode(vf):
                c.mux(pkt)
        for pkt in s.encode():
            c.mux(pkt)

    online = acc.finalize()
    seeked = _sample_video_rgb_stats([mp4], max_frames_total=24)
    assert online["count"][0] == 24
    assert seeked["count"][0] >= 4
    for ch in range(3):
        assert abs(online["mean"][ch][0][0] - seeked["mean"][ch][0][0]) < 0.08


def test_export_progress_endpoint_returns_valid_schema(tmp_path: Path):
    """GET /api/studio/sessions/{id}/export-progress returns idle schema and updates on export."""
    app = create_app()
    client = TestClient(app)

    resp = client.get("/api/studio/sessions/nonexistent-session/export-progress")
    assert resp.status_code == 200
    body = resp.json()
    assert body["active"] is False
    assert body["stage"] == "idle"
    assert "completed_frames" in body
    assert "eta_seconds" in body

    # Also verify StudioManager.export_session populates and clears active flag
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes", mapping_cache_root=tmp_path / "mappings")
    root = tmp_path / "pf_api"
    ep_dir = root / "0"
    ep_dir.mkdir(parents=True)
    for f in range(6):
        with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
            hf.create_dataset("puppet/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("master/joint_position", data=np.full(4, f * 0.1, dtype=np.float32))
            hf.create_dataset("timestamps", data=np.float64(f * 0.05))
            hf.create_dataset("images/cam_a", data=_make_solid_jpeg(80, 100, 120))

    session = mgr.open_dataset(kind="local", path=str(root), start_deep_scan=False)
    out_dir = tmp_path / "mgr_export_out"
    res = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical")
    assert res["episodes_exported"] == 1
    final_prog = mgr.get_export_progress(session.session_id)
    assert final_prog["active"] is False
    assert final_prog["stage"] == "done"
    assert final_prog["completed_frames"] == 6
    assert final_prog["total_frames"] == 6
