"""In-memory Studio session state, SSE pub-sub, Arrow/NumPy tensor helpers, and episode detail snapshots."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
import pyarrow as pa

from .calibration_sync import load_sync_audit_map, summarize_calibration_and_sync
from .curation import compute_before_after_summary
from .fs import is_network_path
from .insights import compute_dataset_insights
from .logging_utils import get_studio_logger
from .signal_remedies import append_remedy_overlay_samples, apply_all_signal_remedies

logger = get_studio_logger(__name__)


class NeedsMappingError(Exception):
    """Raised when an arbitrary HDF5 or ROS 2 MCAP needs 3-second user field confirmation."""

    def __init__(self, probe: dict[str, Any]):
        super().__init__("需要确认字段/Topic 映射")
        self.probe = probe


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
    except Exception as exc:
        logger.debug("Arrow zero-copy matrix fallback to pylist: %s", exc)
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


def _repair_point_semantics(entry: dict[str, Any], dim: int) -> str:
    for grp in entry.get("quat_groups") or ():
        if isinstance(grp, list) and dim in grp:
            return "slerp"
    if dim in (entry.get("euler_dims") or ()):
        return "euler"
    if dim in (entry.get("discrete_dims") or ()):
        return "discrete"
    return "linear"


def _build_repair_overlay(
    raw_state: np.ndarray,
    raw_action: np.ndarray,
    state_mat: np.ndarray,
    action_mat: np.ndarray,
    ep_repairs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build sparse before/after diff points for repaired spikes (zero payload bloat)."""
    if not ep_repairs:
        return []
    overlay: list[dict[str, Any]] = []
    for entry in ep_repairs:
        col = str(entry.get("column") or "")
        frame = int(entry.get("frame", -1))
        raw_m, rep_m = (raw_state, state_mat) if col == "observation.state" else (raw_action, action_mat)
        if col not in {"observation.state", "action"} or raw_m.ndim != 2 or rep_m.ndim != 2:
            continue
        if frame <= 0 or frame >= min(raw_m.shape[0], rep_m.shape[0]) - 1:
            continue
        for raw_d in entry.get("dims") or ():
            dim = int(raw_d)
            if dim < 0 or dim >= min(raw_m.shape[1], rep_m.shape[1]):
                continue
            b_val, a_val = float(raw_m[frame, dim]), float(rep_m[frame, dim])
            if not (math.isfinite(b_val) and math.isfinite(a_val)):
                continue
            if abs(b_val - a_val) <= 1e-7:
                continue
            overlay.append({
                "column": col,
                "dim": dim,
                "frame": frame,
                "before": round(b_val, 4),
                "after": round(a_val, 4),
                "semantics": _repair_point_semantics(entry, dim),
            })
    return overlay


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
    last_accessed_at: float = field(default_factory=time.time)
    episodes: dict[int, dict[str, Any]] = field(default_factory=dict)
    episodes_cache: dict[int, dict[str, Any]] = field(default_factory=dict)
    recipe: dict[str, Any] = field(default_factory=dict)
    recipe_handoff: dict[str, Any] = field(default_factory=dict)
    deep_scan_status: str = "running"  # "running" | "completed" | "error"
    deep_scan_completed: int = 0
    deep_scan_total: int = 0
    deep_scan_ms: float | None = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = field(default_factory=list, repr=False)
    _cancelled: bool = False
    _insights_cache: tuple[str, dict[str, Any]] | None = field(default=None, repr=False)
    _calib_sync_cache: dict[str, Any] | None = field(default=None, repr=False)
    _sync_audit_cache: dict[int, dict[str, Any]] | None = field(default=None, repr=False)

    def calibration_sync_summary(self) -> dict[str, Any]:
        if self._calib_sync_cache is None:
            self._calib_sync_cache = summarize_calibration_and_sync(self.root_path)
        return self._calib_sync_cache

    def episode_sync_audit(self, episode_index: int) -> dict[str, Any] | None:
        if self._sync_audit_cache is None:
            self._sync_audit_cache = load_sync_audit_map(self.root_path)
        return self._sync_audit_cache.get(int(episode_index))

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
                "is_network_source": is_network_path(self.root_path),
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
                "recipe_handoff": self.recipe_handoff,
                "calibration_sync": self.calibration_sync_summary(),
                "summary": summary,
            }

    def insights(self) -> dict[str, Any]:
        with self._lock:
            cache_key = json.dumps(
                {
                    "updated_at": self.recipe.get("updated_at"),
                    "n_ep": len(self.episodes),
                    "scan_done": self.deep_scan_completed,
                    "scan_status": self.deep_scan_status,
                    "dec": self.recipe.get("decisions") or {},
                    "trims": self.recipe.get("trims") or {},
                    "tasks": self.recipe.get("task_overrides") or {},
                    "spike_repairs": self.recipe.get("spike_repairs") or {},
                    "lag_shifts": self.recipe.get("lag_shifts") or {},
                    "smooth_configs": self.recipe.get("smooth_configs") or {},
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
            ep_lag = int((self.recipe.get("lag_shifts") or {}).get(key) or 0)
            ep_smooth = (self.recipe.get("smooth_configs") or {}).get(key)
            state_mat, action_mat, _ = apply_all_signal_remedies(
                cached["state"],
                cached["action"],
                spike_repairs=ep_repairs,
                lag_shift=ep_lag,
                smooth_config=ep_smooth,
                feature_names=self.feature_names,
            )
            repair_overlay = _build_repair_overlay(
                cached["state"], cached["action"], state_mat, action_mat, ep_repairs,
            )
            if ep_lag != 0 or ep_smooth:
                sem_tag = "smooth" if ep_smooth else "lag"
                append_remedy_overlay_samples(repair_overlay, cached["action"], action_mat, column="action", semantics=sem_tag)
                if ep_smooth and "observation.state" in (ep_smooth.get("columns") or []):
                    append_remedy_overlay_samples(repair_overlay, cached["state"], state_mat, column="observation.state", semantics="smooth")
            ts_arr: np.ndarray = cached["timestamps"]
            fi_arr: np.ndarray = cached["frame_indices"]
            n_frames = int(ep["row_count"])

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
                "lag_shift": ep_lag,
                "smooth_config": ep_smooth,
                "repair_overlay": repair_overlay,
                "sync_audit": self.episode_sync_audit(episode_index),
                "channel_names": channel_names,
                "timestamps": ts_list,
                "frame_indices": fi_list,
                "state_series": state_series,
                "action_series": action_series,
                "cameras": cameras_payload,
            }

    def resolve_video_frame_params(
        self, episode_index: int, camera_name: str, frame_index: int
    ) -> tuple[Path, float, float, float | None, float]:
        """Return (video_path, fps, seg_start, seg_end, rel_t) for single-frame JPEG fallback."""
        with self._lock:
            cached = self.episodes_cache.get(episode_index)
            if cached is None:
                raise KeyError(f"未找到轨迹 #{episode_index}")
            video_path = (cached.get("camera_paths") or {}).get(camera_name)
            if video_path is None:
                raise KeyError(f"未找到相机 {camera_name}")
            seg = (cached.get("camera_segments") or {}).get(camera_name) or {}
            fps = float(self.fps or 30.0)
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
        resolved_vp = Path(video_path).resolve()
        if not resolved_vp.is_relative_to(Path(self.root_path).resolve()):
            raise ValueError("视频路径超出数据集根目录")
        return resolved_vp, fps, seg_start, seg_end, rel_t

    def export_inputs(self) -> tuple[dict[str, Any], dict[int, dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        """Thread-safe snapshot of (session_meta, episodes_cache, episodes_list, recipe_copy) for v3 export."""
        with self._lock:
            session_meta = {
                "root_path": str(self.root_path),
                "info": self.info,
                "fps": self.fps,
                "cameras": list(self.cameras),
                "feature_names": list(self.feature_names),
                "robot": self.robot,
                "media_kind": self.media_kind,
            }
            return (
                session_meta,
                dict(self.episodes_cache),
                list(self.episodes.values()),
                json.loads(json.dumps(self.recipe)),
            )


def validate_saved_mapping(saved_raw: Any, probe: dict[str, Any]) -> dict[str, Any] | None:
    """Validate cached schema mapping against live HDF5/MCAP probe candidates and layout."""
    if not isinstance(saved_raw, dict):
        return None
    probe_layout = str(probe.get("layout") or "")
    saved_layout = str(saved_raw.get("_layout") or "")
    num_keys = {str(c.get("key") or "") for c in (probe.get("numeric_candidates") or [])}
    img_keys = {str(c.get("key") or "") for c in (probe.get("image_candidates") or [])}
    s_key = str(saved_raw.get("state_key") or "").strip()
    a_key = str(saved_raw.get("action_key") or "").strip()
    s_keys = [str(k).strip() for k in (saved_raw.get("state_keys") or []) if str(k).strip()]
    a_keys = [str(k).strip() for k in (saved_raw.get("action_keys") or []) if str(k).strip()]
    ts_key = str(saved_raw.get("timestamp_key") or "").strip()
    layout_ok = (not probe_layout.startswith("hdf5_per_frame")) or (saved_layout == probe_layout)
    has_valid_state = (bool(s_key) and s_key in num_keys) or (bool(s_keys) and all(k in num_keys for k in s_keys))
    has_valid_action = (not a_key or a_key in num_keys) and (not a_keys or all(k in num_keys for k in a_keys))
    keys_ok = has_valid_state and has_valid_action and (not ts_key or ts_key in num_keys)
    if not (layout_ok and keys_ok):
        return None
    valid_cams = [str(k) for k in (saved_raw.get("camera_keys") or []) if str(k) in img_keys]
    return {**saved_raw, "camera_keys": valid_cams}
