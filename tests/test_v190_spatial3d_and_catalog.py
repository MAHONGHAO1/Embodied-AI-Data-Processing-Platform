"""Tests for v1.9.0: 3D Trajectory Viewer, Depth Pseudo-Color LUT, and Asset Catalog & Data Lineage."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from robodata.studio import asset_catalog, spatial_viz
from robodata.web import create_app


def test_spatial_trajectory_3d_xyz_pca_and_colormap():
    """Verify XYZ channel auto-detection, 3D PCA fallback, custom dims, jump markers, and Turbo/Inferno LUT."""
    t = np.linspace(0.0, 2.0 * np.pi, 120)
    xyz_mat = np.stack([np.cos(t), np.sin(t), t / (2 * np.pi), (t > np.pi).astype(float)], axis=1)
    res_xyz = spatial_viz.extract_episode_trajectory_3d(
        xyz_mat, xyz_mat, feature_names=["eef_x", "eef_y", "eef_z", "gripper"], source="state",
    )
    assert res_xyz["mode"] == "xyz"
    assert res_xyz["dims"] == [0, 1, 2]
    assert res_xyz["gripper_dim"] == 3
    assert len(res_xyz["points"]) == 120
    assert min(res_xyz["gripper"]) == 0.0 and max(res_xyz["gripper"]) == 1.0

    # Joint-only 6-DoF falls back to 3D PCA projection
    joints = np.stack([np.sin(t + k * 0.5) for k in range(6)], axis=1)
    joints[60, 0] += 8.0  # inject physical jump
    res_pca = spatial_viz.extract_episode_trajectory_3d(
        joints, joints, feature_names=[f"joint_{i}" for i in range(6)], spike_frames=[60], max_points=64,
    )
    assert res_pca["mode"] == "pca"
    assert 60 in res_pca["jump_frames"]
    assert 60 in res_pca["frame_indices"]

    # Custom dims + bounds check
    res_custom = spatial_viz.extract_episode_trajectory_3d(joints, joints, dims=[0, 2, 4])
    assert res_custom["mode"] == "custom"
    assert res_custom["dims"] == [0, 2, 4]
    with pytest.raises(ValueError):
        spatial_viz.extract_episode_trajectory_3d(joints, joints, dims=[0, 1, 99])

    # Pure-NumPy Turbo & Inferno depth colormap LUTs
    grad = np.tile(np.linspace(0, 255, 64, dtype=np.uint8), (48, 1))
    buf = io.BytesIO()
    Image.fromarray(grad, mode="L").save(buf, format="JPEG")
    raw_jpg = buf.getvalue()
    turbo_jpg = spatial_viz.apply_depth_colormap_jpeg(raw_jpg, "turbo")
    inferno_jpg = spatial_viz.apply_depth_colormap_jpeg(raw_jpg, "inferno")
    with Image.open(io.BytesIO(turbo_jpg)) as im_t, Image.open(io.BytesIO(inferno_jpg)) as im_i:
        assert im_t.size == (64, 48) and im_t.mode == "RGB"
        assert im_i.size == (64, 48) and im_i.mode == "RGB"
        arr_t = np.asarray(im_t)
        # Turbo output must actually be colorized (R != G or G != B), not grayscale
        assert int(np.abs(arr_t[:, :, 0].astype(int) - arr_t[:, :, 2].astype(int)).max()) > 40


def test_v190_api_trajectory_colormap_and_catalog_lineage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end API test: 3D trajectory, colormap frame, catalog scan, raw->curated lineage, tags & index delete."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")

    app = create_app()
    client = TestClient(app)

    r_open = client.post("/api/studio/open", json={"kind": "demo"})
    assert r_open.status_code == 200
    snap = r_open.json()
    sid = snap["session_id"]
    first_ep = snap["episodes"][0]["episode_index"]
    first_cam = snap["cameras"][0]

    # 1. 3D trajectory endpoint
    r_t3d = client.get(f"/api/studio/sessions/{sid}/episodes/{first_ep}/trajectory3d?source=state")
    assert r_t3d.status_code == 200, r_t3d.text
    t3d = r_t3d.json()
    assert len(t3d["points"]) > 10
    assert t3d["mode"] in {"xyz", "pca"}

    # 2. Colormap frame endpoint
    r_cm = client.get(
        f"/api/studio/sessions/{sid}/episodes/{first_ep}/frame-colormap",
        params={"camera": first_cam, "frame": 0, "colormap": "turbo"},
    )
    assert r_cm.status_code == 200
    assert r_cm.headers["content-type"].startswith("image/jpeg")
    assert len(r_cm.content) > 200

    # 3. Export raw + curated child under shared root to test Asset Catalog & Data Lineage
    nas_root = tmp_path / "nas_pool"
    raw_ds = nas_root / "raw_batch"
    curated_ds = nas_root / "curated_batch"
    all_eps = [e["episode_index"] for e in snap["episodes"]]
    if len(all_eps) > 2:
        client.patch(f"/api/studio/sessions/{sid}/curation", json={"decisions": {str(e): "drop" for e in all_eps[2:]}})
    assert client.post(f"/api/studio/sessions/{sid}/export", json={"output_dir": str(raw_ds), "mode": "logical"}).status_code == 200
    # Strip QUALITY_REPORT.json from raw_ds so catalog sees it as raw parent
    (raw_ds / "QUALITY_REPORT.json").unlink()

    # Open raw_ds and export curated_ds -> QUALITY_REPORT.json records source_root = raw_ds!
    r_open_raw = client.post("/api/studio/open", json={"kind": "local", "path": str(raw_ds)})
    assert r_open_raw.status_code == 200
    raw_sid = r_open_raw.json()["session_id"]
    assert client.post(f"/api/studio/sessions/{raw_sid}/export", json={"output_dir": str(curated_ds), "mode": "logical"}).status_code == 200

    # Scan nas_root -> detects both raw_batch and curated_batch and links lineage edge!
    r_scan = client.post("/api/studio/catalog/scan", json={"root_path": str(nas_root), "max_depth": 2})
    assert r_scan.status_code == 200, r_scan.text
    cat = r_scan.json()
    assert cat["discovered_count"] == 2
    assert cat["stats"]["raw_count"] == 1
    assert cat["stats"]["curated_count"] == 1
    assert len(cat["edges"]) == 1
    assert cat["edges"][0]["parent_name"] == "raw_batch"
    assert cat["edges"][0]["child_name"] == "curated_batch"

    curated_asset = next(a for a in cat["assets"] if a["name"] == "curated_batch")
    assert curated_asset["parent_name"] == "raw_batch"

    # Update tags & filter
    r_tag = client.patch(f"/api/studio/catalog/{curated_asset['asset_id']}/tags", json={"tags": ["golden", "so101"]})
    assert r_tag.status_code == 200
    assert "golden" in r_tag.json()["tags"]
    r_filtered = client.get("/api/studio/catalog", params={"tag": "golden"})
    assert len(r_filtered.json()["assets"]) == 1

    # Delete index entry NEVER deletes dataset files on disk!
    r_del = client.delete(f"/api/studio/catalog/{curated_asset['asset_id']}")
    assert r_del.status_code == 200
    assert (curated_ds / "meta" / "info.json").is_file()

    # Security: remote host without allow-remote-browse returns 403 across ALL catalog routes
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    assert client.post("/api/studio/catalog/scan", json={"root_path": str(nas_root)}).status_code == 403
    assert client.get("/api/studio/catalog").status_code == 403
    assert client.patch("/api/studio/catalog/abc123/tags", json={"tags": ["x"]}).status_code == 403
    assert client.delete("/api/studio/catalog/abc123").status_code == 403
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")

    # Reject device paths & mixed-slash/malformed UNC in loopback, and ALL UNC in remote mode
    for bad in (r"\\?\C:\Windows", r"\\.\PhysicalDrive0", "//attacker/share", r"\/attacker\share"):
        assert client.post("/api/studio/catalog/scan", json={"root_path": bad}).status_code == 422
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("ROBODATA_ALLOW_REMOTE_BROWSE", "1")
    assert client.post("/api/studio/catalog/scan", json={"root_path": r"\\attacker\share"}).status_code == 422
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)

    # Ensure quat_x/y/z never beats explicit eef_x/y/z in 3D XYZ auto-detection
    mat = np.zeros((20, 7), dtype=np.float32)
    res_q = spatial_viz.extract_episode_trajectory_3d(
        mat, mat, feature_names=["quat_x", "quat_y", "quat_z", "quat_w", "eef_x", "eef_y", "eef_z"],
    )
    assert res_q["mode"] == "xyz"
    assert res_q["dims"] == [4, 5, 6]

    # Untrusted QUALITY_REPORT.json UNC source_root is sanitized to "" without SSRF
    assert asset_catalog._sanitize_untrusted_source_root(r"\\evil\share\ds") == ""
    assert asset_catalog._sanitize_untrusted_source_root("lerobot/aloha_static_coffee") == ""
    assert asset_catalog.list_catalog()["stats"]["total_assets"] == 1
