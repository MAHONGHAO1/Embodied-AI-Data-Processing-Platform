"""End-to-end tests for read-only calibration.json & sync_audit.jsonl integration, 3D frustums, and export preservation."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from robodata.mcp_server.analysis_ops import run_quality_check_op, spatial_and_catalog_op
from robodata.studio.calibration_sync import (
    build_camera_frustums_3d,
    copy_calibration_sync_sidecars,
    summarize_calibration_and_sync,
)
from robodata.studio.engine import StudioManager
from robodata.studio.exporter import export_clean_lerobot_v3


def _make_robocollect_dataset(root: Path) -> Path:
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    info = {
        "codebase_version": "v2.1",
        "robot_type": "franka_panda",
        "total_episodes": 2,
        "total_frames": 40,
        "total_tasks": 1,
        "total_chunks": 1,
        "chunks_size": 1000,
        "fps": 20,
        "splits": {"train": "0:2"},
        "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [4], "names": ["eef_x", "eef_y", "eef_z", "gripper"]},
            "action": {"dtype": "float32", "shape": [4], "names": ["eef_x", "eef_y", "eef_z", "gripper"]},
        },
    }
    (root / "meta" / "info.json").write_text(json.dumps(info), encoding="utf-8")
    (root / "meta" / "tasks.jsonl").write_text(
        json.dumps({"task_index": 0, "task": "pick_cube_to_tray"}) + "\n", encoding="utf-8"
    )
    ep_rows = [
        {"episode_index": 0, "tasks": ["pick_cube_to_tray"], "length": 20},
        {"episode_index": 1, "tasks": ["pick_cube_to_tray"], "length": 20},
    ]
    (root / "meta" / "episodes.jsonl").write_text(
        "\n".join(json.dumps(r) for r in ep_rows) + "\n", encoding="utf-8"
    )
    for ep_i in (0, 1):
        t = np.linspace(0.0, 0.95, 20, dtype=np.float32)
        traj = np.stack([0.3 + 0.1 * t, 0.05 * np.sin(t * 3), 0.2 + 0.05 * t, np.linspace(0.8, 0.2, 20)], axis=1).astype(np.float32)
        tbl = pa.table({
            "episode_index": pa.array([ep_i] * 20, type=pa.int64()),
            "frame_index": pa.array(list(range(20)), type=pa.int64()),
            "index": pa.array([ep_i * 20 + f for f in range(20)], type=pa.int64()),
            "timestamp": pa.array(t, type=pa.float32()),
            "task_index": pa.array([0] * 20, type=pa.int64()),
            "observation.state": pa.array(traj.tolist()),
            "action": pa.array(traj.tolist()),
        })
        pq.write_table(tbl, root / "data" / "chunk-000" / f"episode_{ep_i:06d}.parquet")

    cal = {
        "schema_version": 1,
        "source": "mujoco_ground_truth",
        "robot_type": "franka_panda",
        "cameras": {
            "observation.images.cam_front": {
                "mount_type": "eye_to_hand",
                "parent_frame": "base",
                "width": 360,
                "height": 270,
                "intrinsics_k": [[325.0, 0.0, 180.0], [0.0, 325.0, 135.0], [0.0, 0.0, 1.0]],
                "distortion_model": "plumb_bob",
                "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
                "extrinsics_4x4": [
                    [0.0, -0.5, -0.866, 1.0],
                    [-1.0, 0.0, 0.0, 0.0],
                    [0.0, 0.866, -0.5, 0.6],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                "reprojection_error_px": 0.0,
                "fovy_deg": 45.0,
            },
            "observation.images.cam_wrist": {
                "mount_type": "eye_in_hand",
                "parent_frame": "ee",
                "width": 360,
                "height": 270,
                "intrinsics_k": [[290.0, 0.0, 180.0], [0.0, 290.0, 135.0], [0.0, 0.0, 1.0]],
                "distortion_model": "plumb_bob",
                "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
                "extrinsics_4x4": [
                    [1.0, 0.0, 0.0, 0.04],
                    [0.0, 1.0, 0.0, 0.0],
                    [0.0, 0.0, 1.0, 0.03],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                "reprojection_error_px": 0.12,
                "fovy_deg": 58.0,
            },
        },
    }
    (root / "meta" / "calibration.json").write_text(json.dumps(cal), encoding="utf-8")
    sync_rows = [
        {"episode_index": 0, "mode": "mujoco_step_lock", "max_skew_ms": 0.0, "degraded_frames": 0, "stale_frames": 0},
        {"episode_index": 1, "mode": "approx_time_sync", "max_skew_ms": 34.5, "degraded_frames": 3, "stale_frames": 0},
    ]
    (root / "meta" / "sync_audit.jsonl").write_text(
        "\n".join(json.dumps(r) for r in sync_rows) + "\n", encoding="utf-8"
    )
    return root


def test_calibration_sync_summary_frustums_mcp_and_export_preservation(tmp_path: Path) -> None:
    ds_root = _make_robocollect_dataset(tmp_path / "src_ds")
    summary = summarize_calibration_and_sync(ds_root)
    assert summary["has_calibration"] is True
    assert summary["calibration_source"] == "mujoco_ground_truth"
    assert summary["camera_count"] == 2
    assert summary["has_sync_audit"] is True
    assert summary["max_skew_ms"] == 34.5
    assert summary["degraded_episode_indices"] == [1]

    mgr = StudioManager()
    session = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    snap = session.snapshot()
    assert snap["calibration_sync"]["has_calibration"] is True
    ep1_detail = session.episode_detail(1)
    assert ep1_detail["sync_audit"]["degraded_frames"] == 3

    qc = run_quality_check_op(session_id=session.session_id, manager=mgr, include_insights=False)
    assert qc["calibration_sync"]["has_calibration"] is True
    assert qc["calibration_sync"]["degraded_episode_indices"] == [1]

    traj = spatial_and_catalog_op(
        action="trajectory3d", session_id=session.session_id, episode_index=1, manager=mgr
    )
    assert len(traj["camera_frustums"]) == 2
    mounts = {f["mount_type"] for f in traj["camera_frustums"]}
    assert mounts == {"eye_to_hand", "eye_in_hand"}
    assert traj["episode_sync_audit"]["max_skew_ms"] == 34.5

    # Export dropping episode 0 -> episode 1 becomes new episode 0, calibration + remapped sync_audit preserved
    export_dir = tmp_path / "exported_v3"
    recipe = {**session.recipe, "decisions": {"0": "drop", "1": "keep"}}
    session_meta = {
        "root_path": str(ds_root),
        "info": session.info,
        "fps": session.fps,
        "cameras": session.cameras,
        "media_kind": session.media_kind,
        "robot": session.robot,
        "feature_names": session.feature_names,
    }
    export_clean_lerobot_v3(
        session_meta,
        session.episodes_cache,
        list(session.episodes.values()),
        recipe,
        output_dir=export_dir,
        mode="logical",
        auto_save_html=False,
    )
    assert (export_dir / "meta" / "calibration.json").is_file()
    remapped_lines = [
        json.loads(line)
        for line in (export_dir / "meta" / "sync_audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(remapped_lines) == 1
    assert remapped_lines[0]["episode_index"] == 0
    assert remapped_lines[0]["source_episode_index"] == 1
    assert remapped_lines[0]["max_skew_ms"] == 34.5


def test_missing_sidecars_fail_safely(tmp_path: Path) -> None:
    empty = tmp_path / "no_sidecars"
    empty.mkdir()
    summary = summarize_calibration_and_sync(empty)
    assert summary["has_calibration"] is False
    assert summary["has_sync_audit"] is False
    assert build_camera_frustums_3d(None) == []
    assert copy_calibration_sync_sidecars(empty, tmp_path / "out") == {
        "calibration": False,
        "sync_audit": False,
    }
