"""Tests for 2-level nested ROS 2 MCAP batch discovery (`batch/epXX/recording/*.mcap`)."""

from __future__ import annotations

import json
from pathlib import Path
import struct

import pytest

from robodata.studio.formats_common import detect_local_format
from robodata.studio.fs import _sniff_dir_badge_uncached
from robodata.studio.fs_discover import discover_datasets
from robodata.studio.mcap_loader import load_mcap_dataset, probe_mcap
from robodata.studio.mcap_mapping import discover_mcap_files


def _write_minimal_mcap(path: Path, *, offset: float = 0.0, frames: int = 5) -> None:
    from mcap.writer import Writer

    js_schema = (
        b"std_msgs/Header header\n"
        b"string[] name\n"
        b"float64[] position\n"
        b"float64[] velocity\n"
        b"float64[] effort\n"
        b"================================================================================\n"
        b"MSG: std_msgs/Header\n"
        b"builtin_interfaces/Time stamp\n"
        b"string frame_id\n"
        b"================================================================================\n"
        b"MSG: builtin_interfaces/Time\n"
        b"int32 sec\n"
        b"uint32 nanosec\n"
    )

    def _cdr_s(text: str) -> bytes:
        raw = text.encode() + b"\x00"
        return struct.pack("<I", len(raw)) + raw

    def _js_cdr(ns: int, vals: list[float]) -> bytes:
        buf = bytearray(b"\x00\x01\x00\x00") + struct.pack("<iI", ns // 10**9, ns % 10**9) + _cdr_s("base")
        if len(buf) % 4:
            buf.extend(b"\x00" * (4 - len(buf) % 4))
        buf.extend(struct.pack("<I", 0))
        if (len(buf) - 4) % 8:
            buf.extend(b"\x00" * (8 - (len(buf) - 4) % 8))
        buf.extend(struct.pack("<I", len(vals)))
        if (len(buf) - 4) % 8:
            buf.extend(b"\x00" * (8 - (len(buf) - 4) % 8))
        buf.extend(struct.pack(f"<{len(vals)}d", *vals))
        buf.extend(struct.pack("<II", 0, 0))
        return bytes(buf)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        writer = Writer(stream)
        writer.start()
        schema_id = writer.register_schema("sensor_msgs/msg/JointState", "ros2msg", js_schema)
        state_cid = writer.register_channel("/joint_states", "cdr", schema_id)
        action_cid = writer.register_channel("/action_cmd", "cdr", schema_id)
        for idx in range(frames):
            ns = 1_700_000_000_000_000_000 + idx * 50_000_000
            vals = [offset + idx * 0.1, offset + idx * 0.2]
            writer.add_message(state_cid, log_time=ns, data=_js_cdr(ns, vals), publish_time=ns)
            writer.add_message(action_cid, log_time=ns, data=_js_cdr(ns, [v + 0.05 for v in vals]), publish_time=ns)
        writer.finish()


def test_two_level_nested_mcap_batch_detect_probe_load_and_sort(tmp_path: Path) -> None:
    batch = tmp_path / "v2_h264_420_crf23"
    for ep_name, off in (("ep10_end", 10.0), ("ep2_mid", 2.0), ("ep1_start", 1.0)):
        ep_dir = batch / ep_name
        ep_dir.mkdir(parents=True)
        (ep_dir / "metadata.json").write_text('{"episode": true}', encoding="utf-8")
        rec_dir = ep_dir / "recording"
        _write_minimal_mcap(rec_dir / "recording_0.mcap", offset=off, frames=6)
        (rec_dir / "metadata.yaml").write_text("rosbag2_bagfile_information: {}", encoding="utf-8")

    # Both the batch root (2-level) and an individual episode dir (1-level) detect as MCAP
    assert detect_local_format(batch) == "mcap"
    assert detect_local_format(batch / "ep1_start") == "mcap"

    files = discover_mcap_files(batch)
    assert [p.relative_to(batch).as_posix() for p in files] == [
        "ep1_start/recording/recording_0.mcap",
        "ep2_mid/recording/recording_0.mcap",
        "ep10_end/recording/recording_0.mcap",
    ]

    probe = probe_mcap(batch)
    assert probe["format_kind"] == "mcap"
    assert probe["layout"] == "mcap_dir"
    assert probe["episode_count"] == 3

    ds = load_mcap_dataset(batch, probe["suggested_mapping"])
    assert len(ds["episodes"]) == 3
    assert ds["episodes"][0]["state"].shape == (6, 2)
    assert ds["episodes"][0]["state"][0, 0] == pytest.approx(1.0)
    assert ds["episodes"][2]["state"][0, 0] == pytest.approx(10.0)

    # Local directory badge sniffs 2-level nested MCAP; shallow NAS mode stays bounded
    assert _sniff_dir_badge_uncached(batch, shallow=False) == "mcap"
    assert _sniff_dir_badge_uncached(batch, shallow=True) is None


def test_mixed_one_and_two_level_mcap_batch_discovery(tmp_path: Path) -> None:
    batch = tmp_path / "mixed_depth_mcap"
    (batch / "ep01").mkdir(parents=True)
    (batch / "ep01" / "ep01.mcap").write_bytes(b"\x89MCAP0\r\n")
    (batch / "ep02" / "recording").mkdir(parents=True)
    (batch / "ep02" / "recording" / "recording_0.mcap").write_bytes(b"\x89MCAP0\r\n")

    assert detect_local_format(batch) == "mcap"
    found = discover_mcap_files(batch)
    assert [p.relative_to(batch).as_posix() for p in found] == [
        "ep01/ep01.mcap",
        "ep02/recording/recording_0.mcap",
    ]


def test_three_level_multi_batch_root_and_mixed_format_guards(tmp_path: Path) -> None:
    # 3-level root containing two 2-level MCAP batches (must NOT collapse into one dataset)
    top = tmp_path / "all_batches"
    for batch_name in ("raw", "v2_h264"):
        for i in range(1, 3):
            rec = top / batch_name / f"ep{i:02d}" / "recording"
            rec.mkdir(parents=True)
            (rec / "recording_0.mcap").write_bytes(b"\x89MCAP0\r\n")
            (top / batch_name / f"ep{i:02d}" / "metadata.json").write_text("{}", encoding="utf-8")
            # Ignored auxiliary dir inside an episode folder should not break batch grouping
            logs = top / batch_name / f"ep{i:02d}" / "logs"
            logs.mkdir(parents=True)
            (logs / "collector.log").write_text("ok", encoding="utf-8")

    with pytest.raises(ValueError, match="未识别到"):
        detect_local_format(top)
    assert _sniff_dir_badge_uncached(top, shallow=False) is None

    disc = discover_datasets(top)
    assert disc["total"] == 2
    assert disc["counts_by_format"] == {"mcap": 2}
    by_rel = {item["rel_path"]: item for item in disc["items"]}
    assert by_rel["raw"]["version"] == "nested" and by_rel["raw"]["episode_count"] == 2
    assert by_rel["v2_h264"]["version"] == "nested" and by_rel["v2_h264"]["episode_count"] == 2

    # Mixed root containing both a 2-level MCAP episode and a LeRobot dataset must NOT be tagged as MCAP
    mixed = tmp_path / "mixed_formats_root"
    (mixed / "ep01" / "recording").mkdir(parents=True)
    (mixed / "ep01" / "recording" / "recording_0.mcap").write_bytes(b"\x89MCAP0\r\n")
    lr_meta = mixed / "lr_batch" / "run_a" / "meta"
    lr_meta.mkdir(parents=True)
    (lr_meta / "info.json").write_text(
        json.dumps({"codebase_version": "v3.0", "total_episodes": 4}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="未识别到"):
        detect_local_format(mixed)
    assert _sniff_dir_badge_uncached(mixed, shallow=False) is None

    disc_mixed = discover_datasets(mixed)
    assert disc_mixed["total"] == 2
    assert disc_mixed["counts_by_format"] == {"mcap": 1, "lerobot": 1}
