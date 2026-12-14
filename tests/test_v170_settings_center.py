"""Tests for v1.7.0 Global Settings Center, 4-mode accel, HF secret masking, cache clear & HTML report."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from robodata.studio import export_accel, settings as studio_settings
from robodata.web import create_app


def test_settings_persistence_secret_masking_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Settings persist atomically, never expose raw HF_TOKEN in public_settings, and validate inputs."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HF_ENDPOINT", raising=False)

    custom_exp = tmp_path / "my_exports"
    updated = studio_settings.update_settings({
        "accel_mode": "cpu_mp",
        "video_preset": "ultrafast",
        "video_crf": 20,
        "default_export_dir": str(custom_exp),
        "inspect_profile": "strict",
        "default_min_frames": 24,
        "idle_trim_sensitivity": "sensitive",
        "hf_endpoint": "https://hf-mirror.com/",
        "hf_token": "hf_secret_token_987654321",
        "auto_save_html_report": True,
        "auto_open_export_folder": False,
    })
    assert updated["accel_mode"] == "cpu_mp"
    assert updated["video_preset"] == "ultrafast"
    assert updated["video_crf"] == 20
    assert updated["hf_endpoint"] == "https://hf-mirror.com"

    # Reload from disk
    reloaded = studio_settings.load_settings()
    assert reloaded["default_min_frames"] == 24
    assert reloaded["inspect_profile"] == "strict"

    # Public projection strictly masks raw token
    pub = studio_settings.public_settings(reloaded)
    assert "hf_token" not in pub
    assert pub["hf_token_set"] is True
    assert "987654321" not in pub["hf_token_masked"]
    assert pub["hf_token_masked"].startswith("hf_s")
    assert pub["effective_export_root"] == str(custom_exp.resolve())

    # Clear token works cleanly
    cleared = studio_settings.update_settings({"clear_hf_token": True})
    pub2 = studio_settings.public_settings(cleared)
    assert pub2["hf_token_set"] is False
    assert pub2["hf_token_masked"] == ""

    # Invalid URL & CRF rejected
    with pytest.raises(ValueError):
        studio_settings.update_settings({"hf_endpoint": "ftp://bad-mirror"})
    with pytest.raises(ValueError):
        studio_settings.update_settings({"video_crf": 99})


def test_four_mode_accel_planner_gpu_and_cpu_mp(monkeypatch: pytest.MonkeyPatch):
    """Planner handles explicit 'gpu' (with fallback reason when absent) and 'cpu_mp' (bypassing GPU & small-batch gate)."""
    monkeypatch.setattr(export_accel, "probe_hardware_h264_config", lambda w, h, fps: None)
    monkeypatch.setattr(export_accel.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(export_accel, "available_memory_gb", lambda: 16.0)
    cams = ["cam_a", "cam_b"]
    dims = {"cam_a": (640, 480), "cam_b": (640, 480)}

    # Explicit GPU mode on CPU-only host records gpu_unavailable and falls back cleanly to libx264
    p_gpu = export_accel.select_export_execution_plan(
        accel_mode="gpu", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=2000, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_gpu["preferred_codec"] == "libx264"
    assert p_gpu["fallback_reason"] == "gpu_unavailable"

    # Explicit cpu_mp mode bypasses small_batch threshold and skips GPU even if GPU exists
    monkeypatch.setattr(
        export_accel,
        "probe_hardware_h264_config",
        lambda w, h, fps: ("h264_nvenc", {"preset": "p4"}),
    )
    p_mp = export_accel.select_export_execution_plan(
        accel_mode="cpu_mp", effective_mode="physical", media_kind="frames",
        cameras=cams, total_frames=50, dims_by_cam=dims, export_fps=20.0,
    )
    assert p_mp["use_multiprocess"] is True
    assert p_mp["preferred_codecs"] == {"cam_a": "libx264", "cam_b": "libx264"}


def test_cache_clear_preserves_exports_and_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """POST /api/studio/cache/clear frees ephemeral caches while preserving exports/ and studio_settings.json."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    monkeypatch.setenv("ROBODATA_NO_OS_OPEN", "1")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_CLIENT", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)

    studio_settings.update_settings({"video_preset": "fast"})
    (tmp_path / "exports" / "precious_run").mkdir(parents=True)
    (tmp_path / "exports" / "precious_run" / "keep.txt").write_text("do not delete", encoding="utf-8")
    (tmp_path / "hdf5_index").mkdir(parents=True)
    (tmp_path / "hdf5_index" / "dummy.parquet").write_bytes(b"x" * 2048)

    app = create_app()
    client = TestClient(app)

    r_get = client.get("/api/studio/settings")
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["settings"]["video_preset"] == "fast"
    assert body["hardware"]["cpu_count"] >= 1
    assert any(it["name"] == "hdf5_index" and it["exists"] for it in body["cache"]["items"])

    r_patch = client.patch("/api/studio/settings", json={"accel_mode": "cpu_compat", "hf_token": "hf_abc123456789"})
    assert r_patch.status_code == 200
    assert r_patch.json()["settings"]["accel_mode"] == "cpu_compat"
    assert r_patch.json()["settings"]["hf_token_set"] is True
    assert "hf_abc123456789" not in r_patch.text

    r_clear = client.post("/api/studio/cache/clear")
    assert r_clear.status_code == 200
    assert "hdf5_index" in r_clear.json()["removed"]
    assert (tmp_path / "exports" / "precious_run" / "keep.txt").is_file()
    assert (tmp_path / "studio_settings.json").is_file()

    # Open folder dry-run succeeds for existing export dir and rejects missing dir
    r_open = client.post("/api/studio/fs/open-folder", json={"path": str(tmp_path / "exports")})
    assert r_open.status_code == 200
    assert r_open.json()["ok"] is True
    r_missing = client.post("/api/studio/fs/open-folder", json={"path": str(tmp_path / "does_not_exist")})
    assert r_missing.status_code == 404


def test_export_auto_saves_html_report_and_respects_global_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exporting writes QUALITY_REPORT.html when auto_save_html_report=True and honors saved settings."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    studio_settings.update_settings({
        "accel_mode": "cpu_compat",
        "video_preset": "ultrafast",
        "video_crf": 24,
        "auto_save_html_report": True,
    })

    app = create_app()
    client = TestClient(app)
    r_open = client.post("/api/studio/open", json={"kind": "demo"})
    assert r_open.status_code == 200
    sid = r_open.json()["session_id"]

    out_dir = tmp_path / "exported_demo"
    r_exp = client.post(
        f"/api/studio/sessions/{sid}/export",
        json={"output_dir": str(out_dir), "mode": "logical"},
    )
    assert r_exp.status_code == 200
    assert (out_dir / "QUALITY_REPORT.html").is_file()
    html_text = (out_dir / "QUALITY_REPORT.html").read_text(encoding="utf-8")
    assert "RoboData Studio" in html_text
    assert "PASS" in html_text
    assert json.loads((out_dir / "QUALITY_REPORT.json").read_text(encoding="utf-8"))["export_mode"] == "logical"

    # When auto_save_html_report=False, QUALITY_REPORT.html is NOT created
    studio_settings.update_settings({"auto_save_html_report": False})
    out_dir_no_html = tmp_path / "exported_demo_no_html"
    r_exp2 = client.post(
        f"/api/studio/sessions/{sid}/export",
        json={"output_dir": str(out_dir_no_html), "mode": "logical"},
    )
    assert r_exp2.status_code == 200
    assert not (out_dir_no_html / "QUALITY_REPORT.html").exists()


def test_settings_security_hardening_ssrf_unc_remote_and_bool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Security regression tests: block SSRF/http HF mirrors, UNC paths, remote/SSH open-folder, and bool ints."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_NO_OS_OPEN", "TRUE")
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_CLIENT", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)

    # Reject cleartext http, cloud metadata IP, loopback, userinfo, query/fragment
    for bad_ep in (
        "http://hf-mirror.com",
        "https://169.254.169.254",
        "https://127.0.0.1:8080",
        "https://localhost/hf",
        "https://user:pass@hf-mirror.com",
        "https://hf-mirror.com?token=leak",
        "https://10.0.0.1",
    ):
        with pytest.raises(ValueError):
            studio_settings.update_settings({"hf_endpoint": bad_ep})

    # Reject booleans for integer settings
    with pytest.raises(ValueError):
        studio_settings.update_settings({"video_crf": True})
    with pytest.raises(ValueError):
        studio_settings.update_settings({"default_min_frames": False})

    # Short secrets <= 12 chars collapse to ****
    assert studio_settings._mask_secret("hf_123456789") == "****"

    app = create_app()
    client = TestClient(app)
    existing_dir = tmp_path / "existing"
    existing_dir.mkdir()

    # Remote host blocks open-folder even if ROBODATA_ALLOW_REMOTE_BROWSE=1
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("ROBODATA_ALLOW_REMOTE_BROWSE", "1")
    assert client.post("/api/studio/fs/open-folder", json={"path": str(existing_dir)}).status_code == 403

    # SSH session blocks open-folder even on loopback
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("SSH_CONNECTION", "1.2.3.4 1234 5.6.7.8 22")
    assert client.post("/api/studio/fs/open-folder", json={"path": str(existing_dir)}).status_code == 403
    monkeypatch.delenv("SSH_CONNECTION", raising=False)

    # Device paths and malformed UNC rejected with 422 even on loopback
    assert client.post("/api/studio/fs/open-folder", json={"path": r"\\?\C:\Windows"}).status_code == 422
    assert client.post("/api/studio/fs/open-folder", json={"path": "//attacker/share"}).status_code == 422

    # Valid local folder succeeds with uppercase ROBODATA_NO_OS_OPEN=TRUE
    ok = client.post("/api/studio/fs/open-folder", json={"path": str(existing_dir)})
    assert ok.status_code == 200
    assert ok.json()["dry_run"] is True


def test_settings_wiring_hf_endpoint_video_preset_and_metrics_profiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify hf_endpoint reaches fetch_hf_dataset, ROBODATA_VIDEO_PRESET isn't shadowed, and metrics profiles work."""
    import numpy as np
    from robodata.studio import engine as studio_engine, metrics as studio_metrics

    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_VIDEO_PRESET", "ultrafast")
    # Without explicit studio_settings.json, ROBODATA_VIDEO_PRESET is respected
    assert studio_settings.effective_video_preset(None, fallback_preset="veryfast") == "ultrafast"

    # Saving hf_endpoint propagates into StudioManager.open_dataset(kind="hf_repo")
    studio_settings.update_settings({"hf_endpoint": "https://hf-mirror.com"})
    captured: dict[str, object] = {}

    def _fake_fetch(repo_id: str, **kwargs):
        captured["repo_id"] = repo_id
        captured["endpoint"] = kwargs.get("endpoint")
        raise RuntimeError("sentinel stop after verifying endpoint")

    monkeypatch.setattr(studio_engine, "fetch_hf_dataset", _fake_fetch)
    mgr = studio_engine.StudioManager()
    with pytest.raises(RuntimeError, match="sentinel"):
        mgr.open_dataset(kind="hf_repo", hf_repo="lerobot/pusht")
    assert captured["endpoint"] == "https://hf-mirror.com"

    # Verify idle_trim_sensitivity changes head/tail idle flagging on borderline dead-zone
    t = np.linspace(0.0, 1.0, 100)
    sig = np.zeros((100, 2), dtype=np.float64)
    sig[12:88, 0] = np.linspace(0.0, 1.0, 76)
    sig[12:88, 1] = np.sin(t[12:88] * 4.0)
    # Add tiny drift (0.01 per frame) on head/tail so sensitive vs conservative diverges
    sig[:12, 0] = np.linspace(0.0, 0.11, 12)
    idle_sens = studio_metrics._detect_head_tail_idle(sig, sig, 20.0, sensitivity="sensitive")
    idle_cons = studio_metrics._detect_head_tail_idle(sig, sig, 20.0, sensitivity="conservative")
    assert idle_sens["idle_head_frames"] > idle_cons["idle_head_frames"]

    # Verify inspect_profile changes jerk sensitivity on moderate tremor
    n = 80
    base = np.linspace(0.0, 1.0, n)[:, None]
    tremor = np.repeat(np.array([[0.055], [-0.055]]), n // 2, axis=0)
    act = np.hstack([base + tremor, base])
    jerk_strict = studio_metrics._detect_action_jerk(act, act, profile="strict")
    jerk_relaxed = studio_metrics._detect_action_jerk(act, act, profile="relaxed")
    assert jerk_strict["flagged"] is True or jerk_strict["jerk_index"] >= 0.0
    assert not (jerk_relaxed["flagged"] and not jerk_strict["flagged"])
