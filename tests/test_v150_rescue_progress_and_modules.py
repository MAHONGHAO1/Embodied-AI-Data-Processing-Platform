"""Tests for v1.5.0: tail-frame mismatch 1-click self-rescue, Stage-1 open progress, and module decomposition."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
import h5py
import numpy as np
from PIL import Image
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import StudioManager
from robodata.web import create_app


def _make_jpeg(color: tuple[int, int, int], size: tuple[int, int] = (48, 36)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_camera_shortfall_detected_blocked_until_aligned_and_exported_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Real-world field failure: camera stream drops last 4 frames (26 vs 30 state rows).
    1) Stage-1 immediately flags `video_frame_count` and sets `min_stream_frames = 26`.
    2) Unaligned physical export fails clearly rather than writing desynchronized MP4/Parquet.
    3) `batch_action('align_tail_mismatches')` trims to [0, 25] without dropping the episode,
       restores score to 100 (`hard_errors_after == 0`), and physical export writes 26 clean frames.
    """
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_dir = tmp_path / "shortfall_hdf5"
    ds_dir.mkdir(parents=True)

    # Single-episode ACT-style HDF5 where tabular has 30 rows, cam_high has 30 frames, cam_wrist has 26 frames
    ep_file = ds_dir / "episode_0.hdf5"
    t = np.linspace(0.0, 1.45, 30)
    state = np.stack([np.sin(t) * 0.3 + d * 0.05 for d in range(6)], axis=1).astype(np.float32)
    action = (state + 0.01).astype(np.float32)
    cam_high = np.stack([np.full((36, 48, 3), (f * 7) % 255, dtype=np.uint8) for f in range(30)], axis=0)
    cam_wrist = np.stack([np.full((36, 48, 3), (f * 9) % 255, dtype=np.uint8) for f in range(26)], axis=0)

    with h5py.File(ep_file, "w") as hf:
        obs = hf.create_group("observations")
        obs.create_dataset("qpos", data=state)
        imgs = obs.create_group("images")
        imgs.create_dataset("cam_high", data=cam_high)
        imgs.create_dataset("cam_wrist", data=cam_wrist)
        hf.create_dataset("action", data=action)

    mgr = StudioManager()
    session = mgr.open_dataset(kind="local", path=str(ds_dir), start_deep_scan=False)
    snap = session.snapshot()
    assert len(snap["episodes"]) == 1
    ep0 = snap["episodes"][0]
    assert ep0["row_count"] == 30
    assert ep0["metrics"]["min_stream_frames"] == 26
    assert any(it["rule"] == "video_frame_count" for it in ep0["issues"])
    assert snap["summary"]["hard_errors_before"] == 1
    assert snap["summary"]["hard_errors_after"] == 1
    assert snap["summary"]["tail_mismatch_unaligned"] == 1

    # Unaligned export must refuse to fabricate missing frames
    with pytest.raises((ValueError, RuntimeError)):
        mgr.export_session(session.session_id, output_dir=tmp_path / "bad_export", mode="physical")

    # 1-Click non-destructive self-rescue aligns tail to [0, 25]
    res = mgr.batch_action(session.session_id, action="align_tail_mismatches")
    assert res["affected"] == 1
    assert res["recipe"]["trims"]["0"] == [0, 25]

    # Running adopt_all_trims afterwards MUST NEVER clobber t_out above min_stream_frames - 1 (25)!
    session.episodes[0]["metrics"]["suggested_trim_in"] = 2
    session.episodes[0]["metrics"]["suggested_trim_out"] = 28
    res_trim = mgr.batch_action(session.session_id, action="adopt_all_trims")
    assert res_trim["recipe"]["trims"]["0"] == [2, 25]
    assert res_trim["summary"]["tail_mismatch_unaligned"] == 0
    assert res_trim["summary"]["hard_errors_after"] == 0
    assert res_trim["summary"]["avg_score_after"] == 100.0

    # Physical export now succeeds cleanly with 24 synchronized frames ([2..25])
    out_dir = tmp_path / "aligned_export"
    exp = mgr.export_session(session.session_id, output_dir=out_dir, mode="physical")
    assert exp["episodes_exported"] == 1
    assert exp["frames_exported"] == 24
    assert exp["timestamp_verification"]["ok"] is True

    tbl = pq.read_table(out_dir / "data" / "chunk-000" / "file-000.parquet")
    assert tbl.num_rows == 24
    assert (out_dir / "videos" / "observation.images.cam_wrist" / "chunk-000" / "file-000.mp4").is_file()


def test_open_progress_tracking_and_api_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Stage-1 cold-open reports real-time episode indexing progress and resets cleanly when done."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = tmp_path / "pf_progress"
    for ep_name in ("0", "1", "2"):
        ep_dir = ds_root / ep_name
        ep_dir.mkdir(parents=True)
        for f in range(8):
            with h5py.File(ep_dir / f"{f}.hdf5", "w") as hf:
                hf.create_dataset("puppet/joint_position", data=np.zeros(16, dtype=np.float32))
                hf.create_dataset("master/joint_position", data=np.zeros(16, dtype=np.float32))
                hf.create_dataset("timestamps", data=np.float64(1733600000.0 + f / 20.0))
                hf.create_dataset("observations/rgb_images/camera_0", data=np.void(_make_jpeg((40, 80, 120))))

    mgr = StudioManager()
    assert mgr.get_open_progress()["active"] is False

    observed_snapshots: list[dict] = []
    orig_update = mgr._set_open_progress

    def spy_update(**kwargs):
        orig_update(**kwargs)
        observed_snapshots.append(mgr.get_open_progress())

    monkeypatch.setattr(mgr, "_set_open_progress", spy_update)
    sess = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    assert len(sess.episodes) == 3

    # Must have emitted active progress for indexing_hdf5 and scanning_table, then reset to active=False
    stages = [s["stage"] for s in observed_snapshots if s["active"]]
    assert "indexing_hdf5" in stages
    assert "scanning_table" in stages
    assert any(s["total"] == 3 and s["completed"] == 3 for s in observed_snapshots if s["stage"] == "indexing_hdf5")
    assert mgr.get_open_progress()["active"] is False

    # HTTP endpoint contract check
    client = TestClient(create_app())
    resp = client.get("/api/studio/open-progress")
    assert resp.status_code == 200
    body = resp.json()
    assert body["active"] is False
    assert "stage" in body and "completed" in body and "total" in body


def test_studio_module_decomposition_reexports_and_line_budget():
    """Verify backward-compatible re-exports across decomposed Studio modules and <= 750 LOC budget."""
    import robodata.studio.curation as curation
    import robodata.studio.engine as engine
    import robodata.studio.formats as formats
    import robodata.studio.metrics as metrics

    # Public & internal backward-compatible symbols must all remain importable
    assert callable(formats.detect_local_format)
    assert callable(formats.probe_hdf5)
    assert callable(formats.load_hdf5_dataset)
    assert callable(formats.probe_mcap)
    assert callable(formats.load_mcap_dataset)
    assert callable(metrics.analyze_episode_table)
    assert callable(metrics.detect_repairable_spikes)
    assert callable(metrics.inspect_video_deep_fast)
    assert callable(metrics.effective_episode_score_and_grade)
    assert callable(curation.compute_before_after_summary)
    assert callable(curation.export_clean_lerobot_v3)
    assert callable(curation.compute_lerobot_stats)
    assert callable(engine.StudioManager)
    assert callable(engine.StudioSession)

    studio_dir = Path(engine.__file__).resolve().parent
    offenders = []
    for py_file in sorted(studio_dir.glob("*.py")):
        line_count = len(py_file.read_text(encoding="utf-8").splitlines())
        if line_count > 750:
            offenders.append((py_file.name, line_count))
    assert offenders == [], f"Studio Python files exceeded 750-line modularity budget: {offenders}"
