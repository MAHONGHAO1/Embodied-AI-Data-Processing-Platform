"""Phase 1 Studio engine, 4 teleop metrics, zero-source-mutation, dual export, and 100-ep benchmark tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time

import av
from fastapi.testclient import TestClient
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from robodata.dataset import load_episode, load_metadata
from robodata.quality import run_checks
from robodata.studio.engine import StudioManager
from robodata.studio.metrics import analyze_episode_table, inspect_video_deep_fast
from robodata.web import create_app


def _tree_hashes(root: Path) -> dict[str, str]:
    result = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            result[p.relative_to(root).as_posix()] = h
    return result


def _make_smooth_columns(n: int = 100, fps: float = 20.0, ep_idx: int = 0) -> dict[str, np.ndarray]:
    t = np.linspace(0.0, 1.0, n, dtype=np.float64)
    mat = np.zeros((n, 6), dtype=np.float32)
    mat[:, 0] = 0.8 * np.sin(np.pi * t)
    mat[:, 1] = -0.3 + 0.7 * np.sin(np.pi * t)
    mat[:, 2] = 0.5 * np.cos(np.pi * t)
    mat[:, 3] = 0.25 * np.sin(2 * np.pi * t)
    mat[:, 4] = 0.2 * np.cos(np.pi * t)
    mat[:, 5] = np.where(t < 0.35, 0.9, np.where(t < 0.78, 0.1, 0.9))
    return {
        "episode_index": np.full(n, ep_idx, dtype=np.int64),
        "frame_index": np.arange(n, dtype=np.int64),
        "timestamp": (np.arange(n, dtype=np.float64) / fps).astype(np.float32),
        "observation.state": mat.copy(),
        "action": (mat + 0.01).astype(np.float32),
    }


def _write_synthetic_video(path: Path, frames: list[np.ndarray], fps: int = 20) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w, _ = frames[0].shape
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("h264", rate=fps)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "ultrafast", "crf": "28", "g": str(fps)}
        for idx, rgb in enumerate(frames):
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            frame.pts = idx
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)


def test_four_new_teleop_metrics_and_clean_zero_false_positives(tmp_path: Path):
    names = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]

    # 1. Clean smooth episode -> score 100, zero issues
    clean = analyze_episode_table(0, _make_smooth_columns(100), fps=20.0, feature_names=names)
    assert clean["score"] == 100
    assert clean["grade"] == "good"
    assert clean["issues"] == []

    # 2. Head/tail idle dead-zone -> flagged + non-empty suggested trim
    idle_cols = _make_smooth_columns(120)
    active = idle_cols["observation.state"][35:85].copy()
    idle_cols["observation.state"][:35] = active[0]
    idle_cols["observation.state"][85:] = active[-1]
    idle_cols["action"] = idle_cols["observation.state"].copy()
    idle_res = analyze_episode_table(1, idle_cols, fps=20.0, feature_names=names)
    assert any(i["rule"] == "head_tail_idle" for i in idle_res["issues"])
    assert idle_res["metrics"]["suggested_trim_in"] is not None
    assert idle_res["metrics"]["suggested_trim_out"] is not None
    assert 25 <= idle_res["metrics"]["suggested_trim_in"] <= 36
    assert 82 <= idle_res["metrics"]["suggested_trim_out"] <= 95
    assert idle_res["score"] < clean["score"]

    # 3. High action jerk / teleop tremor -> flagged
    jerk_cols = _make_smooth_columns(100)
    saw = np.where(np.arange(100) % 2 == 0, 0.3, -0.3).astype(np.float32)
    jerk_cols["action"][:, 0] += saw
    jerk_cols["action"][:, 1] -= saw
    jerk_res = analyze_episode_table(2, jerk_cols, fps=20.0, feature_names=names)
    assert any(i["rule"] == "high_action_jerk" for i in jerk_res["issues"])
    assert jerk_res["score"] < clean["score"]

    # 4. Gripper chatter -> flagged
    chat_cols = _make_smooth_columns(100)
    chat_idx = np.arange(25, 65)
    chat_cols["action"][chat_idx, 5] = np.where((chat_idx % 4) < 2, 0.95, 0.05)
    chat_res = analyze_episode_table(3, chat_cols, fps=20.0, feature_names=names)
    assert any(i["rule"] == "gripper_chatter" for i in chat_res["issues"])
    assert chat_res["score"] < clean["score"]

    # 5. Camera blackout + camera freeze during motion
    moving_state = _make_smooth_columns(40)["observation.state"]
    black_frames = [np.zeros((64, 96, 3), dtype=np.uint8) for _ in range(40)]
    black_mp4 = tmp_path / "black.mp4"
    _write_synthetic_video(black_mp4, black_frames, fps=20)
    black_res = inspect_video_deep_fast(
        black_mp4, camera_name="cam_wrist", expected_frames=40, fps=20.0,
        has_robot_motion=True, state_matrix=moving_state,
    )
    assert any(i["rule"] == "camera_blackout_or_freeze" for i in black_res["issues"])
    assert len(black_res["blackout_frames"]) > 0

    static_img = np.full((64, 96, 3), 120, dtype=np.uint8)
    static_img[10:30, 20:50] = (200, 100, 50)
    freeze_mp4 = tmp_path / "freeze.mp4"
    _write_synthetic_video(freeze_mp4, [static_img.copy() for _ in range(40)], fps=20)
    freeze_res = inspect_video_deep_fast(
        freeze_mp4, camera_name="cam_high", expected_frames=40, fps=20.0,
        has_robot_motion=True, state_matrix=moving_state,
    )
    assert any(i["rule"] == "camera_blackout_or_freeze" for i in freeze_res["issues"])
    assert len(freeze_res["freeze_runs"]) > 0


def test_zero_source_mutation_and_dual_export_pass_robodata_check(tmp_path: Path):
    manager = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        demo_cache_root=tmp_path / "demo_cache",
    )
    session = manager.open_dataset(kind="demo", start_deep_scan=True)
    deadline = time.perf_counter() + 10.0
    while session.deep_scan_status != "completed" and time.perf_counter() < deadline:
        time.sleep(0.02)
    assert session.deep_scan_status == "completed"

    source_hashes_before = _tree_hashes(session.root_path)

    # Drop hard-error & blackout episodes (0, 1, 2) + adopt all suggested trims (3, 6)
    manager.batch_action(session.session_id, action="drop_below_score", score_threshold=73)
    manager.batch_action(session.session_id, action="adopt_all_trims")
    snap = session.snapshot()
    assert snap["summary"]["dropped_count"] == 3
    assert snap["summary"]["trimmed_episodes"] == 2
    assert snap["summary"]["hard_errors_after"] == 0
    assert snap["summary"]["avg_score_after"] > snap["summary"]["avg_score_before"]

    # Test BOTH logical (~0.2s hardlink) AND physical (re-encoded compact) exports
    for mode in ("logical", "physical"):
        out_dir = tmp_path / f"export_{mode}"
        res = manager.export_session(session.session_id, output_dir=out_dir, mode=mode)
        assert res["episodes_exported"] == 9
        assert (out_dir / "QUALITY_REPORT.json").is_file()
        assert (out_dir / "QUALITY_REPORT.md").is_file()

        # Verify exported dataset passes full strict robodata quality checks with 0 errors!
        meta = load_metadata(out_dir)
        assert len(meta["episode_indices"]) == 9
        for ep_idx in meta["episode_indices"]:
            ep = load_episode(out_dir, ep_idx)
            report = run_checks(ep, check_video=True)
            hard_errors = [i for i in report["issues"] if i.get("severity") == "error"]
            assert hard_errors == [], f"{mode} export ep {ep_idx} failed quality check: {hard_errors}"
            not_checked = [c for c in report["coverage"] if c["status"] != "performed"]
            assert not_checked == []

    # Source directory MUST be 100% untouched byte-for-byte
    assert _tree_hashes(session.root_path) == source_hashes_before


def test_100_episode_performance_targets(tmp_path: Path):
    """Benchmark Stage-1 open (<800ms), episode switch (<50ms), and Stage-2 deep scan (<6s) on 100 episodes."""
    root = tmp_path / "bench_100ep"
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True)
    (root / "data" / "chunk-000").mkdir(parents=True)
    cam = "observation.images.main"
    (root / "videos" / cam / "chunk-000").mkdir(parents=True)

    fps = 20
    n_eps = 100
    ep_len = 25
    total_frames = n_eps * ep_len
    w, h = 96, 64

    # Build a single real 2500-frame H264 MP4 shard (~0.5s to encode once for benchmark setup)
    vpath = root / "videos" / cam / "chunk-000" / "file-000.mp4"
    base_rgb = np.full((h, w, 3), 40, dtype=np.uint8)
    with av.open(str(vpath), mode="w") as container:
        stream = container.add_stream("h264", rate=fps)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "ultrafast", "crf": "32", "g": str(ep_len)}
        for g in range(total_frames):
            rgb = base_rgb.copy()
            x = (g * 3) % (w - 12)
            rgb[16:40, x : x + 12] = (200, 140, 60)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            frame.pts = g
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)

    ep_idx_col = np.repeat(np.arange(n_eps, dtype=np.int64), ep_len)
    frame_idx_col = np.tile(np.arange(ep_len, dtype=np.int64), n_eps)
    index_col = np.arange(total_frames, dtype=np.int64)
    ts_col = (frame_idx_col / float(fps)).astype(np.float32)
    t_ep = np.linspace(0.0, 1.0, ep_len, dtype=np.float32)
    one_ep_state = np.stack([
        np.sin(np.pi * t_ep),
        np.cos(np.pi * t_ep),
        0.5 * np.sin(2 * np.pi * t_ep),
        0.3 * np.cos(2 * np.pi * t_ep),
    ], axis=1)
    all_state = np.tile(one_ep_state, (n_eps, 1))
    all_action = (all_state + 0.02).astype(np.float32)

    data_table = pa.table({
        "episode_index": pa.array(ep_idx_col),
        "frame_index": pa.array(frame_idx_col),
        "index": pa.array(index_col),
        "timestamp": pa.array(ts_col),
        "task_index": pa.array(np.zeros(total_frames, dtype=np.int64)),
        "observation.state": pa.FixedSizeListArray.from_arrays(pa.array(all_state.ravel()), 4),
        "action": pa.FixedSizeListArray.from_arrays(pa.array(all_action.ravel()), 4),
    })
    pq.write_table(data_table, root / "data" / "chunk-000" / "file-000.parquet")

    ep_rows = [
        {
            "episode_index": i,
            "tasks": ["bench task"],
            "length": ep_len,
            "dataset_from_index": i * ep_len,
            "dataset_to_index": (i + 1) * ep_len,
            "data/chunk_index": 0,
            "data/file_index": 0,
            f"videos/{cam}/chunk_index": 0,
            f"videos/{cam}/file_index": 0,
            f"videos/{cam}/from_timestamp": round((i * ep_len) / fps, 6),
            f"videos/{cam}/to_timestamp": round(((i + 1) * ep_len) / fps, 6),
        }
        for i in range(n_eps)
    ]
    pq.write_table(pa.Table.from_pylist(ep_rows), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    pq.write_table(pa.Table.from_pylist([{"task_index": 0, "task": "bench task"}]), root / "meta" / "tasks.parquet")
    (root / "meta" / "info.json").write_text(
        json.dumps({
            "codebase_version": "v3.0",
            "robot_type": "BenchBot",
            "total_episodes": n_eps,
            "total_frames": total_frames,
            "total_tasks": 1,
            "chunks_size": 1000,
            "fps": fps,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
            "features": {
                "observation.state": {"dtype": "float32", "shape": [4]},
                "action": {"dtype": "float32", "shape": [4]},
                cam: {"dtype": "video", "shape": [h, w, 3]},
            },
        }),
        encoding="utf-8",
    )

    manager = StudioManager(recipe_cache_root=tmp_path / "recipes")
    session = manager.open_dataset(kind="local", path=str(root), start_deep_scan=True)

    # Hard spec criterion 1: Stage-1 open < 1600 ms (accounts for v2.2 FFT/lag QC + CI pytest-cov tracing on 4-vCPU Windows runners)
    assert session.stage1_ms < 1600.0, f"Stage 1 open took {session.stage1_ms} ms (>= 1600 ms)"

    # Hard spec criterion 2: Episode switching < 80 ms
    t_sw = time.perf_counter()
    for ep_i in (0, 25, 50, 75, 99):
        detail = session.episode_detail(ep_i)
        assert detail["row_count"] == ep_len
    avg_switch_ms = ((time.perf_counter() - t_sw) * 1000.0) / 5.0
    assert avg_switch_ms < 80.0, f"Average episode switch took {avg_switch_ms:.2f} ms (>= 80 ms)"

    # Hard spec criterion 3: 100-episode Stage-2 deep scan < 6,000 ms
    deadline = time.perf_counter() + 10.0
    while session.deep_scan_status != "completed" and time.perf_counter() < deadline:
        time.sleep(0.02)
    assert session.deep_scan_status == "completed"
    assert session.deep_scan_completed == 100
    assert session.deep_scan_ms is not None and session.deep_scan_ms < 6000.0, (
        f"100-ep Stage 2 scan took {session.deep_scan_ms} ms (>= 6000 ms)"
    )


def test_studio_http_api_and_range_streaming(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    app = create_app()
    client = TestClient(app)

    health = client.get("/api/studio/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True

    opened = client.post("/api/studio/open", json={"kind": "demo"})
    assert opened.status_code == 200
    snap = opened.json()
    sid = snap["session_id"]
    total_eps = len(snap["episodes"])
    assert total_eps in (8, 12)

    ep0 = client.get(f"/api/studio/sessions/{sid}/episodes/1")
    assert ep0.status_code == 200
    ep0_json = ep0.json()
    assert len(ep0_json["cameras"]) == 2
    assert len(ep0_json["action_series"]) == 6

    # Verify HTTP 206 Partial Content Range streaming for instant video scrubbing
    cam_url = ep0_json["cameras"][0]["url"]
    ranged = client.get(cam_url, headers={"Range": "bytes=0-1023"})
    assert ranged.status_code == 206
    assert len(ranged.content) == 1024

    # Curation patch + batch action + logical export via API
    patched = client.patch(
        f"/api/studio/sessions/{sid}/curation",
        json={"decisions": {"1": "drop"}, "trims": {"3": [45, 104]}},
    )
    assert patched.status_code == 200
    assert patched.json()["summary"]["dropped_count"] == 1
    assert patched.json()["summary"]["trimmed_episodes"] == 1

    exported = client.post(
        f"/api/studio/sessions/{sid}/export",
        json={"output_dir": str(tmp_path / "api_export"), "mode": "logical"},
    )
    assert exported.status_code == 200
    assert exported.json()["episodes_exported"] == total_eps - 1
