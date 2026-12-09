"""Tests for v1.6.0: pure-Python RLDS (OXE TFRecord) & ROS 1 .bag loaders and Layer-3 task outcome triage."""

from __future__ import annotations

import bz2
import gzip
import io
from pathlib import Path
import struct

import numpy as np
from PIL import Image
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import StudioManager
from robodata.studio.formats import detect_local_format, probe_rlds, probe_rosbag
from robodata.studio.fs import _sniff_dir_badge, browse_directory
from robodata.studio.insights import compute_dataset_insights
from robodata.studio.outcome_triage import compute_task_outcome_triage


def _make_jpeg_bytes(color: tuple[int, int, int], size: tuple[int, int] = (48, 36)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


# ---------- Minimal pure-Python TFRecord Example builder for test fixtures ----------

def _encode_varint(val: int) -> bytes:
    if val < 0:
        val += 1 << 64
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_ld(field_no: int, payload: bytes) -> bytes:
    return _encode_varint((field_no << 3) | 2) + _encode_varint(len(payload)) + payload


def _build_tf_example(features: dict[str, tuple[str, list]]) -> bytes:
    entries = bytearray()
    for key, (kind, values) in features.items():
        if kind == "bytes":
            blist = b"".join(_pb_ld(1, bytes(v)) for v in values)
            feat = _pb_ld(1, blist)
        elif kind == "float":
            packed = struct.pack(f"<{len(values)}f", *[float(v) for v in values])
            feat = _pb_ld(2, _pb_ld(1, packed))
        elif kind == "int64":
            packed = b"".join(_encode_varint(int(v)) for v in values)
            feat = _pb_ld(3, _pb_ld(1, packed))
        else:
            raise ValueError(kind)
        entry = _pb_ld(1, key.encode("utf-8")) + _pb_ld(2, feat)
        entries.extend(_pb_ld(1, entry))
    return _pb_ld(1, bytes(entries))


def _write_tfrecord(path: Path, examples: list[bytes], *, compress_gz: bool = False) -> None:
    opener = gzip.open if compress_gz else open
    with opener(path, "wb") as fh:
        for ex in examples:
            fh.write(struct.pack("<QI", len(ex), 0))
            fh.write(ex)
            fh.write(struct.pack("<I", 0))


# ---------- Minimal pure-Python ROS 1 Bag V2.0 builder for test fixtures ----------

def _bag_hdr(fields: dict[str, bytes]) -> bytes:
    parts = [struct.pack("<I", len(k) + 1 + len(v)) + k.encode("ascii") + b"=" + v for k, v in fields.items()]
    body = b"".join(parts)
    return struct.pack("<I", len(body)) + body


def _bag_rec(fields: dict[str, bytes], data: bytes) -> bytes:
    return _bag_hdr(fields) + struct.pack("<I", len(data)) + data


def _ros1_std_header(secs: int, nsecs: int, frame_id: str = "base") -> bytes:
    fid = frame_id.encode("utf-8")
    return struct.pack("<IIII", 0, secs, nsecs, len(fid)) + fid


def _ros1_joint_state(secs: int, nsecs: int, names: list[str], pos: list[float]) -> bytes:
    out = bytearray(_ros1_std_header(secs, nsecs))
    out.extend(struct.pack("<I", len(names)))
    for nm in names:
        nb = nm.encode("utf-8")
        out.extend(struct.pack("<I", len(nb)) + nb)
    out.extend(struct.pack("<I", len(pos)) + struct.pack(f"<{len(pos)}d", *pos))
    out.extend(struct.pack("<II", 0, 0))  # empty velocity & effort
    return bytes(out)


def _ros1_compressed_image(secs: int, nsecs: int, jpeg_bytes: bytes) -> bytes:
    fmt = b"jpeg"
    return (
        _ros1_std_header(secs, nsecs)
        + struct.pack("<I", len(fmt))
        + fmt
        + struct.pack("<I", len(jpeg_bytes))
        + jpeg_bytes
    )


def _write_ros1_bag(path: Path, *, n_frames: int = 24, use_bz2: bool = False, include_tail_index: bool = True) -> None:
    conn1_data = _bag_hdr({"topic": b"/puppet/joint_states", "type": b"sensor_msgs/JointState"})[4:]
    conn2_data = _bag_hdr({"topic": b"/master/joint_action", "type": b"sensor_msgs/JointState"})[4:]
    conn3_data = _bag_hdr({"topic": b"/cam_wrist/image_raw/compressed", "type": b"sensor_msgs/CompressedImage"})[4:]

    c1_rec = _bag_rec({"op": b"\x07", "conn": struct.pack("<I", 1), "topic": b"/puppet/joint_states"}, conn1_data)
    c2_rec = _bag_rec({"op": b"\x07", "conn": struct.pack("<I", 2), "topic": b"/master/joint_action"}, conn2_data)
    c3_rec = _bag_rec({"op": b"\x07", "conn": struct.pack("<I", 3), "topic": b"/cam_wrist/image_raw/compressed"}, conn3_data)

    chunk_inner = bytearray(c1_rec + c2_rec + c3_rec)
    jnames = [f"j{i}" for i in range(6)]
    for f in range(n_frames):
        t_ns = 1_700_000_000_000_000_000 + f * 50_000_000  # 20 Hz
        secs, nsecs = divmod(t_ns, 1_000_000_000)
        t_bytes = struct.pack("<II", secs, nsecs)
        q = [float(np.sin(f * 0.15 + d * 0.2) * 0.5) for d in range(6)]
        cmd = [v + 0.02 for v in q]
        jpg = _make_jpeg_bytes(((f * 10) % 255, 90, 150))
        chunk_inner.extend(_bag_rec({"op": b"\x02", "conn": struct.pack("<I", 1), "time": t_bytes}, _ros1_joint_state(secs, nsecs, jnames, q)))
        chunk_inner.extend(_bag_rec({"op": b"\x02", "conn": struct.pack("<I", 2), "time": t_bytes}, _ros1_joint_state(secs, nsecs, jnames, cmd)))
        chunk_inner.extend(_bag_rec({"op": b"\x02", "conn": struct.pack("<I", 3), "time": t_bytes}, _ros1_compressed_image(secs, nsecs, jpg)))

    raw_uncomp = bytes(chunk_inner)
    comp_bytes = bz2.compress(raw_uncomp) if use_bz2 else raw_uncomp
    comp_name = b"bz2" if use_bz2 else b"none"
    chunk_rec = _bag_rec({"op": b"\x05", "compression": comp_name, "size": struct.pack("<I", len(raw_uncomp))}, comp_bytes)

    with open(path, "wb") as fh:
        fh.write(b"#ROSBAG V2.0\n")
        bag_hdr_pos = fh.tell()
        placeholder_hdr = _bag_rec(
            {"op": b"\x03", "index_pos": struct.pack("<Q", 0), "conn_count": struct.pack("<I", 3), "chunk_count": struct.pack("<I", 1)},
            b"\x20" * 64,
        )
        fh.write(placeholder_hdr)
        fh.write(chunk_rec)
        if include_tail_index:
            idx_pos = fh.tell()
            fh.write(c1_rec + c2_rec + c3_rec)
            ci_data = struct.pack("<IIIIII", 1, n_frames, 2, n_frames, 3, n_frames)
            t0_b = struct.pack("<II", 1_700_000_000, 0)
            t1_b = struct.pack("<II", 1_700_000_001, 150_000_000)
            fh.write(_bag_rec({"op": b"\x06", "ver": struct.pack("<I", 1), "start_time": t0_b, "end_time": t1_b, "count": struct.pack("<I", 3)}, ci_data))
            fh.seek(bag_hdr_pos)
            fh.write(
                _bag_rec(
                    {"op": b"\x03", "index_pos": struct.pack("<Q", idx_pos), "conn_count": struct.pack("<I", 3), "chunk_count": struct.pack("<I", 1)},
                    b"\x20" * 64,
                )
            )


def test_rlds_oxe_versioned_dir_open_and_lerobot_v3_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pure-Python RLDS loader opens TFDS/OXE sharded `.tfrecord` + `.tfrecord.gz` and exports LeRobot v3.0."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = tmp_path / "bridge_oxe"
    ver_dir = ds_root / "1.0.0"
    ver_dir.mkdir(parents=True)
    (ver_dir / "dataset_info.json").write_text('{"description": "Bridge OXE 10 Hz teleop"}', encoding="utf-8")

    examples = []
    for ep_i in range(2):
        t_steps = 16
        state_vals = [float(np.sin(f * 0.2 + d * 0.1 + ep_i)) for f in range(t_steps) for d in range(7)]
        act_vals = [v + 0.01 for v in state_vals]
        imgs = [_make_jpeg_bytes(((f * 15) % 255, 60, 180)) for f in range(t_steps)]
        is_first = [1] + [0] * (t_steps - 1)
        is_term = [0] * (t_steps - 1) + [1]
        lang = [b"put eggplant into pot"] * t_steps
        examples.append(
            _build_tf_example({
                "steps/observation/state": ("float", state_vals),
                "steps/action": ("float", act_vals),
                "steps/observation/image": ("bytes", imgs),
                "steps/is_first": ("int64", is_first),
                "steps/is_terminal": ("int64", is_term),
                "steps/language_instruction": ("bytes", lang),
            })
        )
    _write_tfrecord(ver_dir / "bridge-train.tfrecord-00000-of-00002", [examples[0]], compress_gz=False)
    _write_tfrecord(ver_dir / "bridge-train.tfrecord-00001-of-00002.gz", [examples[1]], compress_gz=True)

    assert detect_local_format(ds_root) == "rlds"
    assert _sniff_dir_badge(ds_root) == "rlds"
    browsed = browse_directory(str(ver_dir))
    assert all(e["badge"] == "rlds" for e in browsed["entries"])

    probe = probe_rlds(ds_root)
    assert probe["format_kind"] == "rlds"
    assert probe["confident"] is True
    assert probe["suggested_mapping"]["fps"] == 10.0

    mgr = StudioManager()
    sess = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    snap = sess.snapshot()
    assert len(snap["episodes"]) == 2
    assert snap["episodes"][0]["task"] == "put eggplant into pot"
    assert snap["episodes"][0]["row_count"] == 16
    assert len(mgr.get_frame_jpeg(sess.session_id, 0, snap["cameras"][0], 3)) > 100

    out_dir = tmp_path / "rlds_exported_v3"
    exp = mgr.export_session(sess.session_id, output_dir=out_dir, mode="physical")
    assert exp["episodes_exported"] == 2
    assert exp["frames_exported"] == 32
    assert exp["timestamp_verification"]["ok"] is True
    assert pq.read_table(out_dir / "data" / "chunk-000" / "file-000.parquet").num_rows == 32


def test_ros1_bag_indexed_and_crashed_bz2_open_and_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pure-Python ROS 1 `.bag` loader handles both indexed uncompressed bags and crashed unindexed bz2 bags."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    bag_dir = tmp_path / "ros1_bags"
    bag_dir.mkdir()
    _write_ros1_bag(bag_dir / "ep_00.bag", n_frames=20, use_bz2=False, include_tail_index=True)
    _write_ros1_bag(bag_dir / "ep_01_crashed.bag", n_frames=18, use_bz2=True, include_tail_index=False)

    assert detect_local_format(bag_dir) == "rosbag"
    assert _sniff_dir_badge(bag_dir) == "rosbag"
    probe = probe_rosbag(bag_dir)
    assert probe["format_kind"] == "rosbag"
    assert probe["confident"] is True
    assert probe["episode_count"] == 2

    mgr = StudioManager()
    sess = mgr.open_dataset(kind="local", path=str(bag_dir), start_deep_scan=False)
    snap = sess.snapshot()
    assert len(snap["episodes"]) == 2
    assert snap["episodes"][0]["row_count"] == 20
    assert snap["episodes"][1]["row_count"] == 18
    assert snap["feature_names"] == ["j0", "j1", "j2", "j3", "j4", "j5"]
    assert len(mgr.get_frame_jpeg(sess.session_id, 1, snap["cameras"][0], 5)) > 100

    out_dir = tmp_path / "rosbag_v3"
    exp = mgr.export_session(sess.session_id, output_dir=out_dir, mode="physical")
    assert exp["episodes_exported"] == 2
    assert exp["frames_exported"] == 38
    assert exp["timestamp_verification"]["ok"] is True


def test_layer3_task_outcome_triage_detects_failures_without_pushing_false_positives():
    """Layer-3 triage flags aborted, missed-grasp, tail-slip, and goal-outlier attempts while staying quiet on clean/pushing data."""
    feature_names = ["j0", "j1", "j2", "j3", "j4", "gripper"]
    fps = 20.0
    episodes = []
    cache: dict[int, dict] = {}

    # 6 clean grasp-and-place episodes (80 frames = 4.0s, gripper closes 0 -> 0.9 -> 0.1, ends at goal [0.6, ...])
    for idx in range(6):
        t = np.linspace(0.0, 1.0, 80)
        s = np.column_stack([
            t * 0.6 + np.random.default_rng(idx).normal(0, 0.005, 80),
            np.sin(t * np.pi) * 0.4,
            t * 0.3,
            np.zeros(80),
            np.zeros(80),
            np.where(t < 0.3, 0.0, np.where(t < 0.85, 0.9, 0.1)),
        ]).astype(np.float32)
        episodes.append({"episode_index": idx, "task": "pick_cube", "row_count": 80})
        cache[idx] = {"state": s, "action": s.copy()}

    # Episode 6: Aborted early (16 frames = 0.8s < 38% of 4.0s)
    s_abort = cache[0]["state"][:16].copy()
    episodes.append({"episode_index": 6, "task": "pick_cube", "row_count": 16})
    cache[6] = {"state": s_abort, "action": s_abort.copy()}

    # Episode 7: Missed grasp (gripper stays flat at 0.0 the whole time!)
    s_miss = cache[0]["state"].copy()
    s_miss[:, 5] = 0.0
    episodes.append({"episode_index": 7, "task": "pick_cube", "row_count": 80})
    cache[7] = {"state": s_miss, "action": s_miss.copy()}

    # Episode 8: Tail frantic re-grasp oscillation + wrong terminal pose
    s_slip = cache[0]["state"].copy()
    s_slip[60:, 5] = np.array([0.9, 0.0, 0.9, 0.0, 0.9, 0.0] * 3 + [0.9, 0.0], dtype=np.float32)
    s_slip[-10:, 0] = -1.5
    episodes.append({"episode_index": 8, "task": "pick_cube", "row_count": 80})
    cache[8] = {"state": s_slip, "action": s_slip.copy()}

    triage = compute_task_outcome_triage(episodes, cache, {}, {}, {}, feature_names, fps)
    assert triage["suspected_failure_count"] == 3
    by_ep = {f["episode_index"]: set(f["reasons"]) for f in triage["flagged_episodes"]}
    assert "aborted_short" in by_ep[6]
    assert "missed_grasp" in by_ep[7]
    assert "tail_frantic_retry" in by_ep[8]
    assert "terminal_pose_outlier" in by_ep[8]

    insights = compute_dataset_insights(episodes, cache, {}, feature_names, fps)
    assert insights["outcome_triage"]["suspected_failure_count"] == 3
    assert any(a["kind"] == "suspected_task_failures" for a in insights["alerts"])

    # Non-prehensile 2D pushing cohort (no gripper movement anywhere) -> MUST have 0 false positives!
    push_eps = [{"episode_index": i, "task": "push_t", "row_count": 60} for i in range(5)]
    push_cache = {
        i: {
            "state": np.column_stack([np.linspace(0, 1, 60), np.sin(np.linspace(0, 2, 60))]).astype(np.float32),
            "action": np.column_stack([np.linspace(0, 1, 60), np.sin(np.linspace(0, 2, 60))]).astype(np.float32),
        }
        for i in range(5)
    }
    push_triage = compute_task_outcome_triage(push_eps, push_cache, {}, {}, {}, ["x", "y"], 10.0)
    assert push_triage["suspected_failure_count"] == 0
