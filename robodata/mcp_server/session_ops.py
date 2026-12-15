"""Hybrid session management, episode diagnosis, and non-destructive recipe mutations for MCP."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..studio.curation import compute_before_after_summary
from ..studio.engine import StudioManager, StudioSession, get_studio_manager
from ..studio.fs import normalize_user_path
from ..studio.metrics import compute_quality_score, effective_episode_score_and_grade
from ..studio.session import _sort_episodes_bad_first
from ..studio.settings import load_settings
from ..studio.visual_qc import run_deep_visual_audit_episode


def _find_open_session_by_root(manager: StudioManager, root: Path) -> StudioSession | None:
    target = root.resolve()
    for info in manager.list_sessions():
        if Path(str(info["root_path"])).resolve() == target:
            try:
                return manager.get_session(str(info["session_id"]))
            except KeyError:
                return None
    return None


def resolve_session(
    *,
    session_id: str | None = None,
    data_root: str | None = None,
    hf_repo: str | None = None,
    hf_revision: str = "main",
    max_episodes: int | None = None,
    manager: StudioManager | None = None,
) -> tuple[StudioSession, StudioManager]:
    """Resolve an existing StudioSession by id or open/reuse one from data_root or hf_repo."""
    mgr = manager or get_studio_manager()
    if session_id and session_id.strip():
        return mgr.get_session(session_id.strip()), mgr
    if data_root and data_root.strip():
        root = normalize_user_path(data_root.strip())
        existing = _find_open_session_by_root(mgr, root)
        if existing is not None:
            return existing, mgr
        opened = mgr.open_dataset(
            kind="local",
            path=str(root),
            max_episodes=max_episodes,
            start_deep_scan=False,
        )
        return opened, mgr
    if hf_repo and hf_repo.strip():
        opened = mgr.open_dataset(
            kind="hf_repo",
            hf_repo=hf_repo.strip(),
            hf_revision=hf_revision or "main",
            max_episodes=max_episodes,
            start_deep_scan=False,
        )
        return opened, mgr
    raise ValueError("Provide either session_id, data_root, or hf_repo.")


def _compact_episode(ep: dict[str, Any], recipe: dict[str, Any]) -> dict[str, Any]:
    eff_score, eff_grade = effective_episode_score_and_grade(ep, recipe)
    idx = str(ep["episode_index"])
    return {
        "episode_index": int(ep["episode_index"]),
        "row_count": int(ep.get("row_count") or 0),
        "task": (recipe.get("task_overrides") or {}).get(idx) or ep.get("task") or "",
        "score": eff_score,
        "grade": eff_grade,
        "decision": (recipe.get("decisions") or {}).get(idx, "unreviewed"),
        "issue_rules": sorted({str(i.get("rule")) for i in (ep.get("issues") or []) if i.get("rule")}),
        "issue_count": len(ep.get("issues") or []),
    }


def open_or_list_sessions_op(
    *,
    action: str = "open",
    kind: str = "local",
    data_root: str | None = None,
    hf_repo: str | None = None,
    hf_revision: str = "main",
    max_episodes: int | None = None,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Open a dataset session into RAM (zero-copy) or list currently active sessions."""
    mgr = manager or get_studio_manager()
    if action == "list":
        return {"sessions": mgr.list_sessions()}

    session = mgr.open_dataset(
        kind=kind,
        path=data_root,
        hf_repo=hf_repo,
        hf_revision=hf_revision,
        max_episodes=max_episodes,
        start_deep_scan=False,
    )
    with session._lock:
        ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
        summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
        preview = [_compact_episode(ep, session.recipe) for ep in ep_list[:20]]
    return {
        "session_id": session.session_id,
        "label": session.label,
        "root_path": str(session.root_path),
        "format_version": session.format_version,
        "robot": session.robot,
        "fps": session.fps,
        "cameras": list(session.cameras),
        "feature_names": list(session.feature_names),
        "episode_count": len(ep_list),
        "stage1_ms": session.stage1_ms,
        "summary": summary,
        "episodes_preview": preview,
    }


def diagnose_episode_op(
    *,
    episode_index: int,
    session_id: str | None = None,
    data_root: str | None = None,
    run_deep_visual_audit: bool = False,
    sample_fps: float = 2.0,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Return full issue breakdown, signal metrics, repair hints, and optional deep visual scan."""
    session, _mgr = resolve_session(session_id=session_id, data_root=data_root, manager=manager)
    with session._lock:
        if episode_index not in session.episodes:
            raise KeyError(f"Episode #{episode_index} not found in session {session.session_id}")
        ep = dict(session.episodes[episode_index])
        cached = session.episodes_cache.get(episode_index) or {}
        cameras = list(session.cameras)
        media_kind = session.media_kind
        cam_paths = dict(cached.get("camera_paths") or {})
        cam_segments = dict(cached.get("camera_segments") or {})
        frame_providers = dict(cached.get("frame_providers") or {})
        expected_frames = int(ep.get("row_count") or 0)
        fps = float(session.fps or 30.0)

    visual_audit: dict[str, Any] | None = None
    if run_deep_visual_audit and cameras:
        profile = str(load_settings(sync_env=False).get("inspect_profile") or "balanced")
        visual_audit = run_deep_visual_audit_episode(
            cameras=cameras,
            media_kind=media_kind,
            cam_paths=cam_paths,
            cam_segments=cam_segments,
            frame_providers=frame_providers,
            expected_frames=expected_frames,
            fps=fps,
            sample_fps=max(0.5, min(4.0, float(sample_fps))),
            profile=profile,
        )
        with session._lock:
            target_ep = session.episodes[episode_index]
            base_issues = [i for i in target_ep["issues"] if not str(i.get("rule", "")).startswith("visual_")]
            merged = base_issues + list(visual_audit["issues"])
            target_ep["issues"] = merged
            target_ep["metrics"] = {
                **target_ep["metrics"],
                "visual_blur_frames": visual_audit["blur_frames"],
                "visual_exposure_frames": visual_audit["exposure_frames"],
                "visual_occlusion_frames": visual_audit["occlusion_frames"],
                "visual_sharpness_median": visual_audit["sharpness_median"],
                "deep_visual_scanned": True,
            }
            sc, gr = compute_quality_score(merged, target_ep["metrics"])
            target_ep["score"], target_ep["grade"] = sc, gr
            ep = dict(target_ep)

    with session._lock:
        eff_score, eff_grade = effective_episode_score_and_grade(ep, session.recipe)
        idx_key = str(episode_index)
        recipe_state = {
            "decision": (session.recipe.get("decisions") or {}).get(idx_key, "unreviewed"),
            "trim": (session.recipe.get("trims") or {}).get(idx_key),
            "spike_repairs": (session.recipe.get("spike_repairs") or {}).get(idx_key),
            "lag_shift": (session.recipe.get("lag_shifts") or {}).get(idx_key),
            "smooth_config": (session.recipe.get("smooth_configs") or {}).get(idx_key),
            "task_override": (session.recipe.get("task_overrides") or {}).get(idx_key),
        }

    return {
        "session_id": session.session_id,
        "episode_index": episode_index,
        "row_count": expected_frames,
        "fps": fps,
        "score": eff_score,
        "grade": eff_grade,
        "issues": ep.get("issues") or [],
        "metrics": ep.get("metrics") or {},
        "recipe_state": recipe_state,
        "deep_visual_audit": visual_audit,
    }


def edit_recipe_op(
    *,
    session_id: str | None = None,
    data_root: str | None = None,
    decisions: dict[str, str] | None = None,
    trims: dict[str, list[int] | None] | None = None,
    task_overrides: dict[str, str | None] | None = None,
    segments: dict[str, list[dict[str, Any]] | None] | None = None,
    spike_repairs: dict[str, list[dict[str, Any]] | None] | None = None,
    lag_shifts: dict[str, int | None] | None = None,
    smooth_configs: dict[str, dict[str, Any] | None] | None = None,
    batch_action: str | None = None,
    score_threshold: int = 60,
    episode_indices: list[int] | None = None,
    save_sidecar: bool = False,
    import_recipe: dict[str, Any] | None = None,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Apply non-destructive curation recipe edits, batch actions, or sidecar save/import."""
    session, mgr = resolve_session(session_id=session_id, data_root=data_root, manager=manager)
    result: dict[str, Any] = {"session_id": session.session_id}
    if import_recipe is not None:
        result["imported"] = mgr.import_session_recipe(session.session_id, import_recipe)
    if batch_action:
        result["batch"] = mgr.batch_action(
            session.session_id,
            action=batch_action,
            score_threshold=score_threshold,
            episode_indices=episode_indices,
        )
    has_patch = any(
        v is not None
        for v in (decisions, trims, task_overrides, segments, spike_repairs, lag_shifts, smooth_configs)
    )
    if has_patch:
        result["mutation"] = mgr.update_curation(
            session.session_id,
            decisions=decisions,
            trims=trims,
            task_overrides=task_overrides,
            segments=segments,
            spike_repairs=spike_repairs,
            lag_shifts=lag_shifts,
            smooth_configs=smooth_configs,
        )
    if save_sidecar:
        result["sidecar"] = mgr.save_session_sidecar(session.session_id)
    with session._lock:
        ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
        result["summary"] = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
    return result
