"""Zero-copy in-memory Studio session manager, progressive Stage-1/Stage-2 coordinator, and curation mutations."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
from pathlib import Path
import threading
import time
from typing import Any, Callable
import uuid

from ..dataset import load_metadata
from ..hf_hub import fetch_hf_dataset
from .curation import compute_before_after_summary, export_clean_lerobot_v3
from .custom_rules import apply_custom_rules_to_episodes
from .deep_scan import _SCAN_POOL, decode_video_frame_jpeg, start_stage2_scan
from .demo_data import ensure_studio_demo
from .engine_loaders import (
    analyze_frame_episodes,
    build_frame_dataset_info,
    collect_lerobot_shard_plan,
    scan_lerobot_shards,
)
from .export_pipeline import format_export_progress, idle_export_progress
from .formats import (
    FRAME_NATIVE_FORMATS, detect_local_format, load_frame_format,
    load_saved_mapping, probe_frame_format, save_mapping,
)
from .fs import normalize_user_path, record_recent_dataset
from .metrics import compute_quality_score
from .mutations import apply_batch_action, apply_curation_mutation
from .recipe_handoff import import_recipe_into_session, resolve_recipe_on_open, save_session_sidecar_for
from .session import (
    NeedsMappingError, StudioSession, _extract_feature_names,
    _finite_float, _sort_episodes_bad_first, validate_saved_mapping,
)
from .settings import load_settings

MAX_ACTIVE_SESSIONS = 4

__all__ = ["MAX_ACTIVE_SESSIONS", "NeedsMappingError", "StudioManager", "StudioSession", "_SCAN_POOL", "get_studio_manager"]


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
            session.last_accessed_at = time.time()
            return session

    def _register_session(self, session: StudioSession) -> None:
        """Store session in RAM and evict LRU idle sessions beyond MAX_ACTIVE_SESSIONS (never evicts active exports)."""
        evicted: list[StudioSession] = []
        session.last_accessed_at = time.time()
        with self._lock:
            self._sessions[session.session_id] = session
            while len(self._sessions) > MAX_ACTIVE_SESSIONS:
                with self._progress_lock:
                    busy = {k for k, p in self._export_progress.items() if isinstance(p, dict) and bool(p.get("active"))}
                cands = [sid for sid in self._sessions if sid != session.session_id and sid not in busy]
                if not cands:
                    break
                lru_id = min(cands, key=lambda sid: self._sessions[sid].last_accessed_at)
                evicted.append(self._sessions.pop(lru_id))
        for old in evicted:
            old._cancelled = True
            from .async_jobs import get_async_job_registry

            get_async_job_registry().clear_session(old.session_id)
            with self._progress_lock:
                self._export_progress.pop(old.session_id, None)
            with self._video_frame_lock:
                for ck in [k for k in self._video_frame_cache if k[0] == old.session_id]:
                    self._video_frame_cache.pop(ck, None)
            old.broadcast("scan_complete", {
                "elapsed_ms": old.deep_scan_ms or 0.0, "completed": old.deep_scan_completed,
                "total": old.deep_scan_total, "episodes": [], "summary": {},
            })
            with old._lock:
                old.episodes_cache.clear()
                old._insights_cache = None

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

    def _resolve_open_source(
        self,
        *,
        kind: str,
        path: str | None,
        hf_repo: str | None,
        hf_revision: str,
        max_episodes: int | None,
    ) -> tuple[Path, str, str, str]:
        if kind == "demo":
            root = ensure_studio_demo(self._demo_cache_root)
            label = (
                "SO-101 开源真机演示集 (8 条)"
                if root.name == "_demo_so101_real"
                else "SO-100 内置坏片演示集 (12 条)"
            )
            return root, label, str(root), "lerobot"
        if kind == "hf_repo":
            if not hf_repo or "/" not in hf_repo.strip():
                raise ValueError("请输入有效的 HuggingFace 数据集名（格式如 lerobot/aloha_static_coffee）")
            repo = hf_repo.strip()
            self._set_open_progress(active=True, stage="downloading_hf", completed=0, total=max_episodes or 20, detail=repo)
            fetched = fetch_hf_dataset(
                repo,
                revision=hf_revision or "main",
                max_episodes=max_episodes or 20,
                skip_video=False,
                endpoint=load_settings().get("hf_endpoint") or None,
            )
            return Path(fetched["data_root"]).resolve(), f"HF · {repo}", repo, "lerobot"
        if not path or not str(path).strip():
            raise ValueError("请提供本地数据集路径（支持 LeRobot 目录、.hdf5/.h5 或 .mcap）")
        root = normalize_user_path(path)
        return root, root.name or str(root), str(root), detect_local_format(root)

    def _record_recent_if_needed(self, kind: str, repo_or_path: str, session: StudioSession) -> None:
        if kind in {"local", "hf_repo"}:
            record_recent_dataset(
                kind=kind,
                target=repo_or_path,
                label=session.label,
                format_version=session.format_version,
                episode_count=len(session.episodes),
                cache_root=self._recipe_cache_root,
            )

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
        ignore_sidecar: bool = False,
    ) -> StudioSession:
        """Open LeRobot v2/v3, HF Hub, HDF5, or ROS 2 MCAP with zero copying (Stage 1) + Stage 2 SSE."""
        self._set_open_progress(active=True, stage="preparing", completed=0, total=0, detail=str(path or hf_repo or "demo"))
        try:
            root, label, repo_or_path, local_fmt = self._resolve_open_source(
                kind=kind, path=path, hf_repo=hf_repo, hf_revision=hf_revision, max_episodes=max_episodes,
            )

            if local_fmt in FRAME_NATIVE_FORMATS:
                session = self._open_frame_dataset(
                    root=root, fmt=local_fmt, label=label, repo_or_path=repo_or_path,
                    max_episodes=max_episodes, mapping=mapping, force_probe=force_probe,
                    start_deep_scan=start_deep_scan, ignore_sidecar=ignore_sidecar,
                )
                self._record_recent_if_needed(kind, repo_or_path, session)
                return session

            t0 = time.perf_counter()
            metadata = load_metadata(root, allow_generic_v2=True, allow_no_video=True)
            info = metadata["info"]
            source = metadata["source"]
            fps = _finite_float(source.get("fps") or info.get("fps"), 30.0) or 30.0
            raw_cams = source.get("cameras")
            cameras = list(raw_cams) if raw_cams is not None else ([source["camera"]] if source.get("camera") else [])
            feature_names = _extract_feature_names(info)
            full_ep_count = len(metadata["episode_indices"])
            all_indices = list(metadata["episode_indices"])
            if max_episodes is not None and max_episodes > 0:
                all_indices = all_indices[:max_episodes]
            is_partial = len(all_indices) < full_ep_count

            recipe_id = hashlib.sha256(f"{kind}:{root}".encode("utf-8")).hexdigest()[:16]
            session_id = f"{recipe_id}-{uuid.uuid4().hex[:6]}"
            shard_to_eps, ep_cam_paths, ep_cam_segments, header_cache = collect_lerobot_shard_plan(
                root, metadata, all_indices, cameras, fps
            )
            cfg = load_settings(sync_env=False)
            episodes_summary, episodes_cache = scan_lerobot_shards(
                shard_to_eps,
                metadata,
                ep_cam_paths=ep_cam_paths,
                ep_cam_segments=ep_cam_segments,
                header_cache=header_cache,
                cameras=cameras,
                fps=fps,
                feature_names=feature_names,
                inspect_profile=str(cfg.get("inspect_profile") or "balanced"),
                idle_trim_sensitivity=str(cfg.get("idle_trim_sensitivity") or "normal"),
                robot_profile=str(cfg.get("robot_profile") or "auto"),
                total_eps_to_scan=len(all_indices),
                progress_cb=lambda done, total, detail: self._set_open_progress(
                    active=True, stage="scanning_table", completed=done, total=total, detail=detail,
                ),
                custom_rules=cfg.get("custom_rules"),
            )

            stage1_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            ep_rows = None if is_partial else {ep_i: int(ep_d["row_count"]) for ep_i, ep_d in episodes_summary.items()}
            recipe, handoff = resolve_recipe_on_open(
                recipe_id=recipe_id, source_root=root, source_kind=kind,
                cache_root=self._recipe_cache_root, episode_rows=ep_rows, ignore_sidecar=ignore_sidecar,
            )
            should_scan = bool(start_deep_scan and all_indices and cameras)
            session = StudioSession(
                session_id=session_id, recipe_id=recipe_id, label=label, source_kind=kind,
                root_path=root, repo_or_path=repo_or_path,
                format_version=str(source.get("format_version") or info.get("codebase_version") or "v3.0"),
                robot=str(source.get("robot") or info.get("robot_type") or "LeRobot"),
                fps=fps, cameras=cameras, feature_names=feature_names, info=info, stage1_ms=stage1_ms,
                episodes=episodes_summary, episodes_cache=episodes_cache, recipe=recipe, recipe_handoff=handoff,
                deep_scan_status="running" if should_scan else "completed",
                deep_scan_completed=0 if should_scan else len(all_indices), deep_scan_total=len(all_indices),
            )

            self._register_session(session)
            if should_scan:
                start_stage2_scan(session, all_indices)
            self._record_recent_if_needed(kind, repo_or_path, session)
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
        ignore_sidecar: bool = False,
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
        loaded = load_frame_format(
            fmt,
            root,
            active_mapping,
            max_episodes=max_episodes,
            progress_cb=lambda done, total, ep_label: self._set_open_progress(
                active=True, stage="indexing_hdf5", completed=done, total=total, detail=ep_label,
            ),
        )
        fps = float(loaded["fps"])
        cameras = list(loaded["cameras"])
        feature_names = list(loaded["feature_names"])
        ep_items = loaded["episodes"][:max_episodes] if (max_episodes and max_episodes > 0) else loaded["episodes"]
        is_partial_frames = len(ep_items) < len(loaded["episodes"])
        cfg = load_settings(sync_env=False)
        all_indices, episodes_summary, episodes_cache = analyze_frame_episodes(
            ep_items,
            cameras=cameras,
            fps=fps,
            feature_names=feature_names,
            inspect_profile=str(cfg.get("inspect_profile") or "balanced"),
            idle_trim_sensitivity=str(cfg.get("idle_trim_sensitivity") or "normal"),
            robot_profile=str(cfg.get("robot_profile") or "auto"),
            progress_cb=lambda done, total, detail: self._set_open_progress(
                active=True, stage="scanning_table", completed=done, total=total, detail=detail,
            ),
            custom_rules=cfg.get("custom_rules"),
        )

        stage1_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        layout_tag = str(probe.get("layout") or "")
        recipe_seed = f"{fmt}:{layout_tag}:{root}" if layout_tag.startswith("hdf5_per_frame") else f"{fmt}:{root}"
        recipe_id = hashlib.sha256(recipe_seed.encode("utf-8")).hexdigest()[:16]
        session_id = f"{recipe_id}-{uuid.uuid4().hex[:6]}"
        ep_rows = None if is_partial_frames else {ep_i: int(ep_d["row_count"]) for ep_i, ep_d in episodes_summary.items()}
        recipe, handoff = resolve_recipe_on_open(
            recipe_id=recipe_id, source_root=root, source_kind="local",
            cache_root=self._recipe_cache_root, episode_rows=ep_rows, ignore_sidecar=ignore_sidecar,
        )
        info = build_frame_dataset_info(loaded, ep_items, fps, feature_names)

        should_scan = bool(start_deep_scan and all_indices and cameras)
        session = StudioSession(
            session_id=session_id, recipe_id=recipe_id, label=label, source_kind="local",
            root_path=root, repo_or_path=repo_or_path, format_version=loaded["format_version"],
            robot=loaded["robot"], fps=fps, cameras=cameras, feature_names=feature_names,
            info=info, stage1_ms=stage1_ms, media_kind="frames", mapping=active_mapping,
            episodes=episodes_summary, episodes_cache=episodes_cache, recipe=recipe, recipe_handoff=handoff,
            deep_scan_status="running" if should_scan else "completed",
            deep_scan_completed=0 if should_scan else len(all_indices), deep_scan_total=len(all_indices),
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
        lag_shifts: dict[str, int | None] | None = None,
        smooth_configs: dict[str, dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        return apply_curation_mutation(
            self.get_session(session_id),
            recipe_cache_root=self._recipe_cache_root,
            decisions=decisions,
            trims=trims,
            task_overrides=task_overrides,
            segments=segments,
            spike_repairs=spike_repairs,
            lag_shifts=lag_shifts,
            smooth_configs=smooth_configs,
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
        progress_cb: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        session = self.get_session(session_id)
        session_meta, ep_cache, ep_list, recipe_copy = session.export_inputs()

        def _default_progress(prog: dict[str, Any]) -> None:
            with self._progress_lock:
                self._export_progress[session_id] = format_export_progress(prog)

        cb = progress_cb if progress_cb is not None else _default_progress
        if progress_cb is None:
            cb({"stage": "preparing", "total": len(ep_list)})
        try:
            return export_clean_lerobot_v3(
                session_meta, ep_cache, ep_list, recipe_copy, output_dir=output_dir,
                mode=mode, subtask_mode=subtask_mode, min_frames=min_frames,
                skip_short=skip_short, val_ratio=val_ratio, accel_mode=accel_mode,
                video_preset=video_preset, video_crf=video_crf, progress_cb=cb,
            )
        except BaseException:
            if progress_cb is None:
                _default_progress({"stage": "error", "total": len(ep_list)})
            raise
        finally:
            if progress_cb is None:
                with self._progress_lock:
                    if session_id in self._export_progress:
                        self._export_progress[session_id]["active"] = False

    def reapply_custom_rules(self, custom_rules: dict[str, Any] | None) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for s in sessions:
            with s._lock:
                apply_custom_rules_to_episodes(
                    s.episodes, s.episodes_cache,
                    cameras=s.cameras, feature_names=s.feature_names,
                    custom_rules=custom_rules, score_fn=compute_quality_score,
                )
                s._insights_cache = None
                ep_list = _sort_episodes_bad_first(list(s.episodes.values()))
                summary = compute_before_after_summary(ep_list, s.recipe, repo_or_path=s.repo_or_path)
                is_running = s.deep_scan_status == "running"
                completed = s.deep_scan_completed
                total = s.deep_scan_total
                elapsed_ms = s.deep_scan_ms or 0.0
            if is_running:
                s.broadcast("sync", {
                    "completed": completed,
                    "total": total,
                    "episodes": ep_list,
                    "summary": summary,
                })
            else:
                s.broadcast("scan_complete", {
                    "elapsed_ms": elapsed_ms,
                    "completed": completed,
                    "total": total,
                    "episodes": ep_list,
                    "summary": summary,
                })

    def save_session_sidecar(self, session_id: str) -> dict[str, Any]:
        return save_session_sidecar_for(self.get_session(session_id), cache_root=self._recipe_cache_root)

    def import_session_recipe(self, session_id: str, raw_recipe: Any) -> dict[str, Any]:
        return import_recipe_into_session(self.get_session(session_id), raw_recipe, cache_root=self._recipe_cache_root)


_GLOBAL_MANAGER = StudioManager()


def get_studio_manager() -> StudioManager:
    return _GLOBAL_MANAGER
