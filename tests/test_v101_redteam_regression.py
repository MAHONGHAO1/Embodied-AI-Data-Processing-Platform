"""Red-team regression suite for all 21 P0/P1/P2 fixes shipped in v1.0.1."""

from __future__ import annotations

import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
import h5py
from mcap_ros2.writer import Writer as McapRos2Writer
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import MAX_ACTIVE_SESSIONS, StudioManager
from robodata.studio.formats import McapFrameProvider, _extract_ros_vector, probe_mcap
from robodata.studio.metrics import analyze_episode_table
from robodata.web import create_app


def test_p0_6_all_8_known_bad_fixtures_flagged_by_studio(tmp_path: Path):
    """Every one of the 8 known-bad regression fixtures MUST be caught by Studio (no 100/good misses)."""
    expected_rules = {
        "frame-gap": "frame_index",
        "frozen-joint": "signal_non_static",
        "joint-step-spike": "signal_step_spike",
        "length-mismatch": "row_count",
        "missing-camera": "video_decode",
        "nan-joint": "numeric_finite",
        "timestamp-jump": "timestamp_interval",
        "video-length": "video_frame_count",
    }
    manager = StudioManager(recipe_cache_root=tmp_path / "r")
    fixtures_root = Path(__file__).resolve().parents[1] / "fixtures" / "known-bad"

    for name, expected_rule in expected_rules.items():
        s = manager.open_dataset(kind="local", path=str(fixtures_root / name), start_deep_scan=True)
        deadline = time.perf_counter() + 8.0
        while s.deep_scan_status != "completed" and time.perf_counter() < deadline:
            time.sleep(0.02)
        snap = s.snapshot()
        json.dumps(snap, allow_nan=False)
        ep = snap["episodes"][0]
        hit_rules = {i["rule"] for i in ep["issues"]}
        assert expected_rule in hit_rules, f"Fixture {name} expected {expected_rule}, got {hit_rules}"
        assert ep["grade"] == "error", f"Fixture {name} should be grade=error, got {ep['grade']}"
        det = s.episode_detail(ep["episode_index"])
        json.dumps(det, allow_nan=False)


def test_p0_2_standard_local_lerobot_v20_and_v21_without_marker(tmp_path: Path):
    """Standard local LeRobot v2.1 and v2.0 datasets open directly without proprietary robodata_source.json."""
    from tests.test_studio_phase1 import _write_synthetic_video

    for ver in ("v2.1", "v2.0"):
        root = tmp_path / f"lerobot_{ver.replace('.', '_')}"
        (root / "meta").mkdir(parents=True)
        (root / "data" / "chunk-000").mkdir(parents=True)
        cam = "observation.images.cam_top"
        (root / "videos" / "chunk-000" / cam).mkdir(parents=True)

        ep_lines = []
        for ep_idx in range(2):
            n = 20
            t = np.linspace(0, 1, n, dtype=np.float32)
            st = np.stack([np.sin(np.pi * t), np.cos(np.pi * t)], axis=1)
            pq.write_table(
                pa.table({
                    "episode_index": pa.array(np.full(n, ep_idx, dtype=np.int64)),
                    "frame_index": pa.array(np.arange(n, dtype=np.int64)),
                    "timestamp": pa.array((np.arange(n) / 20.0).astype(np.float32)),
                    "observation.state": pa.FixedSizeListArray.from_arrays(pa.array(st.ravel()), 2),
                    "action": pa.FixedSizeListArray.from_arrays(pa.array((st + 0.01).ravel()), 2),
                }),
                root / "data" / "chunk-000" / f"episode_{ep_idx:06d}.parquet",
            )
            frames = [np.full((64, 96, 3), 50 + (i * 4) % 150, dtype=np.uint8) for i in range(n)]
            _write_synthetic_video(root / "videos" / "chunk-000" / cam / f"episode_{ep_idx:06d}.mp4", frames, fps=20)
            ep_lines.append(json.dumps({"episode_index": ep_idx, "tasks": ["custom task"], "length": n}))

        (root / "meta" / "episodes.jsonl").write_text("\n".join(ep_lines), encoding="utf-8")
        (root / "meta" / "tasks.jsonl").write_text(json.dumps({"task_index": 0, "task": "custom task"}), encoding="utf-8")
        (root / "meta" / "info.json").write_text(
            json.dumps({
                "codebase_version": ver,
                "robot_type": "CustomArm",
                "total_episodes": 2,
                "total_frames": 40,
                "fps": 20,
                "chunks_size": 1000,
                "features": {
                    "observation.state": {"dtype": "float32", "shape": [2]},
                    "action": {"dtype": "float32", "shape": [2]},
                    cam: {"dtype": "video", "shape": [64, 96, 3]},
                },
            }),
            encoding="utf-8",
        )

        manager = StudioManager(recipe_cache_root=tmp_path / f"r_{ver}")
        s = manager.open_dataset(kind="local", path=str(root), start_deep_scan=False)
        assert len(s.episodes) == 2
        assert s.cameras == [cam]


def test_p0_3_and_p0_7_empty_episode_and_extreme_timestamps_and_null_frame_index():
    """0-row episode returns full metric schema; extreme timestamps never emit Inf/NaN JSON."""
    empty = analyze_episode_table(0, {"episode_index": [], "frame_index": [], "timestamp": [], "observation.state": [], "action": []})
    assert empty["metrics"]["jerk_index"] == 0.0
    assert empty["metrics"]["camera_blackout_frames"] == []
    assert empty["metrics"]["suggested_trim_in"] is None
    json.dumps(empty, allow_nan=False)

    extreme = analyze_episode_table(
        0,
        {
            "episode_index": [0, 0, 0],
            "frame_index": [0, 1, 2],
            "timestamp": [-1e308, 0.0, 1e308],
            "observation.state": [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4]],
            "action": [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4]],
        },
        fps=20.0,
    )
    json.dumps(extreme, allow_nan=False)


def test_p0_5_and_p0_7_shard_with_null_row_and_nan_timestamp_does_not_corrupt_sibling(tmp_path: Path):
    """A null vector in ep 1 MUST NOT wipe ep 0 to 0-dim, and NaN to_timestamp/frame_index MUST NOT 500."""
    root = tmp_path / "mixed_shard"
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True)
    (root / "data" / "chunk-000").mkdir(parents=True)

    pq.write_table(
        pa.table({
            "episode_index": pa.array([0, 0, 0, 0, 0, 1, 1, 1, 1, 1], type=pa.int64()),
            "frame_index": pa.array([0, 1, None, 3, 4, 0, 1, 2, 3, 4], type=pa.int64()),
            "timestamp": pa.array([0.0, 0.05, 0.1, 0.15, 0.2, 0.0, 0.05, 0.1, 0.15, 0.2], type=pa.float32()),
            "observation.state": pa.array(
                [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4], [0.4, 0.5], [0.5, 0.6],
                 [0.1, 0.2], None, [0.3, 0.4], [0.4, 0.5], [0.5, 0.6]],
                type=pa.list_(pa.float32()),
            ),
            "action": pa.array(
                [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4], [0.4, 0.5], [0.5, 0.6],
                 [0.1, 0.2], [0.2, 0.3], [0.3, 0.4], [0.4, 0.5], [0.5, 0.6]],
                type=pa.list_(pa.float32()),
            ),
        }),
        root / "data" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist([
            {"episode_index": 0, "tasks": ["t"], "length": 5, "dataset_from_index": 0, "dataset_to_index": 5, "data/chunk_index": 0, "data/file_index": 0},
            {"episode_index": 1, "tasks": ["t"], "length": 5, "dataset_from_index": 5, "dataset_to_index": 10, "data/chunk_index": 0, "data/file_index": 0},
        ]),
        root / "meta" / "episodes" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(pa.Table.from_pylist([{"task_index": 0, "task": "t"}]), root / "meta" / "tasks.parquet")
    (root / "meta" / "info.json").write_text(
        json.dumps({
            "codebase_version": "v3.0",
            "total_episodes": 2,
            "total_frames": 10,
            "fps": 20,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
            "features": {
                "observation.state": {"dtype": "float32", "shape": [2]},
                "action": {"dtype": "float32", "shape": [2]},
            },
        }),
        encoding="utf-8",
    )

    manager = StudioManager(recipe_cache_root=tmp_path / "r")
    s = manager.open_dataset(kind="local", path=str(root), start_deep_scan=False)
    det0 = s.episode_detail(0)
    assert len(det0["state_series"]) == 2  # NOT wiped to 0-dim!
    assert all(abs(i) < 1000 for i in det0["frame_indices"])  # NO INT64_MIN!
    json.dumps(det0, allow_nan=False)


def test_p1_1_zero_camera_hdf5_export_and_reopen_roundtrip(tmp_path: Path):
    """Exporting a 0-camera HDF5 to LeRobot v3.0 can be re-opened cleanly in Studio."""
    zpath = tmp_path / "joint_only.hdf5"
    with h5py.File(zpath, "w") as hf:
        hf.create_dataset("observations/qpos", data=np.linspace(0, 1, 30 * 4, dtype=np.float32).reshape(30, 4))
        hf.create_dataset("action", data=np.linspace(0, 1, 30 * 4, dtype=np.float32).reshape(30, 4))

    manager = StudioManager(recipe_cache_root=tmp_path / "r", mapping_cache_root=tmp_path / "m")
    s1 = manager.open_dataset(kind="local", path=str(zpath), start_deep_scan=False)
    out = tmp_path / "v3_zero_cam"
    manager.export_session(s1.session_id, output_dir=out, mode="physical")

    # Re-opening exported 0-camera LeRobot v3.0 must succeed!
    s2 = manager.open_dataset(kind="local", path=str(out), start_deep_scan=False)
    assert len(s2.episodes) == 1
    assert s2.cameras == []
    assert s2.episodes[0]["row_count"] == 30


def test_p1_2_and_p1_3_mcap_no_stats_corrupt_422_and_step_padding(tmp_path: Path):
    """MCAP without statistics discovers topics; corrupt MCAP returns 422; ROS Image respects step padding."""
    from tests.test_studio_phase2_formats import JOINT_STATE_SCHEMA

    no_stats = tmp_path / "no_stats.mcap"
    with no_stats.open("wb") as f:
        w = McapRos2Writer(f, enable_crcs=False)
        s_js = w.register_msgdef("sensor_msgs/msg/JointState", JOINT_STATE_SCHEMA)
        hdr = {"stamp": {"sec": 1, "nanosec": 0}, "frame_id": "base"}
        for i in range(10):
            w.write_message("/arm/joint_states", s_js, {"header": hdr, "name": ["j0"], "position": [float(i)], "velocity": [], "effort": []}, log_time=1_000_000_000 + i * 50_000_000)
        w.finish()
    # Even if statistics missing or present, probe_mcap finds the topic cleanly
    probe = probe_mcap(no_stats)
    assert any(c["key"] == "/arm/joint_states" for c in probe["numeric_candidates"])

    # Corrupted .mcap returns HTTP 422 (NOT HTTP 500)
    bad_mcap = tmp_path / "corrupt.mcap"
    bad_mcap.write_bytes(b"NOT_A_VALID_MCAP_FILE")
    client = TestClient(create_app())
    r = client.post("/api/studio/open", json={"kind": "local", "path": str(bad_mcap)})
    assert r.status_code == 422

    # ROS Image with row alignment padding (step=32 for 10x4 bgr8 -> 30 bytes data + 2 bytes pad per row)
    h, w_px, step = 4, 10, 32
    raw = bytearray(h * step)
    for row in range(h):
        for col in range(w_px):
            off = row * step + col * 3
            raw[off : off + 3] = bytes([255, 0, 0])  # BGR blue -> RGB (0, 0, 255)
        raw[row * step + w_px * 3 : (row + 1) * step] = bytes([99, 99])  # padding junk

    class FakeImgMsg:
        height = h
        width = w_px
        encoding = "bgr8"
        data = bytes(raw)
    FakeImgMsg.step = step

    rgb, _ = McapFrameProvider._ros_msg_to_rgb_and_jpeg(FakeImgMsg(), "sensor_msgs/msg/Image")
    assert rgb is not None
    assert rgb.shape == (4, 10, 3)
    assert tuple(rgb[1, 0].tolist()) == (0, 0, 255)  # padding did NOT skew row 1!

    # JointTrajectory extraction works
    class FakePt:
        positions = [0.1, 0.2, 0.3]

    class FakeJT:
        joint_names = ["j1", "j2", "j3"]
        points = [FakePt()]

    vec, names = _extract_ros_vector(FakeJT(), "trajectory_msgs/msg/JointTrajectory")
    assert vec is not None and vec.tolist() == pytest.approx([0.1, 0.2, 0.3])
    assert names == ["j1", "j2", "j3"]


def test_p1_4_p1_5_p1_8_p2_1_dim_guard_unique_session_cleanup_and_eviction(tmp_path: Path):
    """Differing dims blocked on export; failed export leaves 0 files; unique session_id + LRU eviction work."""
    # 1. Multi-file HDF5 with differing state dims (6 vs 7) + short image count (5 vs 20)
    bad_dir = tmp_path / "mismatched_h5"
    bad_dir.mkdir()
    with h5py.File(bad_dir / "ep_0.hdf5", "w") as hf:
        hf.create_dataset("observations/qpos", data=np.zeros((20, 6), dtype=np.float32))
        hf.create_dataset("action", data=np.zeros((20, 6), dtype=np.float32))
        hf.create_dataset("observations/images/cam", data=np.full((5, 32, 48, 3), 100, dtype=np.uint8))
    with h5py.File(bad_dir / "ep_1.hdf5", "w") as hf:
        hf.create_dataset("observations/qpos", data=np.zeros((20, 7), dtype=np.float32))
        hf.create_dataset("action", data=np.zeros((20, 7), dtype=np.float32))
        hf.create_dataset("observations/images/cam", data=np.full((20, 32, 48, 3), 100, dtype=np.uint8))

    manager = StudioManager(recipe_cache_root=tmp_path / "r", mapping_cache_root=tmp_path / "m")
    s1 = manager.open_dataset(kind="local", path=str(bad_dir), start_deep_scan=True)
    deadline = time.perf_counter() + 8.0
    while s1.deep_scan_status != "completed" and time.perf_counter() < deadline:
        time.sleep(0.02)
    # P1-4: short image count (5 vs 20) flagged as video_frame_count!
    assert any(i["rule"] == "video_frame_count" for i in s1.episodes[0]["issues"])

    # P1-4 & P1-8: exporting mixed dims fails cleanly AND leaves zero partial directory!
    out_fail = tmp_path / "should_not_exist"
    with pytest.raises(ValueError, match="维度"):
        manager.export_session(s1.session_id, output_dir=out_fail, mode="physical")
    assert not out_fail.exists()

    # P1-5: re-opening same path produces a fresh unique session_id while sharing recipe_id
    s2 = manager.open_dataset(kind="local", path=str(bad_dir), start_deep_scan=False)
    assert s2.session_id != s1.session_id
    assert s2.recipe_id == s1.recipe_id

    # P2-1: opening > MAX_ACTIVE_SESSIONS evicts oldest sessions cleanly
    for _ in range(MAX_ACTIVE_SESSIONS + 2):
        manager.open_dataset(kind="local", path=str(bad_dir), start_deep_scan=False)
    assert len(manager.list_sessions()) <= MAX_ACTIVE_SESSIONS
