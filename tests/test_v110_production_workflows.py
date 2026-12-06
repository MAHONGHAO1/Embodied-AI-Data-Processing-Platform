"""Production workflow tests for RoboData Studio v1.1.0:
- Visual task relabeling & batch find/replace
- Long-horizon subtask segmentation (`split_episodes` & `dense_task_index`)
- Full meta/stats.json recomputation (q01/q99, RGB stats & zero-variance NaN warning)
- Min-frames guard & Train/Val split
- Multi-dataset safe merge curing LeRobot #5576 (time_base) / #3177 (float drift) / #2326 (camera remap)
- Strict FPS & DoF mismatch blocking + CLI `robodata merge` + FastAPI endpoints
"""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path

import av
from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from robodata.cli import main as cli_main
from robodata.studio.curation import verify_exported_timestamps
from robodata.studio.engine import StudioManager
from robodata.studio.merge import merge_lerobot_datasets, probe_merge_sources
from robodata.web import create_app


def _make_synthetic_lerobot_v3(
    root: Path,
    *,
    fps: int = 20,
    n_episodes: int = 2,
    frames_per_ep: int = 40,
    state_dim: int = 4,
    action_dim: int = 4,
    camera_key: str = "observation.images.cam_high",
    width: int = 160,
    height: int = 120,
    time_base_denom: int | None = None,
    task_text: str = "pick red cub",
    zero_var_last_dim: bool = False,
) -> Path:
    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "videos" / camera_key / "chunk-000").mkdir(parents=True, exist_ok=True)

    mp4_path = root / "videos" / camera_key / "chunk-000" / "file-000.mp4"
    total_frames = n_episodes * frames_per_ep
    with av.open(str(mp4_path), mode="w") as container:
        stream = container.add_stream("h264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "ultrafast", "crf": "23", "g": str(fps)}
        if time_base_denom is not None:
            stream.codec_context.time_base = Fraction(1, time_base_denom)
            pts_step = max(1, int(round(time_base_denom / fps)))
        else:
            pts_step = 1
        for f_idx in range(total_frames):
            img = np.zeros((height, width, 3), dtype=np.uint8)
            img[:, :, 0] = (f_idx * 7) % 255
            img[:, :, 1] = 80
            img[:, :, 2] = 160
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            frame.pts = f_idx * pts_step
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)

    all_ep, all_fi, all_idx, all_ts, all_tidx = [], [], [], [], []
    all_state, all_action = [], []
    ep_rows = []
    cursor = 0

    for ep in range(n_episodes):
        for f in range(frames_per_ep):
            t = f / float(fps)
            s_vec = [round(float(np.sin(t + d + ep)), 4) for d in range(state_dim)]
            a_vec = [round(float(np.cos(t + d + ep)), 4) for d in range(action_dim)]
            if zero_var_last_dim and state_dim > 0:
                s_vec[-1] = 1.0
            all_ep.append(ep)
            all_fi.append(f)
            all_idx.append(cursor + f)
            all_ts.append(round(t, 6))
            all_tidx.append(0)
            all_state.append(s_vec)
            all_action.append(a_vec)
        ep_rows.append({
            "episode_index": ep,
            "tasks": [task_text],
            "length": frames_per_ep,
            "dataset_from_index": cursor,
            "dataset_to_index": cursor + frames_per_ep,
            "data/chunk_index": 0,
            "data/file_index": 0,
            f"videos/{camera_key}/chunk_index": 0,
            f"videos/{camera_key}/file_index": 0,
            f"videos/{camera_key}/from_timestamp": round(cursor / float(fps), 6),
            f"videos/{camera_key}/to_timestamp": round((cursor + frames_per_ep) / float(fps), 6),
        })
        cursor += frames_per_ep

    pq.write_table(
        pa.table({
            "episode_index": pa.array(all_ep, type=pa.int64()),
            "frame_index": pa.array(all_fi, type=pa.int64()),
            "index": pa.array(all_idx, type=pa.int64()),
            "timestamp": pa.array(all_ts, type=pa.float32()),
            "task_index": pa.array(all_tidx, type=pa.int64()),
            "observation.state": pa.array(all_state, type=pa.list_(pa.float32())),
            "action": pa.array(all_action, type=pa.list_(pa.float32())),
        }),
        root / "data" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(pa.Table.from_pylist(ep_rows), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    pq.write_table(pa.Table.from_pylist([{"task_index": 0, "task": task_text}]), root / "meta" / "tasks.parquet")

    info = {
        "codebase_version": "v3.0",
        "robot_type": "so100_test",
        "total_episodes": n_episodes,
        "total_frames": total_frames,
        "total_tasks": 1,
        "chunks_size": 1000,
        "fps": fps,
        "splits": {"train": f"0:{n_episodes}"},
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [state_dim], "names": [f"j{i}" for i in range(state_dim)]},
            "action": {"dtype": "float32", "shape": [action_dim], "names": [f"a{i}" for i in range(action_dim)]},
            "timestamp": {"dtype": "float32", "shape": [1]},
            "frame_index": {"dtype": "int64", "shape": [1]},
            "episode_index": {"dtype": "int64", "shape": [1]},
            "index": {"dtype": "int64", "shape": [1]},
            "task_index": {"dtype": "int64", "shape": [1]},
            camera_key: {
                "dtype": "video",
                "shape": [height, width, 3],
                "names": ["height", "width", "channels"],
                "info": {"video.fps": fps, "video.codec": "h264"},
            },
        },
    }
    (root / "meta" / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return root


def test_relabel_subtask_dual_modes_stats_json_and_min_frames(tmp_path: Path) -> None:
    src = _make_synthetic_lerobot_v3(
        tmp_path / "src_ds",
        n_episodes=2,
        frames_per_ep=60,
        task_text="pick red cub",
        zero_var_last_dim=True,
    )
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes")
    sess = mgr.open_dataset(kind="local", path=str(src), start_deep_scan=False)
    sid = sess.session_id

    # 1. Batch find/replace typo ("cub" -> "cube")
    res_batch = mgr.batch_action(sid, action="relabel_tasks", find_text="cub", replace_text="cube")
    assert res_batch["affected"] == 2
    assert res_batch["recipe"]["task_overrides"]["0"] == "pick red cube"

    # 2. Split episode #0 (60 frames) into 3 subtasks: [0..19], [20..39], [40..59]
    mgr.update_curation(
        sid,
        segments={
            "0": [
                {"start": 0, "end": 19, "task": "reach and grasp"},
                {"start": 20, "end": 39, "task": "pour water"},
                {"start": 40, "end": 59, "task": "place back"},
            ]
        },
    )

    # 3. Verify min_frames strict block when segment (20f) < 25f
    with pytest.raises(ValueError, match="min_frames=25"):
        mgr.export_session(
            sid,
            output_dir=tmp_path / "out_blocked",
            mode="logical",
            subtask_mode="split_episodes",
            min_frames=25,
            skip_short=False,
        )
    assert not (tmp_path / "out_blocked").exists()

    # 4. Export Mode A: split_episodes + val_ratio=0.25 -> 3 child eps from #0 + 1 ep from #1 = 4 episodes
    out_split = tmp_path / "out_split"
    exp_split = mgr.export_session(
        sid,
        output_dir=out_split,
        mode="logical",
        subtask_mode="split_episodes",
        min_frames=16,
        val_ratio=0.25,
    )
    assert exp_split["episodes_exported"] == 4
    assert exp_split["frames_exported"] == 120
    assert exp_split["splits"] == {"train": "0:3", "val": "3:4"}
    assert exp_split["timestamp_verification"]["ok"] is True
    # Zero-variance last channel j3 must trigger NaN warning!
    assert any(w["kind"] == "zero_variance_state" and "j3" in w["channels"] for w in exp_split["stats_warnings"])

    # Verify meta/stats.json schema (min/max/mean/std/q01/q99/count + camera RGB (3,1,1))
    stats = json.loads((out_split / "meta" / "stats.json").read_text(encoding="utf-8"))
    for key in ("min", "max", "mean", "std", "q01", "q99", "count"):
        assert key in stats["observation.state"]
        assert key in stats["action"]
    assert len(stats["observation.images.cam_high"]["mean"]) == 3

    tasks_df = pd.read_parquet(out_split / "meta" / "tasks.parquet")
    assert "task_index" in tasks_df.columns
    task_texts = {str(t) for t in tasks_df.index.tolist()}
    assert task_texts == {"reach and grasp", "pour water", "place back", "pick red cube"}
    assert int(tasks_df.loc["reach and grasp", "task_index"]) == 0

    # 5. Export Mode B: dense_task_index -> keeps 2 continuous episodes, ep #0 switches task_index 0->1->2 per frame!
    out_dense = tmp_path / "out_dense"
    exp_dense = mgr.export_session(
        sid,
        output_dir=out_dense,
        mode="logical",
        subtask_mode="dense_task_index",
        min_frames=16,
    )
    assert exp_dense["episodes_exported"] == 2
    data_dense = pq.read_table(out_dense / "data" / "chunk-000" / "file-000.parquet")
    ep0_mask = data_dense["episode_index"].to_numpy() == 0
    ep0_tidx = data_dense["task_index"].to_numpy()[ep0_mask]
    assert len(ep0_tidx) == 60
    assert set(ep0_tidx[:20].tolist()) == {0}
    assert set(ep0_tidx[20:40].tolist()) == {1}
    assert set(ep0_tidx[40:60].tolist()) == {2}


def test_merge_heterogeneous_timebase_and_camera_remap_dual_modes(tmp_path: Path) -> None:
    # Dataset A: time_base 1/15360, 160x120, cam_high
    ds_a = _make_synthetic_lerobot_v3(
        tmp_path / "day1_am",
        fps=20,
        n_episodes=2,
        frames_per_ep=30,
        camera_key="observation.images.cam_high",
        width=160,
        height=120,
        time_base_denom=15360,
        task_text="day1 pick",
    )
    # Dataset B: time_base 1/90000, 128x96, cam_top (different name + time_base + resolution!)
    ds_b = _make_synthetic_lerobot_v3(
        tmp_path / "day2_pm",
        fps=20,
        n_episodes=2,
        frames_per_ep=25,
        camera_key="observation.images.cam_top",
        width=128,
        height=96,
        time_base_denom=90000,
        task_text="day2 place",
    )

    probe = probe_merge_sources([ds_a, ds_b])
    assert probe["can_merge"] is True
    assert probe["suggested_camera_remaps"]["1"]["observation.images.cam_top"] == "observation.images.cam_high"

    # 1. Safe Sharded Mode (~0.2s, separate MP4 shards -> zero #5576 time_base collision!)
    out_sharded = tmp_path / "merged_sharded"
    res_s = merge_lerobot_datasets(
        [ds_a, ds_b],
        output_dir=out_sharded,
        mode="safe_sharded",
        camera_remaps={1: {"observation.images.cam_top": "observation.images.cam_high"}},
        val_ratio=0.25,
    )
    assert res_s["episodes_merged"] == 4
    assert res_s["frames_merged"] == 110
    assert res_s["timestamp_verification"]["ok"] is True
    assert (out_sharded / "meta" / "stats.json").is_file()
    # Two distinct hardlinked shards preserved -> zero heterogeneous concat!
    cam_files = sorted((out_sharded / "videos" / "observation.images.cam_high" / "chunk-000").glob("file-*.mp4"))
    assert len(cam_files) == 2

    # Reload merged dataset back in StudioManager to guarantee 100% compatibility
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes_reload")
    reopened = mgr.open_dataset(kind="local", path=str(out_sharded), start_deep_scan=False)
    assert len(reopened.episodes) == 4

    # 2. Unified H.264 Re-Encode Mode (normalizes both resolution to 160x120 and single uniform MP4!)
    out_reenc = tmp_path / "merged_reenc"
    res_r = merge_lerobot_datasets(
        [ds_a, ds_b],
        output_dir=out_reenc,
        mode="reencode_h264",
        camera_remaps={1: {"observation.images.cam_top": "observation.images.cam_high"}},
    )
    assert res_r["episodes_merged"] == 4
    assert res_r["frames_merged"] == 110
    assert res_r["timestamp_verification"]["ok"] is True
    reenc_files = sorted((out_reenc / "videos" / "observation.images.cam_high" / "chunk-000").glob("file-*.mp4"))
    assert len(reenc_files) == 1
    with av.open(str(reenc_files[0])) as c:
        st = c.streams.video[0]
        assert st.width == 160 and st.height == 120


def test_merge_blocks_mismatched_fps_and_dof(tmp_path: Path) -> None:
    ds_20 = _make_synthetic_lerobot_v3(tmp_path / "ds20", fps=20, state_dim=4, action_dim=4)
    ds_30 = _make_synthetic_lerobot_v3(tmp_path / "ds30", fps=30, state_dim=4, action_dim=4)
    ds_dof6 = _make_synthetic_lerobot_v3(tmp_path / "ds_dof6", fps=20, state_dim=6, action_dim=6)

    p_fps = probe_merge_sources([ds_20, ds_30])
    assert p_fps["can_merge"] is False
    assert any("帧率" in err for err in p_fps["blocking_errors"])
    with pytest.raises(ValueError, match="帧率"):
        merge_lerobot_datasets([ds_20, ds_30], output_dir=tmp_path / "should_not_exist")
    assert not (tmp_path / "should_not_exist").exists()

    p_dof = probe_merge_sources([ds_20, ds_dof6])
    assert p_dof["can_merge"] is False
    assert any("维度" in err for err in p_dof["blocking_errors"])


def test_cli_merge_and_studio_api_merge(tmp_path: Path) -> None:
    ds_a = _make_synthetic_lerobot_v3(tmp_path / "cli_a", fps=20, n_episodes=1, frames_per_ep=24, camera_key="observation.images.cam_high")
    ds_b = _make_synthetic_lerobot_v3(tmp_path / "cli_b", fps=20, n_episodes=1, frames_per_ep=24, camera_key="observation.images.cam_top")

    cli_out = tmp_path / "cli_merged"
    rc = cli_main([
        "merge",
        str(ds_a),
        str(ds_b),
        "-o",
        str(cli_out),
        "--camera-remap",
        "1:observation.images.cam_top=observation.images.cam_high",
        "--min-frames",
        "16",
        "--val-ratio",
        "0.2",
    ])
    assert rc == 0
    assert (cli_out / "meta" / "stats.json").is_file()
    assert (cli_out / "MERGE_REPORT.json").is_file()

    # FastAPI endpoints
    client = TestClient(create_app())
    r_probe = client.post("/api/studio/merge/probe", json={"sources": [str(ds_a), str(ds_b)]})
    assert r_probe.status_code == 200
    assert r_probe.json()["can_merge"] is True

    api_out = tmp_path / "api_merged"
    r_run = client.post(
        "/api/studio/merge/run",
        json={
            "sources": [str(ds_a), str(ds_b)],
            "output_dir": str(api_out),
            "mode": "safe_sharded",
            "camera_remaps": {"1": {"observation.images.cam_top": "observation.images.cam_high"}},
            "min_frames": 16,
        },
    )
    assert r_run.status_code == 200
    assert r_run.json()["episodes_merged"] == 2
    assert r_run.json()["timestamp_verification"]["ok"] is True

    # Red-team: --probe-only must succeed WITHOUT -o
    assert cli_main(["merge", str(ds_a), str(ds_b), "--probe-only"]) == 0

    # Red-team: invalid non-integer remap key returns clean 422, not 500
    r_bad_key = client.post(
        "/api/studio/merge/run",
        json={
            "sources": [str(ds_a), str(ds_b)],
            "output_dir": str(tmp_path / "bad_key_out"),
            "camera_remaps": {"not_an_int": {"a": "b"}},
        },
    )
    assert r_bad_key.status_code == 422
    assert not (tmp_path / "bad_key_out").exists()


def test_v111_redteam_regressions_tasks_nan_gaps_remaps_and_cleanup(tmp_path: Path) -> None:
    # 1. Official LeRobot v3.0 index-based tasks.parquet with multi-subtask frames survives merge!
    ds_idx = _make_synthetic_lerobot_v3(
        tmp_path / "idx_tasks_a",
        fps=20,
        n_episodes=1,
        frames_per_ep=40,
        camera_key="observation.images.up",
        task_text="phase one",
    )
    # Rewrite meta/tasks.parquet in official index-based format with 2 subtasks
    pd.DataFrame({"task_index": [0, 1]}, index=pd.Index(["phase one", "phase two"])).to_parquet(
        ds_idx / "meta" / "tasks.parquet", index=True
    )
    data_path = ds_idx / "data" / "chunk-000" / "file-000.parquet"
    df_data = pd.read_parquet(data_path)
    df_data.loc[df_data["frame_index"] >= 20, "task_index"] = 1
    df_data.to_parquet(data_path, index=False)

    ds_other_cam = _make_synthetic_lerobot_v3(
        tmp_path / "idx_tasks_b",
        fps=20,
        n_episodes=1,
        frames_per_ep=40,
        camera_key="observation.images.front",
        task_text="other batch task",
    )

    # Positional 1-to-1 fallback must suggest mapping "front" -> "up" even when names don't share keywords
    probe = probe_merge_sources([ds_idx, ds_other_cam])
    assert probe["can_merge"] is True
    assert probe["suggested_camera_remaps"]["1"]["observation.images.front"] == "observation.images.up"

    out_merged = tmp_path / "merged_idx_tasks"
    res_m = merge_lerobot_datasets(
        [ds_idx, ds_other_cam],
        output_dir=out_merged,
        camera_remaps={1: {"observation.images.front": "observation.images.up"}},
    )
    assert res_m["episodes_merged"] == 2
    merged_tasks = pd.read_parquet(out_merged / "meta" / "tasks.parquet")
    assert set(merged_tasks.index.tolist()) == {"phase one", "phase two", "other batch task"}
    merged_df = pd.read_parquet(out_merged / "data" / "chunk-000" / "file-000.parquet")
    ep0_tidx = merged_df.loc[merged_df["episode_index"] == 0, "task_index"].tolist()
    assert len(set(ep0_tidx[:20])) == 1 and len(set(ep0_tidx[20:])) == 1 and ep0_tidx[0] != ep0_tidx[20]

    # 2. Duplicate target camera remap collision must be rejected cleanly with zero leftover dir
    ds_two_cams = _make_synthetic_lerobot_v3(
        tmp_path / "two_cams",
        fps=20,
        n_episodes=1,
        frames_per_ep=30,
        camera_key="observation.images.up",
    )
    with pytest.raises(ValueError, match="同时映射到了同一个目标相机"):
        merge_lerobot_datasets(
            [ds_two_cams, ds_other_cam],
            output_dir=tmp_path / "dup_cam_out",
            camera_remaps={
                1: {
                    "observation.images.front": "observation.images.up",
                    "observation.images.wrist": "observation.images.up",
                }
            },
        )
    assert not (tmp_path / "dup_cam_out").exists()

    # 3. Skip-short filtering out ALL episodes must raise ValueError AND clean up output_dir
    with pytest.raises(ValueError, match="没有保留任何有效轨迹"):
        merge_lerobot_datasets(
            [ds_idx, ds_other_cam],
            output_dir=tmp_path / "all_skipped_out",
            camera_remaps={1: {"observation.images.front": "observation.images.up"}},
            min_frames=999,
            skip_short=True,
        )
    assert not (tmp_path / "all_skipped_out").exists()

    # 4. Null/ragged state row must raise clean ValueError (not TypeError/500) + clean up
    ds_ragged = _make_synthetic_lerobot_v3(
        tmp_path / "ragged_ds",
        fps=20,
        n_episodes=1,
        frames_per_ep=24,
        camera_key="observation.images.up",
    )
    ragged_pq = ds_ragged / "data" / "chunk-000" / "file-000.parquet"
    tbl_r = pq.read_table(ragged_pq)
    states_py = tbl_r["observation.state"].to_pylist()
    states_py[5] = None
    tbl_r = tbl_r.set_column(
        tbl_r.schema.get_field_index("observation.state"),
        "observation.state",
        pa.array(states_py, type=pa.list_(pa.float32())),
    )
    pq.write_table(tbl_r, ragged_pq)
    with pytest.raises(ValueError, match="observation.state"):
        merge_lerobot_datasets([ds_idx, ds_ragged], output_dir=tmp_path / "ragged_out")
    assert not (tmp_path / "ragged_out").exists()

    # 5. dense_task_index gap fills with preceding segment (no phantom base_task), trims intersect segments,
    #    batch relabel updates segments, and episode_detail returns task_override & segments
    mgr = StudioManager(recipe_cache_root=tmp_path / "recipes_v111")
    sess = mgr.open_dataset(kind="local", path=str(ds_other_cam), start_deep_scan=False)
    sid = sess.session_id
    mgr.update_curation(
        sid,
        trims={"0": [5, 34]},
        segments={
            "0": [
                {"start": 0, "end": 14, "task": "step A old"},
                {"start": 25, "end": 39, "task": "step B old"},
            ]
        },
    )
    mgr.batch_action(sid, action="relabel_tasks", find_text="old", replace_text="new")
    detail = sess.episode_detail(0)
    assert [s["task"] for s in detail["segments"]] == ["step A new", "step B new"]

    out_dense_trim = tmp_path / "out_dense_trim"
    exp = mgr.export_session(
        sid,
        output_dir=out_dense_trim,
        mode="logical",
        subtask_mode="dense_task_index",
        min_frames=10,
    )
    # Trim [5..34] -> 30 frames total!
    assert exp["frames_exported"] == 30
    dt_tasks = pd.read_parquet(out_dense_trim / "meta" / "tasks.parquet")
    # Gap [15..24] must inherit "step A new", NEVER leak phantom "other batch task"
    assert set(dt_tasks.index.tolist()) == {"step A new", "step B new"}
    dt_df = pd.read_parquet(out_dense_trim / "data" / "chunk-000" / "file-000.parquet")
    assert len(dt_df) == 30
    idx_a = int(dt_tasks.loc["step A new", "task_index"])
    idx_b = int(dt_tasks.loc["step B new", "task_index"])
    # Local frames 0..19 (original 5..24, including gap 15..24) -> step A new; 20..29 (orig 25..34) -> step B new
    assert set(dt_df["task_index"].tolist()[:20]) == {idx_a}
    assert set(dt_df["task_index"].tolist()[20:]) == {idx_b}

    # 6. NaN timestamps must be flagged by verify_exported_timestamps
    v_res = verify_exported_timestamps(
        out_dense_trim,
        [
            {
                "episode_index": 0,
                "length": 20,
                "videos/observation.images.front/chunk_index": 0,
                "videos/observation.images.front/file_index": 0,
                "videos/observation.images.front/from_timestamp": float("nan"),
                "videos/observation.images.front/to_timestamp": 1.0,
            }
        ],
        ["observation.images.front"],
        20.0,
    )
    assert v_res["ok"] is False
    assert any("非有限时间戳" in issue for issue in v_res["issues"])
