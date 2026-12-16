"""Format detection, 23+1 QC + toxicity insights, VLM assistant, 3D trajectory, catalog, and custom rules."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapters import ADAPTER_CONTRACT_VERSION, descriptors
from ..adapters import detect as detect_adapters
from ..cli_studio_check import STUDIO_UNIVERSAL_FORMATS
from ..studio.asset_catalog import list_catalog, scan_catalog_root, update_catalog_tags
from ..studio.calibration_sync import build_camera_frustums_3d, load_calibration_json
from ..studio.custom_rules import DEFAULT_CUSTOM_RULES, validate_custom_rules
from ..studio.engine import StudioManager, get_studio_manager
from ..studio.fs import normalize_user_path
from ..studio.insights import compute_dataset_insights
from ..studio.metrics import effective_episode_score_and_grade
from ..studio.robot_profiles import list_robot_profiles
from ..studio.settings import load_settings, update_settings
from ..studio.signal_remedies import apply_all_signal_remedies
from ..studio.spatial_viz import extract_episode_trajectory_3d
from ..studio.vlm_engine import (
    semantic_search_episodes,
    test_vlm_connection,
    vlm_auto_segment_episode,
    vlm_runtime_config,
    vlm_triage_episode,
)
from .session_ops import resolve_session


def detect_and_inspect_op(data_root: str | None = None) -> dict[str, Any]:
    """List supported adapters/formats or detect and probe a specific local dataset path."""
    if not data_root or not data_root.strip():
        return {
            "contract_version": ADAPTER_CONTRACT_VERSION,
            "adapters": descriptors(),
            "studio_universal_formats": list(STUDIO_UNIVERSAL_FORMATS),
            "robot_profiles": list_robot_profiles(),
        }
    path = normalize_user_path(data_root.strip())
    candidates = detect_adapters(path)
    chosen = next((c for c in candidates if c.get("supported")), None)
    probe = get_studio_manager().probe_local(str(path))
    return {
        "input": str(path),
        "detected_adapter": chosen,
        "studio_probe": probe,
        "candidates": candidates,
    }


def run_quality_check_op(
    *,
    session_id: str | None = None,
    data_root: str | None = None,
    hf_repo: str | None = None,
    max_episodes: int | None = None,
    include_insights: bool = True,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Run Studio 23+1 embodied QC checks plus optional Layer-4 dataset toxicity/insights."""
    session, _mgr = resolve_session(
        session_id=session_id,
        data_root=data_root,
        hf_repo=hf_repo,
        max_episodes=max_episodes,
        manager=manager,
    )
    with session._lock:
        ep_values = sorted(session.episodes.values(), key=lambda e: int(e["episode_index"]))
        recipe = dict(session.recipe)
        feature_names = list(session.feature_names)
        fps = float(session.fps)
        cache_ref = dict(session.episodes_cache)

    rule_counts: dict[str, int] = {}
    scores: list[int] = []
    flagged: list[dict[str, Any]] = []
    for ep in ep_values:
        eff_score, eff_grade = effective_episode_score_and_grade(ep, recipe)
        scores.append(eff_score)
        issues = list(ep.get("issues") or [])
        for iss in issues:
            r = str(iss.get("rule") or "unknown")
            rule_counts[r] = rule_counts.get(r, 0) + 1
        if issues:
            flagged.append({
                "episode_index": int(ep["episode_index"]),
                "score": eff_score,
                "grade": eff_grade,
                "issues": issues[:12],
            })

    insights_payload: dict[str, Any] | None = None
    if include_insights and ep_values:
        raw_ins = compute_dataset_insights(ep_values, cache_ref, recipe, feature_names, fps)
        insights_payload = {
            "diversity_score": raw_ins.get("diversity_score"),
            "status": raw_ins.get("status"),
            "alerts": raw_ins.get("alerts"),
            "task_balance": raw_ins.get("task_balance"),
            "action_conflicts": raw_ins.get("action_conflicts"),
            "workspace_coverage": raw_ins.get("workspace_coverage"),
            "outcome_triage": raw_ins.get("outcome_triage"),
        }

    return {
        "session_id": session.session_id,
        "root_path": str(session.root_path),
        "format_version": session.format_version,
        "episode_count": len(ep_values),
        "passed": len(flagged) == 0,
        "mean_score": round(sum(scores) / len(scores), 2) if scores else 0.0,
        "min_score": min(scores) if scores else 0,
        "flagged_episode_count": len(flagged),
        "rule_counts": rule_counts,
        "flagged_episodes": flagged[:25],
        "calibration_sync": session.calibration_sync_summary(),
        "insights": insights_payload,
    }


def _sample_keyframes_for_vlm(
    mgr: StudioManager,
    session: Any,
    episode_index: int,
    camera: str | None,
) -> tuple[list[bytes], list[int]]:
    with session._lock:
        ep = session.episodes.get(episode_index)
        if ep is None:
            raise KeyError(f"Episode #{episode_index} not found")
        n = int(ep.get("row_count") or 0)
        cam = camera if (camera and camera in session.cameras) else (session.cameras[0] if session.cameras else None)
    if not cam or n <= 0:
        return [], []
    indices = list(range(n)) if n <= 4 else sorted({0, n // 3, (2 * n) // 3, n - 1})
    fetcher = mgr.get_frame_jpeg if session.media_kind == "frames" else mgr.get_video_frame_jpeg
    frames: list[bytes] = []
    valid: list[int] = []
    for fi in indices:
        try:
            frames.append(fetcher(session.session_id, episode_index, cam, fi))
            valid.append(fi)
        except (OSError, ValueError, KeyError, RuntimeError):
            continue
    return frames, valid


def vlm_assistant_op(
    *,
    action: str = "triage",
    session_id: str | None = None,
    data_root: str | None = None,
    episode_index: int = 0,
    camera: str | None = None,
    query: str = "",
    limit: int = 20,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Run VLM visual triage, auto-segmentation, semantic search, or connection test (offline-safe)."""
    if action == "test_connection":
        return test_vlm_connection()

    session, mgr = resolve_session(session_id=session_id, data_root=data_root, manager=manager)
    if action == "semantic_search":
        with session._lock:
            eps = list(session.episodes.values())
            recipe = dict(session.recipe)
        return semantic_search_episodes(query=query or "anomaly", episodes=eps, recipe=recipe, limit=limit)

    vlm_ready = vlm_runtime_config()[0]
    frames, indices = _sample_keyframes_for_vlm(mgr, session, episode_index, camera) if vlm_ready else ([], [])
    fb_reason = "Video keyframes unavailable; falling back to kinematic heuristic" if (vlm_ready and not frames) else None
    with session._lock:
        ep = session.episodes.get(episode_index)
        cached = session.episodes_cache.get(episode_index) or {}
        if ep is None:
            raise KeyError(f"Episode #{episode_index} not found")
        eff_score, eff_grade = effective_episode_score_and_grade(ep, session.recipe)
        ep_copy = {**dict(ep), "score": eff_score, "grade": eff_grade}
        task = str((session.recipe.get("task_overrides") or {}).get(str(episode_index)) or ep.get("task") or "robot demo")
        state_arr = cached.get("state")
        action_arr = cached.get("action")
        n_frames = int(ep.get("row_count") or 0)

    if action == "auto_segment":
        res = vlm_auto_segment_episode(
            state=state_arr,
            action=action_arr,
            n_frames=n_frames,
            base_task=task,
            frame_jpegs=frames,
            frame_indices=indices,
            fallback_reason=fb_reason,
        )
        return {"session_id": session.session_id, "episode_index": episode_index, **res}

    res = vlm_triage_episode(
        ep_summary=ep_copy,
        task=task,
        frame_jpegs=frames,
        frame_indices=indices,
        fallback_reason=fb_reason,
    )
    return {"session_id": session.session_id, "episode_index": episode_index, "sampled_frames": indices, **res}


def spatial_and_catalog_op(
    *,
    action: str = "trajectory3d",
    session_id: str | None = None,
    data_root: str | None = None,
    episode_index: int = 0,
    source: str = "state",
    dims: list[int] | None = None,
    max_points: int = 300,
    root_path: str | None = None,
    query: str = "",
    asset_id: str | None = None,
    tags: list[str] | None = None,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Extract 3D joint/EEF trajectory with recipe remedies or manage the local dataset asset catalog."""
    if action == "catalog_list":
        return list_catalog(query=query)
    if action == "catalog_scan":
        if not root_path:
            raise ValueError("catalog_scan requires root_path")
        return scan_catalog_root(root_path)
    if action == "catalog_tag":
        if not asset_id:
            raise ValueError("catalog_tag requires asset_id")
        return update_catalog_tags(asset_id, list(tags or []))

    session, _mgr = resolve_session(session_id=session_id, data_root=data_root, manager=manager)
    with session._lock:
        ep_data = session.episodes_cache.get(episode_index)
        ep_sum = session.episodes.get(episode_index)
        if ep_data is None or ep_sum is None:
            raise KeyError(f"Episode #{episode_index} not found")
        state, act = ep_data.get("state"), ep_data.get("action")
        idx_key = str(episode_index)
        repairs = (session.recipe.get("spike_repairs") or {}).get(idx_key)
        ep_lag = int((session.recipe.get("lag_shifts") or {}).get(idx_key) or 0)
        ep_smooth = (session.recipe.get("smooth_configs") or {}).get(idx_key)
        raw_spikes = list((ep_sum.get("metrics") or {}).get("spike_frames") or [])
        feat_names = list(session.feature_names or [])

    if state is not None and act is not None and (repairs or ep_lag or ep_smooth):
        state, act, _ = apply_all_signal_remedies(
            state, act, spike_repairs=repairs, lag_shift=ep_lag, smooth_config=ep_smooth, feature_names=feat_names
        )
    res = extract_episode_trajectory_3d(
        state,
        act,
        feature_names=feat_names,
        spike_frames=raw_spikes,
        dims=dims,
        source=source,
        max_points=max(32, min(1500, int(max_points))),
    )
    return {
        "session_id": session.session_id,
        "episode_index": episode_index,
        **res,
        "camera_frustums": build_camera_frustums_3d(load_calibration_json(session.root_path)),
        "calibration_summary": session.calibration_sync_summary(),
        "episode_sync_audit": session.episode_sync_audit(episode_index),
    }


def manage_custom_rules_op(
    *,
    action: str = "get",
    custom_rules: dict[str, Any] | None = None,
    base_dir: Path | None = None,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Read, validate/update, or reset declarative team QC rules and reapply across active sessions."""
    mgr = manager or get_studio_manager()
    if action == "get":
        cfg = load_settings(base_dir=base_dir, sync_env=False)
        return {
            "custom_rules": cfg.get("custom_rules", dict(DEFAULT_CUSTOM_RULES)),
            "robot_profiles": list_robot_profiles(),
        }
    if action == "reset":
        updated = update_settings({"custom_rules": dict(DEFAULT_CUSTOM_RULES)}, base_dir=base_dir)
        mgr.reapply_custom_rules(updated.get("custom_rules"))
        return {"ok": True, "custom_rules": updated.get("custom_rules")}

    validated = validate_custom_rules(custom_rules, strict=True)
    updated = update_settings({"custom_rules": validated}, base_dir=base_dir)
    mgr.reapply_custom_rules(updated.get("custom_rules"))
    return {"ok": True, "custom_rules": updated.get("custom_rules")}
