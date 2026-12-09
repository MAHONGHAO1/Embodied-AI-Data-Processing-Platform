"""Zero-copy in-memory Studio session manager, progressive Stage-1/Stage-2 coordinator, and curation mutations."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
from pathlib import Path
import threading
import time
from typing import Any
import uuid

import numpy as np
import pyarrow.parquet as pq

from ..dataset import episode_camera_paths, episode_paths, load_metadata
from ..hf_hub import fetch_hf_dataset
from .curation import (
    export_clean_lerobot_v3,
    load_recipe,
)
from .deep_scan import _SCAN_POOL, decode_video_frame_jpeg, start_stage2_scan
from .demo_data import ensure_studio_demo
from .export_pipeline import format_export_progress, idle_export_progress
from .formats import (
    FRAME_NATIVE_FORMATS,
    detect_local_format,
    load_frame_format,
    load_saved_mapping,
    probe_frame_format,
    save_mapping,
)
from .fs import normalize_user_path, record_recent_dataset
from .metrics import (
    STUDIO_RULE_LABELS,
    analyze_episode_table,
    compute_quality_score,
    inspect_video_header_fast,
)
from .mutations import apply_batch_action, apply_curation_mutation
from .settings import load_settings
from .session import (
    NeedsMappingError,
    StudioSession,
    _arrow_vector_column_to_2d,
    _extract_feature_names,
    _extract_task_text,
    _finite_float,
    _safe_int_indices,
    _to_episode_2d_float32,
    validate_saved_mapping,
)

MAX_ACTIVE_SESSIONS = 4

__all__ = [
    "MAX_ACTIVE_SESSIONS",
    "NeedsMappingError",
    "StudioManager",
    "StudioSession",
    "_SCAN_POOL",
    "get_studio_manager",
]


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
        self._progress_lock = threading.Lock()
        self._open_progress: dict[str, Any] = {
            "active": False, "stage": "idle", "completed": 0, "total": 0, "detail": "",
        }
        self._export_progress: dict[str, dict[str, Any]] = {}

    def get_export_progress(self, session_id: str) -> dict[str, Any]:
        with self._progress_lock:
            snap = self._export_progress.get(session_id)
            return dict(snap) if snap is not None else idle_export_progress()

    def _set_open_progress(
        self,
        *,
        active: bool,
        stage: str = "idle",
        completed: int = 0,
        total: int = 0,
        detail: str = "",
    ) -> None:
        with self._progress_lock:
            self._open_progress = {
                "active": active,
                "stage": stage,
                "completed": int(completed),
                "total": int(total),
                "detail": str(detail),
            }

    def get_open_progress(self) -> dict[str, Any]:
        with self._progress_lock:
            return dict(self._open_progress)

    def probe_local(self, path: str) -> dict[str, Any]:
        root = normalize_user_path(path)
        fmt = detect_local_format(root)
        if fmt == "lerobot":
            return {"format_kind": "lerobot", "confident": True, "path": str(root)}
        probe = probe_frame_format(fmt, root)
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
            with self._progress_lock:
                self._export_progress.pop(old.session_id, None)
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
        self._set_open_progress(active=True, stage="preparing", completed=0, total=0, detail=str(path or hf_repo or "demo"))
        try:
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
                self._set_open_progress(active=True, stage="downloading_hf", completed=0, total=max_episodes or 20, detail=hf_repo.strip())
                fetched = fetch_hf_dataset(
                    hf_repo.strip(), revision=hf_revision or "main", max_episodes=max_episodes or 20,
                    skip_video=False, endpoint=load_settings().get("hf_endpoint") or None,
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

            if local_fmt in FRAME_NATIVE_FORMATS:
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
            total_eps_to_scan = len(all_indices)
            scanned_eps = 0
            _cfg = load_settings(sync_env=False)
            _prof, _sens = str(_cfg.get("inspect_profile") or "balanced"), str(_cfg.get("idle_trim_sensitivity") or "normal")

            for shard_path, ep_list in shard_to_eps.items():
                table = pq.read_table(shard_path)
                col_names = set(table.column_names)
                ep_col_np = table.column("episode_index").to_numpy(zero_copy_only=False) if "episode_index" in col_names else None
                fi_col_np = table.column("frame_index").to_numpy(zero_copy_only=False) if "frame_index" in col_names else None
                ts_col_np = table.column("timestamp").to_numpy(zero_copy_only=False) if "timestamp" in col_names else None
                state_all = _arrow_vector_column_to_2d(table.column("observation.state")) if "observation.state" in col_names else None
                action_all = _arrow_vector_column_to_2d(table.column("action")) if "action" in col_names else None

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
                            slice_map[eid] = np.flatnonzero(ep_col_f == eid)

                def _slice_any(data: Any, sel: slice | np.ndarray) -> Any:
                    if isinstance(data, np.ndarray):
                        return data[sel]
                    if isinstance(sel, slice):
                        return data[sel]
                    return [data[int(i)] for i in sel]

                for ep_idx in ep_list:
                    idx_sel = slice_map.get(ep_idx, slice(0, 0) if ep_col_np is not None else slice(0, len(table)))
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
                        ep_idx, ep_cols, fps=fps, feature_names=feature_names,
                        expected_length=expected_len, inspect_profile=_prof, idle_trim_sensitivity=_sens,
                    )
                    task_text = _extract_task_text(metadata, ep_meta_entry)
                    cpaths = ep_cam_paths[ep_idx]
                    cmeta = {cam: header_cache[cpaths[cam]] for cam in cameras}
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
                    scanned_eps += 1

                self._set_open_progress(
                    active=True,
                    stage="scanning_table",
                    completed=scanned_eps,
                    total=total_eps_to_scan,
                    detail=shard_path.name,
                )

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
                start_stage2_scan(session, all_indices)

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
        finally:
            self._set_open_progress(active=False)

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
        self._set_open_progress(active=True, stage="probing_schema", completed=0, total=0, detail=root.name)
        probe = probe_frame_format(fmt, root)
        probe["path"] = str(root)
        saved_raw = load_saved_mapping(root, self._mapping_cache_root)
        saved = validate_saved_mapping(saved_raw, probe)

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

        def _on_hdf5_progress(done: int, total: int, ep_label: str) -> None:
            self._set_open_progress(
                active=True,
                stage="indexing_hdf5",
                completed=done,
                total=total,
                detail=ep_label,
            )

        loaded = load_frame_format(
            fmt, root, active_mapping, max_episodes=max_episodes, progress_cb=_on_hdf5_progress
        )
        fps = float(loaded["fps"])
        cameras = list(loaded["cameras"])
        feature_names = list(loaded["feature_names"])
        ep_items = loaded["episodes"][:max_episodes] if (max_episodes and max_episodes > 0) else loaded["episodes"]

        episodes_summary: dict[int, dict[str, Any]] = {}
        episodes_cache: dict[int, dict[str, Any]] = {}
        all_indices: list[int] = []

        total_ep_items = len(ep_items)
        _cfg = load_settings(sync_env=False)
        _prof, _sens = str(_cfg.get("inspect_profile") or "balanced"), str(_cfg.get("idle_trim_sensitivity") or "normal")
        for idx_i, item in enumerate(ep_items, start=1):
            self._set_open_progress(active=True, stage="scanning_table", completed=idx_i, total=total_ep_items, detail=str(item.get("task") or idx_i))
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
                ep_idx, ep_cols, fps=fps, feature_names=feature_names, inspect_profile=_prof, idle_trim_sensitivity=_sens,
            )
            # Immediate Stage-1 frame-count shortfall detection for HDF5 / MCAP streams
            providers = item.get("frame_providers") or {}
            stream_counts: list[int] = []
            for cam in cameras:
                prov = providers.get(cam)
                if prov is None:
                    continue
                fc = int(prov.frame_count)
                if fc > 0:
                    stream_counts.append(fc)
                if n_frames > 0 and (fc < n_frames or abs(fc - n_frames) > max(2, int(n_frames * 0.03))):
                    analyzed["issues"].append({
                        "rule": "video_frame_count",
                        "label": STUDIO_RULE_LABELS["video_frame_count"],
                        "severity": "error",
                        "message": f"相机 {cam} 图像帧数 ({fc}) 与状态行数 ({n_frames}) 不一致",
                        "frame_index": max(0, min(fc, n_frames) - 1),
                        "timestamp": round(float(max(0, min(fc, n_frames) - 1) / max(fps, 1.0)), 4),
                        "evidence": {"camera": cam, "image_frames": fc, "table_frames": n_frames},
                    })
            if stream_counts:
                min_sf = min(stream_counts)
                if 1 <= min_sf < n_frames:
                    analyzed["metrics"]["min_stream_frames"] = min_sf
                analyzed["score"], analyzed["grade"] = compute_quality_score(
                    analyzed["issues"], analyzed["metrics"]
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
        st_dim = int(ep_items[0]["state"].shape[1]) if ep_items and ep_items[0]["state"].ndim == 2 else len(feature_names)
        ac_dim = int(ep_items[0]["action"].shape[1]) if ep_items and ep_items[0]["action"].ndim == 2 else st_dim
        ac_names = feature_names if ac_dim == len(feature_names) else [f"action_{i}" for i in range(ac_dim)]
        info = {
            "codebase_version": loaded["format_version"],
            "robot_type": loaded["robot"],
            "fps": fps,
            "features": {
                "observation.state": {"dtype": "float32", "shape": [st_dim], "names": feature_names},
                "action": {"dtype": "float32", "shape": [ac_dim], "names": ac_names},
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
            start_stage2_scan(session, all_indices)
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
        video_path, fps, seg_start, seg_end, rel_t = session.resolve_video_frame_params(
            episode_index, camera_name, frame_index
        )
        jpeg_bytes = decode_video_frame_jpeg(
            video_path,
            fps=fps,
            seg_start=seg_start,
            seg_end=seg_end,
            rel_t=rel_t,
        )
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
        return apply_curation_mutation(
            self.get_session(session_id),
            recipe_cache_root=self._recipe_cache_root,
            decisions=decisions,
            trims=trims,
            task_overrides=task_overrides,
            segments=segments,
            spike_repairs=spike_repairs,
        )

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
        return apply_batch_action(
            self.get_session(session_id),
            recipe_cache_root=self._recipe_cache_root,
            action=action,
            score_threshold=score_threshold,
            task_text=task_text,
            find_text=find_text,
            replace_text=replace_text,
            episode_indices=episode_indices,
        )

    def export_session(
        self, session_id: str, *, output_dir: Path, mode: str = "logical",
        subtask_mode: str = "split_episodes", min_frames: int = 1,
        skip_short: bool = False, val_ratio: float = 0.0, accel_mode: str | None = None,
        video_preset: str | None = None, video_crf: int | None = None,
    ) -> dict[str, Any]:
        session = self.get_session(session_id)
        session_meta, ep_cache, ep_list, recipe_copy = session.export_inputs()

        def _on_progress(prog: dict[str, Any]) -> None:
            with self._progress_lock:
                self._export_progress[session_id] = format_export_progress(prog)

        _on_progress({"stage": "preparing", "total": len(ep_list)})
        try:
            return export_clean_lerobot_v3(
                session_meta, ep_cache, ep_list, recipe_copy, output_dir=output_dir,
                mode=mode, subtask_mode=subtask_mode, min_frames=min_frames,
                skip_short=skip_short, val_ratio=val_ratio, accel_mode=accel_mode,
                video_preset=video_preset, video_crf=video_crf, progress_cb=_on_progress,
            )
        except BaseException:
            _on_progress({"stage": "error", "total": len(ep_list)})
            raise
        finally:
            with self._progress_lock:
                if session_id in self._export_progress:
                    self._export_progress[session_id]["active"] = False


_GLOBAL_MANAGER = StudioManager()


def get_studio_manager() -> StudioManager:
    return _GLOBAL_MANAGER
