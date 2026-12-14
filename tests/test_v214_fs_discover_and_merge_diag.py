"""v2.1.4 tests: recursive dataset discovery API & per-source merge preflight diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from robodata.studio.fs_discover import discover_datasets
from robodata.studio.merge_probe import probe_merge_sources
from robodata.web import app


def _make_oss_tree(root: Path) -> dict[str, Path]:
    # 1. Nested ROS 2 MCAP group (like 1_az1_raw_mcap)
    mcap_grp = root / "1_raw_mcap"
    for i in range(2):
        ep = mcap_grp / f"ep_{i:02d}"
        ep.mkdir(parents=True)
        (ep / f"ep_{i:02d}.mcap").write_bytes(b"\x89MCAP0\r\n")

    # 2. Parent folder with 2 LeRobot v3 sub-datasets
    lr_parent = root / "2_lerobot_batch"
    for name, eps in (("run_a", 5), ("run_b", 8)):
        d = lr_parent / name / "meta"
        d.mkdir(parents=True)
        (d / "info.json").write_text(
            json.dumps({"codebase_version": "v3.0", "total_episodes": eps}),
            encoding="utf-8",
        )

    # 3. Per-frame HDF5 nested group
    h5_grp = root / "3_per_frame_hdf5"
    for i in range(2):
        ep = h5_grp / f"ep_{i}"
        ep.mkdir(parents=True)
        (ep / "0.hdf5").write_bytes(b"\x89HDF\r\n\x1a\n")

    # 4. ROS 1 bag folder
    bag_dir = root / "4_ros1"
    bag_dir.mkdir(parents=True)
    (bag_dir / "ep_0.bag").write_bytes(b"#ROSBAG V2.0\n")

    # 5. RLDS versioned TFRecord folder
    rlds_dir = root / "5_rlds" / "1.0.0"
    rlds_dir.mkdir(parents=True)
    (rlds_dir / "demo-train.tfrecord-00000-of-00001").write_bytes(b"\x00" * 16)

    # 6. Ignored hidden / cache dirs
    (root / ".git" / "meta").mkdir(parents=True)
    (root / ".git" / "meta" / "info.json").write_text("{}", encoding="utf-8")
    return {
        "mcap_grp": mcap_grp,
        "lr_parent": lr_parent,
        "h5_grp": h5_grp,
        "bag_dir": bag_dir,
        "rlds_dir": root / "5_rlds",
    }


def test_discover_datasets_all_five_formats_and_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_oss_tree(tmp_path)
    res = discover_datasets(tmp_path)
    assert res["total"] == 6
    assert res["counts_by_format"] == {"mcap": 1, "lerobot": 2, "hdf5": 1, "rosbag": 1, "rlds": 1}
    by_rel = {item["rel_path"]: item for item in res["items"]}
    assert by_rel["1_raw_mcap"]["format"] == "mcap" and by_rel["1_raw_mcap"]["episode_count"] == 2
    assert by_rel["2_lerobot_batch/run_a"]["episode_count"] == 5
    assert by_rel["2_lerobot_batch/run_b"]["episode_count"] == 8
    assert by_rel["3_per_frame_hdf5"]["format"] == "hdf5" and by_rel["3_per_frame_hdf5"]["version"] == "per_frame"
    assert by_rel["4_ros1"]["format"] == "rosbag"
    assert by_rel["5_rlds"]["format"] == "rlds"

    client = TestClient(app)
    r_ok = client.get("/api/studio/fs/discover", params={"path": str(tmp_path)})
    assert r_ok.status_code == 200
    assert r_ok.json()["total"] == 6
    assert client.get("/api/studio/fs/discover", params={"path": str(tmp_path / "missing_xyz")}).status_code == 404
    assert client.get("/api/studio/fs/discover", params={"path": r"\\?\C:\Windows"}).status_code == 422
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("ROBODATA_ALLOW_REMOTE_BROWSE", "1")
    assert client.get("/api/studio/fs/discover", params={"path": r"\\server\share\data"}).status_code == 422


def test_probe_merge_sources_specific_diagnostics_for_parent_and_non_lerobot(tmp_path: Path) -> None:
    paths = _make_oss_tree(tmp_path)
    missing = tmp_path / "does_not_exist"
    with pytest.raises(ValueError) as exc_info:
        probe_merge_sources([paths["mcap_grp"], paths["lr_parent"], paths["h5_grp"], missing])
    msg = str(exc_info.value)
    assert "源 #0 (1_raw_mcap)" in msg and "MCAP" in msg
    assert "源 #1 (2_lerobot_batch)" in msg and "2 个 LeRobot 子数据集" in msg
    assert "源 #2 (3_per_frame_hdf5)" in msg and "HDF5" in msg
    assert "源 #3 (does_not_exist)" in msg and "路径不存在" in msg
