"""Confirmed write operations: multi-format export, dataset merge, batch queue, and run GC."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
import uuid

from .. import gc as gc_mod
from ..layout import Layout
from ..runtime import get_run, list_runs
from ..status import status as runtime_status
from ..studio.batch_queue import default_batch_template, get_batch_queue_manager, normalize_batch_template
from ..studio.curation import compute_before_after_summary
from ..studio.engine import StudioManager
from ..studio.exporters_extra import export_dataset_multiformat
from ..studio.fs import normalize_user_path, safe_export_stem, validate_local_or_nas_path
from ..studio.merge import merge_lerobot_datasets
from ..studio.merge_probe import probe_merge_sources
from ..studio.session import _sort_episodes_bad_first
from ..studio.settings import resolve_default_export_root
from .session_ops import resolve_session


def export_dataset_op(
    *,
    action: str = "preview",
    session_id: str | None = None,
    data_root: str | None = None,
    output_dir: str | None = None,
    export_format: str = "lerobot_v3",
    mode: str = "logical",
    subtask_mode: str = "split_episodes",
    min_frames: int | None = None,
    skip_short: bool = True,
    val_ratio: float = 0.0,
    transforms: dict[str, Any] | None = None,
    confirm: bool = False,
    manager: StudioManager | None = None,
) -> dict[str, Any]:
    """Preview curated export stats or write LeRobot v3.0 / v2.1 / ALOHA HDF5 (requires confirm=True)."""
    session, _mgr = resolve_session(session_id=session_id, data_root=data_root, manager=manager)
    if action == "preview":
        with session._lock:
            ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
            summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
        return {
            "session_id": session.session_id,
            "export_format": export_format,
            "mode": mode,
            "preview_summary": summary,
        }

    if not confirm:
        return {
            "ok": False,
            "blocked": True,
            "reason": "export writes a new dataset directory to disk; re-call with confirm=True.",
        }

    if output_dir and output_dir.strip():
        validate_local_or_nas_path(output_dir)
        out_path = normalize_user_path(output_dir)
    else:
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = {"lerobot_v3": "v3", "lerobot_v21": "v21", "aloha_hdf5": "aloha"}.get(export_format, "exp")
        stamp = f"{safe_export_stem(session.root_path)}_{suffix}_{ts_tag}_{uuid.uuid4().hex[:4]}"
        out_path = (Path(resolve_default_export_root()) / stamp).resolve()

    session_meta, ep_cache, ep_list, recipe_copy = session.export_inputs()
    exported = export_dataset_multiformat(
        source_root=session.root_path,
        output_dir=out_path,
        session_meta=session_meta,
        episodes_summary=ep_list,
        episodes_data=ep_cache,
        recipe=recipe_copy,
        export_format=export_format,
        mode=mode,
        subtask_mode=subtask_mode,
        min_frames=min_frames,
        skip_short=skip_short,
        val_ratio=val_ratio,
        transforms=transforms,
    )
    return {"ok": True, "session_id": session.session_id, **exported}


def merge_datasets_op(
    *,
    action: str = "probe",
    sources: list[str],
    output_dir: str | None = None,
    mode: str = "safe_sharded",
    min_frames: int = 1,
    skip_short: bool = False,
    val_ratio: float = 0.0,
    confirm: bool = False,
) -> dict[str, Any]:
    """Probe compatibility across 2+ LeRobot datasets or merge them safely (merge requires confirm=True)."""
    if len(sources) < 2:
        raise ValueError("Provide at least 2 LeRobot dataset directories in sources.")
    resolved = [normalize_user_path(s) for s in sources]
    if action == "probe":
        return probe_merge_sources(resolved)
    if not confirm:
        return {
            "ok": False,
            "blocked": True,
            "reason": "merge writes a merged dataset directory to disk; re-call with confirm=True.",
        }
    if not output_dir or not output_dir.strip():
        raise ValueError("merge action requires output_dir.")
    validate_local_or_nas_path(output_dir)
    target = normalize_user_path(output_dir)
    return merge_lerobot_datasets(
        resolved,
        output_dir=target,
        mode=mode,
        min_frames=min_frames,
        skip_short=skip_short,
        val_ratio=val_ratio,
    )


def manage_runs_and_batch_op(
    *,
    action: str = "status",
    run_id: str | None = None,
    keep_last: int = 5,
    sources: list[str] | None = None,
    output_root: str | None = None,
    template: dict[str, Any] | None = None,
    job_id: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Inspect run history/GC candidates or operate the sequential batch queue (mutations require confirm=True)."""
    if action == "status":
        return runtime_status()
    if action == "runs_list":
        return {"runs": list_runs()[:30]}
    if action == "runs_show":
        if not run_id:
            raise ValueError("runs_show requires run_id")
        return get_run(run_id)
    if action == "gc_preview":
        return gc_mod.scan(Layout.current(), keep_last=keep_last)
    if action == "gc_apply":
        if not confirm:
            return {
                "ok": False,
                "blocked": True,
                "reason": "gc_apply permanently deletes stale run directories; re-call with confirm=True.",
            }
        return gc_mod.apply(Layout.current(), keep_last=keep_last)
    if action == "batch_template":
        return {"template": default_batch_template()}
    if action == "batch_validate":
        return {"valid": True, "normalized_template": normalize_batch_template(template)}
    if action == "batch_status":
        mgr = get_batch_queue_manager()
        if job_id:
            return mgr.get_job(job_id)
        return {"jobs": mgr.list_jobs()}
    if action == "batch_start":
        if not confirm:
            return {
                "ok": False,
                "blocked": True,
                "reason": "batch_start queues disk exports for all listed datasets; re-call with confirm=True.",
            }
        return get_batch_queue_manager().start_job(
            sources=list(sources or []),
            output_root=output_root,
            template=template,
        )
    raise ValueError(f"Unsupported action: {action!r}")
