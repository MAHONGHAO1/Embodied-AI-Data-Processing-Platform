"""Regression tests for v2.1.2 parallel multi-format export and multiprocess batch ingest."""

from __future__ import annotations

import bz2
import io
import json
from pathlib import Path
import struct
from typing import Any

import av
import h5py
import numpy as np
from PIL import Image
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from robodata.studio.engine import StudioManager
from robodata.studio.export_parallel import (
    describe_episode_media,
    rebuild_episode_media,
    select_aloha_worker_count,
    select_ingest_process_workers,
    select_v21_worker_plan,
    select_v3_transform_cam_workers,
)
from robodata.studio.exporters_extra import export_dataset_multiformat
from robodata.studio.mcap_loader import load_mcap_dataset
from robodata.studio.rlds_loader import load_rlds_dataset
from robodata.studio.ros1_bag_loader import load_rosbag_dataset


def _build_synthetic_lerobot_v3(root: Path, *, n_eps: int = 4, n_frames: int = 24) -> None:
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    cams = ["observation.images.cam_a", "observation.images.cam_b"]
    fps = 30
    w, h = 64, 48
    ep_idx_col, fr_idx_col, idx_col, ts_col, task_col = [], [], [], [], []
    state_rows, action_rows, ep_rows = [], [], []
    gf = 0
    for ep in range(n_eps):
        t = np.linspace(0, 1.5, n_frames, dtype=np.float32)
        st = np.column_stack([np.sin(t + j + ep * 0.2) for j in range(6)]).astype(np.float32)
        ac = (st + 0.1).astype(np.float32)
        for fi in range(n_frames):
            ep_idx_col.append(ep)
            fr_idx_col.append(fi)
            idx_col.append(gf + fi)
            ts_col.append(round(fi / fps, 6))
            task_col.append(0)
            state_rows.append(st[fi].tolist())
            action_rows.append(ac[fi].tolist())
        row: dict[str, Any] = {
            "episode_index": ep, "tasks": [f"task_{ep % 2}"], "length": n_frames,
            "dataset_from_index": gf, "dataset_to_index": gf + n_frames,
            "data/chunk_index": 0, "data/file_index": 0,
        }
        for c in cams:
            row[f"videos/{c}/chunk_index"] = 0
            row[f"videos/{c}/file_index"] = 0
            row[f"videos/{c}/from_timestamp"] = round(gf / fps, 6)
            row[f"videos/{c}/to_timestamp"] = round((gf + n_frames) / fps, 6)
        ep_rows.append(row)
        gf += n_frames

    pq.write_table(
        pa.table({
            "episode_index": pa.array(ep_idx_col, type=pa.int64()),
            "frame_index": pa.array(fr_idx_col, type=pa.int64()),
            "index": pa.array(idx_col, type=pa.int64()),
            "timestamp": pa.array(ts_col, type=pa.float32()),
            "task_index": pa.array(task_col, type=pa.int64()),
            "observation.state": pa.array(state_rows, type=pa.list_(pa.float32())),
            "action": pa.array(action_rows, type=pa.list_(pa.float32())),
        }),
        root / "data" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(pa.Table.from_pylist(ep_rows), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    pq.write_table(pa.table({"task_index": [0, 1], "task": ["task_0", "task_1"]}), root / "meta" / "tasks.parquet")

    for ci, cam in enumerate(cams):
        vdir = root / "videos" / cam / "chunk-000"
        vdir.mkdir(parents=True, exist_ok=True)
        with av.open(str(vdir / "file-000.mp4"), mode="w") as container:
            stream = container.add_stream("h264", rate=fps)
            stream.width, stream.height, stream.pix_fmt = w, h, "yuv420p"
            stream.options = {"preset": "ultrafast", "crf": "23", "g": str(fps)}
            for fi in range(gf):
                arr = np.full((h, w, 3), 40 + (fi * 3 + ci * 40) % 180, dtype=np.uint8)
                vf = av.VideoFrame.from_ndarray(arr, format="rgb24")
                vf.pts = fi
                for pkt in stream.encode(vf):
                    container.mux(pkt)
            for pkt in stream.encode():
                container.mux(pkt)

    features: dict[str, Any] = {
        "observation.state": {"dtype": "float32", "shape": [6], "names": [f"j{i}" for i in range(6)]},
        "action": {"dtype": "float32", "shape": [6], "names": [f"j{i}" for i in range(6)]},
        "timestamp": {"dtype": "float32", "shape": [1]},
        "frame_index": {"dtype": "int64", "shape": [1]},
        "episode_index": {"dtype": "int64", "shape": [1]},
        "index": {"dtype": "int64", "shape": [1]},
        "task_index": {"dtype": "int64", "shape": [1]},
    }
    for c in cams:
        features[c] = {"dtype": "video", "shape": [h, w, 3], "names": ["height", "width", "channels"]}
    (root / "meta" / "info.json").write_text(
        json.dumps({
            "codebase_version": "v3.0", "robot_type": "test_bot", "fps": fps,
            "total_episodes": n_eps, "total_frames": gf, "total_tasks": 2, "chunks_size": 1000,
            "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
            "features": features,
        }),
        encoding="utf-8",
    )


def _open_session_bundle(ds_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[int, dict[str, Any]], dict[str, Any]]:
    mgr = StudioManager()
    sess = mgr.open_dataset(path=str(ds_dir))
    sess._cancelled = True
    session_meta = {
        "dataset_path": str(ds_dir), "fps": sess.fps, "cameras": sess.cameras,
        "media_kind": sess.media_kind, "feature_names": sess.feature_names,
        "info": json.loads((ds_dir / "meta" / "info.json").read_text(encoding="utf-8")),
    }
    ep_summary = [sess.episodes[i] for i in sorted(sess.episodes)]
    recipe = {"decisions": {}, "trims": {}, "task_overrides": {}, "segments": {}, "spike_repairs": {}}
    return session_meta, ep_summary, sess.episodes_cache, recipe


def test_worker_planner_guards_low_ram_and_compat_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert select_aloha_worker_count(accel_mode="cpu_compat", n_episodes=10, total_frames=2000, cpu_count=16, avail_mem_gb=16.0) == 1
    assert select_aloha_worker_count(accel_mode="auto", n_episodes=10, total_frames=2000, cpu_count=16, avail_mem_gb=2.0) == 1
    assert select_aloha_worker_count(accel_mode="auto", n_episodes=10, total_frames=2000, cpu_count=16, avail_mem_gb=16.0) == 8
    assert select_aloha_worker_count(accel_mode="cpu_mp", n_episodes=4, total_frames=80, cpu_count=8, avail_mem_gb=8.0) == 4

    assert select_v21_worker_plan(accel_mode="cpu_compat", n_episodes=8, n_cameras=3, has_hw_codec=False, cpu_count=16, avail_mem_gb=16.0)[0] == 1
    ep_w, x264_t, hw_cap = select_v21_worker_plan(accel_mode="auto", n_episodes=8, n_cameras=3, has_hw_codec=True, cpu_count=16, avail_mem_gb=16.0)
    assert ep_w >= 2 and hw_cap == 3 and x264_t >= 1

    assert select_v3_transform_cam_workers(accel_mode="cpu_compat", n_cameras=3, cpu_count=16) == 1
    assert select_v3_transform_cam_workers(accel_mode="auto", n_cameras=3, cpu_count=16) == 3

    # Size-gated ingest planner
    tiny_files = [tmp_path / f"f{i}.mcap" for i in range(4)]
    for fp in tiny_files:
        fp.write_bytes(b"x" * 1024)
    monkeypatch.delenv("ROBODATA_INGEST_MP_MIN_MB", raising=False)
    monkeypatch.delenv("ROBODATA_DISABLE_INGEST_MP", raising=False)
    assert select_ingest_process_workers(tiny_files) == 1
    monkeypatch.setenv("ROBODATA_INGEST_MP_MIN_MB", "0.0")
    assert select_ingest_process_workers(tiny_files) >= 1
    monkeypatch.setenv("ROBODATA_DISABLE_INGEST_MP", "1")
    assert select_ingest_process_workers(tiny_files) == 1

    # Unserializable custom provider safely returns None
    assert describe_episode_media({"frame_providers": {"c": object()}}, media_kind="frames", cameras=["c"]) is None
    assert rebuild_episode_media({"kind": "none"}) == {}


def test_aloha_hdf5_parallel_matches_compat_serial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ds_dir = tmp_path / "src_lr"
    _build_synthetic_lerobot_v3(ds_dir, n_eps=4, n_frames=24)
    smeta, ep_sum, ep_data, recipe = _open_session_bundle(ds_dir)

    out_serial = tmp_path / "aloha_serial"
    res_s = export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_serial, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="aloha_hdf5", mode="physical",
        accel_mode="cpu_compat", auto_save_html=False,
    )
    assert res_s["acceleration"]["process_workers"] == 0

    monkeypatch.setenv("ROBODATA_ALOHA_MP_MIN_FRAMES", "1")
    out_par = tmp_path / "aloha_parallel"
    res_p = export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_par, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="aloha_hdf5", mode="physical",
        accel_mode="cpu_mp", auto_save_html=False,
    )
    assert res_p["acceleration"]["process_workers"] >= 2
    assert "多进程" in res_p["acceleration"]["label_zh"]

    for i in range(4):
        with h5py.File(out_serial / f"episode_{i}.hdf5", "r") as hs, h5py.File(out_par / f"episode_{i}.hdf5", "r") as hp:
            assert np.array_equal(hs["action"][:], hp["action"][:])
            assert np.array_equal(hs["timestamps"][:], hp["timestamps"][:])
            assert np.array_equal(hs["observations/qpos"][:], hp["observations/qpos"][:])
            assert hs.attrs["task"] == hp.attrs["task"]
            for cam_key in hs["observations/images"].keys():
                assert np.array_equal(hs[f"observations/images/{cam_key}"][:], hp[f"observations/images/{cam_key}"][:])


def test_lerobot_v21_and_v3_transformed_parallel_match_compat(tmp_path: Path) -> None:
    ds_dir = tmp_path / "src_lr"
    _build_synthetic_lerobot_v3(ds_dir, n_eps=4, n_frames=24)
    smeta, ep_sum, ep_data, recipe = _open_session_bundle(ds_dir)

    # LeRobot v2.1 parallel vs compat
    out_v21_s = tmp_path / "v21_serial"
    out_v21_p = tmp_path / "v21_parallel"
    export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_v21_s, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="lerobot_v21", mode="physical",
        accel_mode="cpu_compat", auto_save_html=False,
    )
    export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_v21_p, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="lerobot_v21", mode="physical",
        accel_mode="auto", auto_save_html=False,
    )
    stats_s = [json.loads(ln) for ln in (out_v21_s / "meta" / "episodes_stats.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    stats_p = [json.loads(ln) for ln in (out_v21_p / "meta" / "episodes_stats.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert [x["episode_index"] for x in stats_s] == [0, 1, 2, 3]
    assert [x["episode_index"] for x in stats_p] == [0, 1, 2, 3]
    for i in range(4):
        ts = pq.read_table(out_v21_s / "data" / "chunk-000" / f"episode_{i:06d}.parquet")
        tp = pq.read_table(out_v21_p / "data" / "chunk-000" / f"episode_{i:06d}.parquet")
        assert ts.to_pydict() == tp.to_pydict()

    # Transformed LeRobot v3.0 camera-parallel vs compat
    tf_spec = {"target_fps": 15.0, "resize_width": 48, "resize_height": 48, "crop_mode": "center"}
    out_v3_s = tmp_path / "v3t_serial"
    out_v3_p = tmp_path / "v3t_parallel"
    r_s = export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_v3_s, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="lerobot_v3", mode="physical",
        min_frames=8, accel_mode="cpu_compat", transforms=tf_spec, auto_save_html=False,
    )
    r_p = export_dataset_multiformat(
        source_root=ds_dir, output_dir=out_v3_p, session_meta=smeta, episodes_summary=ep_sum,
        episodes_data=ep_data, recipe=recipe, export_format="lerobot_v3", mode="physical",
        min_frames=8, accel_mode="auto", transforms=tf_spec, auto_save_html=False,
    )
    assert r_s["frames_exported"] == r_p["frames_exported"]
    assert pq.read_table(out_v3_s / "data" / "chunk-000" / "file-000.parquet").to_pydict() == pq.read_table(
        out_v3_p / "data" / "chunk-000" / "file-000.parquet"
    ).to_pydict()


def test_multiprocess_ingest_equivalence_mcap_bag_rlds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mcap.writer import Writer

    buf = io.BytesIO()
    Image.fromarray(np.full((32, 32, 3), 120, dtype=np.uint8)).save(buf, format="JPEG", quality=80)
    jpeg = buf.getvalue()

    # 1) 4 ROS 2 MCAP files
    mcap_dir = tmp_path / "mcaps"
    mcap_dir.mkdir()
    js_schema = b"std_msgs/Header header\nstring[] name\nfloat64[] position\nfloat64[] velocity\nfloat64[] effort\n================================================================================\nMSG: std_msgs/Header\nbuiltin_interfaces/Time stamp\nstring frame_id\n================================================================================\nMSG: builtin_interfaces/Time\nint32 sec\nuint32 nanosec\n"
    im_schema = b"std_msgs/Header header\nstring format\nuint8[] data\n================================================================================\nMSG: std_msgs/Header\nbuiltin_interfaces/Time stamp\nstring frame_id\n================================================================================\nMSG: builtin_interfaces/Time\nint32 sec\nuint32 nanosec\n"

    def _cdr_s(s: str) -> bytes:
        b = s.encode() + b"\x00"
        return struct.pack("<I", len(b)) + b

    def _pad4(b: bytearray) -> None:
        if len(b) % 4:
            b.extend(b"\x00" * (4 - len(b) % 4))

    for fi in range(4):
        with open(mcap_dir / f"ep_{fi:02d}.mcap", "wb") as f:
            w = Writer(f)
            w.start()
            s1 = w.register_schema("sensor_msgs/msg/JointState", "ros2msg", js_schema)
            s2 = w.register_schema("sensor_msgs/msg/CompressedImage", "ros2msg", im_schema)
            c1 = w.register_channel("/js", "cdr", s1)
            c2 = w.register_channel("/img", "cdr", s2)
            for k in range(10):
                ns = 1_700_000_000_000_000_000 + k * 50_000_000
                js_b = bytearray(b"\x00\x01\x00\x00") + struct.pack("<iI", ns // 10**9, ns % 10**9) + _cdr_s("b")
                _pad4(js_b)
                js_b.extend(struct.pack("<I", 2) + _cdr_s("a"))
                _pad4(js_b)
                js_b.extend(_cdr_s("b"))
                _pad4(js_b)
                if (len(js_b) - 4) % 8:
                    js_b.extend(b"\x00" * (8 - (len(js_b) - 4) % 8))
                js_b.extend(struct.pack("<I", 2))
                if (len(js_b) - 4) % 8:
                    js_b.extend(b"\x00" * (8 - (len(js_b) - 4) % 8))
                js_b.extend(struct.pack("<2d", float(fi + k * 0.1), float(k * 0.2)))
                js_b.extend(struct.pack("<II", 0, 0))
                w.add_message(c1, log_time=ns, data=bytes(js_b), publish_time=ns)
                im_b = bytearray(b"\x00\x01\x00\x00") + struct.pack("<iI", ns // 10**9, ns % 10**9) + _cdr_s("c")
                _pad4(im_b)
                im_b.extend(_cdr_s("jpeg"))
                _pad4(im_b)
                im_b.extend(struct.pack("<I", len(jpeg)) + jpeg)
                w.add_message(c2, log_time=ns, data=bytes(im_b), publish_time=ns)
            w.finish()

    # 2) 4 ROS 1 .bag files
    bag_dir = tmp_path / "bags"
    bag_dir.mkdir()

    def _bhdr(fields: dict[str, bytes]) -> bytes:
        return b"".join(struct.pack("<I", len(k.encode() + b"=" + v)) + k.encode() + b"=" + v for k, v in fields.items())

    def _brec(fields: dict[str, bytes], data: bytes) -> bytes:
        h = _bhdr(fields)
        return struct.pack("<I", len(h)) + h + struct.pack("<I", len(data)) + data

    for fi in range(4):
        body = bytearray()
        body.extend(_brec({"op": b"\x07", "conn": struct.pack("<I", 1), "topic": b"/js"}, _bhdr({"topic": b"/js", "type": b"sensor_msgs/JointState", "md5sum": b"0" * 32, "message_definition": b""})))
        body.extend(_brec({"op": b"\x07", "conn": struct.pack("<I", 2), "topic": b"/img"}, _bhdr({"topic": b"/img", "type": b"sensor_msgs/CompressedImage", "md5sum": b"0" * 32, "message_definition": b""})))
        for k in range(10):
            tb = struct.pack("<II", 1_700_000_000, k * 50_000_000)
            js_p = struct.pack("<III", 0, 1_700_000_000, k * 50_000_000) + struct.pack("<I", 1) + b"b" + struct.pack("<I", 0) + struct.pack("<I2dII", 2, float(fi + k * 0.1), float(k * 0.2), 0, 0)
            im_p = struct.pack("<III", 0, 1_700_000_000, k * 50_000_000) + struct.pack("<I", 1) + b"c" + struct.pack("<I", 4) + b"jpeg" + struct.pack("<I", len(jpeg)) + jpeg
            body.extend(_brec({"op": b"\x02", "conn": struct.pack("<I", 1), "time": tb}, js_p))
            body.extend(_brec({"op": b"\x02", "conn": struct.pack("<I", 2), "time": tb}, im_p))
        comp = bz2.compress(bytes(body), compresslevel=1)
        with open(bag_dir / f"ep_{fi:02d}.bag", "wb") as f:
            f.write(b"#ROSBAG V2.0\n")
            f.write(_brec({"op": b"\x03", "index_pos": struct.pack("<Q", 0), "conn_count": struct.pack("<I", 2), "chunk_count": struct.pack("<I", 1)}, b""))
            f.write(_brec({"op": b"\x05", "compression": b"bz2", "size": struct.pack("<I", len(body))}, comp))

    # 3) 4 RLDS TFRecord shards
    rlds_dir = tmp_path / "rlds"
    rlds_dir.mkdir()

    def _varint(n: int) -> bytes:
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            out.append(b | (0x80 if n else 0))
            if not n:
                return bytes(out)

    def _ld(fnum: int, payload: bytes) -> bytes:
        return _varint((fnum << 3) | 2) + _varint(len(payload)) + payload

    for si in range(4):
        st_vals = [float(si + k * 0.1 + j * 0.01) for k in range(8) for j in range(2)]
        fl = _ld(2, _ld(1, struct.pack(f"<{len(st_vals)}f", *st_vals)))
        bl = _ld(1, b"".join(_ld(1, jpeg) for _ in range(8)))
        ex = _ld(1, _ld(1, _ld(1, b"steps/observation/state") + _ld(2, fl)) + _ld(1, _ld(1, b"steps/observation/image") + _ld(2, bl)))
        rec = struct.pack("<QI", len(ex), 0) + ex + struct.pack("<I", 0)
        (rlds_dir / f"d-train.tfrecord-{si:05d}-of-00004").write_bytes(rec)

    mcap_map = {"state_key": "/js", "action_key": "/js", "camera_keys": ["/img"], "fps": 20.0}
    bag_map = {"state_key": "/js", "action_key": "/js", "camera_keys": ["/img"], "fps": 20.0}
    rlds_map = {"state_key": "steps/observation/state", "action_key": "steps/observation/state", "camera_keys": ["steps/observation/image"], "fps": 10.0}

    monkeypatch.setenv("ROBODATA_DISABLE_INGEST_MP", "1")
    m_s = load_mcap_dataset(mcap_dir, mcap_map)
    b_s = load_rosbag_dataset(bag_dir, bag_map)
    r_s = load_rlds_dataset(rlds_dir, rlds_map)

    monkeypatch.delenv("ROBODATA_DISABLE_INGEST_MP", raising=False)
    monkeypatch.setenv("ROBODATA_INGEST_MP_MIN_MB", "0.0")
    m_p = load_mcap_dataset(mcap_dir, mcap_map)
    b_p = load_rosbag_dataset(bag_dir, bag_map)
    r_p = load_rlds_dataset(rlds_dir, rlds_map)

    for ds_s, ds_p in ((m_s, m_p), (b_s, b_p), (r_s, r_p)):
        assert len(ds_s["episodes"]) == len(ds_p["episodes"]) == 4
        for es, ep in zip(ds_s["episodes"], ds_p["episodes"]):
            assert es["episode_index"] == ep["episode_index"]
            assert es["task"] == ep["task"]
            assert np.allclose(es["state"], ep["state"])
            assert np.allclose(es["action"], ep["action"])
            assert np.allclose(es["timestamps"], ep["timestamps"])
            cam = ds_s["cameras"][0]
            assert np.array_equal(es["frame_providers"][cam].get_rgb(0), ep["frame_providers"][cam].get_rgb(0))
