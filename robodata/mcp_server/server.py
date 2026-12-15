"""FastMCP server exposing RoboData Workbench's 12 domain tools and 2 prompts over stdio."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import sys
from typing import Any, Literal

from ..config import APP_VERSION, RULE_VERSION
from ..doctor import run_doctor
from ..studio.engine import StudioManager, get_studio_manager
from .analysis_ops import (
    detect_and_inspect_op,
    manage_custom_rules_op,
    run_quality_check_op,
    spatial_and_catalog_op,
    vlm_assistant_op,
)
from .export_ops import export_dataset_op, manage_runs_and_batch_op, merge_datasets_op
from .session_ops import diagnose_episode_op, edit_recipe_op, open_or_list_sessions_op


def _register_core_tools(mcp: Any, manager: StudioManager, ro: Any, mut: Any) -> None:
    @mcp.tool(
        name="doctor",
        description="Inspect RoboData Workbench version, installed extras (web/formats/mcp), and adapters.",
        annotations=ro,
    )
    def doctor() -> dict[str, Any]:
        rep = run_doctor()
        rep["mcp_extra_installed"] = importlib.util.find_spec("mcp") is not None
        return rep

    @mcp.tool(
        name="detect_and_inspect_dataset",
        description=(
            "List supported formats/robot profiles (omit data_root) or auto-detect format and "
            "probe schema for LeRobot v2/v3, HDF5, ROS 2 MCAP, ROS 1 bag, or RLDS."
        ),
        annotations=ro,
    )
    def detect_and_inspect_dataset(data_root: str | None = None) -> dict[str, Any]:
        return detect_and_inspect_op(data_root)

    @mcp.tool(
        name="open_or_list_sessions",
        description=(
            "Open a local dataset, HuggingFace repo, or built-in 'demo' zero-copy into RAM "
            "for multi-step curation/VLM/export (returns session_id), or list active sessions."
        ),
        annotations=mut,
    )
    def open_or_list_sessions(
        action: Literal["open", "list"] = "open",
        kind: Literal["local", "hf_repo", "demo"] = "local",
        data_root: str | None = None,
        hf_repo: str | None = None,
        hf_revision: str = "main",
        max_episodes: int | None = None,
    ) -> dict[str, Any]:
        return open_or_list_sessions_op(
            action=action,
            kind=kind,
            data_root=data_root,
            hf_repo=hf_repo,
            hf_revision=hf_revision,
            max_episodes=max_episodes,
            manager=manager,
        )

    @mcp.tool(
        name="run_quality_check",
        description=(
            "Run RoboData's 23+1 embodied QC engine and Layer-4 dataset toxicity/insights "
            "(action conflicts, workspace coverage, duplicates, outcome triage) via session_id or data_root."
        ),
        annotations=ro,
    )
    def run_quality_check(
        session_id: str | None = None,
        data_root: str | None = None,
        hf_repo: str | None = None,
        max_episodes: int | None = None,
        include_insights: bool = True,
    ) -> dict[str, Any]:
        return run_quality_check_op(
            session_id=session_id,
            data_root=data_root,
            hf_repo=hf_repo,
            max_episodes=max_episodes,
            include_insights=include_insights,
            manager=manager,
        )

    @mcp.tool(
        name="diagnose_episode",
        description=(
            "Deep-inspect one episode's issues, spike frames, idle-trim bounds, servo lag, "
            "active recipe overrides, and optional dense visual blur/exposure/occlusion audit."
        ),
        annotations=ro,
    )
    def diagnose_episode(
        episode_index: int = 0,
        session_id: str | None = None,
        data_root: str | None = None,
        run_deep_visual_audit: bool = False,
        sample_fps: float = 2.0,
    ) -> dict[str, Any]:
        return diagnose_episode_op(
            episode_index=episode_index,
            session_id=session_id,
            data_root=data_root,
            run_deep_visual_audit=run_deep_visual_audit,
            sample_fps=sample_fps,
            manager=manager,
        )

    @mcp.tool(
        name="edit_recipe",
        description=(
            "Apply non-destructive curation edits (keep/drop decisions, trims, task overrides, "
            "spike repairs, lag shifts, adaptive smoothing, batch_action, or sidecar save/import)."
        ),
        annotations=mut,
    )
    def edit_recipe(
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
    ) -> dict[str, Any]:
        return edit_recipe_op(
            session_id=session_id,
            data_root=data_root,
            decisions=decisions,
            trims=trims,
            task_overrides=task_overrides,
            segments=segments,
            spike_repairs=spike_repairs,
            lag_shifts=lag_shifts,
            smooth_configs=smooth_configs,
            batch_action=batch_action,
            score_threshold=score_threshold,
            episode_indices=episode_indices,
            save_sidecar=save_sidecar,
            import_recipe=import_recipe,
            manager=manager,
        )


def _register_advanced_tools(
    mcp: Any,
    manager: StudioManager,
    ro: Any,
    mut: Any,
    dest: Any,
    settings_dir: Path | None,
) -> None:
    @mcp.tool(
        name="manage_custom_rules",
        description="Get, validate/update, or reset declarative team QC rules and reapply to active sessions.",
        annotations=mut,
    )
    def manage_custom_rules(
        action: Literal["get", "update", "reset"] = "get",
        custom_rules: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return manage_custom_rules_op(
            action=action,
            custom_rules=custom_rules,
            base_dir=settings_dir,
            manager=manager,
        )

    @mcp.tool(
        name="vlm_assistant",
        description=(
            "Run VLM visual triage, subtask auto-segmentation, natural-language semantic search, "
            "or VLM connection test (auto-falls back to kinematic heuristics when offline)."
        ),
        annotations=ro,
    )
    def vlm_assistant(
        action: Literal["triage", "auto_segment", "semantic_search", "test_connection"] = "triage",
        session_id: str | None = None,
        data_root: str | None = None,
        episode_index: int = 0,
        camera: str | None = None,
        query: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        return vlm_assistant_op(
            action=action,
            session_id=session_id,
            data_root=data_root,
            episode_index=episode_index,
            camera=camera,
            query=query,
            limit=limit,
            manager=manager,
        )

    @mcp.tool(
        name="spatial_and_catalog",
        description="Extract 3D trajectory points/jumps for an episode or scan/list/tag the local asset catalog.",
        annotations=mut,
    )
    def spatial_and_catalog(
        action: Literal["trajectory3d", "catalog_list", "catalog_scan", "catalog_tag"] = "trajectory3d",
        session_id: str | None = None,
        data_root: str | None = None,
        episode_index: int = 0,
        source: Literal["state", "action"] = "state",
        dims: list[int] | None = None,
        max_points: int = 300,
        root_path: str | None = None,
        query: str = "",
        asset_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        return spatial_and_catalog_op(
            action=action,
            session_id=session_id,
            data_root=data_root,
            episode_index=episode_index,
            source=source,
            dims=dims,
            max_points=max_points,
            root_path=root_path,
            query=query,
            asset_id=asset_id,
            tags=tags,
            manager=manager,
        )

    @mcp.tool(
        name="export_dataset",
        description=(
            "Preview curated before/after export metrics (action='preview') or write LeRobot v3.0 / "
            "v2.1 / ALOHA HDF5 with optional transforms (action='export' requires confirm=True)."
        ),
        annotations=dest,
    )
    def export_dataset(
        action: Literal["preview", "export"] = "preview",
        session_id: str | None = None,
        data_root: str | None = None,
        output_dir: str | None = None,
        export_format: Literal["lerobot_v3", "lerobot_v21", "aloha_hdf5"] = "lerobot_v3",
        mode: Literal["logical", "physical"] = "logical",
        subtask_mode: Literal["split_episodes", "dense_task_index"] = "split_episodes",
        min_frames: int | None = None,
        skip_short: bool = True,
        val_ratio: float = 0.0,
        transforms: dict[str, Any] | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        return export_dataset_op(
            action=action,
            session_id=session_id,
            data_root=data_root,
            output_dir=output_dir,
            export_format=export_format,
            mode=mode,
            subtask_mode=subtask_mode,
            min_frames=min_frames,
            skip_short=skip_short,
            val_ratio=val_ratio,
            transforms=transforms,
            confirm=confirm,
            manager=manager,
        )

    @mcp.tool(
        name="merge_datasets",
        description=(
            "Probe schema/camera compatibility across 2+ LeRobot datasets (action='probe') or "
            "execute safe merge (action='merge' requires confirm=True)."
        ),
        annotations=dest,
    )
    def merge_datasets(
        sources: list[str],
        action: Literal["probe", "merge"] = "probe",
        output_dir: str | None = None,
        mode: Literal["safe_sharded", "reencode_h264"] = "safe_sharded",
        min_frames: int = 1,
        skip_short: bool = False,
        val_ratio: float = 0.0,
        confirm: bool = False,
    ) -> dict[str, Any]:
        return merge_datasets_op(
            action=action,
            sources=sources,
            output_dir=output_dir,
            mode=mode,
            min_frames=min_frames,
            skip_short=skip_short,
            val_ratio=val_ratio,
            confirm=confirm,
        )

    @mcp.tool(
        name="manage_runs_and_batch",
        description=(
            "Inspect run history, disk status, GC preview/apply (gc_apply requires confirm=True), "
            "or manage sequential multi-dataset batch queue (batch_start requires confirm=True)."
        ),
        annotations=dest,
    )
    def manage_runs_and_batch(
        action: Literal[
            "status",
            "runs_list",
            "runs_show",
            "gc_preview",
            "gc_apply",
            "batch_template",
            "batch_validate",
            "batch_status",
            "batch_start",
        ] = "status",
        run_id: str | None = None,
        keep_last: int = 5,
        sources: list[str] | None = None,
        output_root: str | None = None,
        template: dict[str, Any] | None = None,
        job_id: str | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        return manage_runs_and_batch_op(
            action=action,
            run_id=run_id,
            keep_last=keep_last,
            sources=sources,
            output_root=output_root,
            template=template,
            job_id=job_id,
            confirm=confirm,
        )


def _register_prompts(mcp: Any) -> None:
    @mcp.prompt(
        name="dataset_qc_and_rescue",
        description="Guide full format detection, 23+1 QC, episode diagnosis, recipe repair, and LeRobot v3 export.",
    )
    def dataset_qc_and_rescue(data_root: str) -> str:
        return (
            f"1. Call `detect_and_inspect_dataset(data_root='{data_root}')` and `open_or_list_sessions(data_root='{data_root}')`.\n"
            "2. Call `run_quality_check(session_id=...)` to inspect rule violations and toxicity alerts.\n"
            "3. For flagged episodes, call `diagnose_episode` and `vlm_assistant(action='triage')`.\n"
            "4. Apply non-destructive fixes via `edit_recipe` and preview via `export_dataset(action='preview')`.\n"
            "5. After user approval, call `export_dataset(action='export', confirm=True)`."
        )

    @mcp.prompt(
        name="robocollect_to_robodata_pipeline",
        description="End-to-end prompt chaining RoboCollect MCP recording into RoboData MCP inspection and export.",
    )
    def robocollect_to_robodata_pipeline(data_root: str) -> str:
        return (
            f"1. Open the RoboCollect LeRobot v2.1 dataset at '{data_root}' via `run_quality_check(data_root='{data_root}')`.\n"
            "2. Confirm 0 issues and check `spatial_and_catalog(action='trajectory3d')` for smooth motion.\n"
            "3. If exporting for LeRobot v3.0 training, preview then run `export_dataset(action='export', export_format='lerobot_v3', confirm=True)`."
        )


def create_mcp_server(
    *,
    manager: StudioManager | None = None,
    settings_dir: Path | None = None,
) -> Any:
    """Create a FastMCP instance bound to RoboData Workbench's zero-copy Studio engine."""
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    mgr = manager or get_studio_manager()
    ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
    mut = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False)
    dest = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False)

    mcp = FastMCP(
        name="robodata-workbench",
        instructions=(
            f"RoboData Workbench v{APP_VERSION} (rules {RULE_VERSION}) MCP server. "
            "Source datasets are never modified in place. Disk-writing tools (export, merge, "
            "gc_apply, batch_start) require explicit confirm=True."
        ),
    )
    _register_core_tools(mcp, mgr, ro, mut)
    _register_advanced_tools(mcp, mgr, ro, mut, dest, settings_dir)
    _register_prompts(mcp)
    return mcp


def run_mcp_server() -> int:
    """Run the RoboData Workbench MCP server over stdio."""
    mcp = create_mcp_server()
    mcp.run(transport="stdio")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    """CLI handler for `robodata mcp`."""
    _ = args
    if importlib.util.find_spec("mcp") is None:
        print("请先安装 MCP 扩展依赖：pip install 'robodata-workbench[mcp]'", file=sys.stderr)
        return 2
    return run_mcp_server()
