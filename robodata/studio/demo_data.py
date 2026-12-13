"""Built-in cached 12-episode LeRobot v3.0 demo dataset with real synthetic bad demos.

Allows any first-time user to click "一键体验内置坏片 Demo" and immediately see:
  - Bad-first ranking (camera blackout, single-frame tactile spike, frozen joint,
    severe head/tail idle dead-zone with auto-trim suggestions, high action jerk,
    gripper chatter) alongside 5 clean smooth demonstrations.
  - Synchronized dual-camera MP4 streams (cam_high + cam_wrist) at 20 FPS.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import threading

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..config import runtime_home
from .lerobot_stats import write_lerobot_v3_tasks_parquet

DEMO_VERSION = "studio-demo-v1"
DEMO_FPS = 20
DEMO_CAMERAS = ("observation.images.cam_high", "observation.images.cam_wrist")
DEMO_STATE_NAMES = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
_DEMO_LOCK = threading.Lock()


def _render_frame(
    width: int,
    height: int,
    *,
    ep_idx: int,
    frame_idx: int,
    total_frames: int,
    camera_idx: int,
    arm_angle: float,
    gripper_val: float,
    blackout: bool = False,
    spike: bool = False,
) -> np.ndarray:
    """Render a crisp, fast synthetic robotics camera frame using pure NumPy."""
    if blackout:
        return np.zeros((height, width, 3), dtype=np.uint8)

    # Clean dark-slate lab table background
    img = np.empty((height, width, 3), dtype=np.uint8)
    if camera_idx == 0:
        img[:, :] = (24, 29, 38)
        # Tabletop surface in lower half
        img[height // 2 :, :] = (36, 42, 54)
        # Subtle grid lines on tabletop
        img[height // 2 :: 24, :] = (48, 56, 70)
        img[height // 2 :, :: 32] = (48, 56, 70)
    else:
        img[:, :] = (20, 26, 34)
        img[height // 3 :, :] = (30, 38, 48)

    # Target object cube on table
    cx = int(width * (0.62 if camera_idx == 0 else 0.50))
    cy = int(height * (0.68 if camera_idx == 0 else 0.58))
    cube_size = 18 if camera_idx == 0 else 26
    img[cy - cube_size : cy + cube_size, cx - cube_size : cx + cube_size] = (218, 128, 52)

    # Moving end-effector / robotic link bar driven by actual joint angle
    phase = max(-1.0, min(1.0, arm_angle))
    ee_x = int(width * (0.5 + 0.28 * phase))
    ee_y = int(height * (0.42 + 0.22 * math.sin(phase * 1.4 + camera_idx * 0.5)))
    ee_x = max(24, min(width - 24, ee_x))
    ee_y = max(24, min(height - 24, ee_y))

    # Arm base -> end-effector segment
    base_x = width // 4 if camera_idx == 0 else width // 2
    base_y = height - 18 if camera_idx == 0 else 16
    steps = 40
    for s in range(steps + 1):
        t = s / steps
        px = int(base_x + (ee_x - base_x) * t)
        py = int(base_y + (ee_y - base_y) * t)
        img[max(0, py - 4) : min(height, py + 4), max(0, px - 4) : min(width, px + 4)] = (148, 163, 184)

    # Gripper jaws opening/closing with gripper_val in [0, 1]
    gap = int(6 + 16 * max(0.0, min(1.0, gripper_val)))
    jaw_color = (56, 189, 248) if not spike else (239, 68, 68)
    img[max(0, ee_y - 8) : min(height, ee_y + 12), max(0, ee_x - gap - 4) : max(0, ee_x - gap + 2)] = jaw_color
    img[max(0, ee_y - 8) : min(height, ee_y + 12), min(width, ee_x + gap - 2) : min(width, ee_x + gap + 4)] = jaw_color

    # Progress bar along bottom edge (visually confirms real playback & freeze detection)
    prog_w = max(2, int((frame_idx + 1) / max(1, total_frames) * (width - 16)))
    img[height - 6 : height - 2, 8 : 8 + prog_w] = (34, 197, 94) if not spike else (239, 68, 68)

    # Subtle episode indicator strip top-left
    bar_x = 8 + (ep_idx % 12) * 10
    img[8:14, bar_x : min(width - 8, bar_x + 8)] = (99, 102, 241)
    return img


def _build_episode_signals(ep_idx: int, n_frames: int) -> tuple[np.ndarray, np.ndarray, dict]:
    """Generate realistic 6-DOF teleop trajectories with deliberate bad episodes for ep 0..6."""
    t = np.linspace(0.0, 1.0, n_frames, dtype=np.float64)
    base = np.zeros((n_frames, 6), dtype=np.float64)
    # Smooth pick-and-place motion across 5 joints + 1 gripper
    phase_offset = (ep_idx % 5) * 0.18
    base[:, 0] = 0.85 * np.sin(np.pi * t + phase_offset)
    base[:, 1] = -0.4 + 0.75 * np.sin(np.pi * t)
    base[:, 2] = 0.65 * np.cos(np.pi * t * 1.1)
    base[:, 3] = 0.35 * np.sin(2.0 * np.pi * t)
    base[:, 4] = 0.25 * np.cos(1.5 * np.pi * t)
    # Smooth gripper: open (0.9) -> close at grasp (0.1) -> release (0.85)
    gripper = np.where(t < 0.35, 0.9, np.where(t < 0.78, 0.12, 0.88)).astype(np.float64)
    base[:, 5] = gripper

    state = base.copy()
    action = base + 0.015 * np.sin(np.pi * t)[:, None]
    meta_flags: dict = {"blackout_cam1": False, "spike_frame": None, "task": "Pick orange cube and place in tray"}

    if ep_idx == 0:
        # Camera blackout in wrist camera during middle 40% of episode
        meta_flags["blackout_cam1"] = True
        meta_flags["task"] = "Pick orange cube [故障: 腕部相机黑屏]"
    elif ep_idx == 1:
        # Single-frame sensor spike at frame 42
        spike_f = min(42, n_frames - 5)
        state[spike_f, 2] -= 18.5
        action[spike_f, 2] -= 18.5
        meta_flags["spike_frame"] = spike_f
        meta_flags["task"] = "Pick orange cube [故障: 关节单帧毛刺]"
    elif ep_idx == 2:
        # Completely frozen deadlock joint signal
        state[:, :] = 0.25
        action[:, :] = 0.25
        meta_flags["task"] = "Pick orange cube [故障: 传感器死锁不动]"
    elif ep_idx == 3:
        # Severe head & tail idle dead-zone (35% head + 25% tail!)
        h_cut = int(n_frames * 0.34)
        t_cut = int(n_frames * 0.74)
        active_len = t_cut - h_cut
        ta = np.linspace(0.0, 1.0, active_len)
        act_sig = np.zeros((active_len, 6), dtype=np.float64)
        act_sig[:, 0] = 0.9 * np.sin(np.pi * ta)
        act_sig[:, 1] = -0.3 + 0.8 * np.sin(np.pi * ta)
        act_sig[:, 2] = 0.6 * np.cos(np.pi * ta)
        act_sig[:, 3] = 0.3 * np.sin(2 * np.pi * ta)
        act_sig[:, 4] = 0.2 * np.cos(np.pi * ta)
        act_sig[:, 5] = np.where(ta < 0.35, 0.9, np.where(ta < 0.78, 0.1, 0.9))
        state[:h_cut] = act_sig[0]
        state[h_cut:t_cut] = act_sig
        state[t_cut:] = act_sig[-1]
        action = state.copy()
        meta_flags["task"] = "Pick orange cube [提示: 首尾超长静止死区]"
    elif ep_idx == 4:
        # High action jerk / teleop tremor sawtooth
        saw = np.where(np.arange(n_frames) % 2 == 0, 0.28, -0.28)
        action[:, 0] += saw
        action[:, 1] -= saw * 0.9
        action[:, 2] += saw * 0.8
        meta_flags["task"] = "Pick orange cube [提示: 遥操作高频手抖 Jerk]"
    elif ep_idx == 5:
        # Gripper chatter hesitation during grasp window
        chatter_idx = np.arange(30, min(68, n_frames))
        action[chatter_idx, 5] = np.where((chatter_idx % 4) < 2, 0.92, 0.08)
        state[chatter_idx, 5] = action[chatter_idx, 5]
        meta_flags["task"] = "Pick orange cube [提示: 夹爪犹豫反复抽搐]"
    elif ep_idx == 6:
        # Moderate head idle (22% head idle)
        h_cut = int(n_frames * 0.24)
        active_len = n_frames - h_cut
        ta = np.linspace(0.0, 1.0, active_len)
        act_sig = np.zeros((active_len, 6), dtype=np.float64)
        act_sig[:, 0] = 0.85 * np.sin(np.pi * ta)
        act_sig[:, 1] = -0.35 + 0.7 * np.sin(np.pi * ta)
        act_sig[:, 2] = 0.55 * np.cos(np.pi * ta)
        act_sig[:, 3] = 0.3 * np.sin(2 * np.pi * ta)
        act_sig[:, 4] = 0.2 * np.cos(np.pi * ta)
        act_sig[:, 5] = np.where(ta < 0.35, 0.9, np.where(ta < 0.78, 0.12, 0.88))
        state[:h_cut] = act_sig[0]
        state[h_cut:] = act_sig
        action = state.copy()
        meta_flags["task"] = "Pick orange cube [提示: 开头等待死区]"

    return state.astype(np.float32), action.astype(np.float32), meta_flags


def bundled_real_demo_dir() -> Path | None:
    """Return the bundled Apache-2.0 real SO-101 robot demo directory if present."""
    candidate = (Path(__file__).resolve().parents[1] / "_demo_so101_real").resolve()
    if (candidate / "meta" / "info.json").is_file():
        return candidate
    return None


def ensure_studio_demo(cache_root: Path | None = None) -> Path:
    """Return bundled real SO-101 robot demo (default) or build isolated synthetic fixture."""
    if cache_root is None:
        real_dir = bundled_real_demo_dir()
        if real_dir is not None:
            return real_dir
    root = (cache_root or (runtime_home() / "studio_demo_v1")).resolve()
    marker = root / ".demo_ready.json"
    with _DEMO_LOCK:
        if marker.is_file():
            try:
                if json.loads(marker.read_text(encoding="utf-8")).get("version") == DEMO_VERSION:
                    return root
            except (OSError, ValueError):
                pass
        return _build_studio_demo(root, marker)


def _build_studio_demo(root: Path, marker: Path) -> Path:

    (root / "meta" / "episodes" / "chunk-000").mkdir(parents=True, exist_ok=True)
    (root / "data" / "chunk-000").mkdir(parents=True, exist_ok=True)
    for cam in DEMO_CAMERAS:
        (root / "videos" / cam / "chunk-000").mkdir(parents=True, exist_ok=True)

    width, height = 256, 160
    n_episodes = 12
    frames_per_ep = [100, 90, 80, 140, 95, 95, 110, 90, 95, 85, 100, 90]

    all_ep_idx: list[int] = []
    all_frame_idx: list[int] = []
    all_index: list[int] = []
    all_ts: list[float] = []
    all_task_idx: list[int] = []
    all_state: list[list[float]] = []
    all_action: list[list[float]] = []

    episode_rows: list[dict] = []
    tasks_list: list[str] = []
    task_to_idx: dict[str, int] = {}

    # Encode both shared v3.0 MP4 files cleanly in a single pass
    video_paths = {
        cam: root / "videos" / cam / "chunk-000" / "file-000.mp4"
        for cam in DEMO_CAMERAS
    }
    containers = {}
    streams = {}
    try:
        for cam, vpath in video_paths.items():
            container = av.open(str(vpath), mode="w")
            containers[cam] = container
            stream = container.add_stream("h264", rate=DEMO_FPS)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset": "ultrafast", "crf": "28", "g": str(DEMO_FPS)}
            streams[cam] = stream
    except BaseException:
        for container in containers.values():
            container.close()
        raise

    global_frame = 0
    try:
        for ep_idx in range(n_episodes):
            n_frames = frames_per_ep[ep_idx]
            state, action, flags = _build_episode_signals(ep_idx, n_frames)
            task_text = flags["task"]
            if task_text not in task_to_idx:
                task_to_idx[task_text] = len(tasks_list)
                tasks_list.append(task_text)
            t_idx = task_to_idx[task_text]

            from_index = global_frame
            from_ts = round(global_frame / DEMO_FPS, 6)

            for f in range(n_frames):
                all_ep_idx.append(ep_idx)
                all_frame_idx.append(f)
                all_index.append(global_frame)
                all_ts.append(round(f / DEMO_FPS, 6))
                all_task_idx.append(t_idx)
                all_state.append(state[f].tolist())
                all_action.append(action[f].tolist())

                is_spike = flags["spike_frame"] == f
                for cam_i, cam in enumerate(DEMO_CAMERAS):
                    blackout = bool(cam_i == 1 and flags["blackout_cam1"] and (n_frames * 0.25 <= f <= n_frames * 0.70))
                    rgb = _render_frame(
                        width,
                        height,
                        ep_idx=ep_idx,
                        frame_idx=f,
                        total_frames=n_frames,
                        camera_idx=cam_i,
                        arm_angle=float(state[f, 0]),
                        gripper_val=float(state[f, 5]),
                        blackout=blackout,
                        spike=is_spike,
                    )
                    frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                    frame.pts = global_frame
                    for packet in streams[cam].encode(frame):
                        containers[cam].mux(packet)
                global_frame += 1

            to_ts = round(global_frame / DEMO_FPS, 6)
            row = {
                "episode_index": ep_idx,
                "tasks": [task_text],
                "length": n_frames,
                "dataset_from_index": from_index,
                "dataset_to_index": global_frame,
                "data/chunk_index": 0,
                "data/file_index": 0,
            }
            for cam in DEMO_CAMERAS:
                row[f"videos/{cam}/chunk_index"] = 0
                row[f"videos/{cam}/file_index"] = 0
                row[f"videos/{cam}/from_timestamp"] = from_ts
                row[f"videos/{cam}/to_timestamp"] = to_ts
            episode_rows.append(row)

        for cam in DEMO_CAMERAS:
            for packet in streams[cam].encode():
                containers[cam].mux(packet)
    finally:
        for container in containers.values():
            container.close()

    # Write data parquet
    data_table = pa.table({
        "episode_index": pa.array(all_ep_idx, type=pa.int64()),
        "frame_index": pa.array(all_frame_idx, type=pa.int64()),
        "index": pa.array(all_index, type=pa.int64()),
        "timestamp": pa.array(all_ts, type=pa.float32()),
        "task_index": pa.array(all_task_idx, type=pa.int64()),
        "observation.state": pa.array(all_state, type=pa.list_(pa.float32())),
        "action": pa.array(all_action, type=pa.list_(pa.float32())),
    })
    pq.write_table(data_table, root / "data" / "chunk-000" / "file-000.parquet")

    # Write meta/episodes & meta/tasks parquet (official v3.0 index-based tasks.parquet)
    pq.write_table(pa.Table.from_pylist(episode_rows), root / "meta" / "episodes" / "chunk-000" / "file-000.parquet")
    write_lerobot_v3_tasks_parquet(root / "meta" / "tasks.parquet", tasks_list)

    # Write meta/info.json
    features = {
        "observation.state": {"dtype": "float32", "shape": [6], "names": DEMO_STATE_NAMES},
        "action": {"dtype": "float32", "shape": [6], "names": DEMO_STATE_NAMES},
        "timestamp": {"dtype": "float32", "shape": [1]},
        "frame_index": {"dtype": "int64", "shape": [1]},
        "episode_index": {"dtype": "int64", "shape": [1]},
        "index": {"dtype": "int64", "shape": [1]},
        "task_index": {"dtype": "int64", "shape": [1]},
    }
    for cam in DEMO_CAMERAS:
        features[cam] = {
            "dtype": "video",
            "shape": [height, width, 3],
            "names": ["height", "width", "channels"],
            "info": {"video.fps": DEMO_FPS, "video.codec": "h264"},
        }
    info = {
        "codebase_version": "v3.0",
        "robot_type": "SO-100 Studio Demo (6-DOF)",
        "total_episodes": n_episodes,
        "total_frames": global_frame,
        "total_tasks": len(tasks_list),
        "chunks_size": 1000,
        "fps": DEMO_FPS,
        "splits": {"train": f"0:{n_episodes}"},
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": features,
    }
    (root / "meta" / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    marker.write_text(json.dumps({"version": DEMO_VERSION, "episodes": n_episodes}, indent=2), encoding="utf-8")
    return root
