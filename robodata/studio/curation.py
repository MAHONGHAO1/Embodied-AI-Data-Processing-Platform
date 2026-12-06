"""Non-destructive curation recipe persistence, Before/After summary, and LeRobot v3.0 export.

Zero-source-mutation guarantee:
  - Recipes live under ~/.cache/robodata/studio_recipes/<session_id>.json
  - The user's source dataset directory is opened strictly read-only.
  - Export writes a fresh, self-contained LeRobot v3.0 dataset to a separate target path.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import APP_VERSION, RULE_VERSION, runtime_home


def recipe_path_for(session_id: str, cache_root: Path | None = None) -> Path:
    root = (cache_root or (runtime_home() / "studio_recipes")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{session_id}.json"


def load_recipe(session_id: str, source_root: Path, cache_root: Path | None = None) -> dict[str, Any]:
    path = recipe_path_for(session_id, cache_root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "schema_version": 1,
                    "session_id": session_id,
                    "source_root": str(source_root),
                    "updated_at": data.get("updated_at"),
                    "decisions": {str(k): str(v) for k, v in (data.get("decisions") or {}).items()
                                  if v in {"keep", "drop", "unreviewed"}},
                    "trims": {
                        str(k): [int(v[0]), int(v[1])]
                        for k, v in (data.get("trims") or {}).items()
                        if isinstance(v, list) and len(v) == 2
                    },
                }
        except (OSError, ValueError, TypeError):
            pass
    return {
        "schema_version": 1,
        "session_id": session_id,
        "source_root": str(source_root),
        "updated_at": None,
        "decisions": {},
        "trims": {},
    }


def save_recipe(recipe: dict[str, Any], cache_root: Path | None = None) -> Path:
    path = recipe_path_for(recipe["session_id"], cache_root)
    payload = {
        **recipe,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def compute_before_after_summary(
    episodes: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    repo_or_path: str,
) -> dict[str, Any]:
    """Compute real-time Before/After cleaning summary card and lerobot-edit-dataset command."""
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}

    total_eps = len(episodes)
    total_frames_before = sum(int(ep.get("row_count", 0)) for ep in episodes)
    scores_before = [int(ep.get("score", 100)) for ep in episodes]
    avg_score_before = round(sum(scores_before) / max(1, len(scores_before)), 1)

    kept_eps = 0
    dropped_indices: list[int] = []
    trimmed_episodes = 0
    trimmed_frames = 0
    total_frames_after = 0
    scores_after: list[int] = []
    hard_errors_before = sum(1 for ep in episodes if ep.get("grade") == "error")
    hard_errors_after = 0

    for ep in episodes:
        ep_idx = int(ep["episode_index"])
        key = str(ep_idx)
        decision = decisions.get(key, "unreviewed")
        n_frames = int(ep.get("row_count", 0))
        if decision == "drop":
            dropped_indices.append(ep_idx)
            continue
        kept_eps += 1
        trim = trims.get(key)
        ep_score = int(ep.get("score", 100))
        if trim and n_frames > 0:
            t_in = max(0, min(n_frames - 1, int(trim[0])))
            t_out = max(t_in, min(n_frames - 1, int(trim[1])))
            kept_len = t_out - t_in + 1
            cut = max(0, n_frames - kept_len)
            if cut > 0:
                trimmed_episodes += 1
                trimmed_frames += cut
                # Reclaiming dead-zone frames boosts projected post-clean quality score
                if ep.get("metrics", {}).get("head_tail_idle_flagged"):
                    ep_score = min(100, ep_score + min(18, int(round((cut / max(1, n_frames)) * 40))))
            total_frames_after += kept_len
        else:
            total_frames_after += n_frames
        scores_after.append(ep_score)
        if ep.get("grade") == "error":
            hard_errors_after += 1

    avg_score_after = round(sum(scores_after) / max(1, len(scores_after)), 1) if scores_after else 0.0
    removed_frames = max(0, total_frames_before - total_frames_after)
    frame_savings_pct = round((removed_frames / total_frames_before) * 100.0, 1) if total_frames_before > 0 else 0.0

    dropped_sorted = sorted(dropped_indices)
    if dropped_sorted:
        ep_arg = json.dumps(dropped_sorted)
        cli_command = (
            f'lerobot-edit-dataset --repo_id "{repo_or_path}" '
            f'--operation.type delete_episodes '
            f'--operation.episode_indices "{ep_arg}"'
        )
    else:
        cli_command = f'# 当前未标记整条剔除的轨迹（已裁剪 {trimmed_episodes} 条轨迹的首尾静止帧，请使用 RoboData 导出新 LeRobot v3.0 目录）'

    return {
        "episodes_before": total_eps,
        "episodes_after": kept_eps,
        "dropped_count": len(dropped_sorted),
        "dropped_indices": dropped_sorted,
        "trimmed_episodes": trimmed_episodes,
        "trimmed_frames": trimmed_frames,
        "frames_before": total_frames_before,
        "frames_after": total_frames_after,
        "removed_frames": removed_frames,
        "frame_savings_pct": frame_savings_pct,
        "avg_score_before": avg_score_before,
        "avg_score_after": avg_score_after,
        "score_delta": round(avg_score_after - avg_score_before, 1),
        "hard_errors_before": hard_errors_before,
        "hard_errors_after": hard_errors_after,
        "lerobot_edit_command": cli_command,
    }


def _link_or_copy(src: Path, dst: Path) -> str:
    """Create a zero-copy hardlink when possible; fall back to copy2 across filesystems."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
        return "hardlink"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


def _encode_trimmed_video_segment(
    src_path: Path,
    *,
    container: av.container.OutputContainer,
    out_stream: av.video.stream.VideoStream,
    fps: float,
    src_from_ts: float,
    src_to_ts: float | None,
    trim_in: int,
    trim_out: int,
    global_frame_offset: int,
    target_width: int,
    target_height: int,
) -> int:
    """Decode [trim_in..trim_out] frames from src_path and mux into physical output MP4."""
    needed_count = trim_out - trim_in + 1
    written = 0
    with av.open(str(src_path)) as in_container:
        in_stream = in_container.streams.video[0]
        tb = float(in_stream.time_base) if in_stream.time_base else (1.0 / max(fps, 1.0))
        seg_start = src_from_ts
        seg_end = src_to_ts
        # Seek close to target start to avoid decoding earlier episodes in shared v3.0 shards
        target_seek_ts = max(0.0, seg_start + (trim_in / max(fps, 1.0)) - (2.0 / max(fps, 1.0)))
        if target_seek_ts > 0.2:
            try:
                in_container.seek(int(target_seek_ts / tb), stream=in_stream, backward=True, any_frame=False)
            except av.error.FFmpegError:
                in_container.seek(0, stream=in_stream)

        # Match frames inside episode window by PTS
        eps_tol = 1e-4
        # Compute exact window timestamps for [trim_in, trim_out]
        win_start_ts = seg_start + (trim_in / max(fps, 1.0))
        for frame in in_container.decode(in_stream):
            if frame.pts is None or frame.time_base is None:
                continue
            pts_s = float(frame.pts * frame.time_base)
            if pts_s < win_start_ts - (0.45 / max(fps, 1.0)):
                continue
            if seg_end is not None and pts_s >= seg_end - eps_tol:
                break
            if written >= needed_count:
                break
            rgb = frame.to_ndarray(format="rgb24")
            out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            if out_frame.width != target_width or out_frame.height != target_height:
                out_frame = out_frame.reformat(width=target_width, height=target_height, format="yuv420p")
            out_frame.pts = global_frame_offset + written
            for pkt in out_stream.encode(out_frame):
                container.mux(pkt)
            written += 1
    return written


def export_clean_lerobot_v3(
    session_meta: dict[str, Any],
    episodes_data: dict[int, dict[str, Any]],
    episodes_summary: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    output_dir: Path,
    mode: str = "logical",
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Export curated & trimmed dataset into a clean, self-contained LeRobot v3.0 directory.

    Modes:
      - "logical"  (default, ~0.2s): hardlinks source MP4 files & tightens v3.0
                   [from_timestamp, to_timestamp) windows + rewrites clean Parquet.
      - "physical" (compact): physically re-encodes kept/trimmed frames into compact
                   MP4 files so dropped episodes and dead frames reclaim disk space.
    """
    if mode not in {"logical", "physical"}:
        raise ValueError("导出模式必须是 logical 或 physical")

    source_root = Path(session_meta["root_path"]).resolve()
    target = Path(output_dir).resolve()
    if target == source_root or target.is_relative_to(source_root) or source_root.is_relative_to(target):
        raise ValueError("导出目标目录不能与原始数据目录重合或嵌套，以确保原始数据 100% 只读安全")
    if target.exists() and any(target.iterdir()):
        raise ValueError(f"导出目录非空，请指定一个新的空目录：{target}")

    started = time.perf_counter()
    decisions = recipe.get("decisions") or {}
    trims = recipe.get("trims") or {}
    info = session_meta["info"]
    fps = float(session_meta["fps"])
    cameras: list[str] = list(session_meta["cameras"])
    media_kind: str = str(session_meta.get("media_kind") or "video")
    effective_mode = "physical" if media_kind == "frames" else mode

    # Determine kept episodes in ascending episode_index order
    ordered_eps = sorted(episodes_summary, key=lambda item: int(item["episode_index"]))
    kept_plan: list[tuple[int, int, int, dict[str, Any]]] = []
    for ep in ordered_eps:
        ep_idx = int(ep["episode_index"])
        if decisions.get(str(ep_idx)) == "drop":
            continue
        n_frames = int(ep["row_count"])
        if n_frames <= 0:
            continue
        trim = trims.get(str(ep_idx))
        if trim:
            t_in = max(0, min(n_frames - 1, int(trim[0])))
            t_out = max(t_in, min(n_frames - 1, int(trim[1])))
        else:
            t_in, t_out = 0, n_frames - 1
        kept_plan.append((ep_idx, t_in, t_out, ep))

    if not kept_plan:
        raise ValueError("没有保留任何轨迹，无法导出空数据集")

    # Pre-validate dimensions & media existence BEFORE creating any directory on disk!
    expected_state_dim: int | None = None
    expected_action_dim: int | None = None
    for old_ep_idx, _t_in, _t_out, _ep in kept_plan:
        cached = episodes_data[old_ep_idx]
        s_mat = cached["state"]
        a_mat = cached["action"]
        s_dim = int(s_mat.shape[1]) if s_mat.ndim == 2 else 0
        a_dim = int(a_mat.shape[1]) if a_mat.ndim == 2 else 0
        if expected_state_dim is None:
            expected_state_dim, expected_action_dim = s_dim, a_dim
        elif s_dim != expected_state_dim or a_dim != expected_action_dim:
            raise ValueError(
                f"保留轨迹 #{old_ep_idx} 的状态/动作维度 ({s_dim}/{a_dim}) 与首条保留轨迹 ({expected_state_dim}/{expected_action_dim}) 不一致，请先剔除异常轨迹再导出"
            )
        if media_kind == "frames":
            providers = cached.get("frame_providers") or {}
            for cam in cameras:
                prov = providers.get(cam)
                if prov is None or int(prov.frame_count) <= 0:
                    raise ValueError(f"轨迹 #{old_ep_idx} 缺少相机 {cam} 的可用图像帧，请先剔除该坏片再导出")
        else:
            cam_paths = cached.get("camera_paths") or {}
            for cam in cameras:
                vpath = Path(cam_paths[cam]).resolve() if cam in cam_paths else None
                if vpath is None or not vpath.is_file():
                    raise ValueError(
                        f"轨迹 #{old_ep_idx} 缺少相机 {cam} 的视频文件，请先剔除该坏片再导出"
                    )

    created_target = not target.exists()
    (target / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (target / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    for cam in cameras:
        (target / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

    # Collect sliced Parquet columns and new episode metadata
    all_ep_idx: list[int] = []
    all_frame_idx: list[int] = []
    all_index: list[int] = []
    all_ts: list[float] = []
    all_task_idx: list[int] = []
    all_state: list[list[float]] = []
    all_action: list[list[float]] = []

    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}
    new_episode_rows: list[dict[str, Any]] = []
    link_modes: set[str] = set()

    # For logical mode, deduplicate source MP4 paths per camera -> assign file_index
    logical_cam_map: dict[str, dict[Path, int]] = {cam: {} for cam in cameras}
    # For physical mode, open one output MP4 writer per camera
    phys_containers: dict[str, av.container.OutputContainer] = {}
    phys_streams: dict[str, av.video.stream.VideoStream] = {}
    phys_dims: dict[str, tuple[int, int]] = {}

    export_fps = float(max(1, int(round(fps)))) if effective_mode == "physical" else fps
    if effective_mode == "physical":
        for cam in cameras:
            feat = (info.get("features") or {}).get(cam) or {}
            shape = feat.get("shape") or [240, 320, 3]
            h = int(shape[0]) if len(shape) >= 2 else 240
            w = int(shape[1]) if len(shape) >= 2 else 320
            # Fallback to actual inspected header if available
            first_ep_meta = episodes_data[kept_plan[0][0]]
            cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
            if cam_info.get("width") and cam_info.get("height"):
                w, h = int(cam_info["width"]), int(cam_info["height"])
            # Ensure even dimensions for yuv420p
            w = max(2, w - (w % 2))
            h = max(2, h - (h % 2))
            phys_dims[cam] = (w, h)
            out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
            container = av.open(str(out_mp4), mode="w")
            stream = container.add_stream("h264", rate=int(export_fps))
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset": "fast", "crf": "23", "g": str(int(export_fps))}
            phys_containers[cam] = container
            phys_streams[cam] = stream

    global_frame = 0
    total_steps = len(kept_plan)
    export_failed = False
    try:
        for new_ep_idx, (old_ep_idx, t_in, t_out, ep_summary) in enumerate(kept_plan):
            if progress_cb:
                progress_cb({
                    "stage": "exporting",
                    "completed": new_ep_idx,
                    "total": total_steps,
                    "episode_index": old_ep_idx,
                })
            cached = episodes_data[old_ep_idx]
            state_mat: np.ndarray = cached["state"]
            action_mat: np.ndarray = cached["action"]
            ts_arr: np.ndarray = cached["timestamps"]
            task_text = str(ep_summary.get("task") or "robot demonstration")
            if task_text not in task_to_idx:
                task_to_idx[task_text] = len(tasks_list)
                tasks_list.append(task_text)
            t_idx = task_to_idx[task_text]

            seg_len = t_out - t_in + 1
            from_index = global_frame

            # Re-zero timestamps cleanly starting at 0.0
            # For physical re-encoded exports, normalize to exact uniform export_fps grid
            # so video PTS and Parquet timestamps align to the microsecond even for 29.97 FPS!
            base_ts = float(ts_arr[t_in]) if len(ts_arr) > t_in else (t_in / max(fps, 1.0))
            for local_f in range(seg_len):
                src_f = t_in + local_f
                if effective_mode == "physical":
                    rel_ts = round(local_f / export_fps, 6)
                else:
                    rel_ts = round(float(ts_arr[src_f] - base_ts), 6) if len(ts_arr) > src_f else round(local_f / max(fps, 1.0), 6)
                all_ep_idx.append(new_ep_idx)
                all_frame_idx.append(local_f)
                all_index.append(global_frame + local_f)
                all_ts.append(rel_ts)
                all_task_idx.append(t_idx)
                all_state.append(state_mat[src_f].astype(np.float32).tolist())
                all_action.append(action_mat[src_f].astype(np.float32).tolist())

            ep_row: dict[str, Any] = {
                "episode_index": new_ep_idx,
                "tasks": [task_text],
                "length": seg_len,
                "dataset_from_index": from_index,
                "dataset_to_index": from_index + seg_len,
                "data/chunk_index": 0,
                "data/file_index": 0,
            }

            if media_kind == "frames":
                frame_providers = cached.get("frame_providers") or {}
                new_from = round(global_frame / export_fps, 6)
                new_to = round((global_frame + seg_len) / export_fps, 6)
                for cam in cameras:
                    provider = frame_providers.get(cam)
                    if provider is None:
                        raise RuntimeError(f"轨迹 {old_ep_idx} 缺少相机 {cam} 的帧数据源")
                    w, h = phys_dims[cam]
                    for local_f in range(seg_len):
                        rgb = provider.get_rgb(t_in + local_f)
                        out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                        if out_frame.width != w or out_frame.height != h:
                            out_frame = out_frame.reformat(width=w, height=h, format="yuv420p")
                        out_frame.pts = global_frame + local_f
                        for pkt in phys_streams[cam].encode(out_frame):
                            phys_containers[cam].mux(pkt)
                    ep_row[f"videos/{cam}/chunk_index"] = 0
                    ep_row[f"videos/{cam}/file_index"] = 0
                    ep_row[f"videos/{cam}/from_timestamp"] = new_from
                    ep_row[f"videos/{cam}/to_timestamp"] = new_to
            else:
                cam_paths: dict[str, Path] = cached["camera_paths"]
                cam_segments: dict[str, dict[str, float | None]] = cached["camera_segments"]

                if effective_mode == "logical":
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        file_map = logical_cam_map[cam]
                        if src_mp4 not in file_map:
                            file_idx = len(file_map)
                            file_map[src_mp4] = file_idx
                            dst_mp4 = target / "videos" / cam / "chunk-000" / f"file-{file_idx:03d}.mp4"
                            link_modes.add(_link_or_copy(src_mp4, dst_mp4))
                        else:
                            file_idx = file_map[src_mp4]
                        seg = cam_segments.get(cam) or {}
                        old_from = float(seg.get("from_timestamp") or 0.0)
                        new_from = round(old_from + (t_in / max(fps, 1.0)), 6)
                        new_to = round(old_from + ((t_out + 1) / max(fps, 1.0)), 6)
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = file_idx
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to
                else:
                    # Physical re-encode into compact single file per camera (uses exact export_fps!)
                    new_from = round(global_frame / export_fps, 6)
                    new_to = round((global_frame + seg_len) / export_fps, 6)
                    for cam in cameras:
                        src_mp4 = Path(cam_paths[cam]).resolve()
                        seg = cam_segments.get(cam) or {}
                        old_from = float(seg.get("from_timestamp") or 0.0)
                        old_to = seg.get("to_timestamp")
                        w, h = phys_dims[cam]
                        written = _encode_trimmed_video_segment(
                            src_mp4,
                            container=phys_containers[cam],
                            out_stream=phys_streams[cam],
                            fps=fps,
                            src_from_ts=old_from,
                            src_to_ts=float(old_to) if old_to is not None else None,
                            trim_in=t_in,
                            trim_out=t_out,
                            global_frame_offset=global_frame,
                            target_width=w,
                            target_height=h,
                        )
                        if written != seg_len:
                            raise RuntimeError(
                                f"物理裁剪编码相机 {cam}（轨迹 {old_ep_idx}）帧数不匹配：期望 {seg_len} 帧，实际 {written} 帧"
                            )
                        ep_row[f"videos/{cam}/chunk_index"] = 0
                        ep_row[f"videos/{cam}/file_index"] = 0
                        ep_row[f"videos/{cam}/from_timestamp"] = new_from
                        ep_row[f"videos/{cam}/to_timestamp"] = new_to

            new_episode_rows.append(ep_row)
            global_frame += seg_len

        if effective_mode == "physical":
            for cam in cameras:
                for pkt in phys_streams[cam].encode():
                    phys_containers[cam].mux(pkt)
    except Exception:
        export_failed = True
        raise
    finally:
        for container in phys_containers.values():
            try:
                container.close()
            except Exception:
                pass
        if export_failed and created_target and target.exists():
            shutil.rmtree(target, ignore_errors=True)

    # Write clean Parquet files
    data_table = pa.table({
        "episode_index": pa.array(all_ep_idx, type=pa.int64()),
        "frame_index": pa.array(all_frame_idx, type=pa.int64()),
        "index": pa.array(all_index, type=pa.int64()),
        "timestamp": pa.array(all_ts, type=pa.float32()),
        "task_index": pa.array(all_task_idx, type=pa.int64()),
        "observation.state": pa.array(all_state, type=pa.list_(pa.float32())),
        "action": pa.array(all_action, type=pa.list_(pa.float32())),
    })
    pq.write_table(data_table, target / "data" / "chunk-000" / "file-000.parquet")
    pq.write_table(
        pa.Table.from_pylist(new_episode_rows),
        target / "meta" / "episodes" / "chunk-000" / "file-000.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist([{"task_index": i, "task": text} for i, text in enumerate(tasks_list)]),
        target / "meta" / "tasks.parquet",
    )

    # Build clean v3.0 meta/info.json
    state_dim = len(all_state[0]) if all_state else 0
    action_dim = len(all_action[0]) if all_action else 0
    src_features = info.get("features") or {}
    new_features: dict[str, Any] = {
        "observation.state": {
            "dtype": "float32",
            "shape": [state_dim],
            **({"names": src_features["observation.state"]["names"]}
               if isinstance(src_features.get("observation.state"), dict) and src_features["observation.state"].get("names")
               else {}),
        },
        "action": {
            "dtype": "float32",
            "shape": [action_dim],
            **({"names": src_features["action"]["names"]}
               if isinstance(src_features.get("action"), dict) and src_features["action"].get("names")
               else {}),
        },
        "timestamp": {"dtype": "float32", "shape": [1]},
        "frame_index": {"dtype": "int64", "shape": [1]},
        "episode_index": {"dtype": "int64", "shape": [1]},
        "index": {"dtype": "int64", "shape": [1]},
        "task_index": {"dtype": "int64", "shape": [1]},
    }
    for cam in cameras:
        src_cam_feat = src_features.get(cam) or {}
        shape = src_cam_feat.get("shape") or [240, 320, 3]
        if effective_mode == "physical" and cam in phys_dims:
            w, h = phys_dims[cam]
            shape = [h, w, 3]
        new_features[cam] = {
            "dtype": "video",
            "shape": list(shape),
            "names": ["height", "width", "channels"],
            "info": {"video.fps": export_fps, "video.codec": "h264"},
        }

    new_info = {
        "codebase_version": "v3.0",
        "robot_type": info.get("robot_type") or session_meta.get("robot") or "LeRobot Curated",
        "total_episodes": len(new_episode_rows),
        "total_frames": global_frame,
        "total_tasks": len(tasks_list),
        "chunks_size": 1000,
        "fps": export_fps,
        "splits": {"train": f"0:{len(new_episode_rows)}"},
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": new_features,
    }
    (target / "meta" / "info.json").write_text(json.dumps(new_info, ensure_ascii=False, indent=2), encoding="utf-8")

    # Emit Before/After summary certificate into exported dataset
    summary = compute_before_after_summary(episodes_summary, recipe, repo_or_path=str(source_root))
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    report_payload = {
        "generator": f"robodata-studio {APP_VERSION} (rules {RULE_VERSION})",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "export_mode": effective_mode,
        "video_link_modes": sorted(link_modes),
        "elapsed_ms": elapsed_ms,
        "before_after": summary,
        "recipe": recipe,
    }
    (target / "QUALITY_REPORT.json").write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_lines = [
        "# RoboData Studio 清洗导出报告",
        "",
        f"- **导出模式**：`{effective_mode}`（耗时 `{elapsed_ms} ms`）",
        f"- **轨迹数量**：`{summary['episodes_before']}` → **`{summary['episodes_after']}`**（剔除 `{summary['dropped_count']}` 条坏片）",
        f"- **总帧数**：`{summary['frames_before']}` → **`{summary['frames_after']}`**（裁剪 `{summary['trimmed_episodes']}` 条轨迹，净省 `{summary['removed_frames']}` 帧 / `{summary['frame_savings_pct']}%`）",
        f"- **平均质量分**：`{summary['avg_score_before']}` → **`{summary['avg_score_after']}`**（`+{summary['score_delta']}`）",
        "",
    ]
    (target / "QUALITY_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")

    if progress_cb:
        progress_cb({"stage": "done", "completed": total_steps, "total": total_steps})

    return {
        "output_dir": str(target),
        "mode": effective_mode,
        "elapsed_ms": elapsed_ms,
        "episodes_exported": len(new_episode_rows),
        "frames_exported": global_frame,
        "video_link_modes": sorted(link_modes),
        "summary": summary,
    }
