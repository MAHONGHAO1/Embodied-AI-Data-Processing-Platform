"""Phase 2 tests: Universal HDF5 (ALOHA, Robomimic, Custom) & ROS 2 MCAP native open, mapping, and v3.0 export."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import time

from fastapi.testclient import TestClient
import h5py
from mcap_ros2.writer import Writer as McapRos2Writer
import numpy as np
from PIL import Image
import pytest

from robodata.dataset import load_episode, load_metadata
from robodata.quality import run_checks
from robodata.studio.engine import NeedsMappingError, StudioManager
from robodata.studio.formats import MissingFormatDependencyError
from robodata.web import create_app


JOINT_STATE_SCHEMA = """\
std_msgs/Header header
string[] name
float64[] position
float64[] velocity
float64[] effort
================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
"""

COMPRESSED_IMAGE_SCHEMA = """\
std_msgs/Header header
string format
uint8[] data
================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
"""

RAW_IMAGE_SCHEMA = """\
std_msgs/Header header
uint32 height
uint32 width
string encoding
uint8 is_bigendian
uint32 step
uint8[] data
================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
"""


def _tree_hashes(root: Path) -> dict[str, str]:
    if root.is_file():
        return {root.name: hashlib.sha256(root.read_bytes()).hexdigest()}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _synth_rgb_frames(n: int, w: int = 96, h: int = 64, *, blackout_all: bool = False) -> np.ndarray:
    arr = np.zeros((n, h, w, 3), dtype=np.uint8)
    if blackout_all:
        return arr
    for i in range(n):
        arr[i, :, :] = (32, 42, 56)
        x = 6 + (i * 3) % (w - 22)
        arr[i, 16:44, x : x + 16] = (230, 130, 50)
    return arr


def _rgb_to_jpeg_bytes(rgb: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _smooth_traj(n: int, d: int = 6, *, head_idle: int = 0, tail_idle: int = 0) -> tuple[np.ndarray, np.ndarray]:
    active_len = max(12, n - head_idle - tail_idle)
    t = np.linspace(0.0, 1.0, active_len, dtype=np.float32)
    act = np.zeros((active_len, d), dtype=np.float32)
    act[:, 0] = 0.8 * np.sin(np.pi * t)
    act[:, 1] = -0.3 + 0.7 * np.sin(np.pi * t)
    act[:, 2] = 0.5 * np.cos(np.pi * t)
    if d >= 6:
        act[:, 5] = np.where(t < 0.35, 0.9, np.where(t < 0.78, 0.1, 0.9))
    state = np.zeros((n, d), dtype=np.float32)
    state[:head_idle] = act[0]
    state[head_idle : head_idle + active_len] = act
    state[head_idle + active_len :] = act[-1]
    action = state + 0.01
    return state, action


def _create_aloha_hdf5_dir(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    # ep 0: long head/tail idle + raw RGB cam_high + compressed JPEG cam_wrist
    for ep_idx, (n_frames, hi, ti, blackout) in enumerate([(80, 22, 18, False), (50, 0, 0, False), (40, 0, 0, True)]):
        state, action = _smooth_traj(n_frames, 6, head_idle=hi, tail_idle=ti)
        raw_high = _synth_rgb_frames(n_frames, 96, 64, blackout_all=False)
        raw_wrist = _synth_rgb_frames(n_frames, 96, 64, blackout_all=blackout)
        jpegs = [_rgb_to_jpeg_bytes(raw_wrist[i]) for i in range(n_frames)]
        with h5py.File(root / f"episode_{ep_idx}.hdf5", "w") as hf:
            hf.attrs["task"] = f"ALOHA pick #{ep_idx}"
            hf.create_dataset("action", data=action)
            obs = hf.create_group("observations")
            obs.create_dataset("qpos", data=state)
            imgs = obs.create_group("images")
            imgs.create_dataset("cam_high", data=raw_high)
            dt = h5py.vlen_dtype(np.dtype("uint8"))
            ds_j = imgs.create_dataset("cam_wrist", (n_frames,), dtype=dt)
            for i, b in enumerate(jpegs):
                ds_j[i] = np.frombuffer(b, dtype=np.uint8)
    return root


def _create_robomimic_hdf5(path: Path) -> Path:
    with h5py.File(path, "w") as hf:
        data_grp = hf.create_group("data")
        for idx in range(2):
            demo = data_grp.create_group(f"demo_{idx}")
            state, action = _smooth_traj(45, 7)
            demo.create_dataset("actions", data=action)
            obs = demo.create_group("obs")
            obs.create_dataset("robot0_joint_pos", data=state)
            obs.create_dataset("agentview_image", data=_synth_rgb_frames(45, 84, 84))
    return path


def _create_custom_hdf5(path: Path) -> Path:
    with h5py.File(path, "w") as hf:
        state, action = _smooth_traj(40, 6)
        hf.create_dataset("custom_sensors/arm_reading", data=state)
        hf.create_dataset("custom_sensors/arm_cmd_out", data=action)
        hf.create_dataset("vision/front_rgb", data=_synth_rgb_frames(40, 96, 64))
    return path


def _create_ros2_mcap(
    path: Path,
    *,
    n_frames: int = 50,
    fps: int = 20,
    state_topic: str = "/arm/joint_states",
    action_topic: str = "/leader/action_cmd",
    cam1_topic: str = "/cam_high/image_raw/compressed",
    cam2_topic: str | None = "/cam_wrist/image_raw",
    head_idle: int = 0,
    tail_idle: int = 0,
) -> Path:
    state, action = _smooth_traj(n_frames, 6, head_idle=head_idle, tail_idle=tail_idle)
    frames1 = _synth_rgb_frames(n_frames, 96, 64)
    frames2 = _synth_rgb_frames(n_frames, 96, 64) if cam2_topic else None
    joint_names = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]

    with path.open("wb") as stream:
        writer = McapRos2Writer(stream)
        s_js = writer.register_msgdef("sensor_msgs/msg/JointState", JOINT_STATE_SCHEMA)
        s_comp = writer.register_msgdef("sensor_msgs/msg/CompressedImage", COMPRESSED_IMAGE_SCHEMA)
        s_raw = writer.register_msgdef("sensor_msgs/msg/Image", RAW_IMAGE_SCHEMA) if cam2_topic else None

        base_ns = 1_700_000_000_000_000_000
        step_ns = int(1e9 / fps)
        for i in range(n_frames):
            t_ns = base_ns + i * step_ns
            hdr = {"stamp": {"sec": t_ns // 1_000_000_000, "nanosec": t_ns % 1_000_000_000}, "frame_id": "base"}
            writer.write_message(
                topic=state_topic,
                schema=s_js,
                message={"header": hdr, "name": joint_names, "position": state[i].tolist(), "velocity": [], "effort": []},
                log_time=t_ns,
                publish_time=t_ns,
            )
            writer.write_message(
                topic=action_topic,
                schema=s_js,
                message={"header": hdr, "name": joint_names, "position": action[i].tolist(), "velocity": [], "effort": []},
                log_time=t_ns + 1_000_000,
                publish_time=t_ns + 1_000_000,
            )
            writer.write_message(
                topic=cam1_topic,
                schema=s_comp,
                message={"header": hdr, "format": "jpeg", "data": list(_rgb_to_jpeg_bytes(frames1[i]))},
                log_time=t_ns + 2_000_000,
                publish_time=t_ns + 2_000_000,
            )
            if cam2_topic and s_raw is not None and frames2 is not None:
                writer.write_message(
                    topic=cam2_topic,
                    schema=s_raw,
                    message={
                        "header": hdr,
                        "height": 64,
                        "width": 96,
                        "encoding": "rgb8",
                        "is_bigendian": 0,
                        "step": 96 * 3,
                        "data": frames2[i].tobytes(),
                    },
                    log_time=t_ns + 3_000_000,
                    publish_time=t_ns + 3_000_000,
                )
        writer.finish()
    return path


def test_aloha_hdf5_zero_config_open_blackout_trim_and_v3_export(tmp_path: Path):
    aloha_dir = _create_aloha_hdf5_dir(tmp_path / "aloha_raw")
    hashes_before = _tree_hashes(aloha_dir)

    manager = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        mapping_cache_root=tmp_path / "mappings",
    )
    session = manager.open_dataset(kind="local", path=str(aloha_dir), start_deep_scan=True)
    assert session.media_kind == "frames"
    assert len(session.episodes) == 3
    assert len(session.cameras) == 2

    deadline = time.perf_counter() + 8.0
    while session.deep_scan_status != "completed" and time.perf_counter() < deadline:
        time.sleep(0.02)
    assert session.deep_scan_status == "completed"

    # ep 2 wrist camera blackout caught, ep 0 head/tail idle caught with trim suggestion!
    ep2 = session.episodes[2]
    assert any(i["rule"] == "camera_blackout_or_freeze" for i in ep2["issues"])
    ep0 = session.episodes[0]
    assert ep0["metrics"]["suggested_trim_in"] is not None
    assert ep0["metrics"]["suggested_trim_out"] is not None

    # Lazy JPEG frame fetch returns valid JPEG bytes
    jpeg_bytes = manager.get_frame_jpeg(session.session_id, 0, session.cameras[0], 10)
    assert jpeg_bytes[:2] == b"\xff\xd8"

    # Drop ep 2 (blackout) + adopt trim on ep 0 -> export unified LeRobot v3.0
    manager.update_curation(session.session_id, decisions={"2": "drop"})
    manager.batch_action(session.session_id, action="adopt_all_trims")
    out_v3 = tmp_path / "aloha_clean_v3"
    res = manager.export_session(session.session_id, output_dir=out_v3, mode="physical")
    assert res["episodes_exported"] == 2

    # Exported LeRobot v3.0 MUST pass strict robodata quality checks with 0 errors!
    meta = load_metadata(out_v3)
    assert len(meta["episode_indices"]) == 2
    for ep_idx in meta["episode_indices"]:
        ep = load_episode(out_v3, ep_idx)
        report = run_checks(ep, check_video=True)
        assert [i for i in report["issues"] if i.get("severity") == "error"] == []
        assert [c for c in report["coverage"] if c["status"] != "performed"] == []

    # Source ALOHA HDF5 directory 100% untouched byte-for-byte
    assert _tree_hashes(aloha_dir) == hashes_before


def test_robomimic_and_custom_hdf5_mapping_persistence(tmp_path: Path):
    manager = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        mapping_cache_root=tmp_path / "mappings",
    )
    # 1. Robomimic auto-opens with zero config
    rm_path = _create_robomimic_hdf5(tmp_path / "lift.hdf5")
    s_rm = manager.open_dataset(kind="local", path=str(rm_path), start_deep_scan=False)
    assert len(s_rm.episodes) == 2
    assert s_rm.cameras == ["observation.images.agentview_image"]

    # 2. Custom unknown HDF5 triggers NeedsMappingError -> confirm -> remembers mapping!
    custom_path = _create_custom_hdf5(tmp_path / "custom_bot.hdf5")
    custom_hashes = _tree_hashes(custom_path)
    with pytest.raises(NeedsMappingError) as exc_info:
        manager.open_dataset(kind="local", path=str(custom_path), start_deep_scan=False)
    probe = exc_info.value.probe
    assert probe["format_kind"] == "hdf5"
    assert any(c["key"] == "custom_sensors/arm_reading" for c in probe["numeric_candidates"])
    assert any(c["key"] == "vision/front_rgb" for c in probe["image_candidates"])

    # Submit user mapping -> opens cleanly
    s_custom = manager.open_dataset(
        kind="local",
        path=str(custom_path),
        mapping={
            "state_key": "custom_sensors/arm_reading",
            "action_key": "custom_sensors/arm_cmd_out",
            "camera_keys": ["vision/front_rgb"],
            "fps": 20.0,
        },
        start_deep_scan=False,
    )
    assert len(s_custom.episodes) == 1
    assert s_custom.episodes[0]["row_count"] == 40

    # Re-opening same path WITHOUT passing mapping now succeeds automatically via saved mapping!
    s_reopen = manager.open_dataset(kind="local", path=str(custom_path), start_deep_scan=False)
    assert len(s_reopen.episodes) == 1
    assert _tree_hashes(custom_path) == custom_hashes


def test_ros2_mcap_auto_open_custom_mapping_http_frames_and_v3_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    mcap_dir = tmp_path / "ros2_bags"
    mcap_dir.mkdir()
    _create_ros2_mcap(mcap_dir / "ep_0.mcap", n_frames=65, head_idle=18, tail_idle=12)
    _create_ros2_mcap(mcap_dir / "ep_1.mcap", n_frames=45, head_idle=0, tail_idle=0)
    hashes_before = _tree_hashes(mcap_dir)

    app = create_app()
    client = TestClient(app)

    # 1. Auto-sniff confident ROS 2 MCAP directory via HTTP /api/studio/open
    opened = client.post("/api/studio/open", json={"kind": "local", "path": str(mcap_dir)})
    assert opened.status_code == 200
    snap = opened.json()
    assert snap["status"] == "ready"
    assert snap["media_kind"] == "frames"
    assert snap["format_version"] == "ROS 2 MCAP (native)"
    assert len(snap["episodes"]) == 2
    assert len(snap["cameras"]) == 2
    assert snap["feature_names"][-1] == "gripper"

    sid = snap["session_id"]
    ep0 = client.get(f"/api/studio/sessions/{sid}/episodes/0").json()
    assert ep0["cameras"][0]["media_kind"] == "frames"

    # 2. Lazy JPEG frame endpoint works for BOTH CompressedImage AND raw sensor_msgs/Image!
    for cam in ep0["cameras"]:
        frame_resp = client.get(f"{cam['url']}/10")
        assert frame_resp.status_code == 200
        assert frame_resp.headers["content-type"].startswith("image/jpeg")
        assert frame_resp.content[:2] == b"\xff\xd8"

    # 3. Adopt head/tail trim on ep 0 & export unified LeRobot v3.0
    client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "adopt_all_trims"})
    out_v3 = tmp_path / "mcap_export_v3"
    exp = client.post(
        f"/api/studio/sessions/{sid}/export",
        json={"output_dir": str(out_v3), "mode": "logical"},  # frames source auto-encodes physical v3.0!
    )
    assert exp.status_code == 200
    assert exp.json()["mode"] == "physical"
    assert exp.json()["episodes_exported"] == 2

    meta = load_metadata(out_v3)
    assert len(meta["episode_indices"]) == 2
    for ep_idx in meta["episode_indices"]:
        ep = load_episode(out_v3, ep_idx)
        report = run_checks(ep, check_video=True)
        assert [i for i in report["issues"] if i.get("severity") == "error"] == []
        assert [c for c in report["coverage"] if c["status"] != "performed"] == []

    # 4. Custom non-standard ROS 2 topic names trigger 3-second mapping card response
    odd_mcap = _create_ros2_mcap(
        tmp_path / "odd.mcap",
        n_frames=30,
        state_topic="/robot_alpha/mux_a",
        action_topic="/robot_alpha/mux_b",
        cam1_topic="/sensor_eye/compressed",
        cam2_topic=None,
    )
    probe_resp = client.post("/api/studio/open", json={"kind": "local", "path": str(odd_mcap)})
    assert probe_resp.status_code == 200
    body = probe_resp.json()
    assert body["status"] == "needs_mapping"
    assert body["probe"]["format_kind"] == "mcap"

    # Source MCAP dir 100% untouched
    assert _tree_hashes(mcap_dir) == hashes_before


def test_missing_formats_dependency_returns_422_install_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dummy_h5 = tmp_path / "dummy.hdf5"
    dummy_h5.write_bytes(b"not-used")

    def fake_require():
        raise MissingFormatDependencyError(
            '打开 HDF5 (.hdf5/.h5) 数据需要安装可选格式依赖，请执行：pip install "robodata-workbench[formats]"'
        )

    monkeypatch.setattr("robodata.studio.formats._require_h5py", fake_require)
    client = TestClient(create_app())
    resp = client.post("/api/studio/open", json={"kind": "local", "path": str(dummy_h5)})
    assert resp.status_code == 422
    assert "robodata-workbench[formats]" in resp.json()["detail"]
