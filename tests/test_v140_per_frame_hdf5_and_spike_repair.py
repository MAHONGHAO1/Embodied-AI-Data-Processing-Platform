"""Tests for v1.4.0: per-frame HDF5 directory hybrid loader (with Parquet cache) & isolated spike repair."""

from __future__ import annotations

import io
from pathlib import Path

import h5py
import numpy as np
from PIL import Image
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import StudioManager
from robodata.studio.formats import detect_local_format, load_hdf5_dataset, probe_hdf5
from robodata.studio.fs import _sniff_dir_badge
from robodata.studio.metrics import apply_spike_repairs_to_matrices, detect_repairable_spikes


def _make_jpeg_bytes(color: tuple[int, int, int], size: tuple[int, int] = (64, 48)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _create_matching_cable_fixture(
    root: Path,
    *,
    episodes: dict[str, int] | None = None,
    inject_spike_ep: str | None = None,
) -> Path:
    """Create a realistic per-frame Matching Cable HDF5 directory (16-DoF, 20 FPS, RGB + Depth)."""
    episodes = episodes or {"68": 24, "70": 20}
    root.mkdir(parents=True, exist_ok=True)
    for ep_name, n_frames in episodes.items():
        ep_dir = root / ep_name
        ep_dir.mkdir(parents=True, exist_ok=True)
        t_grid = np.linspace(0.0, 1.0, n_frames)
        for f in range(n_frames):
            # Smooth 16-DoF joint trajectories across time
            base = np.array([np.sin(2.0 * np.pi * t_grid[f] * 0.5 + d * 0.15) * 0.4 for d in range(16)], dtype=np.float32)
            state = base.copy()
            action = (base + 0.01).astype(np.float32)
            if inject_spike_ep == ep_name and f == n_frames // 2:
                state[3] = np.float32(state[3] + 15.0)
                action[3] = np.float32(action[3] + 15.0)

            jpg0 = _make_jpeg_bytes(((f * 11) % 255, 80, 140))
            jpg1 = _make_jpeg_bytes((40, (f * 13) % 255, 190))
            depth = np.full((48, 64), 1000 + f * 5, dtype=np.uint16)

            with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
                hf.create_dataset("puppet/joint_position", data=state)
                hf.create_dataset("master/joint_position", data=action)
                hf.create_dataset("timestamps", data=np.float64(1733600000.0 + f / 20.0))
                # Mix two real-world compressed storage forms: 0D scalar bytes & 1D uint8 buffer
                hf.create_dataset("observations/rgb_images/camera_0", data=np.void(jpg0))
                hf.create_dataset("observations/rgb_images/camera_1", data=np.frombuffer(jpg1, dtype=np.uint8))
                hf.create_dataset("observations/depth_images/camera_1", data=depth)
    return root


def test_per_frame_matching_cable_parent_dir_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = _create_matching_cable_fixture(tmp_path / "matching_cable")

    assert detect_local_format(ds_root) == "hdf5"
    assert _sniff_dir_badge(ds_root) == "hdf5"

    probe = probe_hdf5(ds_root)
    assert probe["layout"] == "hdf5_per_frame_dir"
    assert probe["preset"] == "matching_cable_hdf5"
    assert probe["confident"] is True
    assert probe["episode_count"] == 2
    assert probe["suggested_mapping"]["fps"] == 20.0
    assert probe["suggested_mapping"]["state_key"] == "puppet/joint_position"
    assert probe["suggested_mapping"]["action_key"] == "master/joint_position"
    # Depth stream should not be auto-selected as default RGB camera
    assert sorted(probe["suggested_mapping"]["camera_keys"]) == [
        "observations/rgb_images/camera_0",
        "observations/rgb_images/camera_1",
    ]

    # First load builds local Parquet index cache; second load hits cache cleanly
    loaded1 = load_hdf5_dataset(ds_root, probe["suggested_mapping"])
    assert loaded1["cache_hit"] is False
    assert len(loaded1["episodes"]) == 2
    assert loaded1["episodes"][0]["state"].shape == (24, 16)
    assert loaded1["episodes"][1]["state"].shape == (20, 16)
    assert loaded1["episodes"][0]["frame_providers"]["observation.images.camera_0"].frame_count == 24
    assert loaded1["episodes"][0]["frame_providers"]["observation.images.camera_1"].get_rgb(5).shape == (48, 64, 3)

    loaded2 = load_hdf5_dataset(ds_root, probe["suggested_mapping"])
    assert loaded2["cache_hit"] is True
    assert np.allclose(loaded2["episodes"][0]["state"], loaded1["episodes"][0]["state"])

    # Adding a new frame invalidates cache automatically
    ep68 = ds_root / "68"
    with h5py.File(ep68 / "24.hdf5", "w") as hf:
        hf.create_dataset("puppet/joint_position", data=np.zeros(16, dtype=np.float32))
        hf.create_dataset("master/joint_position", data=np.zeros(16, dtype=np.float32))
        hf.create_dataset("timestamps", data=np.float64(1733600000.0 + 24 / 20.0))
        hf.create_dataset("observations/rgb_images/camera_0", data=np.void(_make_jpeg_bytes((10, 20, 30))))
        hf.create_dataset("observations/rgb_images/camera_1", data=np.frombuffer(_make_jpeg_bytes((30, 20, 10)), dtype=np.uint8))

    loaded3 = load_hdf5_dataset(ds_root, probe["suggested_mapping"])
    assert loaded3["cache_hit"] is False
    assert loaded3["episodes"][0]["state"].shape == (25, 16)


def test_per_frame_single_episode_subdir_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Opening a single episode subdir (e.g. matching_cable/68) must aggregate into 1 episode, not N fake ones."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = _create_matching_cable_fixture(tmp_path / "matching_cable", episodes={"68": 30})
    single_ep_dir = ds_root / "68"

    assert detect_local_format(single_ep_dir) == "hdf5"
    probe = probe_hdf5(single_ep_dir)
    assert probe["layout"] == "hdf5_per_frame_single"
    assert probe["episode_count"] == 1
    assert probe["confident"] is True

    mgr = StudioManager()
    session = mgr.open_dataset(kind="local", path=str(single_ep_dir), start_deep_scan=False)
    snap = session.snapshot()
    assert len(snap["episodes"]) == 1
    ep = snap["episodes"][0]
    assert ep["row_count"] == 30
    assert ep["duration_s"] > 1.0
    # Must NOT have video_frame_count, high_action_jerk, or gripper_chatter false positives!
    rules = {it["rule"] for it in ep["issues"]}
    assert "video_frame_count" not in rules
    assert "high_action_jerk" not in rules
    assert "gripper_chatter" not in rules


def test_per_frame_custom_schema_needs_mapping_and_exports_v3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = tmp_path / "custom_pf"
    for ep in ("ep_a", "ep_b"):
        d = ds_root / ep
        d.mkdir(parents=True)
        for f in range(18):
            with h5py.File(d / f"{f:04d}.h5", "w") as hf:
                hf.create_dataset("arm/q", data=np.full(6, f * 0.05, dtype=np.float32))
                hf.create_dataset("arm/cmd", data=np.full(6, f * 0.05 + 0.01, dtype=np.float32))
                hf.create_dataset("cam/front", data=np.full((32, 48, 3), (f * 10) % 255, dtype=np.uint8))

    probe = probe_hdf5(ds_root)
    assert probe["layout"] == "hdf5_per_frame_dir"
    assert probe["confident"] is False
    assert probe["episode_count"] == 2

    mgr = StudioManager()
    session = mgr.open_dataset(
        kind="local",
        path=str(ds_root),
        mapping={
            "state_key": "arm/q",
            "action_key": "arm/cmd",
            "camera_keys": ["cam/front"],
            "timestamp_key": None,
            "fps": 15.0,
        },
        start_deep_scan=False,
    )
    out_dir = tmp_path / "exported_v3"
    res = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical")
    assert res["episodes_exported"] == 2
    assert res["frames_exported"] == 36
    assert res["timestamp_verification"]["ok"] is True
    assert (out_dir / "meta" / "info.json").is_file()
    assert (out_dir / "meta" / "stats.json").is_file()
    assert (out_dir / "videos" / "observation.images.front" / "chunk-000" / "file-000.mp4").is_file()


def test_isolated_spike_detection_safety_and_linear_interpolation_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    n = 40
    t = np.linspace(0.0, 2.0, n)
    state = np.stack([np.sin(t) * 0.5, np.cos(t) * 0.5, np.linspace(0.0, 1.0, n)], axis=1).astype(np.float32)
    action = state.copy()

    # 1. Inject strictly isolated spike at frame 15 (dim 1) -> SHOULD be repairable
    expected_mid = np.float32(0.5 * (float(state[14, 1]) + float(state[16, 1])))
    state[15, 1] = np.float32(state[15, 1] + 18.0)

    # 2. Inject consecutive 2-frame jump at frames 25 & 26 (dim 0) -> MUST NOT be auto-interpolated
    state[25, 0] = np.float32(state[25, 0] + 18.0)
    state[26, 0] = np.float32(state[26, 0] + 18.0)

    # 3. Inject boundary spike at frame 0 (dim 2) -> MUST NOT be extrapolated
    state[0, 2] = np.float32(25.0)

    repairs = detect_repairable_spikes(state, action)
    repaired_frames = [(r["column"], r["frame"], r["dims"]) for r in repairs]
    assert ("observation.state", 15, [1]) in repaired_frames
    assert all(f not in (0, 25, 26, n - 1) for _, f, _ in repaired_frames)

    new_state, new_action, count = apply_spike_repairs_to_matrices(state, action, repairs)
    assert count == 1
    assert np.isclose(new_state[15, 1], expected_mid, atol=1e-5)
    # Original matrix must not be mutated in place
    assert state[15, 1] > 10.0

    # End-to-end Studio session: Matching Cable dataset with isolated spike -> repair -> export -> verify Parquet
    ds_root = _create_matching_cable_fixture(
        tmp_path / "mc_spike",
        episodes={"68": 24, "70": 20},
        inject_spike_ep="68",
    )
    mgr = StudioManager()
    session = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    snap = session.snapshot()
    ep0 = next(e for e in snap["episodes"] if e["episode_index"] == 0)
    assert ep0["metrics"]["repairable_spike_count"] >= 2  # state + action at frame 12
    score_before = snap["summary"]["avg_score_before"]
    hard_before = snap["summary"]["hard_errors_before"]
    assert hard_before == 1

    # Apply batch spike repair (without dropping any episode!)
    r = mgr.batch_action(session.session_id, action="repair_all_spikes")
    assert r["affected"] == 1
    assert r["summary"]["dropped_count"] == 0
    assert r["summary"]["repaired_spike_episodes"] == 1
    assert r["summary"]["repaired_spike_count"] >= 2
    assert r["summary"]["hard_errors_after"] == 0
    assert r["summary"]["avg_score_after"] > score_before

    # Export and verify Parquet actually contains the interpolated midpoint value!
    orig_state = session.episodes_cache[0]["state"]
    expected_ep0_f12_d3 = 0.5 * (float(orig_state[11, 3]) + float(orig_state[13, 3]))

    out_dir = tmp_path / "mc_repaired_v3"
    exp = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical")
    assert exp["episodes_exported"] == 2
    assert exp["frames_exported"] == 44
    assert exp["repaired_spike_count"] >= 2
    assert exp["timestamp_verification"]["ok"] is True

    tbl = pq.read_table(out_dir / "data" / "chunk-000" / "file-000.parquet")
    exported_states = tbl.column("observation.state").to_pylist()
    assert abs(float(exported_states[12][3]) - expected_ep0_f12_d3) < 1e-4


def test_per_frame_2d_calibration_matrices_microsecond_ts_and_depth_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """P1-2 & P1-3 & P2-4 regression: (3,3)/(4,4) matrices must not break per-frame detection; us timestamps scale cleanly."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = tmp_path / "mc_calib"
    ep_dir = ds_root / "0"
    ep_dir.mkdir(parents=True)
    for f in range(20):
        with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
            hf.create_dataset("puppet/joint_position", data=np.full(16, f * 0.02, dtype=np.float32))
            hf.create_dataset("master/joint_position", data=np.full(16, f * 0.02 + 0.005, dtype=np.float32))
            # Unix microsecond timestamps (~1.73e15), 20 FPS -> 50,000 us per frame
            hf.create_dataset("timestamps", data=np.int64(1_733_600_000_000_000 + f * 50_000))
            hf.create_dataset("camera_intrinsics", data=np.eye(3, dtype=np.float32))
            hf.create_dataset("camera_extrinsics", data=np.eye(4, dtype=np.float32))
            hf.create_dataset("observations/rgb_images/camera_0", data=np.void(_make_jpeg_bytes((f * 10, 120, 80))))
            hf.create_dataset("observations/depth_images/camera_1", data=np.linspace(500, 4000, 48 * 64, dtype=np.uint16).reshape(48, 64))

    probe = probe_hdf5(ds_root)
    assert probe["layout"] == "hdf5_per_frame_dir"
    assert probe["preset"] == "matching_cable_hdf5"

    mgr = StudioManager()
    sess = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    ep = sess.snapshot()["episodes"][0]
    assert ep["row_count"] == 20
    assert abs(ep["duration_s"] - 0.95) < 0.02
    assert "timestamp_interval" not in {i["rule"] for i in ep["issues"]}

    # Explicitly verify 16-bit depth rendering is not clipped to solid white 255
    loaded_depth = load_hdf5_dataset(
        ds_root,
        {**probe["suggested_mapping"], "camera_keys": ["observations/depth_images/camera_1"]},
    )
    depth_rgb = loaded_depth["episodes"][0]["frame_providers"]["observation.images.camera_1"].get_rgb(0)
    assert int(depth_rgb.min()) < 100 and int(depth_rgb.max()) > 200


def test_deep_scan_all_corrupt_frames_emits_video_decode_error(tmp_path: Path):
    """P1-4 regression: if all sampled frames fail to decode, Stage-2 MUST emit video_decode error (never silent PASS)."""
    from robodata.studio.formats import PerFrameHdf5FrameProvider, inspect_frame_provider_deep

    ep_dir = tmp_path / "bad_frames"
    ep_dir.mkdir()
    files = []
    for f in range(10):
        p = ep_dir / f"{f}.hdf5"
        with h5py.File(p, "w") as hf:
            hf.create_dataset("observations/rgb_images/camera_0", data=np.void(b"\xff\xd8corrupt_not_valid_jpeg"))
        files.append(p)

    prov = PerFrameHdf5FrameProvider(files, "observations/rgb_images/camera_0", compressed=True, width=64, height=48)
    res = inspect_frame_provider_deep(prov, camera_name="observation.images.camera_0", expected_frames=10, fps=20.0)
    assert any(it["rule"] == "video_decode" and it["severity"] == "error" for it in res["issues"])


def test_v131_stale_mapping_and_recipe_upgrade_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """P0-4 regression: legacy v1.3.1 saved_mapping (no _layout, fps=30, stale keys) & old recipe must not hijack v1.4.0."""
    from robodata.studio.curation import save_recipe
    from robodata.studio.formats import save_mapping
    import hashlib

    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = _create_matching_cable_fixture(tmp_path / "mc_upgrade", episodes={"68": 24})
    ep68 = ds_root / "68"

    # Plant stale v1.3.1 mapping (no _layout, fps=30, includes depth & bogus key) + stale recipe dropping ep 0
    save_mapping(
        ep68,
        {"state_key": "nonexistent/old_key", "action_key": "master/joint_position", "camera_keys": ["observations/depth_images/camera_1"], "fps": 30.0},
    )
    legacy_recipe_id = hashlib.sha256(f"hdf5:{ep68.resolve()}".encode("utf-8")).hexdigest()[:16]
    save_recipe({"session_id": legacy_recipe_id, "source_root": str(ep68), "decisions": {"0": "drop"}, "trims": {}})

    mgr = StudioManager()
    sess = mgr.open_dataset(kind="local", path=str(ep68), start_deep_scan=False)
    snap = sess.snapshot()
    assert snap["fps"] == 20.0
    assert len(snap["episodes"]) == 1
    assert snap["recipe"]["decisions"] == {}


def test_spike_resolution_exact_keys_detail_insights_and_batch_drop_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """P0-1, P0-3, P0-5, P2-3 regression: exact (col,frame,dim) matching, adjacent rejection, waveform & batch drop guard."""
    from robodata.studio.curation import normalize_spike_repairs
    from robodata.studio.metrics import are_episode_spikes_resolved

    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))

    # Adjacent frames on same (col, dim) must be rejected by normalize_spike_repairs
    cleaned = normalize_spike_repairs(
        [
            {"column": "observation.state", "frame": 10, "dims": [1]},
            {"column": "observation.state", "frame": 11, "dims": [1]},
            {"column": "observation.state", "frame": 20, "dims": [2]},
        ],
        n_frames=40,
    )
    assert cleaned == [{"column": "observation.state", "frame": 20, "dims": [2]}]

    # Multi-column same-frame spike: repairing only state must NOT resolve action spike
    fake_ep = {
        "metrics": {
            "spike_frames": [12],
            "spike_targets": [
                {"column": "observation.state", "frame": 12, "dims": [3]},
                {"column": "action", "frame": 12, "dims": [3]},
            ],
        }
    }
    assert are_episode_spikes_resolved(fake_ep, [{"column": "observation.state", "frame": 12, "dims": [3]}]) is False
    assert are_episode_spikes_resolved(
        fake_ep,
        [
            {"column": "observation.state", "frame": 12, "dims": [3]},
            {"column": "action", "frame": 12, "dims": [3]},
        ],
    ) is True

    # End-to-end: repair spikes -> episode_detail waveform is smoothed & batch drop_hard_errors preserves repaired ep!
    ds_root = _create_matching_cable_fixture(tmp_path / "mc_full", episodes={"68": 24, "70": 20}, inject_spike_ep="68")
    mgr = StudioManager()
    sess = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    detail_before = sess.episode_detail(0)
    assert detail_before["state_series"][3][12] > 10.0

    mgr.batch_action(sess.session_id, action="repair_all_spikes")
    detail_after = sess.episode_detail(0)
    expected_mid = 0.5 * (detail_before["state_series"][3][11] + detail_before["state_series"][3][13])
    assert abs(detail_after["state_series"][3][12] - expected_mid) < 1e-3
    assert len(detail_after["spike_repairs"]) >= 2

    # Batch drop_hard_errors & drop_below_score must NOT drop the repaired episode!
    drop_res = mgr.batch_action(sess.session_id, action="drop_hard_errors")
    assert drop_res["affected"] == 0
    assert drop_res["summary"]["dropped_count"] == 0

    # Insights must reflect repaired matrix (cache invalidated & no spike distortion)
    ins = sess.insights()
    assert ins["active_episodes"] == 2


def test_version_upgrade_auto_cleans_ephemeral_caches_and_preserves_exports(tmp_path: Path):
    """Clean upgrade guard: changing APP_VERSION wipes old caches while strictly preserving exports/."""
    from robodata.config import APP_VERSION, ensure_clean_runtime_caches

    home = tmp_path / "runtime_home"
    (home / "studio_mappings").mkdir(parents=True)
    (home / "studio_mappings" / "old.json").write_text("{}", encoding="utf-8")
    (home / "studio_recipes").mkdir(parents=True)
    (home / "studio_recipes" / "old.json").write_text("{}", encoding="utf-8")
    (home / "hdf5_index").mkdir(parents=True)
    (home / "hdf5_index" / "old.parquet").write_bytes(b"old")
    (home / "studio_recent.json").write_text("[]", encoding="utf-8")
    (home / "exports" / "my_curated_dataset").mkdir(parents=True)
    export_marker = home / "exports" / "my_curated_dataset" / "keep.txt"
    export_marker.write_text("precious user output", encoding="utf-8")
    (home / ".runtime_version").write_text("1.3.1\n", encoding="utf-8")

    # 1. Version mismatch (1.3.1 -> current) cleans ephemeral caches while preserving exports/, recipes, and mappings
    res1 = ensure_clean_runtime_caches(home)
    assert res1["cleaned"] is True
    assert res1["previous_version"] == "1.3.1"
    assert (home / "studio_mappings" / "old.json").is_file()
    assert (home / "studio_recipes" / "old.json").is_file()
    assert not (home / "hdf5_index").exists()
    assert (home / "studio_recent.json").is_file()
    assert export_marker.read_text(encoding="utf-8") == "precious user output"
    assert (home / ".runtime_version").read_text(encoding="utf-8").strip() == APP_VERSION

    # 2. Subsequent launch on same version is a no-op (keeps newly created caches)
    (home / "studio_mappings").mkdir(parents=True, exist_ok=True)
    (home / "studio_mappings" / "new.json").write_text("{}", encoding="utf-8")
    res2 = ensure_clean_runtime_caches(home)
    assert res2["cleaned"] is False
    assert (home / "studio_mappings" / "new.json").is_file()


def test_html_entry_disables_browser_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Browser cache guard: root index.html must serve Cache-Control: no-cache so upgrades show immediately."""
    from fastapi.testclient import TestClient
    import robodata.web as web_mod

    # Mount a self-contained temp dist dir so this test passes even in bare CI runners without `npm run build`
    fake_dist = tmp_path / "dist"
    fake_dist.mkdir()
    (fake_dist / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    monkeypatch.setattr(web_mod, "FRONTEND_DIST", fake_dist)

    client = TestClient(web_mod.create_app())
    resp = client.get("/")
    assert resp.status_code == 200
    cc = resp.headers.get("cache-control", "").lower()
    assert "no-cache" in cc and "no-store" in cc


def test_monotonic_boot_clock_ms_timestamps_and_gap_preservation():
    """Boot-clock ms timestamps (e.g. 3250827, 3250877 @ 20 FPS) normalize to seconds while real gaps still fail."""
    from robodata.studio.formats import _normalize_per_frame_timestamps
    from robodata.studio.metrics import analyze_episode_table

    # 1. Telecom-style monotonic ms timestamps (50ms step @ 20 FPS, a0 ~ 3.25e6 << 1e11)
    raw_ms = [3250827 + i * 50 for i in range(100)]
    rel_s = _normalize_per_frame_timestamps(raw_ms, fps=20.0)
    assert np.allclose(rel_s[:4], [0.0, 0.05, 0.10, 0.15], atol=1e-6)
    assert abs(float(rel_s[-1]) - 4.95) < 1e-6

    t = np.linspace(0.0, 2.0 * np.pi, 100)
    mat = np.column_stack([np.sin(t), np.cos(t)]).astype(np.float32)
    res_ok = analyze_episode_table(
        0,
        {
            "episode_index": np.zeros(100, dtype=np.int64),
            "frame_index": np.arange(100, dtype=np.int64),
            "timestamp": rel_s,
            "observation.state": mat,
            "action": mat,
        },
        fps=20.0,
        feature_names=["j0", "j1"],
    )
    assert "timestamp_interval" not in {i["rule"] for i in res_ok["issues"]}

    # 2. Genuine 5.0-second frame drop in second-scale timestamps must NOT be rescaled away
    gapped_s = np.arange(100, dtype=np.float64) / 20.0
    gapped_s[50:] += 5.0
    rel_gap = _normalize_per_frame_timestamps(gapped_s, fps=20.0)
    assert abs(float(rel_gap[50] - rel_gap[49]) - 5.05) < 1e-3
    res_gap = analyze_episode_table(
        1,
        {
            "episode_index": np.ones(100, dtype=np.int64),
            "frame_index": np.arange(100, dtype=np.int64),
            "timestamp": rel_gap,
            "observation.state": mat,
            "action": mat,
        },
        fps=20.0,
        feature_names=["j0", "j1"],
    )
    assert "timestamp_interval" in {i["rule"] for i in res_gap["issues"]}


def test_long_episode_normal_gripper_not_flagged_as_chatter():
    """90s multi-step task with 8 spaced gripper transitions is normal; rapid 2s burst is still flagged."""
    from robodata.studio.metrics import _detect_gripper_chatter

    # 90 seconds @ 20 FPS = 1800 frames; 4 calm pick-and-place cycles (8 transitions, spaced 10s apart)
    n = 1800
    t = np.linspace(0.0, 10.0, n)
    grip = np.zeros(n, dtype=np.float64)
    for k in range(4):
        grip[k * 400 + 100 : k * 400 + 280] = 1.0
    action = np.column_stack([np.sin(t), grip])
    normal_res = _detect_gripper_chatter(action, action, ["arm", "gripper"], fps=20.0)
    assert normal_res["reversals"] == 8
    assert normal_res["window_max_reversals"] <= 2
    assert normal_res["flagged"] is False

    # Rapid hesitation burst: 6 transitions inside 1.5 seconds -> MUST still flag
    burst_grip = grip.copy()
    for b in range(6):
        burst_grip[200 + b * 4 : 200 + b * 4 + 2] = 1.0 if b % 2 == 0 else 0.0
    burst_action = np.column_stack([np.sin(t), burst_grip])
    burst_res = _detect_gripper_chatter(burst_action, burst_action, ["arm", "gripper"], fps=20.0)
    assert burst_res["window_max_reversals"] >= 4
    assert burst_res["flagged"] is True


def test_hdf5_string_and_uint8_non_image_datasets_not_misclassified_as_cameras(tmp_path: Path):
    """Regression: 1D string columns & non-JPEG/PNG 2D uint8 arrays must never be misclassified as camera streams."""
    from robodata.studio.formats import _is_single_frame_hdf5_file, probe_hdf5

    # 1. Episode-level HDF5 with 1D string instructions, 2D non-image uint8 mask, and 1 real JPEG camera
    ep_file = tmp_path / "episode_0.hdf5"
    jpeg_bytes = _make_jpeg_bytes((40, 120, 200))
    with h5py.File(ep_file, "w") as hf:
        hf.create_dataset("observations/qpos", data=np.zeros((20, 6), dtype=np.float32))
        hf.create_dataset("action", data=np.zeros((20, 6), dtype=np.float32))
        hf.create_dataset("language_instruction", data=np.array([b"pick up the red block"] * 20, dtype="S32"))
        hf.create_dataset("non_image_tokens", data=np.ones((20, 160), dtype=np.uint8))
        dt_vlen = h5py.vlen_dtype(np.dtype("uint8"))
        cam_ds = hf.create_dataset("observations/images/cam_high", (20,), dtype=dt_vlen)
        for i in range(20):
            cam_ds[i] = np.frombuffer(jpeg_bytes, dtype=np.uint8)

    probe = probe_hdf5(ep_file)
    img_keys = [c["key"] for c in probe["image_candidates"]]
    assert img_keys == ["observations/images/cam_high"]

    # 2. Single-frame HDF5 with multi-element string metadata array (shape=(2,)) must still be detected as single-frame
    sf_file = tmp_path / "frame_0.hdf5"
    with h5py.File(sf_file, "w") as hf:
        hf.create_dataset("observations/qpos", data=np.zeros((7,), dtype=np.float32))
        hf.create_dataset("action", data=np.zeros((7,), dtype=np.float32))
        hf.create_dataset("meta/camera_names", data=np.array([b"cam_high", b"cam_wrist"], dtype="S16"))
        hf.create_dataset("observations/rgb_images/camera_0", data=np.frombuffer(jpeg_bytes, dtype=np.uint8))

    assert _is_single_frame_hdf5_file(sf_file) is True


def test_per_frame_hdf5_sibling_warmup_opens_file_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Reading 4 cameras from the same per-frame HDF5 file must open the file once and warm siblings."""
    from robodata.studio.hdf5_per_frame import PerFrameHdf5FrameProvider

    ep_dir = tmp_path / "ep0"
    ep_dir.mkdir()
    frame_file = ep_dir / "0.hdf5"
    with h5py.File(frame_file, "w") as hf:
        for idx, color in enumerate([(20, 40, 60), (80, 100, 120), (140, 160, 180), (200, 220, 240)]):
            hf.create_dataset(f"observations/rgb_images/camera_{idx}", data=np.void(_make_jpeg_bytes(color)))

    provs = [
        PerFrameHdf5FrameProvider([frame_file], f"observations/rgb_images/camera_{i}", compressed=True, width=64, height=48)
        for i in range(4)
    ]
    PerFrameHdf5FrameProvider.link_siblings(provs)

    open_calls = 0
    real_file = h5py.File

    def counting_file(*args, **kwargs):
        nonlocal open_calls
        open_calls += 1
        return real_file(*args, **kwargs)

    monkeypatch.setattr(h5py, "File", counting_file)
    jpegs = [p.get_jpeg(0) for p in provs]
    assert open_calls == 1
    assert all(b[:2] == b"\xff\xd8" for b in jpegs)
    assert len(set(jpegs)) == 4





