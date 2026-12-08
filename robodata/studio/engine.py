"""Zero-copy in-memory Studio session engine with two-stage progressive SSE deep scanning.

Performance design:
  - Stage 1 (< 800 ms for 100 episodes):
      Reads each unique Parquet shard ONCE with PyArrow, slices episodes in RAM,
      runs vectorized 13-rule table & soft-metric analysis, reads MP4 headers ONCE
      per unique file (< 1 ms), returns bad-first sorted snapshot immediately.
  - Episode switch (< 50 ms):
      Served directly from in-memory NumPy episode buffers (zero disk I/O).
  - Stage 2 (< 6 s for 100 episodes):
      Persistent module-level ThreadPoolExecutor runs packet-only demux PTS checks
      and sparse 8-keyframe blackout/freeze sampling, pushing live updates via SSE.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import io
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid

import av
import numpy as np
from PIL import Image
import pyarrow as pa
import pyarrow.parquet as pq

from ..dataset import episode_camera_paths, episode_paths, load_metadata
from ..hf_hub import fetch_hf_dataset
from .curation import (
    compute_before_after_summary,
    export_clean_lerobot_v3,
    load_recipe,
    normalize_segments,
    normalize_spike_repairs,
    save_recipe,
)
from .demo_data import ensure_studio_demo
from .formats import (
    detect_local_format,
    inspect_frame_provider_deep,
    load_hdf5_dataset,
    load_mcap_dataset,
    load_saved_mapping,
    probe_hdf5,
    probe_mcap,
    save_mapping,
)
from .fs import normalize_user_path, record_recent_dataset
from .insights import compute_dataset_insights
from .metrics import (
    analyze_episode_table,
    apply_spike_repairs_to_matrices,
    compute_quality_score,
    effective_episode_score_and_grade,
    inspect_video_deep_fast,
    inspect_video_header_fast,
)


class NeedsMappingError(Exception):
    """Raised when an arbitrary HDF5 or ROS 2 MCAP needs 3-second user field confirmation."""

    def __init__(self, probe: dict[str, Any]):
        super().__init__("需要确认字段/Topic 映射")
        self.probe = probe

# Persistent process-wide thread pool so we NEVER spawn subprocesses per episode
_SCAN_POOL = ThreadPoolExecutor(
    max_workers=min(8, max(2, os.cpu_count() or 4)),
    thread_name_prefix="robodata-studio-scan",
)
MAX_ACTIVE_SESSIONS = 4


def _finite_float(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        v = float(value)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _to_episode_2d_float32(raw: Any, row_count: int) -> np.ndarray:
    """Safely convert one episode's sliced state/action (ndarray or Python list) into (T, D) float32."""
    if raw is None or row_count <= 0:
        return np.zeros((max(0, row_count), 0), dtype=np.float32)
    if isinstance(raw, np.ndarray) and raw.dtype != object:
        arr = raw.astype(np.float32, copy=False)
        if arr.ndim == 1:
            return arr[:, None]
        if arr.ndim > 2:
            return arr.reshape(arr.shape[0], -1)
        return arr
    # Fallback when shard had nulls/ragged rows in ANOTHER episode -> salvage this episode cleanly!
    valid_rows: list[np.ndarray] = []
    dim: int | None = None
    for item in raw:
        if item is None:
            valid_rows.append(np.array([], dtype=np.float32))
            continue
        try:
            v = np.asarray(item, dtype=np.float32).reshape(-1)
            if v.size > 0 and dim is None:
                dim = int(v.size)
            valid_rows.append(v)
        except (TypeError, ValueError):
            valid_rows.append(np.array([], dtype=np.float32))
    if not dim:
        return np.zeros((row_count, 0), dtype=np.float32)
    out = np.full((len(valid_rows), dim), np.nan, dtype=np.float32)
    for idx, v in enumerate(valid_rows):
        if v.size == dim:
            out[idx] = v
    return out


def _safe_int_indices(raw: Any, row_count: int) -> np.ndarray:
    """Convert nullable/float frame_index column safely without casting NaN to INT64_MIN."""
    if raw is None or row_count <= 0:
        return np.arange(max(0, row_count), dtype=np.int64)
    try:
        arr = np.asarray(raw, dtype=np.float64)
        fallback = np.arange(len(arr), dtype=np.int64)
        finite = np.isfinite(arr)
        out = fallback.copy()
        out[finite] = np.round(arr[finite]).astype(np.int64)
        return out
    except (TypeError, ValueError):
        return np.arange(row_count, dtype=np.int64)


def _extract_feature_names(info: dict[str, Any]) -> list[str]:
    features = info.get("features") or {}
    for key in ("action", "observation.state"):
        feat = features.get(key)
        if not isinstance(feat, dict):
            continue
        names = feat.get("names")
        if isinstance(names, list) and names:
            return [str(n) for n in names]
        if isinstance(names, dict):
            for sub in names.values():
                if isinstance(sub, list) and sub:
                    return [str(n) for n in sub]
    return []


def _extract_task_text(metadata: dict[str, Any], ep_entry: dict[str, Any]) -> str:
    tasks = ep_entry.get("tasks")
    if isinstance(tasks, str) and tasks.strip():
        return tasks.strip()
    if isinstance(tasks, (list, tuple, np.ndarray)) and len(tasks) > 0:
        first = tasks[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
        try:
            return str(metadata["tasks"][int(first)]["task"])
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    task_idx = ep_entry.get("task_index")
    if task_idx is not None:
        try:
            return str(metadata["tasks"][int(task_idx)]["task"])
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    return "Robot Demonstration"


def _arrow_vector_column_to_2d(col: pa.ChunkedArray | pa.Array) -> np.ndarray | list[Any]:
    """Fast conversion of a PyArrow list/fixed_size_list float column into a (N, D) float32 ndarray."""
    n = len(col)
    if n == 0:
        return np.empty((0, 0), dtype=np.float32)
    try:
        combined = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
        t = combined.type
        if pa.types.is_fixed_size_list(t) and combined.null_count == 0:
            dim = t.list_size
            flat = combined.values.to_numpy(zero_copy_only=False)
            return np.asarray(flat, dtype=np.float32).reshape(n, dim)
        if (pa.types.is_list(t) or pa.types.is_large_list(t)) and combined.null_count == 0:
            offsets = combined.offsets.to_numpy(zero_copy_only=False)
            lengths = np.diff(offsets)
            if lengths.size > 0 and np.all(lengths == lengths[0]) and lengths[0] > 0:
                dim = int(lengths[0])
                start = int(offsets[0])
                end = int(offsets[-1])
                flat = combined.values.slice(start, end - start).to_numpy(zero_copy_only=False)
                return np.asarray(flat, dtype=np.float32).reshape(n, dim)
    except Exception:
        pass
    return col.to_pylist()


def _sort_episodes_bad_first(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grade_rank = {"error": 0, "warn": 1, "good": 2}
    return sorted(
        episodes,
        key=lambda ep: (
            grade_rank.get(ep.get("grade", "good"), 2),
            int(ep.get("score", 100)),
            int(ep.get("episode_index", 0)),
        ),
    )


@dataclass
class StudioSession:
    session_id: str
    recipe_id: str
    label: str
    source_kind: str  # "local" | "hf_repo" | "demo"
    root_path: Path
    repo_or_path: str
    format_version: str
    robot: str
    fps: float
    cameras: list[str]
    feature_names: list[str]
    info: dict[str, Any]
    stage1_ms: float
    media_kind: str = "video"  # "video" (LeRobot MP4) | "frames" (HDF5 / ROS 2 MCAP)
    mapping: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    episodes: dict[int, dict[str, Any]] = field(default_factory=dict)
    episodes_cache: dict[int, dict[str, Any]] = field(default_factory=dict)
    recipe: dict[str, Any] = field(default_factory=dict)
    deep_scan_status: str = "running"  # "running" | "completed" | "error"
    deep_scan_completed: int = 0
    deep_scan_total: int = 0
    deep_scan_ms: float | None = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = field(default_factory=list, repr=False)
    _cancelled: bool = False
    _insights_cache: tuple[str, dict[str, Any]] | None = field(default=None, repr=False)

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=512)
        with self._lock:
            self._subscribers.append((loop, queue))
        return loop, queue

    def unsubscribe(self, entry: tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(entry)
            except ValueError:
                pass

    def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(self._enqueue_nowait, queue, (event_type, payload))
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue, item: tuple[str, dict[str, Any]]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            ep_list = _sort_episodes_bad_first(list(self.episodes.values()))
            summary = compute_before_after_summary(ep_list, self.recipe, repo_or_path=self.repo_or_path)
            return {
                "session_id": self.session_id,
                "label": self.label,
                "source_kind": self.source_kind,
                "root_path": str(self.root_path),
                "repo_or_path": self.repo_or_path,
                "format_version": self.format_version,
                "media_kind": self.media_kind,
                "mapping": self.mapping,
                "robot": self.robot,
                "fps": self.fps,
                "cameras": self.cameras,
                "feature_names": self.feature_names,
                "stage1_ms": self.stage1_ms,
                "deep_scan": {
                    "status": self.deep_scan_status,
                    "completed": self.deep_scan_completed,
                    "total": self.deep_scan_total,
                    "elapsed_ms": self.deep_scan_ms,
                },
                "episodes": ep_list,
                "recipe": self.recipe,
                "summary": summary,
            }

    def insights(self) -> dict[str, Any]:
        with self._lock:
            cache_key = json.dumps(
                {
                    "updated_at": self.recipe.get("updated_at"),
                    "n_ep": len(self.episodes),
                    "dec": self.recipe.get("decisions") or {},
                    "trims": self.recipe.get("trims") or {},
                    "tasks": self.recipe.get("task_overrides") or {},
                    "spike_repairs": self.recipe.get("spike_repairs") or {},
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            if self._insights_cache and self._insights_cache[0] == cache_key:
                return self._insights_cache[1]
            ep_list = list(self.episodes.values())
            result = compute_dataset_insights(
                episodes=ep_list,
                episodes_cache=self.episodes_cache,
                recipe=self.recipe,
                feature_names=self.feature_names,
                fps=self.fps,
            )
            self._insights_cache = (cache_key, result)
            return result

    def episode_detail(self, episode_index: int) -> dict[str, Any]:
        with self._lock:
            if episode_index not in self.episodes or episode_index not in self.episodes_cache:
                raise KeyError(f"未找到轨迹 #{episode_index}")
            ep = dict(self.episodes[episode_index])
            cached = self.episodes_cache[episode_index]
            key = str(episode_index)
            ep_repairs = (self.recipe.get("spike_repairs") or {}).get(key) or []
            state_mat, action_mat, _ = apply_spike_repairs_to_matrices(
                cached["state"],
                cached["action"],
                ep_repairs,
            )
            ts_arr: np.ndarray = cached["timestamps"]
            fi_arr: np.ndarray = cached["frame_indices"]
            n_frames = int(ep["row_count"])

            # Cap channels sent to uPlot cleanly (up to 16 dims, keeping names aligned)
            state_dim = state_mat.shape[1] if state_mat.ndim == 2 else 0
            action_dim = action_mat.shape[1] if action_mat.ndim == 2 else 0
            max_ch = min(16, max(state_dim, action_dim))
            channel_names = [
                self.feature_names[i] if i < len(self.feature_names) else f"ch_{i}"
                for i in range(max_ch)
            ]

            state_series = [
                np.round(state_mat[:, c].astype(np.float64), 4).tolist()
                if state_mat.ndim == 2 and c < state_dim and np.isfinite(state_mat[:, c]).all()
                else [float(v) if np.isfinite(v) else None for v in (state_mat[:, c] if state_mat.ndim == 2 and c < state_dim else [])]
                for c in range(min(max_ch, state_dim))
            ]
            action_series = [
                np.round(action_mat[:, c].astype(np.float64), 4).tolist()
                if action_mat.ndim == 2 and c < action_dim and np.isfinite(action_mat[:, c]).all()
                else [float(v) if np.isfinite(v) else None for v in (action_mat[:, c] if action_mat.ndim == 2 and c < action_dim else [])]
                for c in range(min(max_ch, action_dim))
            ]

            cam_meta = cached["camera_meta"]
            cam_segments = cached.get("camera_segments") or {}
            cameras_payload = []
            for cam in self.cameras:
                seg = cam_segments.get(cam) or {}
                meta = cam_meta.get(cam) or {}
                if self.media_kind == "frames":
                    url = f"/api/studio/sessions/{self.session_id}/frames/{episode_index}/{cam}"
                    fallback_frame_url = None
                else:
                    url = f"/api/studio/sessions/{self.session_id}/videos/{episode_index}/{cam}"
                    fallback_frame_url = f"/api/studio/sessions/{self.session_id}/video-frame/{episode_index}/{cam}"
                cameras_payload.append({
                    "name": cam,
                    "short_name": cam.split(".")[-1],
                    "media_kind": self.media_kind,
                    "url": url,
                    "fallback_frame_url": fallback_frame_url,
                    "segment_start": float(seg.get("from_timestamp") or 0.0),
                    "segment_end": float(seg["to_timestamp"]) if seg.get("to_timestamp") is not None else None,
                    "width": meta.get("width", 0),
                    "height": meta.get("height", 0),
                    "fps": meta.get("fps") or self.fps,
                    "codec": meta.get("codec") or "unknown",
                    "missing": bool(meta.get("missing", False)),
                })

            decision = (self.recipe.get("decisions") or {}).get(key, "unreviewed")
            trim = (self.recipe.get("trims") or {}).get(key)
            task_override = (self.recipe.get("task_overrides") or {}).get(key)
            segments = (self.recipe.get("segments") or {}).get(key) or []

            ts_list = [
                round(float(v), 4) if (isinstance(v, (int, float, np.number)) and math.isfinite(float(v)))
                else round(i / max(self.fps, 1.0), 4)
                for i, v in enumerate(ts_arr[:n_frames])
            ]
            fi_list = [int(v) for v in fi_arr[:n_frames]]

            return {
                **ep,
                "decision": decision,
                "trim": trim,
                "task_override": task_override,
                "segments": segments,
                "spike_repairs": ep_repairs,
                "channel_names": channel_names,
                "timestamps": ts_list,
                "frame_indices": fi_list,
                "state_series": state_series,
                "action_series": action_series,
                "cameras": cameras_payload,
            }


class StudioManager:
    """Manages zero-copy Studio sessions in RAM and coordinates Stage-2 SSE deep scans."""

    def __init__(
        self,
        *,
        recipe_cache_root: Path | None = None,
        demo_cache_root: Path | None = None,
        mapping_cache_root: Path | None = None,
    ):
        self._sessions: dict[str, StudioSession] = {}
        self._lock = threading.RLock()
        self._recipe_cache_root = recipe_cache_root
        self._demo_cache_root = demo_cache_root
        self._mapping_cache_root = mapping_cache_root
        self._video_frame_cache: OrderedDict[tuple[str, int, str, int], bytes] = OrderedDict()
        self._video_frame_lock = threading.Lock()

    def probe_local(self, path: str) -> dict[str, Any]:
        root = normalize_user_path(path)
        fmt = detect_local_format(root)
        if fmt == "lerobot":
            return {"format_kind": "lerobot", "confident": True, "path": str(root)}
        probe = probe_hdf5(root) if fmt == "hdf5" else probe_mcap(root)
        saved = load_saved_mapping(root, self._mapping_cache_root)
        if saved:
            probe["saved_mapping"] = saved
        probe["path"] = str(root)
        return probe

    def get_session(self, session_id: str) -> StudioSession:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"会话不存在或已过期：{session_id}")
            return session

    def _register_session(self, session: StudioSession) -> None:
        """Store session in RAM and evict oldest sessions beyond MAX_ACTIVE_SESSIONS (prevents RAM leak)."""
        evicted: list[StudioSession] = []
        with self._lock:
            self._sessions[session.session_id] = session
            while len(self._sessions) > MAX_ACTIVE_SESSIONS:
                oldest_id = min(self._sessions, key=lambda sid: self._sessions[sid].created_at)
                if oldest_id == session.session_id:
                    break
                evicted.append(self._sessions.pop(oldest_id))
        for old in evicted:
            old._cancelled = True
            old.broadcast("scan_complete", {
                "elapsed_ms": old.deep_scan_ms or 0.0,
                "completed": old.deep_scan_completed,
                "total": old.deep_scan_total,
                "episodes": [],
                "summary": {},
            })
    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "session_id": s.session_id,
                    "label": s.label,
                    "source_kind": s.source_kind,
                    "root_path": str(s.root_path),
                    "episode_count": len(s.episodes),
                    "format_version": s.format_version,
                    "stage1_ms": s.stage1_ms,
                }
                for s in self._sessions.values()
            ]

    def open_dataset(
        self,
        *,
        kind: str = "local",
        path: str | None = None,
        hf_repo: str | None = None,
        hf_revision: str = "main",
        max_episodes: int | None = None,
        mapping: dict[str, Any] | None = None,
        force_probe: bool = False,
        start_deep_scan: bool = True,
    ) -> StudioSession:
        """Open LeRobot v2/v3, HF Hub, HDF5, or ROS 2 MCAP with zero copying (Stage 1) + Stage 2 SSE."""
        if kind == "demo":
            root = ensure_studio_demo(self._demo_cache_root)
            label = (
                "SO-101 开源真机演示集 (8 条)"
                if root.name == "_demo_so101_real"
                else "SO-100 内置坏片演示集 (12 条)"
            )
            repo_or_path = str(root)
            local_fmt = "lerobot"
        elif kind == "hf_repo":
            if not hf_repo or "/" not in hf_repo.strip():
                raise ValueError("请输入有效的 HuggingFace 数据集名（格式如 lerobot/aloha_static_coffee）")
            fetched = fetch_hf_dataset(
                hf_repo.strip(),
                revision=hf_revision or "main",
                max_episodes=max_episodes or 20,
                skip_video=False,
            )
            root = Path(fetched["data_root"]).resolve()
            label = f"HF · {hf_repo.strip()}"
            repo_or_path = hf_repo.strip()
            local_fmt = "lerobot"
        else:
            if not path or not str(path).strip():
                raise ValueError("请提供本地数据集路径（支持 LeRobot 目录、.hdf5/.h5 或 .mcap）")
            root = normalize_user_path(path)
            local_fmt = detect_local_format(root)
            label = root.name or str(root)
            repo_or_path = str(root)

        if local_fmt in {"hdf5", "mcap"}:
            session = self._open_frame_dataset(
                root=root,
                fmt=local_fmt,
                label=label,
                repo_or_path=repo_or_path,
                max_episodes=max_episodes,
                mapping=mapping,
                force_probe=force_probe,
                start_deep_scan=start_deep_scan,
            )
            if kind in {"local", "hf_repo"}:
                record_recent_dataset(
                    kind=kind,
                    target=repo_or_path,
                    label=session.label,
                    format_version=session.format_version,
                    episode_count=len(session.episodes),
                    cache_root=self._recipe_cache_root,
                )
            return session

        t0 = time.perf_counter()
        metadata = load_metadata(root, allow_generic_v2=True, allow_no_video=True)
        info = metadata["info"]
        source = metadata["source"]
        fps = _finite_float(source.get("fps") or info.get("fps"), 30.0) or 30.0
        raw_cams = source.get("cameras")
        cameras = list(raw_cams) if raw_cams is not None else ([source["camera"]] if source.get("camera") else [])
        feature_names = _extract_feature_names(info)
        all_indices = list(metadata["episode_indices"])
        if max_episodes is not None and max_episodes > 0:
            all_indices = all_indices[:max_episodes]

        recipe_id = hashlib.sha256(f"{kind}:{root}".encode("utf-8")).hexdigest()[:16]
        session_id = f"{recipe_id}-{uuid.uuid4().hex[:6]}"

        # Group episodes by Parquet data shard so each shard file is read ONCE into RAM!
        shard_to_eps: dict[Path, list[int]] = {}
        ep_cam_paths: dict[int, dict[str, Path]] = {}
        ep_cam_segments: dict[int, dict[str, dict[str, float | None]]] = {}
        header_cache: dict[Path, dict[str, Any]] = {}

        for ep_idx in all_indices:
            data_path, _ = episode_paths(root, metadata, ep_idx)
            shard_to_eps.setdefault(data_path, []).append(ep_idx)
            cpaths = episode_camera_paths(root, metadata, ep_idx)
            ep_cam_paths[ep_idx] = cpaths
            entry = metadata["episodes"][ep_idx]
            segs: dict[str, dict[str, float | None]] = {}
            for cam in cameras:
                if info.get("codebase_version") == "v3.0":
                    segs[cam] = {
                        "from_timestamp": _finite_float(entry.get(f"videos/{cam}/from_timestamp"), 0.0) or 0.0,
                        "to_timestamp": _finite_float(entry.get(f"videos/{cam}/to_timestamp"), None),
                    }
                else:
                    segs[cam] = {"from_timestamp": 0.0, "to_timestamp": None}
                vpath = cpaths[cam]
                if vpath not in header_cache:
                    if vpath.is_file():
                        try:
                            header_cache[vpath] = {**inspect_video_header_fast(vpath), "missing": False}
                        except Exception:
                            header_cache[vpath] = {"width": 0, "height": 0, "fps": fps, "codec": "error", "missing": False}
                    else:
                        header_cache[vpath] = {"width": 0, "height": 0, "fps": fps, "codec": "missing", "missing": True}
            ep_cam_segments[ep_idx] = segs

        episodes_summary: dict[int, dict[str, Any]] = {}
        episodes_cache: dict[int, dict[str, Any]] = {}

        # Vectorized Stage-1 scan: 1 Parquet read per shard -> slice every episode in RAM
        for shard_path, ep_list in shard_to_eps.items():
            table = pq.read_table(shard_path)
            col_names = set(table.column_names)
            ep_col_np = table.column("episode_index").to_numpy(zero_copy_only=False) if "episode_index" in col_names else None
            fi_col_np = table.column("frame_index").to_numpy(zero_copy_only=False) if "frame_index" in col_names else None
            ts_col_np = table.column("timestamp").to_numpy(zero_copy_only=False) if "timestamp" in col_names else None
            state_all = _arrow_vector_column_to_2d(table.column("observation.state")) if "observation.state" in col_names else None
            action_all = _arrow_vector_column_to_2d(table.column("action")) if "action" in col_names else None

            # Build O(N) start/end slice map per episode_index inside this shard (safe against NaN/null)
            slice_map: dict[int, slice | np.ndarray] = {}
            if ep_col_np is not None and len(ep_col_np) > 0:
                ep_col_f = np.asarray(ep_col_np, dtype=np.float64)
                all_ep_finite = bool(np.isfinite(ep_col_f).all())
                if all_ep_finite and len(ep_list) == 1 and int(ep_col_f[0]) == ep_list[0] and int(ep_col_f[-1]) == ep_list[0]:
                    slice_map[ep_list[0]] = slice(0, len(ep_col_f))
                elif all_ep_finite:
                    ep_col_int = ep_col_f.astype(np.int64)
                    change_pts = np.flatnonzero(np.diff(ep_col_int) != 0) + 1
                    starts = np.concatenate(([0], change_pts))
                    ends = np.concatenate((change_pts, [len(ep_col_int)]))
                    seen: dict[int, list[tuple[int, int]]] = {}
                    for s_i, e_i in zip(starts.tolist(), ends.tolist()):
                        eid = int(ep_col_int[s_i])
                        seen.setdefault(eid, []).append((s_i, e_i))
                    for eid, spans in seen.items():
                        if len(spans) == 1:
                            slice_map[eid] = slice(spans[0][0], spans[0][1])
                        else:
                            slice_map[eid] = np.concatenate([np.arange(a, b) for a, b in spans])
                else:
                    for eid in ep_list:
                        hits = np.flatnonzero(np.isfinite(ep_col_f) & (ep_col_f == float(eid)))
                        if hits.size > 0:
                            slice_map[eid] = hits

            for ep_idx in ep_list:
                idx_sel = slice_map.get(ep_idx)
                if idx_sel is None:
                    # Fallback if episode_index column is corrupted or missing
                    if len(ep_list) == 1:
                        idx_sel = slice(0, table.num_rows)
                    else:
                        idx_sel = slice(0, 0)

                def _slice_any(arr: Any, sel: slice | np.ndarray) -> Any:
                    if arr is None:
                        return None
                    if isinstance(arr, np.ndarray):
                        return arr[sel]
                    if isinstance(sel, slice):
                        return arr[sel]
                    return [arr[i] for i in sel.tolist()]

                ep_cols: dict[str, Any] = {}
                if ep_col_np is not None:
                    ep_cols["episode_index"] = _slice_any(ep_col_np, idx_sel)
                if fi_col_np is not None:
                    ep_cols["frame_index"] = _slice_any(fi_col_np, idx_sel)
                if ts_col_np is not None:
                    ep_cols["timestamp"] = _slice_any(ts_col_np, idx_sel)
                if state_all is not None:
                    ep_cols["observation.state"] = _slice_any(state_all, idx_sel)
                if action_all is not None:
                    ep_cols["action"] = _slice_any(action_all, idx_sel)

                ep_meta_entry = metadata["episodes"][ep_idx]
                raw_expected_len = ep_meta_entry.get("length")
                expected_len = int(raw_expected_len) if isinstance(raw_expected_len, (int, np.integer)) and not isinstance(raw_expected_len, bool) else None
                analyzed = analyze_episode_table(
                    ep_idx,
                    ep_cols,
                    fps=fps,
                    feature_names=feature_names,
                    expected_length=expected_len,
                )
                task_text = _extract_task_text(metadata, ep_meta_entry)
                cpaths = ep_cam_paths[ep_idx]
                cmeta = {cam: header_cache[cpaths[cam]] for cam in cameras}
                # Immediate missing-video check in Stage 1 (0 ms!)
                for cam, meta in cmeta.items():
                    if meta.get("missing"):
                        analyzed["issues"].append({
                            "rule": "video_decode",
                            "label": "视频完整解码",
                            "severity": "error",
                            "message": f"相机 {cam} 视频文件缺失：{cpaths[cam].name}",
                            "frame_index": 0,
                            "timestamp": 0.0,
                            "evidence": {"camera": cam, "missing": cpaths[cam].name},
                        })
                        analyzed["score"], analyzed["grade"] = compute_quality_score(
                            analyzed["issues"], analyzed["metrics"]
                        )

                episodes_summary[ep_idx] = {
                    "episode_index": ep_idx,
                    "task": task_text,
                    "row_count": analyzed["row_count"],
                    "duration_s": analyzed["duration_s"],
                    "score": analyzed["score"],
                    "grade": analyzed["grade"],
                    "issues": analyzed["issues"],
                    "metrics": analyzed["metrics"],
                    "deep_scanned": False,
                }

                # Prepare contiguous arrays for instant < 5 ms episode_detail switching
                st_np = _to_episode_2d_float32(ep_cols.get("observation.state"), analyzed["row_count"])
                ac_np = _to_episode_2d_float32(ep_cols.get("action"), analyzed["row_count"])
                ts_np = np.asarray(ep_cols.get("timestamp", np.arange(analyzed["row_count"]) / max(fps, 1.0)), dtype=np.float64)
                fi_np = _safe_int_indices(ep_cols.get("frame_index"), analyzed["row_count"])

                episodes_cache[ep_idx] = {
                    "state": st_np,
                    "action": ac_np,
                    "timestamps": ts_np,
                    "frame_indices": fi_np,
                    "camera_paths": cpaths,
                    "camera_segments": ep_cam_segments[ep_idx],
                    "camera_meta": cmeta,
                    "has_motion": analyzed["has_motion"],
                }

        stage1_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        recipe = load_recipe(recipe_id, root, self._recipe_cache_root)
        should_scan = bool(start_deep_scan and all_indices and cameras)

        session = StudioSession(
            session_id=session_id,
            recipe_id=recipe_id,
            label=label,
            source_kind=kind,
            root_path=root,
            repo_or_path=repo_or_path,
            format_version=str(source.get("format_version") or info.get("codebase_version") or "v3.0"),
            robot=str(source.get("robot") or info.get("robot_type") or "LeRobot"),
            fps=fps,
            cameras=cameras,
            feature_names=feature_names,
            info=info,
            stage1_ms=stage1_ms,
            episodes=episodes_summary,
            episodes_cache=episodes_cache,
            recipe=recipe,
            deep_scan_status="running" if should_scan else "completed",
            deep_scan_completed=0 if should_scan else len(all_indices),
            deep_scan_total=len(all_indices),
        )

        self._register_session(session)

        if should_scan:
            self._start_stage2_scan(session, all_indices)

        if kind in {"local", "hf_repo"}:
            record_recent_dataset(
                kind=kind,
                target=repo_or_path,
                label=session.label,
                format_version=session.format_version,
                episode_count=len(session.episodes),
                cache_root=self._recipe_cache_root,
            )

        return session

    def _open_frame_dataset(
        self,
        *,
        root: Path,
        fmt: str,
        label: str,
        repo_or_path: str,
        max_episodes: int | None,
        mapping: dict[str, Any] | None,
        force_probe: bool,
        start_deep_scan: bool,
    ) -> StudioSession:
        """Open universal HDF5 or ROS 2 MCAP datasets with smart sniffing & lazy frame streaming."""
        probe = probe_hdf5(root) if fmt == "hdf5" else probe_mcap(root)
        probe["path"] = str(root)
        saved_raw = load_saved_mapping(root, self._mapping_cache_root)
        # Validate saved mapping against current probe layout & candidate keys (guards v1.3.1 -> v1.4.0 upgrades!)
        saved: dict[str, Any] | None = None
        if isinstance(saved_raw, dict):
            probe_layout = str(probe.get("layout") or "")
            saved_layout = str(saved_raw.get("_layout") or "")
            num_keys = {str(c.get("key") or "") for c in (probe.get("numeric_candidates") or [])}
            img_keys = {str(c.get("key") or "") for c in (probe.get("image_candidates") or [])}
            s_key = str(saved_raw.get("state_key") or "").strip()
            a_key = str(saved_raw.get("action_key") or "").strip()
            ts_key = str(saved_raw.get("timestamp_key") or "").strip()
            layout_ok = (not probe_layout.startswith("hdf5_per_frame")) or (saved_layout == probe_layout)
            keys_ok = (
                bool(s_key)
                and s_key in num_keys
                and (not a_key or a_key in num_keys)
                and (not ts_key or ts_key in num_keys)
            )
            if layout_ok and keys_ok:
                valid_cams = [str(k) for k in (saved_raw.get("camera_keys") or []) if str(k) in img_keys]
                saved = {**saved_raw, "camera_keys": valid_cams}

        if force_probe and mapping is None:
            if saved:
                probe["saved_mapping"] = saved
            raise NeedsMappingError(probe)

        if mapping is not None:
            active_mapping = {**dict(mapping), "_layout": str(probe.get("layout") or "")}
            save_mapping(root, active_mapping, self._mapping_cache_root)
        elif saved is not None:
            active_mapping = saved
        elif probe.get("confident"):
            active_mapping = {**dict(probe["suggested_mapping"]), "_layout": str(probe.get("layout") or "")}
        else:
            raise NeedsMappingError(probe)

        t0 = time.perf_counter()
        loaded = (
            load_hdf5_dataset(root, active_mapping, max_episodes=max_episodes)
            if fmt == "hdf5"
            else load_mcap_dataset(root, active_mapping)
        )
        fps = float(loaded["fps"])
        cameras = list(loaded["cameras"])
        feature_names = list(loaded["feature_names"])
        ep_items = loaded["episodes"][:max_episodes] if (max_episodes and max_episodes > 0) else loaded["episodes"]

        episodes_summary: dict[int, dict[str, Any]] = {}
        episodes_cache: dict[int, dict[str, Any]] = {}
        all_indices: list[int] = []

        for item in ep_items:
            ep_idx = int(item["episode_index"])
            all_indices.append(ep_idx)
            n_frames = int(item["state"].shape[0])
            ep_cols = {
                "episode_index": np.full(n_frames, ep_idx, dtype=np.int64),
                "frame_index": item["frame_indices"],
                "timestamp": item["timestamps"],
                "observation.state": item["state"],
                "action": item["action"],
            }
            analyzed = analyze_episode_table(
                ep_idx,
                ep_cols,
                fps=fps,
                feature_names=feature_names,
            )
            episodes_summary[ep_idx] = {
                "episode_index": ep_idx,
                "task": item["task"],
                "row_count": analyzed["row_count"],
                "duration_s": analyzed["duration_s"],
                "score": analyzed["score"],
                "grade": analyzed["grade"],
                "issues": analyzed["issues"],
                "metrics": analyzed["metrics"],
                "deep_scanned": False if cameras else True,
            }
            episodes_cache[ep_idx] = {
                "state": item["state"],
                "action": item["action"],
                "timestamps": item["timestamps"],
                "frame_indices": item["frame_indices"],
                "frame_providers": item["frame_providers"],
                "camera_meta": item["camera_meta"],
                "camera_segments": {},
                "has_motion": analyzed["has_motion"],
            }

        stage1_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        layout_tag = str(probe.get("layout") or "")
        recipe_seed = f"{fmt}:{layout_tag}:{root}" if layout_tag.startswith("hdf5_per_frame") else f"{fmt}:{root}"
        recipe_id = hashlib.sha256(recipe_seed.encode("utf-8")).hexdigest()[:16]
        session_id = f"{recipe_id}-{uuid.uuid4().hex[:6]}"
        recipe = load_recipe(recipe_id, root, self._recipe_cache_root)
        info = {
            "codebase_version": loaded["format_version"],
            "robot_type": loaded["robot"],
            "fps": fps,
            "features": {
                "observation.state": {"dtype": "float32", "shape": [len(feature_names)], "names": feature_names},
                "action": {"dtype": "float32", "shape": [len(feature_names)], "names": feature_names},
            },
        }

        should_scan = bool(start_deep_scan and all_indices and cameras)
        session = StudioSession(
            session_id=session_id,
            recipe_id=recipe_id,
            label=label,
            source_kind="local",
            root_path=root,
            repo_or_path=repo_or_path,
            format_version=loaded["format_version"],
            robot=loaded["robot"],
            fps=fps,
            cameras=cameras,
            feature_names=feature_names,
            info=info,
            stage1_ms=stage1_ms,
            media_kind="frames",
            mapping=active_mapping,
            episodes=episodes_summary,
            episodes_cache=episodes_cache,
            recipe=recipe,
            deep_scan_status="running" if should_scan else "completed",
            deep_scan_completed=0 if should_scan else len(all_indices),
            deep_scan_total=len(all_indices),
        )
        self._register_session(session)

        if should_scan:
            self._start_stage2_scan(session, all_indices)
        return session

    def get_video_frame_jpeg(self, session_id: str, episode_index: int, camera_name: str, frame_index: int) -> bytes:
        """PyAV software-decoded single-frame JPEG fallback for browsers that cannot natively decode AV1/HEVC."""
        cache_key = (session_id, int(episode_index), camera_name, int(frame_index))
        with self._video_frame_lock:
            hit = self._video_frame_cache.get(cache_key)
            if hit is not None:
                self._video_frame_cache.move_to_end(cache_key)
                return hit

        session = self.get_session(session_id)
        with session._lock:
            cached = session.episodes_cache.get(episode_index)
            if cached is None:
                raise KeyError(f"未找到轨迹 #{episode_index}")
            video_path = (cached.get("camera_paths") or {}).get(camera_name)
            if video_path is None:
                raise KeyError(f"未找到相机 {camera_name}")
            seg = (cached.get("camera_segments") or {}).get(camera_name) or {}
            fps = float(session.fps or 30.0)
            seg_start = float(seg.get("from_timestamp") or 0.0)
            seg_end = float(seg["to_timestamp"]) if seg.get("to_timestamp") is not None else None
            ts_arr = cached.get("timestamps")
            if ts_arr is not None and len(ts_arr) > 0:
                clamped_f = max(0, min(len(ts_arr) - 1, int(frame_index)))
                t0 = float(ts_arr[0]) if math.isfinite(float(ts_arr[0])) else 0.0
                raw_t = float(ts_arr[clamped_f]) if math.isfinite(float(ts_arr[clamped_f])) else (clamped_f / max(fps, 1.0))
                rel_t = max(0.0, raw_t - t0)
            else:
                rel_t = max(0, int(frame_index)) / max(fps, 1.0)

        resolved = Path(video_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"视频文件不存在：{resolved.name}")

        target_ts = seg_start + rel_t
        if seg_end is not None and math.isfinite(seg_end):
            target_ts = min(target_ts, max(seg_start, seg_end - 0.5 / max(fps, 1.0)))

        chosen_rgb: np.ndarray | None = None
        try:
            with av.open(str(resolved)) as container:
                stream = container.streams.video[0]
                tb = float(stream.time_base) if stream.time_base else (1.0 / max(fps, 1.0))
                seek_s = max(0.0, target_ts - 1.5 / max(fps, 1.0))
                if seek_s > 0.1:
                    try:
                        container.seek(int(seek_s / tb), stream=stream, backward=True, any_frame=False)
                    except av.error.FFmpegError:
                        container.seek(0, stream=stream)
                for frame in container.decode(stream):
                    chosen_rgb = frame.to_ndarray(format="rgb24")
                    if frame.pts is not None and frame.time_base is not None:
                        pts_s = float(frame.pts * frame.time_base)
                        if pts_s >= target_ts - (0.35 / max(fps, 1.0)):
                            break
        except av.error.FFmpegError as exc:
            raise ValueError(f"PyAV 解码视频帧失败（文件可能损坏或编码异常）：{resolved.name}") from exc

        if chosen_rgb is None:
            raise ValueError(f"视频中未解码出有效画面：{resolved.name}")

        buf = io.BytesIO()
        Image.fromarray(chosen_rgb).save(buf, format="JPEG", quality=82)
        jpeg_bytes = buf.getvalue()
        with self._video_frame_lock:
            self._video_frame_cache[cache_key] = jpeg_bytes
            self._video_frame_cache.move_to_end(cache_key)
            while len(self._video_frame_cache) > 64:
                self._video_frame_cache.popitem(last=False)
        return jpeg_bytes

    def get_frame_jpeg(self, session_id: str, episode_index: int, camera_name: str, frame_index: int) -> bytes:
        session = self.get_session(session_id)
        with session._lock:
            cached = session.episodes_cache.get(episode_index)
            if cached is None:
                raise KeyError(f"未找到轨迹 #{episode_index}")
            providers = cached.get("frame_providers") or {}
            provider = providers.get(camera_name)
            if provider is None:
                raise KeyError(f"未找到相机 {camera_name}")
        return provider.get_jpeg(frame_index)

    def _start_stage2_scan(self, session: StudioSession, indices: list[int]) -> None:
        """Run Stage-2 fast video demux PTS + 8-keyframe blackout/freeze scan in background pool."""
        t_start = time.perf_counter()

        def scan_one(ep_idx: int) -> tuple[int, dict[str, Any]]:
            if session._cancelled:
                return ep_idx, {}
            with session._lock:
                cached = session.episodes_cache[ep_idx]
                ep = session.episodes[ep_idx]
                expected_frames = int(ep["row_count"])
                has_motion = bool(cached["has_motion"])
                state_mat = cached["state"]
                media_kind = session.media_kind
                cam_paths = dict(cached.get("camera_paths") or {})
                cam_segments = dict(cached.get("camera_segments") or {})
                frame_providers = dict(cached.get("frame_providers") or {})

            new_video_issues: list[dict[str, Any]] = []
            all_blackout: list[int] = []
            all_freeze: list[dict[str, Any]] = []

            for cam in session.cameras:
                if session._cancelled:
                    break
                if media_kind == "frames":
                    provider = frame_providers.get(cam)
                    if provider is None:
                        continue
                    res = inspect_frame_provider_deep(
                        provider,
                        camera_name=cam,
                        expected_frames=expected_frames,
                        fps=session.fps,
                        has_robot_motion=has_motion,
                        state_matrix=state_mat,
                        sample_count=8,
                    )
                else:
                    seg = cam_segments.get(cam) or {}
                    res = inspect_video_deep_fast(
                        cam_paths[cam],
                        camera_name=cam,
                        expected_frames=expected_frames,
                        fps=session.fps,
                        segment_start=float(seg.get("from_timestamp") or 0.0),
                        segment_end=float(seg["to_timestamp"]) if seg.get("to_timestamp") is not None else None,
                        has_robot_motion=has_motion,
                        state_matrix=state_mat,
                        sample_count=8,
                    )
                new_video_issues.extend(res["issues"])
                all_blackout.extend(res["blackout_frames"])
                all_freeze.extend(res["freeze_runs"])

            return ep_idx, {
                "video_issues": new_video_issues,
                "blackout_frames": sorted(set(all_blackout)),
                "freeze_runs": all_freeze,
            }

        def coordinator() -> None:
            futures = [_SCAN_POOL.submit(scan_one, ep_idx) for ep_idx in indices]
            for fut in futures:
                if session._cancelled:
                    break
                try:
                    ep_idx, result = fut.result()
                except Exception:
                    with session._lock:
                        session.deep_scan_completed += 1
                    continue
                if session._cancelled or not result:
                    continue
                with session._lock:
                    ep = session.episodes[ep_idx]
                    # Keep non-video issues from Stage 1 and merge fresh Stage-2 video issues
                    base_issues = [item for item in ep["issues"] if not item["rule"].startswith("video_") and item["rule"] != "camera_blackout_or_freeze"]
                    merged_issues = base_issues + result["video_issues"]
                    metrics = {
                        **ep["metrics"],
                        "camera_blackout_frames": result["blackout_frames"],
                        "camera_freeze_runs": result["freeze_runs"],
                    }
                    score, grade = compute_quality_score(merged_issues, metrics)
                    ep["issues"] = merged_issues
                    ep["metrics"] = metrics
                    ep["score"] = score
                    ep["grade"] = grade
                    ep["deep_scanned"] = True
                    session.deep_scan_completed += 1
                    ep_payload = dict(ep)
                    completed = session.deep_scan_completed
                    total = session.deep_scan_total

                session.broadcast("episode_update", {
                    "episode": ep_payload,
                    "completed": completed,
                    "total": total,
                })

            elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
            with session._lock:
                session.deep_scan_status = "completed"
                session.deep_scan_ms = elapsed_ms
                ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
                summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
            session.broadcast("scan_complete", {
                "elapsed_ms": elapsed_ms,
                "completed": session.deep_scan_completed,
                "total": session.deep_scan_total,
                "episodes": ep_list,
                "summary": summary,
            })

        threading.Thread(target=coordinator, name=f"studio-sse-{session.session_id[:6]}", daemon=True).start()

    # ---------- Non-destructive curation mutations ----------

    def update_curation(
        self,
        session_id: str,
        *,
        decisions: dict[str, str] | None = None,
        trims: dict[str, list[int] | None] | None = None,
        task_overrides: dict[str, str | None] | None = None,
        segments: dict[str, list[dict[str, Any]] | None] | None = None,
        spike_repairs: dict[str, list[dict[str, Any]] | None] | None = None,
    ) -> dict[str, Any]:
        session = self.get_session(session_id)
        with session._lock:
            cur_decisions = dict(session.recipe.get("decisions") or {})
            cur_trims = dict(session.recipe.get("trims") or {})
            cur_tasks = dict(session.recipe.get("task_overrides") or {})
            cur_segments = dict(session.recipe.get("segments") or {})
            cur_repairs = dict(session.recipe.get("spike_repairs") or {})

            if decisions:
                for ep_str, val in decisions.items():
                    if val not in {"keep", "drop", "unreviewed"}:
                        raise ValueError(f"无效筛选状态：{val}")
                    if val == "unreviewed":
                        cur_decisions.pop(str(ep_str), None)
                    else:
                        cur_decisions[str(ep_str)] = val

            if trims:
                for ep_str, bounds in trims.items():
                    if bounds is None:
                        cur_trims.pop(str(ep_str), None)
                    else:
                        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                            raise ValueError(f"无效的裁剪范围：{bounds}")
                        ep_idx = int(ep_str)
                        if ep_idx not in session.episodes:
                            raise KeyError(f"未找到轨迹 #{ep_idx}")
                        n_frames = int(session.episodes[ep_idx]["row_count"])
                        if n_frames <= 0:
                            cur_trims.pop(str(ep_str), None)
                            continue
                        t_in = max(0, min(n_frames - 1, int(bounds[0])))
                        t_out = max(t_in, min(n_frames - 1, int(bounds[1])))
                        if t_in == 0 and t_out == n_frames - 1:
                            cur_trims.pop(str(ep_str), None)
                        else:
                            cur_trims[str(ep_str)] = [t_in, t_out]

            if task_overrides:
                for ep_str, text in task_overrides.items():
                    ep_idx = int(ep_str)
                    if ep_idx not in session.episodes:
                        raise KeyError(f"未找到轨迹 #{ep_idx}")
                    cleaned = (text or "").strip() if text is not None else ""
                    orig_task = str(session.episodes[ep_idx].get("task") or "").strip()
                    if not cleaned or cleaned == orig_task:
                        cur_tasks.pop(str(ep_str), None)
                    else:
                        cur_tasks[str(ep_str)] = cleaned

            if segments:
                for ep_str, raw_segs in segments.items():
                    ep_idx = int(ep_str)
                    if ep_idx not in session.episodes:
                        raise KeyError(f"未找到轨迹 #{ep_idx}")
                    if not raw_segs:
                        cur_segments.pop(str(ep_str), None)
                    else:
                        n_frames = int(session.episodes[ep_idx]["row_count"])
                        base_task = cur_tasks.get(str(ep_str)) or str(session.episodes[ep_idx].get("task") or "robot demonstration")
                        norm = normalize_segments(raw_segs, n_frames, base_task)
                        if norm:
                            cur_segments[str(ep_str)] = norm
                        else:
                            cur_segments.pop(str(ep_str), None)

            if spike_repairs:
                for ep_str, raw_reps in spike_repairs.items():
                    ep_idx = int(ep_str)
                    if ep_idx not in session.episodes:
                        raise KeyError(f"未找到轨迹 #{ep_idx}")
                    if not raw_reps:
                        cur_repairs.pop(str(ep_str), None)
                    else:
                        n_frames = int(session.episodes[ep_idx]["row_count"])
                        norm_reps = normalize_spike_repairs(raw_reps, n_frames)
                        if norm_reps:
                            cur_repairs[str(ep_str)] = norm_reps
                        else:
                            cur_repairs.pop(str(ep_str), None)

            session.recipe["decisions"] = cur_decisions
            session.recipe["trims"] = cur_trims
            session.recipe["task_overrides"] = cur_tasks
            session.recipe["segments"] = cur_segments
            session.recipe["spike_repairs"] = cur_repairs
            save_recipe(session.recipe, self._recipe_cache_root)
            ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
            summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
            return {"recipe": session.recipe, "summary": summary}

    def batch_action(
        self,
        session_id: str,
        *,
        action: str,
        score_threshold: int = 60,
        task_text: str | None = None,
        find_text: str | None = None,
        replace_text: str | None = None,
        episode_indices: list[int] | None = None,
    ) -> dict[str, Any]:
        """One-click batch curation: drop below score, drop hard errors, adopt all suggested trims, relabel, or reset."""
        session = self.get_session(session_id)
        with session._lock:
            decisions = dict(session.recipe.get("decisions") or {})
            trims = dict(session.recipe.get("trims") or {})
            task_overrides = dict(session.recipe.get("task_overrides") or {})
            segments = dict(session.recipe.get("segments") or {})
            spike_repairs = dict(session.recipe.get("spike_repairs") or {})
            affected = 0

            if action == "drop_below_score":
                for ep_idx, ep in session.episodes.items():
                    eff_score, _ = effective_episode_score_and_grade(ep, session.recipe)
                    if eff_score < score_threshold:
                        decisions[str(ep_idx)] = "drop"
                        affected += 1
            elif action == "drop_hard_errors":
                for ep_idx, ep in session.episodes.items():
                    _, eff_grade = effective_episode_score_and_grade(ep, session.recipe)
                    if eff_grade == "error":
                        decisions[str(ep_idx)] = "drop"
                        affected += 1
            elif action == "adopt_all_trims":
                for ep_idx, ep in session.episodes.items():
                    if decisions.get(str(ep_idx)) == "drop":
                        continue
                    m = ep.get("metrics") or {}
                    t_in = m.get("suggested_trim_in")
                    t_out = m.get("suggested_trim_out")
                    if t_in is not None and t_out is not None:
                        trims[str(ep_idx)] = [int(t_in), int(t_out)]
                        affected += 1
            elif action == "relabel_tasks":
                target_set = set(int(i) for i in episode_indices) if episode_indices else None
                new_val = (task_text or "").strip()
                needle = find_text if (find_text is not None and find_text != "") else ""
                repl = replace_text if replace_text is not None else ""
                if not new_val and not needle:
                    raise ValueError("批量改指令需要提供新的任务文本或查找替换关键词")
                for ep_idx, ep in session.episodes.items():
                    if decisions.get(str(ep_idx)) == "drop":
                        continue
                    if target_set is not None and ep_idx not in target_set:
                        continue
                    key = str(ep_idx)
                    orig_t = str(ep.get("task") or "").strip()
                    cur_t = task_overrides.get(key) or orig_t
                    ep_changed = False
                    if needle:
                        updated_t = cur_t.replace(needle, repl).strip()
                        if updated_t and updated_t != cur_t:
                            if updated_t == orig_t:
                                task_overrides.pop(key, None)
                            else:
                                task_overrides[key] = updated_t
                            ep_changed = True
                        # Also apply find/replace inside existing subtask segments!
                        if key in segments:
                            new_segs = []
                            seg_changed = False
                            for s in segments[key]:
                                st_old = str(s.get("task") or "")
                                st_new = st_old.replace(needle, repl).strip() or st_old
                                if st_new != st_old:
                                    seg_changed = True
                                new_segs.append({**s, "task": st_new})
                            if seg_changed:
                                segments[key] = new_segs
                                ep_changed = True
                    elif new_val:
                        if new_val != cur_t:
                            if new_val == orig_t:
                                task_overrides.pop(key, None)
                            else:
                                task_overrides[key] = new_val
                            ep_changed = True
                        if key in segments:
                            segments[key] = [{**s, "task": new_val} for s in segments[key]]
                            ep_changed = True
                    if ep_changed:
                        affected += 1
            elif action == "repair_all_spikes":
                for ep_idx, ep in session.episodes.items():
                    if decisions.get(str(ep_idx)) == "drop":
                        continue
                    reps = (ep.get("metrics") or {}).get("repairable_spikes") or []
                    if reps:
                        norm = normalize_spike_repairs(reps, int(ep["row_count"]))
                        if norm:
                            spike_repairs[str(ep_idx)] = norm
                            affected += 1
            elif action == "reset_all":
                affected = len(decisions) + len(trims) + len(task_overrides) + len(segments) + len(spike_repairs)
                decisions = {}
                trims = {}
                task_overrides = {}
                segments = {}
                spike_repairs = {}
            else:
                raise ValueError(f"未知批量操作：{action}")

            session.recipe["decisions"] = decisions
            session.recipe["trims"] = trims
            session.recipe["task_overrides"] = task_overrides
            session.recipe["segments"] = segments
            session.recipe["spike_repairs"] = spike_repairs
            save_recipe(session.recipe, self._recipe_cache_root)
            ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
            summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
            return {"affected": affected, "recipe": session.recipe, "summary": summary}

    def export_session(
        self,
        session_id: str,
        *,
        output_dir: Path,
        mode: str = "logical",
        subtask_mode: str = "split_episodes",
        min_frames: int = 1,
        skip_short: bool = False,
        val_ratio: float = 0.0,
    ) -> dict[str, Any]:
        session = self.get_session(session_id)
        with session._lock:
            session_meta = {
                "root_path": str(session.root_path),
                "info": session.info,
                "fps": session.fps,
                "cameras": list(session.cameras),
                "robot": session.robot,
                "media_kind": session.media_kind,
            }
            ep_cache = dict(session.episodes_cache)
            ep_list = list(session.episodes.values())
            recipe_copy = json.loads(json.dumps(session.recipe))

        return export_clean_lerobot_v3(
            session_meta,
            ep_cache,
            ep_list,
            recipe_copy,
            output_dir=output_dir,
            mode=mode,
            subtask_mode=subtask_mode,
            min_frames=min_frames,
            skip_short=skip_short,
            val_ratio=val_ratio,
        )


_GLOBAL_MANAGER = StudioManager()


def get_studio_manager() -> StudioManager:
    return _GLOBAL_MANAGER
