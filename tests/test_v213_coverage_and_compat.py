"""v2.1.3 tests: ROS 1 codec coverage, export_accel branches, router guards, dual-arm nested MCAP & repair overlay."""

from __future__ import annotations

import io
from pathlib import Path
import struct
import warnings

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from robodata.studio.engine import StudioManager
from robodata.studio.export_accel import (
    _hw_codec_option_variants,
    build_acceleration_summary,
    format_accel_labels,
    select_export_execution_plan,
)
from robodata.studio.formats_common import detect_local_format
from robodata.studio.mcap_loader import load_mcap_dataset, probe_mcap
from robodata.studio.metrics import analyze_episode_table
from robodata.studio.ros1_bag_codec import (
    _decode_ros1_image_msg,
    _decode_ros1_numeric_msg,
    _parse_bag_header_fields,
    _skip_std_header,
)
from robodata.web import app


def _std_hdr(sec: int = 10, nsec: int = 20, frame_id: str = "base") -> bytes:
    fb = frame_id.encode("utf-8")
    return struct.pack("<IIII", 1, sec, nsec, len(fb)) + fb


def test_ros1_bag_codec_all_message_types_and_image_encodings() -> None:
    # Header parser including malformed/truncated tail
    raw_hdr = struct.pack("<I", 5) + b"a=123" + struct.pack("<I", 99) + b"trunc"
    assert _parse_bag_header_fields(raw_hdr) == {"a": b"123"}
    with pytest.raises(ValueError, match="Truncated"):
        _skip_std_header(memoryview(b"short"), 0)

    # JointState velocity fallback when position is empty
    js_vel = _std_hdr() + struct.pack("<I", 1) + struct.pack("<I", 2) + b"j0" + struct.pack("<I", 0) + struct.pack("<Id", 1, 2.5)
    vec, names = _decode_ros1_numeric_msg(js_vel, "sensor_msgs/JointState")
    assert vec is not None and np.allclose(vec, [2.5]) and names == ["j0"]

    # Float32MultiArray & Float64MultiArray with layout dim
    dim_hdr = struct.pack("<II", 1, 1) + b"x" + struct.pack("<III", 2, 2, 0)
    f32_msg = dim_hdr + struct.pack("<I2f", 2, 1.5, -0.5)
    v32, _ = _decode_ros1_numeric_msg(f32_msg, "std_msgs/Float32MultiArray")
    assert v32 is not None and np.allclose(v32, [1.5, -0.5])
    f64_msg = dim_hdr + struct.pack("<I2d", 2, 3.0, 4.0)
    v64, _ = _decode_ros1_numeric_msg(f64_msg, "std_msgs/Float64MultiArray")
    assert v64 is not None and np.allclose(v64, [3.0, 4.0])
    assert _decode_ros1_numeric_msg(dim_hdr + struct.pack("<I", 0), "std_msgs/Float32MultiArray")[0] is None
    assert _decode_ros1_numeric_msg(dim_hdr + struct.pack("<I", 99), "std_msgs/Float32MultiArray")[0] is None

    # PoseStamped, Pose, TwistStamped, Twist & invalid fallback
    pose_vals = struct.pack("<7d", 1, 2, 3, 0, 0, 0, 1)
    vp, np_names = _decode_ros1_numeric_msg(_std_hdr() + pose_vals, "geometry_msgs/PoseStamped")
    assert vp is not None and vp.shape == (7,) and np_names[-1] == "qw"
    vp2, _ = _decode_ros1_numeric_msg(pose_vals, "geometry_msgs/Pose")
    assert vp2 is not None and np.allclose(vp2, vp)

    twist_vals = struct.pack("<6d", 0.1, 0.2, 0.3, 0.4, 0.5, 0.6)
    vt, nt_names = _decode_ros1_numeric_msg(_std_hdr() + twist_vals, "geometry_msgs/TwistStamped")
    assert vt is not None and vt.shape == (6,) and nt_names[0] == "vx"
    vt2, _ = _decode_ros1_numeric_msg(twist_vals, "geometry_msgs/Twist")
    assert vt2 is not None and np.allclose(vt2, vt)
    assert _decode_ros1_numeric_msg(b"\x00", "sensor_msgs/JointState")[0] is None
    assert _decode_ros1_numeric_msg(b"1234", "unknown/Msg")[0] is None

    # CompressedImage (JPEG & PNG)
    buf_jpg = io.BytesIO()
    Image.fromarray(np.full((4, 4, 3), 80, dtype=np.uint8)).save(buf_jpg, format="JPEG")
    jpg = buf_jpg.getvalue()
    rgb_j, raw_j = _decode_ros1_image_msg(_std_hdr() + struct.pack("<I", 4) + b"jpeg" + struct.pack("<I", len(jpg)) + jpg, "sensor_msgs/CompressedImage")
    assert rgb_j is None and raw_j == jpg

    buf_png = io.BytesIO()
    Image.fromarray(np.full((4, 4, 3), 120, dtype=np.uint8)).save(buf_png, format="PNG")
    png = buf_png.getvalue()
    rgb_p, raw_p = _decode_ros1_image_msg(_std_hdr() + struct.pack("<I", 3) + b"png" + struct.pack("<I", len(png)) + png, "sensor_msgs/CompressedImage")
    assert rgb_p is not None and rgb_p.shape == (4, 4, 3) and raw_p is None

    # Raw sensor_msgs/Image across encodings + padded row stride + error guards
    def _raw_img(h: int, w: int, enc: str, pix: bytes, step: int = 0) -> bytes:
        eb = enc.encode("ascii")
        return _std_hdr() + struct.pack("<III", h, w, len(eb)) + eb + struct.pack("<BII", 0, step, len(pix)) + pix

    for enc, ch in (("rgb8", 3), ("bgr8", 3), ("rgba8", 4), ("bgra8", 4), ("mono8", 1)):
        pix = bytes(range(2 * 3 * ch))
        out, _ = _decode_ros1_image_msg(_raw_img(2, 3, enc, pix), "sensor_msgs/Image")
        assert out is not None and out.shape == (2, 3, 3)
    # 16UC1 depth & padded stride
    out16, _ = _decode_ros1_image_msg(_raw_img(2, 2, "16uc1", struct.pack("<4H", 100, 200, 300, 400)), "sensor_msgs/Image")
    assert out16 is not None and out16.shape == (2, 2, 3)
    out_pad, _ = _decode_ros1_image_msg(_raw_img(2, 2, "rgb8", bytes(2 * 8), step=8), "sensor_msgs/Image")
    assert out_pad is not None and out_pad.shape == (2, 2, 3)
    with pytest.raises(ValueError, match="分辨率无效"):
        _decode_ros1_image_msg(_raw_img(0, 2, "rgb8", b""), "sensor_msgs/Image")
    with pytest.raises(ValueError, match="暂不支持"):
        _decode_ros1_image_msg(_raw_img(2, 2, "yuv422", bytes(16)), "sensor_msgs/Image")
    with pytest.raises(ValueError, match="像素字节不足"):
        _decode_ros1_image_msg(_raw_img(2, 2, "rgb8", b"\x00\x01"), "sensor_msgs/Image")


def test_export_accel_hw_probe_fallback_and_label_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _hw_codec_option_variants("h264_nvenc", 30.0, 20, "veryfast")[0]["rc"] == "vbr"
    assert "q:v" in _hw_codec_option_variants("h264_videotoolbox", 30.0, 22)[0]
    assert _hw_codec_option_variants("libx264", 30.0) == [{}]

    # Hybrid GPU + CPU label, multiprocess GPU, and ALOHA multiprocess labels
    zh, en, hw, partial = format_accel_labels(
        accel_mode="auto", effective_mode="physical",
        codecs={"c1": "h264_nvenc", "c2": "libx264"}, process_worker_count=0, fallback_suffix=True,
    )
    assert hw and partial and "混合加速" in zh and "fallback" in en

    zh_mp, _, hw_mp, _ = format_accel_labels(
        accel_mode="auto", effective_mode="physical",
        codecs={"c1": "h264_nvenc"}, process_worker_count=2,
    )
    assert hw_mp and "2 进程" in zh_mp

    zh_aloha, en_aloha, _, _ = format_accel_labels(
        accel_mode="auto", effective_mode="physical",
        codecs={"c1": "hdf5_rgb"}, process_worker_count=4, fallback_suffix=True,
    )
    assert "4 进程" in zh_aloha and "4 procs" in en_aloha

    # select_export_execution_plan across GPU available, cpu_mp, compat, low RAM
    monkeypatch.setattr("robodata.studio.export_accel.os.cpu_count", lambda: 8)
    monkeypatch.setattr("robodata.studio.export_accel.probe_hardware_h264_config", lambda w, h, fps: ("h264_nvenc", {"preset": "p4"}))
    monkeypatch.setattr("robodata.studio.export_accel.available_memory_gb", lambda: 16.0)
    plan_gpu = select_export_execution_plan(
        accel_mode="gpu", effective_mode="physical", media_kind="frames",
        cameras=["c1", "c2"], total_frames=2000, dims_by_cam={"c1": (320, 240), "c2": (320, 240)},
        export_fps=30.0, has_compressed_hdf5_frames=True,
    )
    assert plan_gpu["preferred_codec"] == "h264_nvenc" and plan_gpu["use_multiprocess"] is True

    monkeypatch.setattr("robodata.studio.export_accel.available_memory_gb", lambda: 2.0)
    plan_low_ram = select_export_execution_plan(
        accel_mode="auto", effective_mode="physical", media_kind="frames",
        cameras=["c1", "c2"], total_frames=2000, dims_by_cam={"c1": (320, 240), "c2": (320, 240)},
        export_fps=30.0, has_compressed_hdf5_frames=True,
    )
    assert plan_low_ram["use_multiprocess"] is False and plan_low_ram["fallback_reason"] == "low_available_ram"

    summary = build_acceleration_summary(
        plan=plan_gpu, effective_mode="physical", actual_codecs={"c1": "h264_nvenc"}, process_worker_count=2,
    )
    assert summary["backend"] == "multiprocess" and summary["hw_accelerated"] is True


def test_studio_router_error_and_edge_guards() -> None:
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/studio/open-progress").status_code == 200
    assert client.get("/api/studio/recent").status_code == 200
    assert client.get("/api/studio/sessions").status_code == 200
    assert client.get("/api/studio/sessions/nonexistent-id").status_code == 404
    assert client.get("/api/studio/sessions/nonexistent-id/episodes/0").status_code == 404
    assert client.patch("/api/studio/sessions/nonexistent-id/curation", json={"decisions": {"0": "drop"}}).status_code == 404
    assert client.post("/api/studio/sessions/nonexistent-id/batch-action", json={"action": "reset_all"}).status_code in {404, 405}
    assert client.get("/api/studio/sessions/nonexistent-id/frames/0/cam/0").status_code == 404
    assert client.post("/api/studio/probe", json={"path": "Z:/definitely/missing/dataset_xyz"}).status_code in {400, 404, 422}
    assert client.post("/api/studio/open", json={"kind": "local", "path": "Z:/definitely/missing/dataset_xyz"}).status_code in {400, 404, 422}


def test_dual_arm_nested_mcap_and_camera_clock_alignment(tmp_path: Path) -> None:
    from mcap.writer import Writer

    buf = io.BytesIO()
    Image.fromarray(np.full((48, 64, 3), 100, dtype=np.uint8)).save(buf, format="JPEG", quality=80)
    jpeg = buf.getvalue()

    js_schema = b"std_msgs/Header header\nstring[] name\nfloat64[] position\nfloat64[] velocity\nfloat64[] effort\n================================================================================\nMSG: std_msgs/Header\nbuiltin_interfaces/Time stamp\nstring frame_id\n================================================================================\nMSG: builtin_interfaces/Time\nint32 sec\nuint32 nanosec\n"
    im_schema = b"std_msgs/Header header\nstring format\nuint8[] data\n================================================================================\nMSG: std_msgs/Header\nbuiltin_interfaces/Time stamp\nstring frame_id\n================================================================================\nMSG: builtin_interfaces/Time\nint32 sec\nuint32 nanosec\n"

    def _cdr_s(s: str) -> bytes:
        b = s.encode() + b"\x00"
        return struct.pack("<I", len(b)) + b

    def _pad4(b: bytearray) -> None:
        if len(b) % 4:
            b.extend(b"\x00" * (4 - len(b) % 4))

    def _js_cdr(ns: int, vals: list[float]) -> bytes:
        b = bytearray(b"\x00\x01\x00\x00") + struct.pack("<iI", ns // 10**9, ns % 10**9) + _cdr_s("b")
        _pad4(b)
        b.extend(struct.pack("<I", 0))
        if (len(b) - 4) % 8:
            b.extend(b"\x00" * (8 - (len(b) - 4) % 8))
        b.extend(struct.pack("<I", len(vals)))
        if (len(b) - 4) % 8:
            b.extend(b"\x00" * (8 - (len(b) - 4) % 8))
        b.extend(struct.pack(f"<{len(vals)}d", *vals))
        b.extend(struct.pack("<II", 0, 0))
        return bytes(b)

    def _im_cdr(ns: int) -> bytes:
        b = bytearray(b"\x00\x01\x00\x00") + struct.pack("<iI", ns // 10**9, ns % 10**9) + _cdr_s("c")
        _pad4(b)
        b.extend(_cdr_s("jpeg"))
        _pad4(b)
        b.extend(struct.pack("<I", len(jpeg)) + jpeg)
        return bytes(b)

    root = tmp_path / "az1_nested"
    for ep in range(2):
        ep_dir = root / f"ep_{ep:02d}"
        ep_dir.mkdir(parents=True)
        with open(ep_dir / f"ep_{ep:02d}.mcap", "wb") as f:
            w = Writer(f)
            w.start()
            s_js = w.register_schema("sensor_msgs/msg/JointState", "ros2msg", js_schema)
            s_im = w.register_schema("sensor_msgs/msg/CompressedImage", "ros2msg", im_schema)
            topics = [
                ("/hdas/feedback_arm_left", 6),
                ("/hdas/feedback_gripper_left", 1),
                ("/hdas/feedback_arm_right", 6),
                ("/hdas/feedback_gripper_right", 1),
                ("/motion_target/target_joint_state_arm_left", 6),
                ("/motion_target/target_position_gripper_left", 1),
                ("/motion_target/target_joint_state_arm_right", 6),
                ("/motion_target/target_position_gripper_right", 1),
            ]
            cids = {t: (w.register_channel(t, "cdr", s_js), d) for t, d in topics}
            c_head = w.register_channel("/hdas/camera_head/color/compressed", "cdr", s_im)
            # 100 Hz joints (100 msgs) vs 10 Hz camera (10 msgs) over 1s
            for k in range(100):
                ns = 1_700_000_000_000_000_000 + k * 10_000_000
                for t, (cid, dim) in cids.items():
                    w.add_message(cid, log_time=ns, data=_js_cdr(ns, [float(ep + k * 0.01 + j) for j in range(dim)]), publish_time=ns)
                if k % 10 == 0:
                    w.add_message(c_head, log_time=ns, data=_im_cdr(ns), publish_time=ns)
            w.finish()

    assert detect_local_format(root) == "mcap"
    pr = probe_mcap(root)
    assert pr["preset"] == "dual_arm_mcap" and pr["confident"] is True and pr["episode_count"] == 2
    assert pr["suggested_mapping"]["clock_mode"] == "camera"
    assert len(pr["suggested_mapping"]["state_keys"]) == 4
    assert len(pr["suggested_mapping"]["action_keys"]) == 4

    ds = load_mcap_dataset(root, pr["suggested_mapping"])
    assert len(ds["episodes"]) == 2
    assert ds["episodes"][0]["state"].shape == (10, 14)
    assert ds["episodes"][0]["action"].shape == (10, 14)
    assert any("gripper_left" in nm for nm in ds["feature_names"])
    assert any("gripper_right" in nm for nm in ds["feature_names"])


def test_repair_overlay_and_zero_overflow_warning() -> None:
    # 1) Extreme timestamp table emits zero RuntimeWarning
    ts = np.asarray([-1e308, 1e308], dtype=np.float64)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        analyze_episode_table(
            0,
            {"timestamp": ts, "frame_index": np.asarray([0, 1]), "observation.state": np.zeros((2, 2), dtype=np.float32), "action": np.zeros((2, 2), dtype=np.float32)},
            fps=30.0, expected_length=2,
        )
    assert not [w for w in caught if "overflow" in str(w.message).lower()]

    # 2) Demo episode spike repair produces sparse before/after repair_overlay
    mgr = StudioManager()
    sess = mgr.open_dataset(kind="demo", start_deep_scan=False)
    mgr.batch_action(sess.session_id, action="repair_all_spikes")
    overlays_found = []
    for ep_idx in sorted(sess.episodes):
        detail = sess.episode_detail(ep_idx)
        if detail.get("repair_overlay"):
            overlays_found.extend(detail["repair_overlay"])
    assert len(overlays_found) > 0
    item0 = overlays_found[0]
    assert item0["before"] != item0["after"]
    assert item0["column"] in {"observation.state", "action"}
    assert item0["semantics"] in {"linear", "slerp", "euler", "discrete"}
