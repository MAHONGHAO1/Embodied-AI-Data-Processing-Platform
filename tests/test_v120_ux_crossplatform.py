"""Cross-platform UX, directory browser security, SSH/port fallback, PyAV video-frame fallback,
and 1:1 backend error-alignment tests for RoboData Studio v1.2.0.
"""

from __future__ import annotations

from pathlib import Path
import socket
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
import requests

from robodata.studio.fs import (
    browse_directory,
    format_ssh_tunnel_hint,
    is_headless_or_ssh,
    list_recent_datasets,
    normalize_user_path,
    pick_available_port,
    record_recent_dataset,
)
from robodata.web import create_app
from tests.test_v110_production_workflows import _make_synthetic_lerobot_v3


def test_normalize_user_path_quotes_tilde_and_blank(tmp_path: Path) -> None:
    d = tmp_path / "quoted folder"
    d.mkdir()
    assert normalize_user_path(f'"{d}"') == d.resolve()
    assert normalize_user_path(f"'{d}'") == d.resolve()
    assert normalize_user_path(f"  \"{d}\"  ") == d.resolve()
    assert normalize_user_path("~") == Path.home().resolve()
    with pytest.raises(ValueError, match="不能为空"):
        normalize_user_path("   ")


def test_browse_directory_badges_and_remote_security_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_synthetic_lerobot_v3(tmp_path / "lr_batch", n_episodes=1, frames_per_ep=20)
    h5_dir = tmp_path / "aloha_dir"
    h5_dir.mkdir()
    (h5_dir / "episode_0.hdf5").write_bytes(b"stub")
    mcap_file = tmp_path / "bag_01.mcap"
    mcap_file.write_bytes(b"stub")

    listing = browse_directory(str(tmp_path))
    by_name = {e["name"]: e for e in listing["entries"]}
    assert by_name["lr_batch"]["badge"] == "lerobot"
    assert by_name["aloha_dir"]["badge"] == "hdf5"
    assert by_name["bag_01.mcap"]["badge"] == "mcap"
    assert by_name["bag_01.mcap"]["kind"] == "file"

    # Security guard: loopback allows browse; 0.0.0.0 blocks with 403 unless opted in
    client = TestClient(create_app())
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    r_ok = client.get("/api/studio/fs/browse", params={"path": str(tmp_path)})
    assert r_ok.status_code == 200
    assert r_ok.json()["current_path"] == str(tmp_path.resolve())

    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    r_block = client.get("/api/studio/fs/browse", params={"path": str(tmp_path)})
    assert r_block.status_code == 403
    assert "ssh -L" in r_block.json()["detail"]
    assert client.get("/api/studio/health").json()["browse_enabled"] is False

    monkeypatch.setenv("ROBODATA_ALLOW_REMOTE_BROWSE", "1")
    r_optin = client.get("/api/studio/fs/browse", params={"path": str(tmp_path)})
    assert r_optin.status_code == 200
    assert client.get("/api/studio/health").json()["browse_enabled"] is True


def test_recent_datasets_persistence_and_moved_flag(tmp_path: Path) -> None:
    ds_dir = tmp_path / "my_ds"
    ds_dir.mkdir()
    record_recent_dataset(
        kind="local",
        target=str(ds_dir),
        label="my_ds",
        format_version="v3.0",
        episode_count=12,
        cache_root=tmp_path,
    )
    record_recent_dataset(
        kind="hf_repo",
        target="lerobot/pusht",
        label="HF · lerobot/pusht",
        format_version="v3.0",
        episode_count=10,
        cache_root=tmp_path,
    )
    items = list_recent_datasets(tmp_path)
    assert len(items) == 2
    assert items[0]["target"] == "lerobot/pusht"
    assert items[1]["exists"] is True

    ds_dir.rmdir()
    items2 = list_recent_datasets(tmp_path)
    assert items2[1]["exists"] is False


def test_headless_ssh_detection_and_port_auto_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 54321 10.0.0.2 22")
    assert is_headless_or_ssh() is True
    hint = format_ssh_tunnel_hint(8766)
    assert "ssh -L 8766:127.0.0.1:8766" in hint

    # Occupy a real ephemeral port and verify pick_available_port shifts cleanly
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        busy_port = blocker.getsockname()[1]
        blocker.listen(1)
        chosen, shifted = pick_available_port("127.0.0.1", busy_port, max_tries=10)
        assert shifted is True
        assert chosen != busy_port


def test_pyav_video_frame_fallback_and_error_alignment(tmp_path: Path) -> None:
    ds = _make_synthetic_lerobot_v3(tmp_path / "video_ds", n_episodes=1, frames_per_ep=24)
    client = TestClient(create_app())

    # 1. Open using Windows-style quoted path!
    r_open = client.post("/api/studio/open", json={"kind": "local", "path": f'"{ds}"'})
    assert r_open.status_code == 200
    snap = r_open.json()
    sid = snap["session_id"]

    # 2. Verify episode_detail includes fallback_frame_url and PyAV returns valid JPEG bytes
    det = client.get(f"/api/studio/sessions/{sid}/episodes/0").json()
    cam = det["cameras"][0]
    assert cam["fallback_frame_url"].startswith(f"/api/studio/sessions/{sid}/video-frame/0/")
    r_jpg = client.get(f"{cam['fallback_frame_url']}/5")
    assert r_jpg.status_code == 200
    assert r_jpg.headers["content-type"] == "image/jpeg"
    assert r_jpg.content[:2] == b"\xff\xd8"

    # 3. Corrupted MP4 returns clean 422 JSON error (never silent 500)
    mp4 = ds / "videos" / "observation.images.cam_high" / "chunk-000" / "file-000.mp4"
    mp4.write_bytes(b"not-a-valid-mp4-stream")
    r_bad_jpg = client.get(f"{cam['fallback_frame_url']}/12")
    assert r_bad_jpg.status_code == 422
    assert "解码" in r_bad_jpg.json()["detail"]

    # 4. Real error-alignment checks (nonexistent path, corrupted JSON, HF 404/401/offline)
    r_404 = client.post("/api/studio/open", json={"kind": "local", "path": str(tmp_path / "no_such_dir")})
    assert r_404.status_code == 404

    bad_json_ds = tmp_path / "bad_json_ds"
    (bad_json_ds / "meta").mkdir(parents=True)
    (bad_json_ds / "meta" / "info.json").write_text("{broken json", encoding="utf-8")
    r_bad_json = client.post("/api/studio/open", json={"kind": "local", "path": str(bad_json_ds)})
    assert r_bad_json.status_code == 422
    assert "JSON" in r_bad_json.json()["detail"]

    # Mock HF 401 private repo & ConnectionError offline
    resp_401 = requests.Response()
    resp_401.status_code = 401
    with patch("robodata.studio.engine.fetch_hf_dataset", side_effect=requests.exceptions.HTTPError(response=resp_401)):
        r_hf_401 = client.post("/api/studio/open", json={"kind": "hf_repo", "hf_repo": "org/private_ds"})
        assert r_hf_401.status_code == 401
        assert "HF_TOKEN" in r_hf_401.json()["detail"]

    with patch("robodata.studio.engine.fetch_hf_dataset", side_effect=requests.exceptions.ConnectionError("offline")):
        r_hf_net = client.post("/api/studio/open", json={"kind": "hf_repo", "hf_repo": "lerobot/pusht"})
        assert r_hf_net.status_code == 503
        assert "HF_ENDPOINT" in r_hf_net.json()["detail"]
