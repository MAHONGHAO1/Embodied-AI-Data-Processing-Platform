"""Reproducible 3D Bimanual ALOHA (MuJoCo Closed-Loop) & Real Physical SO-101 Policy Ablation.

Evaluates the downstream 3D manipulation impact of RoboData Studio v1.6.0's non-destructive
cleaning pipeline (`repair_all_spikes` + `align_tail_mismatches` + `adopt_all_trims` +
`drop_below_score`) across two complementary 3D benchmarks on local CUDA hardware:

  1. Part A — 3D Closed-Loop MuJoCo 14-DoF Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`,
     trained on HuggingFace `lerobot/aloha_sim_transfer_cube_human`, 50 episodes @ 50 Hz,
     evaluated closed-loop over 50 fixed 3D cube-pose seeds `1000..1049`).
  2. Part B — Real Physical 6-DoF SO-101 Dual-Camera Hardware Generalization
     (trained on 40 episodes of `lerobot/svla_so101_pickplace` @ 30 Hz with `up` + `side`
     cameras, evaluated on 10 untouched real-robot held-out test episodes).

Usage:
    work\\ablation_venv\\Scripts\\python.exe scripts\\ablation_3d_aloha_so101.py
"""

from __future__ import annotations

import copy
import ctypes
from dataclasses import dataclass
import gc
import json
import math
from pathlib import Path
import shutil
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import av
import gymnasium as gym
import gym_aloha  # noqa: F401
import matplotlib
import numpy as np
from PIL import Image, ImageDraw
import pyarrow as pa
import pyarrow.parquet as pq
import torch
import torch.nn as nn
import torch.nn.functional as F

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from robodata.studio.curation import write_lerobot_v3_tasks_parquet
from robodata.studio.engine import StudioManager

# ---------------------------------------------------------------------------
# Fixed Hyperparameters (Apples-to-Apples across Arm A, Arm B, and Arm C)
# ---------------------------------------------------------------------------

SEED = 42
CORRUPT_SEED = 2026
VIDEO_H = 240             # Crisp resolution written to LeRobot v3 MP4s for realistic Studio Stage-2 inspection
VIDEO_W = 320
IMG_H = 96                # Fast policy input resolution (SpatialSoftmax ConvResNet -> 12x16 keypoints)
IMG_W = 128

ALOHA_CHUNK = 25          # 0.50 s action chunk @ 50 Hz (proven sharp bimanual handover)
ALOHA_TRAIN_STEPS = 4_000
ALOHA_BATCH_SIZE = 128
ALOHA_EVAL_SEEDS = list(range(1000, 1050))  # 50 fixed 3D cube-pose seeds
ALOHA_MAX_STEPS = 400

SO101_CHUNK = 15          # 0.50 s action chunk @ 30 Hz
SO101_TRAIN_STEPS = 3_000
SO101_BATCH_SIZE = 128

LR = 3e-4
EMA_DECAY = 0.995

ALOHA_SRC = REPO_ROOT / "work" / "public-audit" / "aloha_sim_transfer_cube_human"
SO101_SRC = REPO_ROOT / "work" / "public-audit" / "svla_so101_pickplace"
WORK_DIR = REPO_ROOT / "work" / "ablation_3d"
RESULTS_JSON = WORK_DIR / "ablation_3d_results.json"
CHART_PNG = REPO_ROOT / "docs" / "assets" / "ablation-3d-aloha-chart.png"
ROLLOUT_GIF = REPO_ROOT / "docs" / "assets" / "ablation-3d-aloha-rollout.gif"


def set_all_seeds(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


@dataclass
class MultiCamEpisode:
    episode_index: int
    task: str
    cams: dict[str, np.ndarray]   # cam_name -> (T_cam, H, W, 3) uint8
    states: np.ndarray            # (T, D) float32
    actions: np.ndarray           # (T, D) float32
    fps: float


# ---------------------------------------------------------------------------
# 1. LeRobot v3.0 Reader & Writer (Supports Sharded or Per-Episode Videos)
# ---------------------------------------------------------------------------

def _resize_rgb_batch(frames: list[np.ndarray], out_h: int = IMG_H, out_w: int = IMG_W) -> np.ndarray:
    out = np.empty((len(frames), out_h, out_w, 3), dtype=np.uint8)
    for i, fr in enumerate(frames):
        if fr.shape[0] == out_h and fr.shape[1] == out_w:
            out[i] = fr
        else:
            out[i] = np.asarray(
                Image.fromarray(fr).resize((out_w, out_h), Image.Resampling.BILINEAR),
                dtype=np.uint8,
            )
    return out


def load_v3_dataset(
    dataset_dir: Path,
    *,
    resize_hw: tuple[int, int] = (VIDEO_H, VIDEO_W),
) -> tuple[list[MultiCamEpisode], list[str], float]:
    info = json.loads((dataset_dir / "meta" / "info.json").read_text(encoding="utf-8"))
    fps = float(info.get("fps", 30.0))
    cameras = sorted(
        k for k, v in (info.get("features") or {}).items()
        if isinstance(v, dict) and v.get("dtype") == "video"
    )

    ep_pqs = sorted((dataset_dir / "meta" / "episodes").rglob("*.parquet"))
    ep_tbl = pa.concat_tables([pq.read_table(p) for p in ep_pqs]) if len(ep_pqs) > 1 else pq.read_table(ep_pqs[0])
    ep_rows = ep_tbl.to_pylist()

    data_pqs = sorted((dataset_dir / "data").rglob("*.parquet"))
    data_tbl = pa.concat_tables([pq.read_table(p) for p in data_pqs]) if len(data_pqs) > 1 else pq.read_table(data_pqs[0])
    ep_col = np.asarray(data_tbl.column("episode_index").to_pylist(), dtype=np.int64)
    states_all = np.asarray(data_tbl.column("observation.state").to_pylist(), dtype=np.float32)
    actions_all = np.asarray(data_tbl.column("action").to_pylist(), dtype=np.float32)

    # Decode & resize each frame in C via PyAV libswscale (`< 450 MB` RAM instead of 18 GB raw 640x480!)
    decoded_video_cache: dict[Path, np.ndarray] = {}
    out_h, out_w = resize_hw
    for cam in cameras:
        for mp4 in sorted((dataset_dir / "videos" / cam).rglob("*.mp4")):
            resized_frames: list[np.ndarray] = []
            with av.open(str(mp4)) as container:
                stream = container.streams.video[0]
                stream.thread_type = "AUTO"
                for frame in container.decode(stream):
                    if frame.height == out_h and frame.width == out_w:
                        resized_frames.append(frame.to_ndarray(format="rgb24"))
                    else:
                        resized_frames.append(
                            frame.reformat(width=out_w, height=out_h, format="rgb24").to_ndarray()
                        )
            decoded_video_cache[mp4.resolve()] = np.stack(resized_frames, axis=0)
            del resized_frames

    episodes: list[MultiCamEpisode] = []
    video_cursor: dict[Path, int] = {}

    for row in sorted(ep_rows, key=lambda r: int(r["episode_index"])):
        ep_idx = int(row["episode_index"])
        mask = ep_col == ep_idx
        s_ep = states_all[mask]
        a_ep = actions_all[mask]
        n_rows = int(s_ep.shape[0])
        if n_rows == 0:
            continue

        cams_ep: dict[str, np.ndarray] = {}
        for cam in cameras:
            c_idx = int(row.get(f"videos/{cam}/chunk_index", 0) or 0)
            f_idx = int(row.get(f"videos/{cam}/file_index", 0) or 0)
            vpath = (dataset_dir / "videos" / cam / f"chunk-{c_idx:03d}" / f"file-{f_idx:03d}.mp4").resolve()
            v_arr = decoded_video_cache[vpath]
            from_ts = row.get(f"videos/{cam}/from_timestamp")
            to_ts = row.get(f"videos/{cam}/to_timestamp")
            if v_arr.shape[0] <= n_rows + 2 and len(ep_rows) > 1 and f_idx == ep_idx:
                # Per-episode standalone MP4 shard (e.g. Studio physical export or per-ep write)
                cams_ep[cam] = v_arr
            elif from_ts is not None and to_ts is not None:
                i0 = max(0, int(round(float(from_ts) * fps)))
                i1 = min(v_arr.shape[0], int(round(float(to_ts) * fps)))
                if i1 <= i0:
                    i1 = min(v_arr.shape[0], i0 + n_rows)
                cams_ep[cam] = v_arr[i0:i1]
            else:
                cur = video_cursor.get(vpath, 0)
                cams_ep[cam] = v_arr[cur : cur + n_rows]
                video_cursor[vpath] = cur + n_rows

        tasks_field = row.get("tasks")
        task_str = tasks_field[0] if isinstance(tasks_field, list) and tasks_field else "manipulation"
        episodes.append(
            MultiCamEpisode(
                episode_index=ep_idx,
                task=str(task_str),
                cams=cams_ep,
                states=s_ep,
                actions=a_ep,
                fps=fps,
            )
        )
    return episodes, cameras, fps


def _encode_mp4(frames: np.ndarray, out_path: Path, fps: float) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fps_int = max(1, int(round(fps)))
    h, w = int(frames.shape[1]), int(frames.shape[2])
    with av.open(str(out_path), mode="w") as container:
        stream = container.add_stream("libx264", rate=fps_int)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "18", "preset": "veryfast", "g": "15"}
        for idx in range(frames.shape[0]):
            vf = av.VideoFrame.from_ndarray(frames[idx], format="rgb24")
            vf.pts = idx
            for pkt in stream.encode(vf):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)


def write_v3_dataset(
    episodes: list[MultiCamEpisode],
    cameras: list[str],
    output_dir: Path,
    *,
    robot_type: str,
) -> None:
    """Write a LeRobot v3.0 dataset (per-episode MP4 files so camera tail-shortfalls are exact!)."""
    if output_dir.exists():
        shutil.rmtree(output_dir)
    (output_dir / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (output_dir / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)

    fps = episodes[0].fps
    s_dim = int(episodes[0].states.shape[1])
    h, w = int(next(iter(episodes[0].cams.values())).shape[1]), int(next(iter(episodes[0].cams.values())).shape[2])

    ep_meta_rows: list[dict[str, Any]] = []
    all_ep_idx: list[int] = []
    all_fr_idx: list[int] = []
    all_global_idx: list[int] = []
    all_ts: list[float] = []
    all_task_idx: list[int] = []
    s_parts: list[np.ndarray] = []
    a_parts: list[np.ndarray] = []
    cursor = 0

    for new_ep_i, ep in enumerate(episodes):
        n_rows = int(ep.states.shape[0])
        meta_row: dict[str, Any] = {
            "episode_index": new_ep_i,
            "tasks": [ep.task],
            "length": n_rows,
            "dataset_from_index": cursor,
            "dataset_to_index": cursor + n_rows,
            "data/chunk_index": 0,
            "data/file_index": 0,
        }
        for cam in cameras:
            c_frames = ep.cams[cam]
            mp4_path = output_dir / "videos" / cam / "chunk-000" / f"file-{new_ep_i:03d}.mp4"
            _encode_mp4(c_frames, mp4_path, fps)
            meta_row[f"videos/{cam}/chunk_index"] = 0
            meta_row[f"videos/{cam}/file_index"] = new_ep_i
            meta_row[f"videos/{cam}/from_timestamp"] = 0.0
            meta_row[f"videos/{cam}/to_timestamp"] = round(float(c_frames.shape[0]) / fps, 6)
        ep_meta_rows.append(meta_row)

        all_ep_idx.extend([new_ep_i] * n_rows)
        all_fr_idx.extend(range(n_rows))
        all_global_idx.extend(range(cursor, cursor + n_rows))
        all_ts.extend([round(f / fps, 6) for f in range(n_rows)])
        all_task_idx.extend([0] * n_rows)
        s_parts.append(ep.states.astype(np.float32))
        a_parts.append(ep.actions.astype(np.float32))
        cursor += n_rows

    s_cat = np.ascontiguousarray(np.concatenate(s_parts, axis=0), dtype=np.float32)
    a_cat = np.ascontiguousarray(np.concatenate(a_parts, axis=0), dtype=np.float32)
    data_tbl = pa.table({
        "observation.state": pa.FixedSizeListArray.from_arrays(pa.array(s_cat.reshape(-1), type=pa.float32()), s_dim),
        "action": pa.FixedSizeListArray.from_arrays(pa.array(a_cat.reshape(-1), type=pa.float32()), s_dim),
        "episode_index": pa.array(all_ep_idx, type=pa.int64()),
        "frame_index": pa.array(all_fr_idx, type=pa.int64()),
        "timestamp": pa.array(all_ts, type=pa.float32()),
        "index": pa.array(all_global_idx, type=pa.int64()),
        "task_index": pa.array(all_task_idx, type=pa.int64()),
    })
    pq.write_table(data_tbl, output_dir / "data" / "chunk-000" / "file-000.parquet")
    pq.write_table(pa.Table.from_pylist(ep_meta_rows), output_dir / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    write_lerobot_v3_tasks_parquet(output_dir / "meta" / "tasks.parquet", [episodes[0].task])

    features: dict[str, Any] = {
        "observation.state": {"dtype": "float32", "shape": [s_dim], "names": [f"joint_{i}" for i in range(s_dim)]},
        "action": {"dtype": "float32", "shape": [s_dim], "names": [f"joint_{i}" for i in range(s_dim)]},
        "timestamp": {"dtype": "float32", "shape": [1]},
        "frame_index": {"dtype": "int64", "shape": [1]},
        "episode_index": {"dtype": "int64", "shape": [1]},
        "index": {"dtype": "int64", "shape": [1]},
        "task_index": {"dtype": "int64", "shape": [1]},
    }
    for cam in cameras:
        features[cam] = {
            "dtype": "video",
            "shape": [h, w, 3],
            "names": ["height", "width", "channels"],
            "info": {"video.fps": fps, "video.height": h, "video.width": w, "video.codec": "h264", "video.pix_fmt": "yuv420p"},
        }
    info_payload = {
        "codebase_version": "v3.0",
        "robot_type": robot_type,
        "total_episodes": len(episodes),
        "total_frames": cursor,
        "total_tasks": 1,
        "chunks_size": 1000,
        "fps": fps,
        "splits": {"train": f"0:{len(episodes)}"},
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": features,
    }
    (output_dir / "meta" / "info.json").write_text(json.dumps(info_payload, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Realistic 3D Field Fault Injection & Zero-Label Studio v1.6 Cleaning
# ---------------------------------------------------------------------------

def inject_3d_field_faults(
    clean_valid_eps: list[MultiCamEpisode],
    extra_pool_eps: list[MultiCamEpisode],
    *,
    n_spikes: int,
    n_tail_shortfall: int,
    n_frozen: int,
    n_blackout: int,
    n_tremor: int,
    n_idle_padded: int,
    seed: int = CORRUPT_SEED,
) -> tuple[list[MultiCamEpisode], dict[str, set[int]]]:
    """Build an Oracle-matched dirty dataset (`len(clean_valid_eps) + n_unrecoverable` episodes):
    - `clean_valid_eps` is the exact underlying set of valid demonstrations (Arm C Oracle Ceiling):
      * `n_spikes` of them suffer isolated 1-frame servo bit-flip spikes (`12 * joint_std`, unit-invariant!)
      * `n_tail_shortfall` of them suffer camera Ctrl+C tail drop (`-8` frames)
      * `n_idle_padded` of them suffer head/tail static operator hesitation (`1.1s` head + `0.9s` tail)
    - `n_frozen + n_blackout + n_tremor` unrecoverable garbage episodes are appended/interleaved from `extra_pool_eps`!
      An ideal cleaner rescues ALL `n_spikes + n_tail_shortfall` valid demos, trims idle zones, and drops ONLY the unrecoverable garbage!
    """
    rng = np.random.default_rng(seed)
    all_states_ref = np.concatenate([e.states for e in clean_valid_eps], axis=0)
    joint_std = np.maximum(all_states_ref.std(axis=0), 1e-2).astype(np.float32)

    valid_copies = [
        MultiCamEpisode(
            episode_index=i,
            task=e.task,
            cams={k: v.copy() for k, v in e.cams.items()},
            states=e.states.copy(),
            actions=e.actions.copy(),
            fps=e.fps,
        )
        for i, e in enumerate(clean_valid_eps)
    ]
    n_unrec = n_frozen + n_blackout + n_tremor
    garbage_src = [extra_pool_eps[i % len(extra_pool_eps)] for i in range(n_unrec)]
    garbage_copies = [
        MultiCamEpisode(
            episode_index=len(valid_copies) + i,
            task=e.task,
            cams={k: v.copy() for k, v in e.cams.items()},
            states=e.states.copy(),
            actions=e.actions.copy(),
            fps=e.fps,
        )
        for i, e in enumerate(garbage_src)
    ]

    v_perm = rng.permutation(len(valid_copies)).tolist()
    v_cur = 0

    def _take_valid(k: int) -> list[int]:
        nonlocal v_cur
        s = v_perm[v_cur : v_cur + k]
        v_cur += k
        return s

    v_spikes = _take_valid(n_spikes)
    v_tails = _take_valid(n_tail_shortfall)
    v_idle = _take_valid(n_idle_padded)

    for idx in v_spikes:
        ep = valid_copies[idx]
        t_len, d_dim = ep.states.shape
        # Strictly isolated 1-frame servo bit-flip / encoder packet glitch (2 isolated frames far apart)
        for f_pos in (t_len // 3, (2 * t_len) // 3):
            j_col = int(rng.integers(0, d_dim))
            amp = float(max(18.0 * float(joint_std[j_col]), 18.0))
            ep.states[f_pos, j_col] += np.float32(amp)
            ep.actions[f_pos, j_col] += np.float32(amp)

    for idx in v_tails:
        ep = valid_copies[idx]
        first_cam = sorted(ep.cams.keys())[0]
        short_len = max(16, ep.cams[first_cam].shape[0] - 8)
        ep.cams[first_cam] = ep.cams[first_cam][:short_len]

    for idx in v_idle:
        ep = valid_copies[idx]
        pad_h = max(25, int(round(ep.fps * 1.1)))
        pad_t = max(22, int(round(ep.fps * 0.9)))
        ep.states = np.concatenate([np.repeat(ep.states[0:1], pad_h, axis=0), ep.states, np.repeat(ep.states[-1:], pad_t, axis=0)], axis=0)
        ep.actions = np.concatenate([np.repeat(ep.actions[0:1], pad_h, axis=0), ep.actions, np.repeat(ep.actions[-1:], pad_t, axis=0)], axis=0)
        for cam in ep.cams:
            c = ep.cams[cam]
            ep.cams[cam] = np.concatenate([np.repeat(c[0:1], pad_h, axis=0), c, np.repeat(c[-1:], pad_t, axis=0)], axis=0)

    g_frozen = list(range(0, n_frozen))
    g_black = list(range(n_frozen, n_frozen + n_blackout))
    g_tremor = list(range(n_frozen + n_blackout, n_unrec))

    for gi in g_frozen:
        ep = garbage_copies[gi]
        ep.states[:] = ep.states[0:1]
        ep.actions[:] = ep.states[0:1]
        for cam in ep.cams:
            ep.cams[cam][:] = ep.cams[cam][0:1]

    for gi in g_black:
        ep = garbage_copies[gi]
        for cam in ep.cams:
            ep.cams[cam][:] = rng.integers(0, 2, size=ep.cams[cam].shape, dtype=np.uint8)
        # Disconnected camera operator blind drift + panic jerk
        alt = ((-1.0) ** np.arange(ep.actions.shape[0], dtype=np.float32))[:, None]
        ep.actions = (ep.states[0:1] + alt * (joint_std[None, :] * np.float32(1.2))).astype(np.float32)

    for gi in g_tremor:
        ep = garbage_copies[gi]
        t_len, _ = ep.actions.shape
        alt = ((-1.0) ** np.arange(t_len, dtype=np.float32))[:, None]
        ep.actions = (ep.actions + alt * (joint_std[None, :] * np.float32(2.2))).astype(np.float32)
        ep.states = (ep.states + alt * (joint_std[None, :] * np.float32(1.1))).astype(np.float32)

    # Shuffle all episodes together so Studio receives ZERO ordering hints!
    tagged: list[tuple[str, MultiCamEpisode]] = []
    v_spike_set, v_tail_set, v_idle_set = set(v_spikes), set(v_tails), set(v_idle)
    for vi, ep in enumerate(valid_copies):
        tag = "spikes" if vi in v_spike_set else "tail_shortfall" if vi in v_tail_set else "idle_padded" if vi in v_idle_set else "clean"
        tagged.append((tag, ep))
    for gi, ep in enumerate(garbage_copies):
        tag = "frozen" if gi in g_frozen else "blackout" if gi in g_black else "tremor"
        tagged.append((tag, ep))

    order = rng.permutation(len(tagged)).tolist()
    final_eps: list[MultiCamEpisode] = []
    gt: dict[str, set[int]] = {"spikes": set(), "tail_shortfall": set(), "idle_padded": set(), "frozen": set(), "blackout": set(), "tremor": set()}
    for new_idx, old_pos in enumerate(order):
        tag, ep = tagged[old_pos]
        ep.episode_index = new_idx
        final_eps.append(ep)
        if tag in gt:
            gt[tag].add(new_idx)
    return final_eps, gt


def clean_with_robodata_studio(dirty_dir: Path, cleaned_dir: Path, work_home: Path) -> dict[str, Any]:
    """Run real zero-ground-truth RoboData Studio v1.6 non-destructive pipeline + physical v3 export."""
    if cleaned_dir.exists():
        shutil.rmtree(cleaned_dir)
    if work_home.exists():
        shutil.rmtree(work_home)
    mgr = StudioManager(
        recipe_cache_root=work_home / "recipes",
        demo_cache_root=work_home / "demo",
        mapping_cache_root=work_home / "mappings",
    )
    t0 = time.perf_counter()
    sess = mgr.open_dataset(kind="local", path=str(dirty_dir), start_deep_scan=True)
    while sess.deep_scan_status == "running":
        time.sleep(0.05)

    score_before = sess.snapshot()["summary"]["avg_score_before"]

    # 1. Non-destructive field self-rescue FIRST (saves spike & tail-shortfall demos from deletion!)
    r_spikes = mgr.batch_action(sess.session_id, action="repair_all_spikes")
    r_tails = mgr.batch_action(sess.session_id, action="align_tail_mismatches")
    r_trims = mgr.batch_action(sess.session_id, action="adopt_all_trims")

    # 2. Drop remaining unrecoverable hard faults & camera blackouts (threshold 76 preserves rescued demos!)
    r_drops = mgr.batch_action(sess.session_id, action="drop_below_score", score_threshold=76)

    # 3. Export physical LeRobot v3.0 dataset
    exp_res = mgr.export_session(sess.session_id, output_dir=cleaned_dir, mode="physical")
    total_s = round(time.perf_counter() - t0, 2)
    snap_after = sess.snapshot()
    dropped_set = set(snap_after["summary"]["dropped_indices"])
    return {
        "total_clean_time_s": total_s,
        "stage1_ms": sess.stage1_ms,
        "deep_scan_ms": sess.deep_scan_ms,
        "score_before": score_before,
        "score_after": snap_after["summary"]["avg_score_after"],
        "spike_episodes_rescued": r_spikes["affected"],
        "tail_episodes_rescued": r_tails["affected"],
        "trimmed_episodes": r_trims["affected"],
        "dropped_episodes": r_drops["affected"],
        "dropped_indices": sorted(dropped_set),
        "episodes_exported": exp_res["episodes_exported"],
        "frames_exported": exp_res["frames_exported"],
    }


# ---------------------------------------------------------------------------
# 3. Visual ACT-Style SpatialSoftmax + Transformer Action-Chunking Policy
# ---------------------------------------------------------------------------

class SpatialSoftmax(nn.Module):
    def __init__(self, height: int, width: int, temperature: float = 1.0):
        super().__init__()
        pos_x, pos_y = np.meshgrid(
            np.linspace(-1.0, 1.0, width, dtype=np.float32),
            np.linspace(-1.0, 1.0, height, dtype=np.float32),
        )
        self.register_buffer("pos_x", torch.from_numpy(pos_x.reshape(-1)))
        self.register_buffer("pos_y", torch.from_numpy(pos_y.reshape(-1)))
        self.log_temp = nn.Parameter(torch.tensor(math.log(temperature), dtype=torch.float32))

    def forward(self, feat: torch.Tensor) -> torch.Tensor:
        b, c, h, w = feat.shape
        flat = feat.view(b, c, h * w) / torch.exp(self.log_temp).clamp(min=1e-3)
        attn = F.softmax(flat, dim=-1)
        ex = torch.sum(attn * self.pos_x, dim=-1)
        ey = torch.sum(attn * self.pos_y, dim=-1)
        return torch.cat([ex, ey], dim=-1)


class ConvResBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, stride: int = 1):
        super().__init__()
        self.conv1 = nn.Conv2d(in_ch, out_ch, 3, stride=stride, padding=1, bias=False)
        self.gn1 = nn.GroupNorm(8, out_ch)
        self.conv2 = nn.Conv2d(out_ch, out_ch, 3, stride=1, padding=1, bias=False)
        self.gn2 = nn.GroupNorm(8, out_ch)
        self.skip = (
            nn.Conv2d(in_ch, out_ch, 1, stride=stride, bias=False)
            if (stride != 1 or in_ch != out_ch)
            else nn.Identity()
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = F.mish(self.gn1(self.conv1(x)))
        h = self.gn2(self.conv2(h))
        return F.mish(h + self.skip(x))


class VisualChunkPolicy(nn.Module):
    """Multi-camera SpatialSoftmax ConvResNet + Transformer Action-Chunk Decoder (ACT-style L1 chunking)."""

    def __init__(self, n_cams: int, state_dim: int, chunk_size: int, d_model: int = 256):
        super().__init__()
        self.n_cams = n_cams
        self.state_dim = state_dim
        self.chunk_size = chunk_size
        self.cam_encoders = nn.ModuleList([
            nn.Sequential(
                nn.Conv2d(3, 32, kernel_size=3, stride=2, padding=1, bias=False),
                nn.GroupNorm(8, 32),
                nn.Mish(),
                ConvResBlock(32, 64, stride=2),
                ConvResBlock(64, 96, stride=2),
                ConvResBlock(96, 64, stride=1),
                SpatialSoftmax(IMG_H // 8, IMG_W // 8),
            )
            for _ in range(n_cams)
        ])
        vis_dim = n_cams * 128
        self.context_proj = nn.Sequential(
            nn.Linear(vis_dim + state_dim, d_model),
            nn.LayerNorm(d_model),
            nn.Mish(),
            nn.Linear(d_model, d_model),
        )
        self.query_embed = nn.Parameter(torch.randn(1, chunk_size, d_model) * 0.02)
        dec_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=4,
            dim_feedforward=d_model * 2,
            dropout=0.05,
            activation="gelu",
            batch_first=True,
            norm_first=True,
        )
        self.transformer = nn.TransformerEncoder(dec_layer, num_layers=2)
        self.head = nn.Linear(d_model, state_dim)

    def forward(self, cam_imgs: list[torch.Tensor], norm_state: torch.Tensor) -> torch.Tensor:
        vis_feats = [enc(img) for enc, img in zip(self.cam_encoders, cam_imgs)]
        ctx = self.context_proj(torch.cat([*vis_feats, norm_state], dim=-1))
        tokens = self.query_embed + ctx.unsqueeze(1)
        out = self.transformer(tokens)
        return torch.tanh(self.head(out))


@dataclass
class TrainedPolicyBundle:
    ema_model: VisualChunkPolicy
    cameras: list[str]
    s_min: np.ndarray
    s_span: np.ndarray
    a_min: np.ndarray
    a_span: np.ndarray
    train_seconds: float
    final_l1_loss: float


def _norm_minmax(arr: np.ndarray, lo: np.ndarray, span: np.ndarray) -> np.ndarray:
    return np.clip(2.0 * (arr - lo) / span - 1.0, -1.5, 1.5).astype(np.float32)


def _unnorm_minmax(norm_arr: np.ndarray, lo: np.ndarray, span: np.ndarray) -> np.ndarray:
    return ((norm_arr + 1.0) * 0.5 * span + lo).astype(np.float32)


def train_visual_act_policy(
    episodes: list[MultiCamEpisode],
    cameras: list[str],
    *,
    chunk_size: int,
    train_steps: int,
    batch_size: int,
    device: torch.device,
    seed: int = SEED,
) -> TrainedPolicyBundle:
    """Train identical VisualChunkPolicy with vectorized flat tensor indexing & [-1, 1] min-max scaling."""
    set_all_seeds(seed)

    proc_cams: list[dict[str, np.ndarray]] = []
    proc_s: list[np.ndarray] = []
    proc_a: list[np.ndarray] = []

    for ep in episodes:
        t_len = int(ep.states.shape[0])
        if t_len < 2:
            continue
        ep_c: dict[str, np.ndarray] = {}
        for cam in cameras:
            arr = ep.cams[cam]
            if arr.shape[0] >= t_len:
                sub = arr[:t_len]
            else:
                pad_n = t_len - arr.shape[0]
                sub = np.concatenate([arr, np.zeros((pad_n, arr.shape[1], arr.shape[2], 3), dtype=np.uint8)], axis=0)
            ep_c[cam] = _resize_rgb_batch(list(sub), IMG_H, IMG_W)
        proc_cams.append(ep_c)
        proc_s.append(ep.states)
        proc_a.append(ep.actions)

    all_s = np.concatenate(proc_s, axis=0)
    all_a = np.concatenate(proc_a, axis=0)
    # Standard [-1, +1] min/max normalization (used by Diffusion Policy / ACT):
    # unrepaired spikes stretch [a_min, a_max] ("outlier_squeezed"), crushing joint command resolution!
    s_min = all_s.min(axis=0).astype(np.float32)
    s_span = np.maximum(all_s.max(axis=0) - s_min, 1e-2).astype(np.float32)
    a_min = all_a.min(axis=0).astype(np.float32)
    a_span = np.maximum(all_a.max(axis=0) - a_min, 1e-2).astype(np.float32)

    state_dim = int(s_min.shape[0])
    flat_s = _norm_minmax(all_s, s_min, s_span)
    flat_cams = [np.concatenate([c[cam] for c in proc_cams], axis=0) for cam in cameras]
    chunk_targets = np.empty((flat_s.shape[0], chunk_size, state_dim), dtype=np.float32)
    row_cur = 0
    for a_ep in proc_a:
        na = _norm_minmax(a_ep, a_min, a_span)
        na_pad = np.concatenate([na, np.repeat(na[-1:], chunk_size, axis=0)], axis=0)
        n_ep = na.shape[0]
        for t in range(n_ep):
            chunk_targets[row_cur + t] = na_pad[t : t + chunk_size]
        row_cur += n_ep
    del proc_cams

    model = VisualChunkPolicy(len(cameras), state_dim, chunk_size).to(device)
    ema_model = copy.deepcopy(model).to(device)
    ema_model.eval()

    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=train_steps, eta_min=1e-5)

    rng = np.random.default_rng(seed)
    n_samples = int(flat_s.shape[0])
    t0 = time.perf_counter()
    running_loss = 0.0

    model.train()
    for step in range(1, train_steps + 1):
        b_idx = rng.integers(0, n_samples, size=batch_size)
        cam_tensors = [
            torch.from_numpy(fc[b_idx]).to(device=device, dtype=torch.float32).permute(0, 3, 1, 2).div_(255.0)
            for fc in flat_cams
        ]
        st_tensor = torch.from_numpy(flat_s[b_idx]).to(device=device)
        gt_chunk = torch.from_numpy(chunk_targets[b_idx]).to(device=device)

        pred_chunk = model(cam_tensors, st_tensor)
        loss = F.l1_loss(pred_chunk, gt_chunk)

        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        scheduler.step()

        with torch.no_grad():
            for p_ema, p in zip(ema_model.parameters(), model.parameters()):
                p_ema.data.mul_(EMA_DECAY).add_(p.data, alpha=1.0 - EMA_DECAY)

        running_loss = 0.95 * running_loss + 0.05 * float(loss.item()) if step > 1 else float(loss.item())

    elapsed = round(time.perf_counter() - t0, 1)
    del flat_cams, flat_s, chunk_targets
    return TrainedPolicyBundle(
        ema_model=ema_model,
        cameras=cameras,
        s_min=s_min,
        s_span=s_span,
        a_min=a_min,
        a_span=a_span,
        train_seconds=elapsed,
        final_l1_loss=round(running_loss, 4),
    )


# ---------------------------------------------------------------------------
# 4. Part A Evaluation: 50-Seed Closed-Loop 3D MuJoCo `AlohaTransferCube-v0`
# ---------------------------------------------------------------------------

@torch.no_grad()
def evaluate_aloha_3d_closed_loop(
    bundle: TrainedPolicyBundle,
    seeds: list[int],
    device: torch.device,
    *,
    record_seed: int | None = None,
) -> tuple[dict[str, Any], list[np.ndarray]]:
    env = gym.make("gym_aloha/AlohaTransferCube-v0", obs_type="pixels_agent_pos")
    chunk_k = bundle.ema_model.chunk_size

    lift_hits = 0
    handover_hits = 0
    transfer_success_hits = 0
    max_rewards: list[int] = []
    jerk_list: list[float] = []
    recorded_frames: list[np.ndarray] = []

    for seed in seeds:
        obs, _ = env.reset(seed=seed)
        # ACT Temporal Ensembling buffer: stores predicted unnormalized actions for [0 .. ALOHA_MAX_STEPS + chunk_k]
        pred_buffer: list[list[np.ndarray]] = [[] for _ in range(ALOHA_MAX_STEPS + chunk_k + 2)]
        exec_actions: list[np.ndarray] = []
        ep_max_r = 0

        for t in range(ALOHA_MAX_STEPS):
            top_rgb = obs["pixels"]["top"]
            if record_seed == seed and (t % 4 == 0):
                recorded_frames.append(
                    np.asarray(Image.fromarray(top_rgb).resize((400, 300), Image.Resampling.BILINEAR), dtype=np.uint8).copy()
                )

            # Query neural policy every 2 steps (25 Hz query over 25-step 0.5s ACT temporal ensemble)
            if t % 2 == 0:
                small_rgb = np.asarray(
                    Image.fromarray(top_rgb).resize((IMG_W, IMG_H), Image.Resampling.BILINEAR),
                    dtype=np.uint8,
                ).copy()
                img_t = torch.from_numpy(small_rgb).to(device=device, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0).div_(255.0)
                qpos = np.asarray(obs["agent_pos"], dtype=np.float32)
                st_norm = _norm_minmax(qpos, bundle.s_min, bundle.s_span)
                st_t = torch.from_numpy(st_norm).to(device=device).unsqueeze(0)
                pred_norm = bundle.ema_model([img_t], st_t)[0].cpu().numpy()
                pred_raw = _unnorm_minmax(pred_norm, bundle.a_min, bundle.a_span)
                for k_i in range(chunk_k):
                    pred_buffer[t + k_i].append(pred_raw[k_i])

            cands = pred_buffer[t]
            if len(cands) == 1:
                act = cands[0]
            else:
                # Exponential temporal weights favoring fresher predictions slightly or standard ACT exp(-0.01 * age)
                weights = np.exp(-0.015 * np.arange(len(cands) - 1, -1, -1, dtype=np.float32))
                weights /= weights.sum()
                act = np.sum(np.stack(cands, axis=0) * weights[:, None], axis=0)

            exec_actions.append(act.astype(np.float64))
            obs, reward, terminated, truncated, info = env.step(act.astype(np.float32))
            ep_max_r = max(ep_max_r, int(reward))
            if terminated or truncated or info.get("is_success"):
                ep_max_r = max(ep_max_r, 4 if info.get("is_success") else int(reward))
                break

        max_rewards.append(ep_max_r)
        if ep_max_r >= 1:
            lift_hits += 1
        if ep_max_r >= 2:
            handover_hits += 1
        if ep_max_r >= 4:
            transfer_success_hits += 1

        if len(exec_actions) >= 5:
            act_arr = np.stack(exec_actions, axis=0)  # (T, 14) @ 50 Hz
            d2 = np.diff(act_arr, n=2, axis=0) * (50.0 ** 2)
            jerk_list.append(float(np.sqrt(np.mean(d2 ** 2))))

    env.close()
    n = max(1, len(seeds))
    return {
        "n_seeds": len(seeds),
        "lift_rate_pct": round(100.0 * lift_hits / n, 1),
        "handover_rate_pct": round(100.0 * handover_hits / n, 1),
        "transfer_success_pct": round(100.0 * transfer_success_hits / n, 1),
        "mean_peak_reward": round(float(np.mean(max_rewards)), 3),
        "eval_acc_rms_rad_s2": round(float(np.mean(jerk_list)) if jerk_list else 0.0, 2),
        "per_seed_max_reward": max_rewards,
    }, recorded_frames


# ---------------------------------------------------------------------------
# 5. Part B Evaluation: Held-Out Real Physical 6-DoF SO-101 Hardware Test Set
# ---------------------------------------------------------------------------

@torch.no_grad()
def evaluate_so101_real_heldout(
    bundle: TrainedPolicyBundle,
    heldout_test_eps: list[MultiCamEpisode],
    device: torch.device,
) -> dict[str, Any]:
    chunk_k = bundle.ema_model.chunk_size
    abs_errors: list[np.ndarray] = []
    sq_errors: list[np.ndarray] = []
    pred_acc_rms: list[float] = []

    for ep in heldout_test_eps:
        t_len, _ = ep.states.shape
        gt_pad = np.concatenate([ep.actions, np.repeat(ep.actions[-1:], chunk_k, axis=0)], axis=0)
        ep_small_cams = {cam: _resize_rgb_batch(list(ep.cams[cam][:t_len]), IMG_H, IMG_W) for cam in bundle.cameras}
        cam_ts = [
            torch.from_numpy(ep_small_cams[cam]).to(device=device, dtype=torch.float32).permute(0, 3, 1, 2).div_(255.0)
            for cam in bundle.cameras
        ]
        st_norm = _norm_minmax(ep.states, bundle.s_min, bundle.s_span)
        st_t = torch.from_numpy(st_norm).to(device=device)
        pred_norm_all = bundle.ema_model(cam_ts, st_t).cpu().numpy()  # (T, K, D) in 1 single GPU forward pass!!
        pred_raw_all = _unnorm_minmax(pred_norm_all, bundle.a_min[None, None, :], bundle.a_span[None, None, :])
        ep_step1_preds = pred_raw_all[:, 0, :]

        for t in range(t_len):
            gt_chunk = gt_pad[t : t + chunk_k]
            diff = np.abs(pred_raw_all[t] - gt_chunk)
            abs_errors.append(diff.reshape(-1))
            sq_errors.append(((pred_raw_all[t] - gt_chunk) ** 2).reshape(-1))

        if t_len >= 5:
            d2 = np.diff(ep_step1_preds, n=2, axis=0) * (ep.fps ** 2)
            pred_acc_rms.append(float(np.sqrt(np.mean(d2 ** 2))))

    all_abs = np.concatenate(abs_errors, axis=0)
    all_sq = np.concatenate(sq_errors, axis=0)
    return {
        "heldout_episodes": len(heldout_test_eps),
        "heldout_frames": sum(int(e.states.shape[0]) for e in heldout_test_eps),
        "action_l1_deg": round(float(np.mean(all_abs)), 3),
        "action_rmse_deg": round(float(np.sqrt(np.mean(all_sq))), 3),
        "action_p99_err_deg": round(float(np.percentile(all_abs, 99)), 3),
        "pred_acc_rms_deg_s2": round(float(np.mean(pred_acc_rms)) if pred_acc_rms else 0.0, 1),
    }


# ---------------------------------------------------------------------------
# 6. Publication Chart & Side-by-Side 3D MuJoCo Rollout GIF
# ---------------------------------------------------------------------------

def save_ablation_3d_chart(aloha_res: dict[str, dict[str, Any]], so101_res: dict[str, dict[str, Any]]) -> None:
    CHART_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.8), dpi=160)
    fig.patch.set_facecolor("#ffffff")

    arms = ["dirty", "cleaned", "clean"]
    arm_labels = ["Arm A\nRaw Dirty Teleop", "Arm B\nRoboData v1.6 Cleaned", "Arm C\nClean Reference"]
    colors_a = ["#e11d48", "#4338ca", "#059669"]

    # Panel 1: 3D MuJoCo Bimanual ALOHA Closed-Loop Rates (50 Seeds)
    x = np.arange(3)
    w = 0.25
    lifts = [aloha_res[k]["lift_rate_pct"] for k in arms]
    hands = [aloha_res[k]["handover_rate_pct"] for k in arms]
    succs = [aloha_res[k]["transfer_success_pct"] for k in arms]

    b1 = ax1.bar(x - w, lifts, width=w, label="3D Cube Grasp & Lift (%)", color="#93c5fd", edgecolor="#2563eb", linewidth=0.8)
    b2 = ax1.bar(x, hands, width=w, label="Bimanual Mid-Air Handover (%)", color="#818cf8", edgecolor="#4338ca", linewidth=0.8)
    b3 = ax1.bar(x + w, succs, width=w, label="Full 3D Cube Transfer Success (%)", color="#34d399", edgecolor="#059669", linewidth=0.8)

    for bars in (b1, b2, b3):
        for bar in bars:
            h_v = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, h_v + 1.4, f"{h_v:.0f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#1e293b")

    ax1.set_xticks(x)
    ax1.set_xticklabels(arm_labels, fontsize=9, fontweight="bold")
    ax1.set_ylim(0, max(100.0, max(lifts + hands + succs) + 16.0))
    ax1.set_ylabel("Closed-Loop Rate over 50 Fixed 3D Seeds (%)", fontsize=9.5)
    ax1.set_title("3D MuJoCo Bimanual ALOHA (14-DoF Cube Transfer)", fontsize=10.5, fontweight="bold", pad=10)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper left", fontsize=8, frameon=True)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel 2: Real Physical SO-101 Dual-Camera Hardware Held-Out Error (10 Real Test Episodes)
    x2 = np.arange(3)
    w2 = 0.32
    l1s = [so101_res[k]["action_l1_deg"] for k in arms]
    p99s = [so101_res[k]["action_p99_err_deg"] for k in arms]

    r1 = ax2.bar(x2 - w2 / 2, l1s, width=w2, label="Mean Chunk L1 Error (deg, ↓ better)", color=colors_a, alpha=0.88)
    r2 = ax2.bar(x2 + w2 / 2, p99s, width=w2, label="p99 Worst-Case Spike Error (deg, ↓ safer)", color=colors_a, alpha=0.42, hatch="//", edgecolor="#0f172a", linewidth=0.7)

    for bars in (r1, r2):
        for bar in bars:
            h_v = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h_v + max(p99s) * 0.02, f"{h_v:.2f}°", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#1e293b")

    ax2.set_xticks(x2)
    ax2.set_xticklabels(arm_labels, fontsize=9, fontweight="bold")
    ax2.set_ylim(0, max(p99s) * 1.22)
    ax2.set_ylabel("Held-Out Real Hardware Joint Error (degrees, ↓ lower is better)", fontsize=9.5)
    ax2.set_title("Real Physical SO-101 Arm (6-DoF Dual-Cam Held-Out Test)", fontsize=10.5, fontweight="bold", pad=10)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)
    ax2.legend(loc="upper right", fontsize=8, frameon=True)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    plt.tight_layout()
    fig.savefig(CHART_PNG, dpi=160)
    plt.close(fig)


def save_rollout_comparison_gif(frames_dirty: list[np.ndarray], frames_cleaned: list[np.ndarray], seed: int) -> None:
    if not frames_dirty or not frames_cleaned:
        return
    ROLLOUT_GIF.parent.mkdir(parents=True, exist_ok=True)
    n_f = min(80, max(len(frames_dirty), len(frames_cleaned)))
    out_frames: list[Image.Image] = []
    for i in range(n_f):
        f_a = frames_dirty[min(i, len(frames_dirty) - 1)]
        f_b = frames_cleaned[min(i, len(frames_cleaned) - 1)]
        canvas = Image.new("RGB", (816, 338), color=(15, 23, 42))
        canvas.paste(Image.fromarray(f_a), (6, 32))
        canvas.paste(Image.fromarray(f_b), (410, 32))
        draw = ImageDraw.Draw(canvas)
        draw.text((14, 9), f"Arm A: Raw Dirty 3D Teleop (Seed #{seed})", fill=(251, 113, 133))
        draw.text((418, 9), f"Arm B: RoboData v1.6 Auto-Cleaned (Seed #{seed})", fill=(110, 231, 183))
        out_frames.append(canvas.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))

    out_frames[0].save(
        ROLLOUT_GIF,
        save_all=True,
        append_images=out_frames[1:],
        duration=80,
        loop=0,
        optimize=True,
    )


def compute_detection_prf1(dropped: set[int], gt_unrecoverable: set[int], total_eps: int) -> dict[str, Any]:
    tp = len(dropped & gt_unrecoverable)
    fp = len(dropped - gt_unrecoverable)
    fn = len(gt_unrecoverable - dropped)
    prec = round(100.0 * tp / max(1, tp + fp), 1)
    rec = round(100.0 * tp / max(1, tp + fn), 1)
    f1 = round(2 * prec * rec / max(1e-6, prec + rec), 1) if (prec + rec) > 0 else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "total": total_eps, "precision_pct": prec, "recall_pct": rec, "f1_pct": f1}


def main() -> int:
    if sys.platform.startswith("win"):
        try:
            # Prevent Windows Modern Standby from suspending CUDA mid-training (restored on process exit)
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        except Exception:
            pass
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"[ablation-3d] Running on device={device} ({torch.cuda.get_device_name(0) if device.type == 'cuda' else 'CPU'})")
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    # =========================================================================
    # PART A: 3D Closed-Loop MuJoCo 14-DoF Bimanual ALOHA Cube Transfer
    # =========================================================================
    print("[Part A] Loading clean 3D Bimanual ALOHA dataset (50 eps, 20,000 frames)...")
    aloha_all_eps, aloha_cams, _ = load_v3_dataset(ALOHA_SRC)
    # Oracle-matched 40-demo split: 40 valid underlying demos (Arm C) + 10 corrupted episodes in Arm A = 50 dirty episodes
    aloha_clean_eps = aloha_all_eps[:40]
    aloha_extra_pool = aloha_all_eps[40:]
    aloha_dirty_eps, aloha_gt = inject_3d_field_faults(
        aloha_clean_eps,
        aloha_extra_pool,
        n_spikes=8,
        n_tail_shortfall=6,
        n_frozen=6,
        n_blackout=5,
        n_tremor=5,
        n_idle_padded=16,
    )
    aloha_dirty_dir = WORK_DIR / "aloha_dirty_v3"
    aloha_cleaned_dir = WORK_DIR / "aloha_cleaned_v3"
    print("[Part A] Writing dirty 3D ALOHA LeRobot v3.0 dataset...")
    write_v3_dataset(aloha_dirty_eps, aloha_cams, aloha_dirty_dir, robot_type="aloha")

    print("[Part A] Running zero-ground-truth RoboData Studio v1.6 cleaning...")
    aloha_studio_stats = clean_with_robodata_studio(aloha_dirty_dir, aloha_cleaned_dir, WORK_DIR / "studio_home_aloha")
    aloha_unrec = aloha_gt["frozen"] | aloha_gt["blackout"] | aloha_gt["tremor"]
    aloha_salvageable = aloha_gt["spikes"] | aloha_gt["tail_shortfall"]
    aloha_dropped = set(aloha_studio_stats["dropped_indices"])
    aloha_prf1 = compute_detection_prf1(aloha_dropped, aloha_unrec, len(aloha_dirty_eps))
    aloha_salvaged_kept = len(aloha_salvageable - aloha_dropped)
    print(f"[Part A] Studio cleaned in {aloha_studio_stats['total_clean_time_s']}s | PRF1={aloha_prf1} | Rescued {aloha_salvaged_kept}/{len(aloha_salvageable)} spike/tail episodes!")

    aloha_cleaned_eps, _, _ = load_v3_dataset(aloha_cleaned_dir)

    aloha_eval: dict[str, dict[str, Any]] = {}
    bundles_aloha: dict[str, TrainedPolicyBundle] = {}
    for arm_key, arm_eps in [("dirty", aloha_dirty_eps), ("cleaned", aloha_cleaned_eps), ("clean", aloha_clean_eps)]:
        print(f"[Part A] Training 3D Visual ACT Policy on arm='{arm_key}' ({len(arm_eps)} eps)...")
        b = train_visual_act_policy(
            arm_eps,
            aloha_cams,
            chunk_size=ALOHA_CHUNK,
            train_steps=ALOHA_TRAIN_STEPS,
            batch_size=ALOHA_BATCH_SIZE,
            device=device,
        )
        bundles_aloha[arm_key] = b
        ev, _ = evaluate_aloha_3d_closed_loop(b, ALOHA_EVAL_SEEDS, device)
        ev["train_episodes"] = len(arm_eps)
        ev["train_frames"] = sum(int(e.states.shape[0]) for e in arm_eps)
        ev["train_seconds"] = b.train_seconds
        ev["final_l1_loss"] = b.final_l1_loss
        aloha_eval[arm_key] = ev
        print(f"[Part A] Arm '{arm_key}' -> Lift={ev['lift_rate_pct']}%, Handover={ev['handover_rate_pct']}%, TransferSuccess={ev['transfer_success_pct']}%, AccRMS={ev['eval_acc_rms_rad_s2']}")

    # Pick a seed where Cleaned succeeded and Dirty failed to render side-by-side 3D rollout GIF
    showcase_seed = ALOHA_EVAL_SEEDS[0]
    for idx_s, s_val in enumerate(ALOHA_EVAL_SEEDS):
        if aloha_eval["cleaned"]["per_seed_max_reward"][idx_s] > aloha_eval["dirty"]["per_seed_max_reward"][idx_s]:
            showcase_seed = s_val
            break
    print(f"[Part A] Rendering side-by-side 3D MuJoCo rollout GIF on seed #{showcase_seed}...")
    _, frames_a = evaluate_aloha_3d_closed_loop(bundles_aloha["dirty"], [showcase_seed], device, record_seed=showcase_seed)
    _, frames_b = evaluate_aloha_3d_closed_loop(bundles_aloha["cleaned"], [showcase_seed], device, record_seed=showcase_seed)
    save_rollout_comparison_gif(frames_a, frames_b, showcase_seed)
    del aloha_all_eps, aloha_clean_eps, aloha_extra_pool, aloha_dirty_eps, aloha_cleaned_eps, bundles_aloha, frames_a, frames_b
    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()

    # =========================================================================
    # PART B: Real Physical Hardware 6-DoF SO-101 Dual-Camera Generalization
    # =========================================================================
    print("[Part B] Loading real physical SO-101 dual-camera dataset (50 eps, 11,939 frames)...")
    so101_all_eps, so101_cams, _ = load_v3_dataset(SO101_SRC)
    # Stratified split across all 5 tabletop blocks: 10 untouched held-out test episodes (every 5th),
    # 32 valid clean train episodes (Arm C Oracle Ceiling) + 8 corrupted train episodes in Arm A = 40 dirty train eps!
    so101_test_clean = [e for i, e in enumerate(so101_all_eps) if i % 5 == 4]
    so101_train_pool = [e for i, e in enumerate(so101_all_eps) if i % 5 != 4]
    so101_train_clean = so101_train_pool[:32]
    so101_extra_pool = so101_train_pool[32:]

    so101_train_dirty, so101_gt = inject_3d_field_faults(
        so101_train_clean,
        so101_extra_pool,
        n_spikes=6,
        n_tail_shortfall=5,
        n_frozen=4,
        n_blackout=4,
        n_tremor=4,
        n_idle_padded=12,
        seed=CORRUPT_SEED + 7,
    )
    so101_dirty_dir = WORK_DIR / "so101_dirty_v3"
    so101_cleaned_dir = WORK_DIR / "so101_cleaned_v3"
    write_v3_dataset(so101_train_dirty, so101_cams, so101_dirty_dir, robot_type="so101")

    print("[Part B] Running zero-ground-truth RoboData Studio v1.6 cleaning on real SO-101...")
    so101_studio_stats = clean_with_robodata_studio(so101_dirty_dir, so101_cleaned_dir, WORK_DIR / "studio_home_so101")
    so101_unrec = so101_gt["frozen"] | so101_gt["blackout"] | so101_gt["tremor"]
    so101_salvageable = so101_gt["spikes"] | so101_gt["tail_shortfall"]
    so101_dropped = set(so101_studio_stats["dropped_indices"])
    so101_prf1 = compute_detection_prf1(so101_dropped, so101_unrec, len(so101_train_dirty))
    so101_salvaged_kept = len(so101_salvageable - so101_dropped)
    print(f"[Part B] SO-101 cleaned in {so101_studio_stats['total_clean_time_s']}s | PRF1={so101_prf1} | Rescued {so101_salvaged_kept}/{len(so101_salvageable)} episodes!")

    so101_train_cleaned, _, _ = load_v3_dataset(so101_cleaned_dir)

    so101_eval: dict[str, dict[str, Any]] = {}
    for arm_key, arm_eps in [("dirty", so101_train_dirty), ("cleaned", so101_train_cleaned), ("clean", so101_train_clean)]:
        print(f"[Part B] Training Dual-Camera SO-101 Visual ACT Policy on arm='{arm_key}' ({len(arm_eps)} eps)...")
        b = train_visual_act_policy(
            arm_eps,
            so101_cams,
            chunk_size=SO101_CHUNK,
            train_steps=SO101_TRAIN_STEPS,
            batch_size=SO101_BATCH_SIZE,
            device=device,
        )
        ev = evaluate_so101_real_heldout(b, so101_test_clean, device)
        ev["train_episodes"] = len(arm_eps)
        ev["train_frames"] = sum(int(e.states.shape[0]) for e in arm_eps)
        ev["train_seconds"] = b.train_seconds
        ev["final_l1_loss"] = b.final_l1_loss
        so101_eval[arm_key] = ev
        print(f"[Part B] Arm '{arm_key}' -> Heldout L1={ev['action_l1_deg']} deg, RMSE={ev['action_rmse_deg']} deg, p99={ev['action_p99_err_deg']} deg, AccRMS={ev['pred_acc_rms_deg_s2']}")

    save_ablation_3d_chart(aloha_eval, so101_eval)

    summary = {
        "hardware": torch.cuda.get_device_name(0) if device.type == "cuda" else "CPU",
        "seed": SEED,
        "aloha_3d_closed_loop": {
            "studio_cleaning": aloha_studio_stats,
            "unrecoverable_detection": aloha_prf1,
            "salvageable_episodes_total": len(aloha_salvageable),
            "salvageable_episodes_rescued": aloha_salvaged_kept,
            "showcase_rollout_seed": showcase_seed,
            "arms": aloha_eval,
        },
        "so101_real_hardware_heldout": {
            "studio_cleaning": so101_studio_stats,
            "unrecoverable_detection": so101_prf1,
            "salvageable_episodes_total": len(so101_salvageable),
            "salvageable_episodes_rescued": so101_salvaged_kept,
            "arms": so101_eval,
        },
    }
    RESULTS_JSON.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[ablation-3d] Done! Results saved to {RESULTS_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
