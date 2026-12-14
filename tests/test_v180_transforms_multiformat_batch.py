"""Tests for v1.8.0: Transform Toolbox, Multi-Format Export (v3/v2.1/ALOHA HDF5) & Batch Queue Pipeline."""

from __future__ import annotations

import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
import h5py
import numpy as np
import pyarrow.parquet as pq
import pytest

from robodata.studio import transforms as studio_transforms
from robodata.web import create_app


def test_transform_spec_validation_and_math():
    """TransformSpec validates bounds cleanly and performs exact unit/delta/resample/resize math."""
    spec = studio_transforms.normalize_transform_spec({
        "target_fps": 15,
        "resize_width": 225,  # rounds down to even 224
        "resize_height": 224,
        "crop_mode": "center",
        "unit_convert": "deg2rad",
        "unit_dims": [0, 1],
        "action_mode": "abs_to_delta",
    })
    assert spec["resize_width"] == 224
    assert spec["resize_height"] == 224
    assert spec["target_fps"] == 15.0

    # Validation rejections
    with pytest.raises(ValueError):
        studio_transforms.normalize_transform_spec({"resize_width": 224})  # unpaired height
    with pytest.raises(ValueError):
        studio_transforms.normalize_transform_spec({"target_fps": 500})
    with pytest.raises(ValueError):
        studio_transforms.normalize_transform_spec({"target_fps": 12.5})  # fractional rejected
    with pytest.raises(ValueError):
        studio_transforms.normalize_transform_spec({"target_fps": True})
    with pytest.raises(ValueError):
        studio_transforms.normalize_transform_spec({"unit_convert": "meters"})

    # Shell injection safety in build_hf_upload_command
    evil_dir = Path("/tmp/foo$(id);rm -rf /")
    cmd = studio_transforms.build_hf_upload_command(evil_dir, "https://hf-mirror.com")
    assert "huggingface-cli upload <your-org>/" in cmd
    assert "$(id)" not in cmd.split("<your-org>/")[1].split()[0]
    assert ";rm" not in cmd.split("<your-org>/")[1].split()[0]

    # Monotonic FPS resampling 30 -> 15 Hz halves frame count
    idx = studio_transforms.resample_indices(30, 30.0, 15.0)
    assert len(idx) == 15
    assert int(idx[0]) == 0 and int(idx[-1]) <= 29
    assert np.all(np.diff(idx) >= 0)

    # Unit conversion + abs_to_delta -> delta_to_abs exact roundtrip
    st = np.array([[0.0, 90.0, 1.0], [90.0, 180.0, 1.0], [180.0, 270.0, 0.0]], dtype=np.float32)
    ac = np.array([[0.0, 90.0, 1.0], [45.0, 135.0, 1.0], [90.0, 180.0, 0.0]], dtype=np.float32)
    st_rad, ac_delta = studio_transforms.transform_tabular_arrays(st, ac, spec)
    # Dim 2 was excluded from unit_dims so stays 1.0; dim 1 converted deg->rad
    assert np.isclose(st_rad[0, 1], np.pi / 2, atol=1e-5)
    assert np.isclose(st_rad[0, 2], 1.0, atol=1e-6)
    assert np.allclose(ac_delta[0], 0.0, atol=1e-6)
    assert np.isclose(ac_delta[1, 0], np.pi / 4, atol=1e-5)

    # Recover abs from delta anchored at st_rad[0]
    _, ac_rec = studio_transforms.transform_tabular_arrays(
        st_rad, ac_delta, {"unit_convert": "none", "action_mode": "delta_to_abs"},
    )
    assert np.allclose(ac_rec[:, 0], np.array([0.0, np.pi / 4, np.pi / 2]), atol=1e-5)

    # RGB resize with center crop
    rgb = np.zeros((240, 320, 3), dtype=np.uint8)
    out = studio_transforms.transform_rgb_frame(
        rgb, {"resize_width": 160, "resize_height": 160, "crop_mode": "center"},
    )
    assert out.shape == (160, 160, 3)


def test_multiformat_exports_v3_transformed_v21_and_aloha_hdf5(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exporting demo session succeeds in transformed LeRobot v3.0, LeRobot v2.1, and ALOHA HDF5."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")

    app = create_app()
    client = TestClient(app)

    r_open = client.post("/api/studio/open", json={"kind": "demo"})
    assert r_open.status_code == 200
    snap = r_open.json()
    sid = snap["session_id"]
    # Keep first 2 episodes so multi-format test runs fast
    all_eps = [ep["episode_index"] for ep in snap["episodes"]]
    if len(all_eps) > 2:
        drop_patch = {str(ep): "drop" for ep in all_eps[2:]}
        assert client.patch(f"/api/studio/sessions/{sid}/curation", json={"decisions": drop_patch}).status_code == 200

    # 1. Transformed LeRobot v3.0 (10 Hz + 160x120 center crop + abs_to_delta)
    out_v3 = tmp_path / "out_v3_transformed"
    r_v3 = client.post(
        f"/api/studio/sessions/{sid}/export-advanced",
        json={
            "output_dir": str(out_v3),
            "export_format": "lerobot_v3",
            "mode": "physical",
            "min_frames": 4,
            "transforms": {
                "target_fps": 10,
                "resize_width": 160,
                "resize_height": 120,
                "crop_mode": "center",
                "unit_convert": "deg2rad",
                "action_mode": "abs_to_delta",
            },
        },
    )
    assert r_v3.status_code == 200, r_v3.text
    b_v3 = r_v3.json()
    assert b_v3["export_format"] == "lerobot_v3"
    assert "huggingface-cli upload" in b_v3["hf_upload_command"]
    info_v3 = json.loads((out_v3 / "meta" / "info.json").read_text(encoding="utf-8"))
    assert info_v3["codebase_version"] == "v3.0"
    assert float(info_v3["fps"]) == 10.0
    assert (out_v3 / "meta" / "stats.json").is_file()
    assert (out_v3 / "QUALITY_REPORT.html").is_file()
    tbl_v3 = pq.read_table(out_v3 / "data" / "chunk-000" / "file-000.parquet")
    assert tbl_v3.num_rows == b_v3["frames_exported"]

    # 2. LeRobot v2.1 export + roundtrip re-open in Studio
    out_v21 = tmp_path / "out_v21"
    r_v21 = client.post(
        f"/api/studio/sessions/{sid}/export-advanced",
        json={"output_dir": str(out_v21), "export_format": "lerobot_v21", "min_frames": 4},
    )
    assert r_v21.status_code == 200, r_v21.text
    info_v21 = json.loads((out_v21 / "meta" / "info.json").read_text(encoding="utf-8"))
    assert info_v21["codebase_version"] == "v2.1"
    assert (out_v21 / "meta" / "episodes.jsonl").is_file()
    assert (out_v21 / "meta" / "episodes_stats.jsonl").is_file()
    assert (out_v21 / "meta" / "tasks.jsonl").is_file()
    # Verify episodes_stats.jsonl schema: every feature value must be a dict, NEVER an un-unpacked tuple/list
    for line in (out_v21 / "meta" / "episodes_stats.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        assert isinstance(row["stats"]["observation.state"], dict)
        assert isinstance(row["stats"]["action"], dict)
        assert "min" in row["stats"]["action"] and "max" in row["stats"]["action"]
    assert (out_v21 / "data" / "chunk-000" / "episode_000000.parquet").is_file()
    r_reopen_v21 = client.post("/api/studio/open", json={"kind": "local", "path": str(out_v21)})
    assert r_reopen_v21.status_code == 200

    # Non-empty output directory is rejected cleanly with 422
    r_nonempty = client.post(
        f"/api/studio/sessions/{sid}/export-advanced",
        json={"output_dir": str(out_v21), "export_format": "lerobot_v21", "min_frames": 4},
    )
    assert r_nonempty.status_code == 422

    # Post-resample min_frames guardrail rejects when skip_short=False
    r_short = client.post(
        f"/api/studio/sessions/{sid}/export-advanced",
        json={
            "output_dir": str(tmp_path / "out_too_short"),
            "export_format": "lerobot_v21",
            "min_frames": 500,
            "skip_short": False,
            "transforms": {"target_fps": 5},
        },
    )
    assert r_short.status_code == 422

    # 3. ALOHA HDF5 export + structure & roundtrip check
    out_h5 = tmp_path / "out_aloha"
    r_h5 = client.post(
        f"/api/studio/sessions/{sid}/export-advanced",
        json={
            "output_dir": str(out_h5),
            "export_format": "aloha_hdf5",
            "min_frames": 4,
            "transforms": {"resize_width": 128, "resize_height": 96},
        },
    )
    assert r_h5.status_code == 200, r_h5.text
    ep0_h5 = out_h5 / "episode_0.hdf5"
    assert ep0_h5.is_file()
    with h5py.File(ep0_h5, "r") as hf:
        assert "action" in hf
        assert "observations/qpos" in hf
        assert "observations/images" in hf
        first_cam = next(iter(hf["observations/images"].keys()))
        assert hf[f"observations/images/{first_cam}"].shape[1:] == (96, 128, 3)


def test_batch_queue_pipeline_templates_and_fault_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Batch Queue runs sequential clean+export across folders, isolates errors, and validates templates."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")

    app = create_app()
    client = TestClient(app)

    # Create a tiny valid local LeRobot v3 dataset by exporting 2 episodes from demo
    r_open = client.post("/api/studio/open", json={"kind": "demo"})
    sid = r_open.json()["session_id"]
    all_eps = [ep["episode_index"] for ep in r_open.json()["episodes"]]
    if len(all_eps) > 2:
        client.patch(f"/api/studio/sessions/{sid}/curation", json={"decisions": {str(e): "drop" for e in all_eps[2:]}})
    src_a = tmp_path / "ds_a"
    src_b = tmp_path / "ds_b"
    assert client.post(f"/api/studio/sessions/{sid}/export", json={"output_dir": str(src_a), "mode": "logical"}).status_code == 200
    assert client.post(f"/api/studio/sessions/{sid}/export", json={"output_dir": str(src_b), "mode": "logical"}).status_code == 200

    # Template default + validate
    r_tpl = client.get("/api/studio/batch-queue/template-default")
    assert r_tpl.status_code == 200
    tpl = r_tpl.json()["template"]
    tpl["export"]["min_frames"] = 4
    r_val = client.post("/api/studio/batch-queue/template-validate", json={"template": tpl})
    assert r_val.status_code == 200
    assert r_val.json()["template"]["export"]["min_frames"] == 4

    # Start batch with 2 valid datasets + 1 nonexistent path -> fault isolation!
    batch_out = tmp_path / "batch_out"
    r_start = client.post(
        "/api/studio/batch-queue/start",
        json={
            "sources": [str(src_a), str(tmp_path / "missing_dataset"), str(src_b)],
            "output_root": str(batch_out),
            "template": tpl,
        },
    )
    assert r_start.status_code == 200, r_start.text
    job_id = r_start.json()["job_id"]

    # Poll until complete
    final_job = None
    for _ in range(120):
        r_poll = client.get(f"/api/studio/batch-queue/{job_id}")
        assert r_poll.status_code == 200
        final_job = r_poll.json()
        if final_job["status"] != "running":
            break
        time.sleep(0.1)

    assert final_job is not None
    assert final_job["status"] == "completed_with_errors"
    assert final_job["succeeded"] == 2
    assert final_job["failed"] == 1
    assert final_job["items"][0]["status"] == "done"
    assert final_job["items"][1]["status"] == "failed"
    assert final_job["items"][2]["status"] == "done"
    assert (Path(final_job["items"][0]["output_dir"]) / "QUALITY_REPORT.json").is_file()
    assert (Path(final_job["items"][2]["output_dir"]) / "QUALITY_REPORT.json").is_file()

    # List jobs includes our job
    r_list = client.get("/api/studio/batch-queue")
    assert r_list.status_code == 200
    assert any(j["job_id"] == job_id for j in r_list.json()["jobs"])

    # Security: remote host without allow-remote-browse returns 403; remote UNC & device paths return 422
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    assert client.post("/api/studio/batch-queue/start", json={"sources": [str(src_a)]}).status_code == 403
    monkeypatch.setenv("ROBODATA_ALLOW_REMOTE_BROWSE", "1")
    assert client.post("/api/studio/batch-queue/start", json={"sources": [r"\\attacker\share"]}).status_code == 422
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    assert client.post("/api/studio/batch-queue/start", json={"sources": [r"\\?\C:\Windows"]}).status_code == 422
    # Output root inside input dir is rejected
    assert client.post(
        "/api/studio/batch-queue/start",
        json={"sources": [str(src_a)], "output_root": str(src_a / "nested_out")},
    ).status_code == 422
