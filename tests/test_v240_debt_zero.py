"""Regression & coverage suite for RoboData v2.4.0 full-stack technical-debt elimination."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import h5py
import numpy as np
import pandas as pd
import pytest

from robodata.cli import main as cli_main
from robodata.config import APP_VERSION, ensure_clean_runtime_caches
from robodata.contract import verify_contract
from robodata.dataset import load_metadata
from robodata.doctor import run_doctor
from robodata.layout import Layout
from robodata.studio import desktop_launcher
from robodata.studio.demo_data import bundled_real_demo_dir
from robodata.studio.engine import StudioManager
from robodata.studio.export_reports import write_export_quality_reports
from robodata.studio.exporters_extra import export_dataset_multiformat
from robodata.studio.insights import compute_dataset_insights
from robodata.studio.ros1_bag_loader import _topic_to_cam_name, discover_rosbag_files
from robodata.studio.router import _scrub_session_paths, get_recent_datasets, studio_health


def test_version_upgrade_preserves_user_recipes_and_mappings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    (tmp_path / ".runtime_version").write_text("2.3.1\n", encoding="utf-8")

    recipe_file = tmp_path / "studio_recipes" / "abc123.json"
    mapping_file = tmp_path / "studio_mappings" / "map123.json"
    ephemeral_file = tmp_path / "hdf5_index" / "idx.parquet"
    export_file = tmp_path / "exports" / "clean_run" / "README.md"
    for fp in (recipe_file, mapping_file, ephemeral_file, export_file):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("keep", encoding="utf-8")

    res = ensure_clean_runtime_caches()
    assert res["cleaned"] is True
    assert recipe_file.is_file(), "User curation recipes MUST survive version upgrades!"
    assert mapping_file.is_file(), "User schema mappings MUST survive version upgrades!"
    assert export_file.is_file(), "User exports MUST survive version upgrades!"
    assert not ephemeral_file.exists(), "Ephemeral index cache should be refreshed on upgrade"


def test_layout_does_not_create_empty_business_queue_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    monkeypatch.delenv("ROBODATA_BUSINESS_ROOT", raising=False)
    layout = Layout.current().ensure()
    assert layout.runs.is_dir()
    assert not (tmp_path / "business").exists()
    assert not (tmp_path / "business" / "queue").exists()


def test_desktop_launcher_no_self_overwrite_and_xdg_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bat_file = tmp_path / "launch_robodata_studio.bat"
    bat_file.write_text("@echo off\r\n", encoding="utf-8")
    monkeypatch.setenv("ROBODATA_RUNNING_LAUNCHER", str(bat_file))
    assert desktop_launcher._is_running_same_script(bat_file) is True
    assert desktop_launcher._is_running_same_script(tmp_path / "other.bat") is False

    # Test Linux XDG user-dirs.dirs parsing
    fake_home = tmp_path / "linux_home"
    xdg_desk = fake_home / "桌面"
    (fake_home / ".config").mkdir(parents=True)
    xdg_desk.mkdir(parents=True)
    (fake_home / ".config" / "user-dirs.dirs").write_text(
        'XDG_DESKTOP_DIR="$HOME/桌面"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    assert desktop_launcher._linux_xdg_desktop() == xdg_desk


def test_multiformat_export_preserves_quaternion_slerp_unit_norm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    h5_path = tmp_path / "quat_demo.hdf5"
    n_frames = 30
    angles = np.linspace(0.0, np.pi * 0.8, n_frames)
    # Unit quaternion rotating around Z: [0, 0, sin(theta/2), cos(theta/2)] + 3 XYZ pos = 7 dims
    pos = np.column_stack([np.linspace(0.1, 0.4, n_frames), np.zeros(n_frames), np.full(n_frames, 0.2)])
    quats = np.column_stack([
        np.zeros(n_frames),
        np.zeros(n_frames),
        np.sin(angles / 2.0),
        np.cos(angles / 2.0),
    ])
    state = np.hstack([pos, quats]).astype(np.float32)
    # Inject antipodal / 180-deg spike at frame 15 that linear LERP would collapse toward norm 0!
    spiked_state = state.copy()
    spiked_state[15, 3:7] = np.array([0.7, -0.7, 0.0, 0.1414], dtype=np.float32)
    spiked_state[15, 3:7] /= np.linalg.norm(spiked_state[15, 3:7])

    with h5py.File(h5_path, "w") as f:
        ep = f.create_group("data/demo_0")
        ep.create_dataset("obs/eef_state", data=spiked_state)
        ep.create_dataset("actions", data=state)

    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes", mapping_cache_root=tmp_path / "mappings")
    sess = mgr.open_dataset(
        kind="local",
        path=str(h5_path),
        mapping={"state_key": "obs/eef_state", "action_key": "actions", "camera_keys": {}, "fps": 30.0},
        start_deep_scan=False,
    )
    sess.feature_names = ["eef_x", "eef_y", "eef_z", "eef_qx", "eef_qy", "eef_qz", "eef_qw"]
    mgr.update_curation(
        sess.session_id,
        spike_repairs={"0": [{"frame": 15, "dims": [3, 4, 5, 6]}]},
    )

    out_dir = tmp_path / "exported_v21"
    session_meta, ep_data, ep_sum_list, recipe_copy = sess.export_inputs()
    assert session_meta["feature_names"] == ["eef_x", "eef_y", "eef_z", "eef_qx", "eef_qy", "eef_qz", "eef_qw"]
    export_dataset_multiformat(
        source_root=h5_path,
        output_dir=out_dir,
        session_meta=session_meta,
        episodes_summary=ep_sum_list,
        episodes_data=ep_data,
        recipe=recipe_copy,
        export_format="lerobot_v21",
        mode="physical",
        min_frames=1,
    )
    exported_df = pd.read_parquet(out_dir / "data" / "chunk-000" / "episode_000000.parquet")
    row15_state = np.asarray(exported_df.iloc[15]["observation.state"], dtype=np.float64)
    quat_norm = float(np.linalg.norm(row15_state[3:7]))
    assert abs(quat_norm - 1.0) < 1e-3, f"Expected unit quaternion SLERP norm ~1.0, got {quat_norm}"

    # Verify Studio's exported QUALITY_REPORT.json carries contract_digest and passes verify_contract!
    qr = json.loads((out_dir / "QUALITY_REPORT.json").read_text(encoding="utf-8"))
    assert qr["app_version"] == APP_VERSION
    assert verify_contract(qr) is True


def test_write_export_quality_reports_is_verifiable_contract(tmp_path: Path) -> None:
    write_export_quality_reports(
        tmp_path,
        effective_mode="logical",
        subtask_mode="split_episodes",
        accel_summary={"label_zh": "零拷贝硬链接"},
        min_frames=16,
        skipped_short=[],
        splits={"train": "0:1"},
        link_modes={"hardlink"},
        elapsed_ms=12.5,
        stats_warnings=[],
        ts_verify={"ok": True, "checked_segments": 1, "max_duration_drift_s": 0.0},
        summary={
            "episodes_before": 1,
            "dropped_count": 0,
            "frames_before": 20,
            "trimmed_episodes": 0,
            "removed_frames": 0,
            "frame_savings_pct": 0.0,
            "repaired_spike_count": 0,
            "relabeled_episodes": 0,
            "segmented_episodes": 0,
        },
        recipe={"decisions": {}},
        exported_episodes=1,
        global_frame=20,
        tasks_count=1,
    )
    contract_payload = json.loads((tmp_path / "QUALITY_REPORT.json").read_text(encoding="utf-8"))
    assert verify_contract(contract_payload) is True


def test_ros1_bag_nested_discovery_and_camera_slug_dedup(tmp_path: Path) -> None:
    (tmp_path / "ep_01").mkdir()
    (tmp_path / "ep_02").mkdir()
    (tmp_path / "ep_01" / "record.bag").write_bytes(b"#ROSBAG V2.0\n")
    (tmp_path / "ep_02" / "record.bag").write_bytes(b"#ROSBAG V2.0\n")
    found = discover_rosbag_files(tmp_path)
    assert len(found) == 2

    # Same base slug on distinct ROS topics is disambiguated with _2 suffix
    cam_topics = ["/cam/image_raw", "/cam/compressed"]
    used: set[str] = set()
    mapped: list[str] = []
    for topic in cam_topics:
        base_c = _topic_to_cam_name(topic)
        cand = base_c
        suf = 2
        while cand in used:
            cand = f"{base_c}_{suf}"
            suf += 1
        used.add(cand)
        mapped.append(cand)
    assert mapped == ["observation.images.cam", "observation.images.cam_2"]


def test_insights_reflect_lag_shift_and_smoothing() -> None:
    t = np.linspace(0.0, 2.0 * np.pi, 60)
    clean = np.column_stack([np.sin(t), np.cos(t), np.linspace(0.0, 1.0, 60)]).astype(np.float32)
    chatter = clean.copy()
    chatter[:, 0] += (np.where(np.arange(60) % 2 == 0, 0.35, -0.35)).astype(np.float32)
    episodes = [
        {"episode_index": 0, "row_count": 60, "task": "pick"},
        {"episode_index": 1, "row_count": 60, "task": "pick"},
    ]
    cache = {
        0: {"state": clean, "action": clean},
        1: {"state": clean, "action": chatter},
    }
    ins_raw = compute_dataset_insights(episodes, cache, {}, ["j0", "j1", "gripper"], 30.0)
    ins_smooth = compute_dataset_insights(
        episodes,
        cache,
        {"smooth_configs": {"1": {"window": 5, "polyorder": 2}}},
        ["j0", "j1", "gripper"],
        30.0,
    )
    assert ins_smooth["duplicate_clusters"]["duplicate_episode_count"] >= ins_raw["duplicate_clusters"]["duplicate_episode_count"]


def test_universal_cli_adapters_inspect_and_check_across_formats(tmp_path: Path) -> None:
    # 1. Bundled real SO-101 demo (unpinned LeRobot v3.0)
    real_demo = bundled_real_demo_dir()
    assert real_demo is not None
    assert cli_main(["adapters", "detect", "--input", str(real_demo)]) == 0
    assert cli_main(["adapters", "inspect", "--input", str(real_demo)]) == 0
    assert cli_main([
        "check", "--data-root", str(real_demo), "--max-episodes", "2", "--skip-video",
        "--output", str(tmp_path / "demo_rep"), "--runs-root", str(tmp_path / "runs"),
    ]) == 0
    demo_rep = json.loads((tmp_path / "demo_rep" / "quality_report.json").read_text(encoding="utf-8"))
    assert demo_rep["studio_summary"]["engine"] == "studio_23_plus_1"

    # 2. Unpinned generic LeRobot v2.1 directory WITHOUT robodata_source.json
    v21_dir = tmp_path / "plain_v21"
    (v21_dir / "meta").mkdir(parents=True)
    (v21_dir / "data" / "chunk-000").mkdir(parents=True)
    (v21_dir / "meta" / "info.json").write_text(json.dumps({
        "codebase_version": "v2.1",
        "fps": 20,
        "robot_type": "so101",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [3], "names": ["j0", "j1", "g"]},
            "action": {"dtype": "float32", "shape": [3], "names": ["j0", "j1", "g"]},
        },
    }), encoding="utf-8")
    (v21_dir / "meta" / "tasks.jsonl").write_text(json.dumps({"task_index": 0, "task": "pick"}) + "\n", encoding="utf-8")
    (v21_dir / "meta" / "episodes.jsonl").write_text(json.dumps({"episode_index": 0, "length": 8, "tasks": ["pick"]}) + "\n", encoding="utf-8")
    ts = np.arange(8, dtype=np.float32) / 20.0
    pd.DataFrame({
        "episode_index": [0] * 8,
        "frame_index": list(range(8)),
        "timestamp": ts,
        "task_index": [0] * 8,
        "observation.state": [np.array([0.1 * i, 0.2 * i, 0.5], dtype=np.float32) for i in range(8)],
        "action": [np.array([0.1 * i, 0.2 * i, 0.5], dtype=np.float32) for i in range(8)],
    }).to_parquet(v21_dir / "data" / "chunk-000" / "episode_000000.parquet")

    meta_v21 = load_metadata(v21_dir, allow_no_video=True)
    assert meta_v21["generic"] is True
    assert cli_main([
        "check", "--data-root", str(v21_dir), "--skip-video",
        "--output", str(tmp_path / "v21_rep"), "--runs-root", str(tmp_path / "runs"),
    ]) == 0

    # 3. Native HDF5 file (.hdf5) via `robodata adapters`, `robodata inspect`, and `robodata check`
    h5_file = tmp_path / "sample_clean.hdf5"
    with h5py.File(h5_file, "w") as f:
        g = f.create_group("data/demo_0")
        pts = np.column_stack([np.sin(np.linspace(0, 2.0, 24)), np.cos(np.linspace(0, 2.0, 24))]).astype(np.float32)
        g.create_dataset("obs/joint_pos", data=pts)
        g.create_dataset("actions", data=pts)

    assert cli_main(["adapters", "detect", "--input", str(h5_file)]) == 0
    assert cli_main(["adapters", "inspect", "--input", str(h5_file)]) == 0
    assert cli_main(["inspect", "--data-root", str(h5_file), "--episode", "0"]) == 0
    contract_dir = tmp_path / "h5_contract"
    assert cli_main([
        "check", "--data-root", str(h5_file), "--skip-video",
        "--output", str(tmp_path / "h5_rep"), "--emit-contract", str(contract_dir),
        "--format", "sarif", "--runs-root", str(tmp_path / "runs"),
    ]) == 0
    assert (tmp_path / "h5_rep" / "quality_sarif.sarif").is_file()
    h5_rep = json.loads((tmp_path / "h5_rep" / "quality_report.json").read_text(encoding="utf-8"))
    assert h5_rep["episodes"][0]["status"] == "incomplete", "Skipped video checks must mark episode status incomplete"
    assert h5_rep["summary"]["passed_episode_count"] == 0
    h5_contract = json.loads((contract_dir / "QUALITY_REPORT.json").read_text(encoding="utf-8"))
    assert verify_contract(h5_contract) is True


def test_remote_mode_scrubs_local_filesystem_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from robodata.web import create_app

    real_demo = bundled_real_demo_dir()
    assert real_demo is not None
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    monkeypatch.setenv("ROBODATA_STUDIO_OPEN_KIND", "local")
    monkeypatch.setenv("ROBODATA_STUDIO_OPEN_TARGET", str(real_demo))

    health = studio_health()
    assert health["browse_enabled"] is False
    assert health["default_export_root"] == ""
    assert health["initial_open"]["target"] == real_demo.name
    assert get_recent_datasets() == {"items": []}
    scrubbed = _scrub_session_paths({
        "root_path": "/home/secret_user/datasets/run_01",
        "repo_or_path": "/home/secret_user/datasets/run_01",
        "recipe": {"source_root": "/home/secret_user/datasets/run_01"},
        "recipe_handoff": {"sidecar_path": "/home/secret_user/datasets/run_01/.robodata_recipe.json"},
        "summary": {"lerobot_edit_command": "lerobot-edit-dataset --root /home/secret_user/datasets/run_01"},
        "label": "run_01",
    })
    assert scrubbed["root_path"] == "run_01"
    assert scrubbed["repo_or_path"] == "run_01"
    assert scrubbed["recipe"]["source_root"] == "run_01"
    assert scrubbed["recipe_handoff"]["sidecar_path"] == ".robodata_recipe.json"
    assert scrubbed["summary"]["lerobot_edit_command"] == ""

    client = TestClient(create_app())
    # Operator-configured ROBODATA_STUDIO_OPEN_TARGET auto-opens cleanly, while arbitrary local paths & remote disk exports return 403!
    r_boot = client.post("/api/studio/open", json={"kind": "local", "path": real_demo.name})
    assert r_boot.status_code == 200
    assert str(real_demo.parent) not in r_boot.text
    sid = r_boot.json()["session_id"]
    assert client.post("/api/studio/open", json={"kind": "local", "path": "/etc/passwd"}).status_code == 403
    assert client.post(f"/api/studio/sessions/{sid}/export", json={}).status_code == 403
    assert client.post(f"/api/studio/sessions/{sid}/export-advanced", json={"export_format": "lerobot_v21"}).status_code == 403
    assert client.get("/api/studio/batch-queue").status_code == 403
    r_cfg = client.get("/api/studio/settings")
    assert r_cfg.status_code == 200
    assert r_cfg.json()["settings"]["effective_export_root"] == ""


def test_benchmark_quality_and_doctor_smoke(tmp_path: Path) -> None:
    out_json = tmp_path / "bench.json"
    proc = subprocess.run(
        [sys.executable, "scripts/benchmark_quality.py", "--rows", "60,120", "--repeats", "1", "--output", str(out_json)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(payload["results"]) == 2
    assert all(r["data_issues"] == [0] for r in payload["results"])

    doc = run_doctor()
    assert doc["ok"] is True
