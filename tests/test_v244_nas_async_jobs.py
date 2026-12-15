"""Regression tests for RoboData v2.4.4 NAS/mount compatibility, browse cache, and async open/export jobs."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import threading
import time
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pytest

from robodata.studio import (
    asset_catalog,
    async_jobs,
    engine as studio_engine,
    fs as studio_fs,
    fs_discover,
)
from robodata.studio.demo_data import ensure_studio_demo
from robodata.web import create_app


def _wait_until(predicate: Any, *, timeout_s: float = 15.0, interval_s: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval_s)
    raise AssertionError(f"Timed out after {timeout_s}s; last={last!r}")


def _poll_json(client: TestClient, url: str, check: Any, *, timeout_s: float = 15.0) -> dict[str, Any]:
    def _step() -> dict[str, Any] | None:
        data = client.get(url).json()
        return data if check(data) else None

    return _wait_until(_step, timeout_s=timeout_s)


def test_nas_path_policy_mapped_drive_preservation_and_network_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mapped NAS drives & loopback SMB UNC are allowed; device paths & remote UNC are blocked."""
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    assert studio_fs.validate_local_or_nas_path(r"\\nas-box\datasets\demo") == r"\\nas-box\datasets\demo"
    assert studio_fs.is_network_path(r"\\nas-box\datasets\demo") is True
    for bad in (r"\\?\C:\Windows", r"\\.\PhysicalDrive0", r"\/nas\share", "//nas/share", r"\\onlyhost"):
        with pytest.raises(ValueError):
            studio_fs.validate_local_or_nas_path(bad)

    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    with pytest.raises(ValueError):
        studio_fs.validate_local_or_nas_path(r"\\nas-box\datasets\demo")
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")

    # Mapped network drive `W:\` preserves drive letter instead of expanding to UNC via Path.resolve()
    monkeypatch.setattr(studio_fs, "detect_os_family", lambda: "windows")
    monkeypatch.setattr(studio_fs, "_windows_drive_type", lambda d: 4 if d.upper() == "W" else 3)
    assert studio_fs.is_network_path(r"W:\30fDatasets\matching_cable") is True
    assert studio_fs.is_network_path(r"C:\local\demo") is False
    norm_w = studio_fs.normalize_user_path(r"W:\30fDatasets\matching_cable")
    assert str(norm_w).upper().startswith("W:")
    # Verify POSIX runner simulation also preserves the Windows drive letter via ntpath
    monkeypatch.setattr(studio_fs.os, "name", "posix")
    norm_w_posix = studio_fs.normalize_user_path(r"W:\30fDatasets\matching_cable")
    assert str(norm_w_posix).upper().startswith("W:")


def test_pinned_so100_manifest_scopes_cameras_to_fetched_subset() -> None:
    """Single-camera pinned fetch-sample manifests must not require unfetched secondary cameras."""
    from robodata import config as rd_config, dataset as rd_dataset

    info = {
        "codebase_version": "v2.0",
        "fps": 30,
        "features": {
            "observation.images.laptop": {"dtype": "video", "shape": [480, 640, 3]},
            "observation.images.phone": {"dtype": "video", "shape": [480, 640, 3]},
        },
    }
    manifest = {
        "repo_id": rd_config.REPO_ID,
        "revision": rd_config.REVISION,
        "files": [
            {"path": "videos/chunk-000/observation.images.laptop/episode_000000.mp4"},
        ],
    }
    src = rd_dataset._source(info, manifest)
    assert src["cameras"] == ["observation.images.laptop"]
    assert src["camera"] == "observation.images.laptop"


def test_discover_and_catalog_follow_symlinks_with_cycle_guard_and_badge_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlinked/mounted dataset roots are discovered safely without loops, and browse badges use 30s TTL cache."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    studio_fs.clear_browse_badge_cache()

    real_nas = tmp_path / "nas_target" / "so101_real"
    shutil.copytree(ensure_studio_demo(tmp_path / "seed"), real_nas)
    mount_root = tmp_path / "mounted_root"
    mount_root.mkdir()

    linked = mount_root / "nas_link"
    try:
        os.symlink(real_nas.parent, linked, target_is_directory=True)
        os.symlink(mount_root, real_nas.parent / "loop_back", target_is_directory=True)
        symlink_ok = True
    except OSError:
        symlink_ok = False

    if symlink_ok:
        disc = fs_discover.discover_datasets(mount_root, max_depth=4)
        assert any(it["format"] == "lerobot" and "so101_real" in it["path"] for it in disc["items"])
        cat = asset_catalog.scan_catalog_root(str(mount_root), max_depth=4, base_dir=tmp_path / "cat")
        assert cat["discovered_count"] >= 1

    # Verify browse badge TTL cache prevents redundant scandir calls on repeated browse
    sub = tmp_path / "browse_cache_dir"
    (sub / "child_a" / "nested").mkdir(parents=True)
    (sub / "child_a" / "nested" / "ep0.hdf5").write_bytes(b"h5")

    scandir_calls = 0
    orig_scandir = studio_fs.os.scandir

    def _counting_scandir(p: Any) -> Any:
        nonlocal scandir_calls
        scandir_calls += 1
        return orig_scandir(p)

    monkeypatch.setattr(studio_fs.os, "scandir", _counting_scandir)
    first = studio_fs._sniff_dir_badge(sub / "child_a", shallow=False)
    calls_after_first = scandir_calls
    second = studio_fs._sniff_dir_badge(sub / "child_a", shallow=False)
    assert first == "hdf5" and second == "hdf5"
    assert scandir_calls == calls_after_first
    # Network shallow mode skips 2nd-level subdir scan
    assert studio_fs._sniff_dir_badge(sub / "child_a", shallow=True) is None


def test_async_open_and_async_export_and_cancel_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Async open & export eliminate long-HTTP timeouts, reject concurrent 409, and cancel cleanly."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    demo_dir = tmp_path / "demo_ds"
    shutil.copytree(ensure_studio_demo(tmp_path / "seed"), demo_dir)

    with TestClient(create_app()) as client:
        # 1. Async open returns pending + job_id immediately, completes in /open-progress
        r_open = client.post("/api/studio/open", json={"kind": "local", "path": str(demo_dir), "async_job": True})
        assert r_open.status_code == 200
        open_init = r_open.json()
        assert open_init["status"] == "pending" and open_init["job_id"].startswith("open_")

        done_open = _poll_json(
            client,
            "/api/studio/open-progress",
            lambda p: p.get("job_id") == open_init["job_id"] and p.get("status") in {"ready", "needs_mapping", "error"},
        )
        assert done_open["status"] == "ready"
        snap = done_open["result"]
        sid = snap["session_id"]
        assert snap["is_network_source"] is False

        # 2. Async open error propagates cleanly via /open-progress
        r_bad = client.post("/api/studio/open", json={"kind": "local", "path": str(tmp_path / "missing_ds"), "async_job": True})
        assert r_bad.status_code == 200
        bad_id = r_bad.json()["job_id"]
        bad_done = _poll_json(
            client,
            "/api/studio/open-progress",
            lambda p: p.get("job_id") == bad_id and p.get("status") == "error",
        )
        assert bad_done["error_status"] == 404 and bad_done["error"]

        # 3. Async export (/export) succeeds via /export-progress
        out_dir = tmp_path / "async_out_v3"
        r_exp = client.post(
            f"/api/studio/sessions/{sid}/export",
            json={"output_dir": str(out_dir), "mode": "logical", "async_job": True},
        )
        assert r_exp.status_code == 200
        exp_id = r_exp.json()["job_id"]
        exp_done = _poll_json(
            client,
            f"/api/studio/sessions/{sid}/export-progress",
            lambda p: p.get("job_id") == exp_id and p.get("status") == "done",
        )
        assert exp_done["result"]["episodes_exported"] >= 1
        assert Path(exp_done["result"]["output_dir"]).is_dir()

        # 4. Async export cancel interrupts running job & concurrent start returns 409
        started_ev = threading.Event()
        release_ev = threading.Event()
        mgr = studio_engine.get_studio_manager()

        def _slow_export(_sid: str, **kw: Any) -> dict[str, Any]:
            cb = kw["progress_cb"]
            started_ev.set()
            for step in range(40):
                cb({"stage": "exporting", "completed": step, "total": 40})
                if release_ev.wait(timeout=0.05):
                    break
            return {"output_dir": str(tmp_path / "never_done")}

        monkeypatch.setattr(mgr, "export_session", _slow_export)
        r_slow = client.post(
            f"/api/studio/sessions/{sid}/export",
            json={"output_dir": str(tmp_path / "cancelled_out"), "mode": "physical", "async_job": True},
        )
        assert r_slow.status_code == 200
        slow_id = r_slow.json()["job_id"]
        assert started_ev.wait(timeout=3.0)

        # Concurrent export on same session -> 409
        r_dup = client.post(
            f"/api/studio/sessions/{sid}/export",
            json={"output_dir": str(tmp_path / "dup_out"), "mode": "logical", "async_job": True},
        )
        assert r_dup.status_code == 409

        # Cancel active export -> status becomes cancelled
        r_can = client.post(f"/api/studio/sessions/{sid}/export-cancel")
        assert r_can.status_code == 200 and r_can.json()["cancelled"] is True
        can_done = _poll_json(
            client,
            f"/api/studio/sessions/{sid}/export-progress",
            lambda p: p.get("job_id") == slow_id and p.get("status") == "cancelled",
        )
        assert can_done["active"] is False
        release_ev.set()
        async_jobs.get_async_job_registry().clear_session(sid)
