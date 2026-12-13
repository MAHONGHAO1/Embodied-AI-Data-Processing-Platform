"""Automated scale & streaming batching regression tests for RoboData v2.4.1 (5,000-episode multi-camera benchmark)."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import robodata.studio.deep_scan as deep_scan_mod
from robodata.studio.deep_scan import _compute_sse_batch_stride, start_stage2_scan
from robodata.studio.engine import StudioManager
from robodata.studio.engine_loaders import _probe_video_headers_bounded, scan_lerobot_shards
from robodata.studio.shard_worker import scan_shard_summary_worker


def _make_mini_mp4(path: Path, frames: int = 8) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=30)
        stream.width = 48
        stream.height = 36
        stream.pix_fmt = "yuv420p"
        for idx in range(frames):
            rgb = np.full((36, 48, 3), 50 + (idx * 9) % 120, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)


def _create_5000ep_dataset(root: Path, *, num_episodes: int = 5000, frames_per_ep: int = 24, num_shards: int = 8) -> None:
    fps = 30
    dof = 6
    cams = ["observation.images.top", "observation.images.wrist"]
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)

    # Create 10 unique video files (> 8 threshold so bounded parallel header pool is exercised)
    video_files = 5
    for cam in cams:
        for vf in range(video_files):
            _make_mini_mp4(root / "videos" / cam / "chunk-000" / f"file-{vf:03d}.mp4", frames=8)

    pq.write_table(
        pa.table({"task_index": [0], "task": ["pick block"]}),
        root / "meta" / "tasks.parquet",
    )

    eps_per_shard = (num_episodes + num_shards - 1) // num_shards
    meta_cols: dict[str, list[Any]] = {
        "episode_index": [],
        "length": [],
        "tasks": [],
        "data/chunk_index": [],
        "data/file_index": [],
    }
    for cam in cams:
        meta_cols[f"videos/{cam}/chunk_index"] = []
        meta_cols[f"videos/{cam}/file_index"] = []
        meta_cols[f"videos/{cam}/from_timestamp"] = []
        meta_cols[f"videos/{cam}/to_timestamp"] = []

    t_ep = np.arange(frames_per_ep, dtype=np.float64) / fps
    wave = np.sin(np.linspace(0.0, 1.8, frames_per_ep, dtype=np.float32))[:, None]
    ep_mat = np.repeat(wave, dof, axis=1)

    for shard_i in range(num_shards):
        s_ep = shard_i * eps_per_shard
        e_ep = min(num_episodes, s_ep + eps_per_shard)
        if s_ep >= e_ep:
            break
        cnt = e_ep - s_ep
        ep_col = np.repeat(np.arange(s_ep, e_ep, dtype=np.int64), frames_per_ep)
        fr_col = np.tile(np.arange(frames_per_ep, dtype=np.int64), cnt)
        ts_col = np.tile(t_ep, cnt)
        st_mat = np.tile(ep_mat, (cnt, 1))
        ac_mat = st_mat + np.float32(0.02)

        vec_t = pa.list_(pa.float32(), dof)
        st_arr = pa.FixedSizeListArray.from_arrays(pa.array(st_mat.reshape(-1), type=pa.float32()), dof).cast(vec_t)
        ac_arr = pa.FixedSizeListArray.from_arrays(pa.array(ac_mat.reshape(-1), type=pa.float32()), dof).cast(vec_t)
        # Include an extra dummy column to ensure column-projected Parquet reading skips unused columns
        extra_col = pa.array(np.zeros(cnt * frames_per_ep, dtype=np.int32))
        tbl = pa.Table.from_arrays(
            [pa.array(ep_col), pa.array(fr_col), pa.array(ts_col), st_arr, ac_arr, extra_col],
            names=["episode_index", "frame_index", "timestamp", "observation.state", "action", "extra_unused_payload"],
        )
        pq.write_table(tbl, root / "data" / "chunk-000" / f"file-{shard_i:03d}.parquet")

        for eid in range(s_ep, e_ep):
            vf = eid % video_files
            meta_cols["episode_index"].append(eid)
            meta_cols["length"].append(frames_per_ep)
            meta_cols["tasks"].append(["pick block"])
            meta_cols["data/chunk_index"].append(0)
            meta_cols["data/file_index"].append(shard_i)
            for cam in cams:
                meta_cols[f"videos/{cam}/chunk_index"].append(0)
                meta_cols[f"videos/{cam}/file_index"].append(vf)
                meta_cols[f"videos/{cam}/from_timestamp"].append(0.0)
                meta_cols[f"videos/{cam}/to_timestamp"].append(round(frames_per_ep / fps, 4))

    pq.write_table(pa.table(meta_cols), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    names = [f"joint_{i}" for i in range(dof)]
    info = {
        "codebase_version": "v3.0",
        "robot_type": "so101",
        "fps": fps,
        "total_episodes": num_episodes,
        "total_frames": num_episodes * frames_per_ep,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [dof], "names": names},
            "action": {"dtype": "float32", "shape": [dof], "names": names},
            cams[0]: {"dtype": "video", "shape": [36, 48, 3]},
            cams[1]: {"dtype": "video", "shape": [36, 48, 3]},
        },
    }
    import json

    (root / "meta" / "info.json").write_text(json.dumps(info), encoding="utf-8")


def test_5000_episode_stage1_parallel_open_and_batched_stage2_sse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ds_root = tmp_path / "lerobot_5000"
    _create_5000ep_dataset(ds_root, num_episodes=5000, frames_per_ep=24, num_shards=8)

    mgr = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        demo_cache_root=tmp_path / "demos",
        mapping_cache_root=tmp_path / "mappings",
    )
    t0 = time.perf_counter()
    session = mgr.open_dataset(kind="local", path=str(ds_root), start_deep_scan=False)
    elapsed_s = time.perf_counter() - t0

    assert len(session.episodes) == 5000
    assert list(session.episodes.keys()) == list(range(5000))
    # Allow slack for Python coverage.py line-tracing & 2-core shared cloud CI runners;
    # scripts/bench_5000ep_scale.py enforces the strict un-instrumented < 3.0s SLA.
    assert elapsed_s < 12.0, f"5,000-episode Stage-1 open took {elapsed_s:.2f}s"

    insights = session.insights()
    assert insights["task_balance"]["unique_tasks"] == 1

    # Verify Stage-2 SSE batching bounds 5,000 episodes to <= 50 intermediate broadcasts
    assert _compute_sse_batch_stride(8) == 1
    assert _compute_sse_batch_stride(5000) == 125

    events: list[tuple[str, dict[str, Any]]] = []
    orig_broadcast = session.broadcast
    session.broadcast = lambda ev, payload: (events.append((ev, payload)), orig_broadcast(ev, payload))  # type: ignore[method-assign, assignment]

    monkeypatch.setattr(
        deep_scan_mod,
        "inspect_video_deep_fast",
        lambda *a, **kw: {
            "frame_count": 24,
            "issues": [],
            "blackout_frames": [],
            "freeze_runs": [],
            "blur_frames": [],
            "exposure_frames": [],
            "occlusion_frames": [],
            "sharpness_median": 20.0,
        },
    )
    session.deep_scan_status = "running"
    session.deep_scan_completed = 0
    session.deep_scan_total = 5000
    start_stage2_scan(session, list(range(5000)))

    deadline = time.perf_counter() + 15.0
    while session.deep_scan_status != "completed" and time.perf_counter() < deadline:
        time.sleep(0.02)

    assert session.deep_scan_status == "completed"
    updates = [payload for ev, payload in events if ev == "episode_update"]
    assert 1 <= len(updates) <= 50, f"Expected <= 50 batched SSE updates, got {len(updates)}"
    delivered_ids = [ep["episode_index"] for u in updates for ep in u["episodes"]]
    assert len(delivered_ids) == 5000
    assert set(delivered_ids) == set(range(5000))
    assert any(ev == "scan_complete" for ev, _ in events)


def test_parallel_header_probe_handles_missing_and_corrupt_files(tmp_path: Path) -> None:
    good = tmp_path / "good.mp4"
    _make_mini_mp4(good, frames=4)
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"not-an-mp4")
    paths = [good, corrupt, *[tmp_path / f"missing_{i}.mp4" for i in range(8)]]
    assert len(paths) == 10  # > 8 triggers bounded thread pool

    res = _probe_video_headers_bounded(paths, fps=30.0)
    assert res[good]["missing"] is False
    assert res[good]["width"] == 48
    assert res[corrupt]["codec"] == "error"
    assert res[paths[-1]]["missing"] is True
    assert isinstance(scan_lerobot_shards, object)


def test_shard_worker_direct_in_process_and_missing_cam_penalty(tmp_path: Path) -> None:
    ds_root = tmp_path / "mini_lerobot"
    _create_5000ep_dataset(ds_root, num_episodes=4, frames_per_ep=16, num_shards=1)
    shard_file = ds_root / "data" / "chunk-000" / "file-000.parquet"
    summary, motion, shard_name = scan_shard_summary_worker({
        "shard_path": str(shard_file),
        "ep_list": [0, 1],
        "mini_meta": {
            "tasks": {0: {"task": "pick block"}},
            "episodes": {0: {"length": 16, "task_index": 0}, 1: {"length": 16}},
        },
        "ep_cam_names": {0: {"observation.images.top": "file-000.mp4"}, 1: {"observation.images.top": "missing.mp4"}},
        "missing_cams_by_ep": {0: [], 1: ["observation.images.top"]},
        "fps": 30.0,
        "feature_names": [f"joint_{i}" for i in range(6)],
        "inspect_profile": "balanced",
        "idle_trim_sensitivity": "normal",
        "robot_profile": "auto",
    })
    assert shard_name == "file-000.parquet"
    assert summary[0]["task"] == "pick block"
    assert summary[0]["grade"] == "good"
    assert motion[0] is True
    assert any(i["rule"] == "video_decode" for i in summary[1]["issues"])
    assert summary[1]["grade"] == "error"


def test_redteam_audit_regressions_task_parity_binary_gripper_and_dc_offset() -> None:
    from robodata.studio.physics_qc import (
        analyze_episode_physics_qc,
        compute_sparc_and_ldj,
        detect_state_action_lag_and_stall,
    )
    from robodata.studio.shard_worker import _extract_task_fast

    # 1. Nullable Parquet float task_index (1.0) must resolve Task 1 instead of collapsing to Task 0
    mini_meta = {"tasks": {0: {"task": "task_zero"}, 1: {"task": "task_one"}}}
    assert _extract_task_fast(mini_meta, {"task_index": 1.0}) == "task_one"
    assert _extract_task_fast(mini_meta, {"tasks": "custom string task"}) == "custom string task"
    assert _extract_task_fast(mini_meta, {"task_index": True}) == "Robot Demonstration"

    # 2. Binary gripper in action_mat vs continuous encoder in state_mat must match standalone compute_sparc_and_ldj
    t = np.linspace(0.0, 2.0 * np.pi, 60)
    state_mat = np.column_stack([np.sin(t), np.cos(t), np.linspace(0.0, 0.78, 60)])
    action_mat = np.column_stack([np.sin(t), np.cos(t), np.where(t > np.pi, 1.0, 0.0)])
    fnames = ["j0", "j1", "gripper"]
    standalone_sparc = compute_sparc_and_ldj(action_mat, 30.0, feature_names=fnames)
    combined_phys = analyze_episode_physics_qc(state_mat, action_mat, 30.0, feature_names=fnames)
    assert combined_phys["smoothness"]["sparc_score"] == standalone_sparc["sparc_score"]
    assert combined_phys["smoothness"]["ldj_score"] == standalone_sparc["ldj_score"]

    # 3. Large DC offset (2048 +/- 0.05 ticks) must not suffer float64 cancellation in action-space & lag detection
    dc_cmd = 2048.0 + 0.05 * np.column_stack([np.sin(t), np.cos(t)])
    dc_meas = np.vstack([np.repeat(dc_cmd[:1], 4, axis=0), dc_cmd[:-4]])
    dc_lag = detect_state_action_lag_and_stall(dc_meas, dc_cmd, 30.0)
    assert dc_lag["action_space"] == "position"
    assert dc_lag["lag_flagged"] is True
    assert dc_lag["lag_frames"] == 4


def test_shard_worker_arrow_offset_list_and_noncontiguous_spans() -> None:
    from robodata.studio.shard_worker import arrow_vector_column_to_2d_fast, build_shard_slice_map_fast

    # Sliced FixedSizeListArray (combined.offset > 0)
    flat_vals = pa.array(np.arange(18, dtype=np.float32))
    fsl = pa.FixedSizeListArray.from_arrays(flat_vals, 3).slice(2, 4)
    mat_fsl = arrow_vector_column_to_2d_fast(pa.chunked_array([fsl]))
    assert isinstance(mat_fsl, np.ndarray) and mat_fsl.shape == (4, 3)
    assert float(mat_fsl[0, 0]) == 6.0

    # Uniform variable-length ListArray
    var_list = pa.array([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]], type=pa.list_(pa.float32()))
    mat_var = arrow_vector_column_to_2d_fast(pa.chunked_array([var_list]))
    assert isinstance(mat_var, np.ndarray) and mat_var.shape == (3, 2)

    # Empty & non-contiguous & NaN episode_index spans
    assert arrow_vector_column_to_2d_fast(pa.chunked_array([], type=pa.list_(pa.float32()))).shape == (0, 0)
    assert build_shard_slice_map_fast(None, [0]) == {}
    spans = build_shard_slice_map_fast(np.array([0, 0, 1, 0]), [0, 1])
    assert isinstance(spans[0], np.ndarray) and spans[0].tolist() == [0, 1, 3]
    nan_spans = build_shard_slice_map_fast(np.array([0.0, np.nan, 0.0]), [0])
    assert nan_spans[0].tolist() == [0, 2]


def test_studio_spatial_sse_video_security_and_semantic_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from robodata.studio.vlm_engine import semantic_search_episodes
    from robodata.web import create_app

    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    ds_root = tmp_path / "mini_ds"
    _create_5000ep_dataset(ds_root, num_episodes=4, frames_per_ep=24, num_shards=1)

    client = TestClient(create_app())
    opened = client.post("/api/studio/open", json={"kind": "local", "path": str(ds_root)}).json()
    sid = opened["session_id"]

    # SSE stream returns scan_complete or sync cleanly
    with client.stream("GET", f"/api/studio/sessions/{sid}/events") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "event:" in body

    # Apply trim + spike_repairs + lag_shifts, then query 3D trajectory & colormap JPEG (twice for LRU cache hit)
    client.patch(
        f"/api/studio/sessions/{sid}/curation",
        json={
            "trims": {"0": [2, 20]},
            "lag_shifts": {"0": 1},
            "spike_repairs": {"0": [{"column": "action", "frame": 5, "dims": [0]}]},
        },
    )
    t3d = client.get(f"/api/studio/sessions/{sid}/episodes/0/trajectory3d?dims=0,1,2&source=action")
    assert t3d.status_code == 200 and t3d.json()["total_frames"] == 19
    assert client.get(f"/api/studio/sessions/{sid}/episodes/0/trajectory3d?dims=bad").status_code == 422
    assert client.get(f"/api/studio/sessions/{sid}/episodes/999/trajectory3d").status_code == 404
    assert client.get("/api/studio/sessions/no-such-session/episodes/0/trajectory3d").status_code == 404

    cm1 = client.get(f"/api/studio/sessions/{sid}/episodes/0/frame-colormap?camera=observation.images.top&frame=2&colormap=turbo")
    cm2 = client.get(f"/api/studio/sessions/{sid}/episodes/0/frame-colormap?camera=observation.images.top&frame=2&colormap=turbo")
    assert cm1.status_code == 200 and cm2.status_code == 200 and cm1.headers["content-type"] == "image/jpeg"

    # Video stream 200, frame fallback 200, missing camera 404, and out-of-root TOCTOU defense 403
    v_ok = client.get(f"/api/studio/sessions/{sid}/videos/0/observation.images.top")
    assert v_ok.status_code == 200
    vf_ok = client.get(f"/api/studio/sessions/{sid}/video-frame/0/observation.images.top/1")
    assert vf_ok.status_code == 200
    assert client.get(f"/api/studio/sessions/{sid}/videos/0/no_such_cam").status_code == 404

    from robodata.studio.engine import get_studio_manager

    outside_mp4 = tmp_path / "outside.mp4"
    _make_mini_mp4(outside_mp4, frames=4)
    sess_obj = get_studio_manager().get_session(sid)
    sess_obj.episodes_cache[0]["camera_paths"]["observation.images.top"] = outside_mp4
    assert client.get(f"/api/studio/sessions/{sid}/videos/0/observation.images.top").status_code == 403

    # Catalog endpoints (empty list + 404 on missing asset/folder)
    assert client.get("/api/studio/catalog").status_code == 200
    assert client.post("/api/studio/catalog/scan", json={"root_path": str(tmp_path / "nope")}).status_code == 404
    assert client.patch("/api/studio/catalog/missing-id/tags", json={"tags": ["clean"]}).status_code == 404
    assert client.delete("/api/studio/catalog/missing-id").status_code == 404

    # Bilingual semantic search across all concept buckets
    rich_eps = [
        {
            "episode_index": 0,
            "task": "pick red mug",
            "row_count": 50,
            "score": 52,
            "grade": "error",
            "issues": [{"rule": "video_frame_count", "severity": "error", "message": "tail mismatch", "frame_index": 45, "evidence": {"actual_frames": 45}}],
            "metrics": {
                "head_tail_idle_flagged": True,
                "idle_ratio": 0.4,
                "suggested_trim_in": 8,
                "high_action_jerk_flagged": True,
                "jerk_index": 0.9,
                "jerk_peak_frames": [14],
                "spike_frames": [22],
                "gripper_chatter_flagged": True,
                "gripper_reversals": 9,
                "camera_blackout_frames": [30],
                "camera_freeze_runs": [],
                "min_stream_frames": 45,
            },
        },
        {
            "episode_index": 1,
            "task": "place green block",
            "row_count": 40,
            "score": 98,
            "grade": "good",
            "issues": [],
            "metrics": {},
        },
    ]
    for query in ("#0 idle jerk spike gripper blackout tail failure", "high score block", "video_frame_count"):
        hits = semantic_search_episodes(query=query, episodes=rich_eps, recipe={"decisions": {"0": "drop"}})
        assert hits["total_matches"] >= 1


def test_pinned_aloha_and_hdf5_adapter_detect_and_preflight(tmp_path: Path) -> None:
    import json

    from robodata.adapters.builtin.aloha import adapter as aloha_adapter
    from robodata.adapters.builtin.hdf5 import adapter as hdf5_adapter
    from robodata.aloha import ALOHA_CAMERAS, ALOHA_MANIFEST_NAME, ALOHA_REPO_ID, ALOHA_REVISION

    # ALOHA adapter validation chain
    assert aloha_adapter.detect(tmp_path / "missing").supported is False
    d = tmp_path / "aloha_cand"
    d.mkdir()
    assert aloha_adapter.detect(d).supported is False
    (d / "meta").mkdir()
    (d / "meta" / "info.json").write_text("{bad", encoding="utf-8")
    assert aloha_adapter.detect(d).supported is False
    (d / "meta" / "info.json").write_text(json.dumps({"codebase_version": "v2.1"}), encoding="utf-8")
    assert aloha_adapter.detect(d).supported is False

    valid_info = {
        "codebase_version": "v3.0",
        "fps": 50,
        "features": {c: {"dtype": "video"} for c in ALOHA_CAMERAS},
    }
    (d / "meta" / "info.json").write_text(json.dumps(valid_info), encoding="utf-8")
    assert aloha_adapter.detect(d).supported is False
    (d / "data").mkdir()
    (d / "data" / "f.parquet").write_bytes(b"PAR1")
    assert aloha_adapter.detect(d).supported is False
    (d / "videos").mkdir()
    (d / "videos" / "v.mp4").write_bytes(b"0000")
    assert aloha_adapter.detect(d).supported is False
    (d / ALOHA_MANIFEST_NAME).write_text(
        json.dumps({"source": {"repo_id": ALOHA_REPO_ID, "revision": ALOHA_REVISION}}),
        encoding="utf-8",
    )
    assert aloha_adapter.detect(d).supported is True
    assert aloha_adapter.preflight(d).supported is True

    # HDF5 adapter validation chain + test_label fault-copy path
    assert hdf5_adapter.detect(tmp_path / "missing.hdf5").supported is False
    txt = tmp_path / "wrong.txt"
    txt.write_text("hi", encoding="utf-8")
    assert hdf5_adapter.detect(txt).supported is False
    h5 = tmp_path / "fault.hdf5"
    h5.write_bytes(b"synthetic-hdf5-bytes")
    assert hdf5_adapter.detect(h5).supported is False
    assert hdf5_adapter.preflight(h5).supported is False
    assert hdf5_adapter.detect(h5, test_label="injected-fault").supported is True
    raw_dir = tmp_path / "raw_h5"
    raw_dir.mkdir()
    prep = hdf5_adapter.prepare({"input_path": str(h5), "test_label": "injected-fault", "label": "b1"}, raw_dir, tmp_path / "mg")
    assert len(prep.files) == 1
