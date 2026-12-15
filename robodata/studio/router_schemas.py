"""Pydantic request schemas for RoboData Studio FastAPI router (/api/studio/*)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .fs import is_remote_browse_allowed, normalize_user_path, validate_local_or_nas_path


class OpenDatasetRequest(BaseModel):
    kind: Literal["local", "hf_repo", "demo"] = "local"
    path: str | None = None
    hf_repo: str | None = None
    hf_revision: str = "main"
    max_episodes: int | None = Field(default=None, ge=1, le=5000)
    mapping: dict[str, object] | None = None
    force_probe: bool = False
    async_job: bool = False


class ProbeRequest(BaseModel):
    path: str


class SubtaskSegmentPayload(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    task: str = ""


class SpikeRepairPayload(BaseModel):
    column: Literal["observation.state", "action"]
    frame: int = Field(ge=1)
    dims: list[int] = Field(min_length=1)


class SmoothConfigPayload(BaseModel):
    method: Literal["savgol", "binomial"] = "savgol"
    window: Literal[5, 7, 9] = 5
    polyorder: int = Field(default=2, ge=1, le=2)
    columns: list[Literal["action", "observation.state"]] = Field(default_factory=lambda: ["action"])
    resolved: bool | None = None
    residual_jerk_index: float | None = None


class CurationPatchRequest(BaseModel):
    decisions: dict[str, Literal["keep", "drop", "unreviewed"]] | None = None
    trims: dict[str, list[int] | None] | None = None
    task_overrides: dict[str, str | None] | None = None
    segments: dict[str, list[SubtaskSegmentPayload] | None] | None = None
    spike_repairs: dict[str, list[SpikeRepairPayload] | None] | None = None
    lag_shifts: dict[str, int | None] | None = None
    smooth_configs: dict[str, SmoothConfigPayload | None] | None = None


class BatchActionRequest(BaseModel):
    action: Literal[
        "drop_below_score",
        "drop_hard_errors",
        "adopt_all_trims",
        "align_tail_mismatches",
        "repair_all_spikes",
        "adopt_lag_alignments",
        "smooth_high_jerk",
        "apply_diversity_dedup",
        "relabel_tasks",
        "reset_all",
    ]
    score_threshold: int = Field(default=60, ge=0, le=100)
    task_text: str | None = None
    find_text: str | None = None
    replace_text: str | None = None
    episode_indices: list[int] | None = None


class ExportRequest(BaseModel):
    output_dir: str | None = None
    mode: Literal["logical", "physical"] = "logical"
    subtask_mode: Literal["split_episodes", "dense_task_index"] = "split_episodes"
    min_frames: int = Field(default=1, ge=1, le=10000)
    skip_short: bool = False
    val_ratio: float = Field(default=0.0, ge=0.0, lt=0.5)
    accel_mode: Literal["auto", "gpu", "cpu_mp", "cpu_compat", "compat"] | None = None
    video_preset: Literal["ultrafast", "veryfast", "fast"] | None = None
    video_crf: int | None = Field(default=None, ge=18, le=28)
    async_job: bool = False


class SettingsPatchRequest(BaseModel):
    accel_mode: Literal["auto", "gpu", "cpu_mp", "cpu_compat", "compat"] | None = None
    video_preset: Literal["ultrafast", "veryfast", "fast"] | None = None
    video_crf: int | None = Field(default=None, ge=18, le=28)
    async_job: bool = False
    default_export_dir: str | None = None
    inspect_profile: Literal["balanced", "strict", "relaxed"] | None = None
    robot_profile: str | None = None
    default_min_frames: int | None = Field(default=None, ge=1, le=1000)
    idle_trim_sensitivity: Literal["normal", "sensitive", "conservative"] | None = None
    hf_endpoint: str | None = None
    hf_token: str | None = None
    clear_hf_token: bool = False
    default_ui_mode: Literal["simple", "pro"] | None = None
    auto_save_html_report: bool | None = None
    auto_open_export_folder: bool | None = None
    vlm_enabled: bool | None = None
    vlm_base_url: str | None = None
    vlm_model: str | None = None
    vlm_api_key: str | None = None
    clear_vlm_api_key: bool = False
    custom_rules: dict[str, object] | None = None


class OpenFolderRequest(BaseModel):
    path: str


class MergeProbeRequest(BaseModel):
    sources: list[str] = Field(min_length=2)


class MergeRunRequest(BaseModel):
    sources: list[str] = Field(min_length=2)
    output_dir: str | None = None
    mode: Literal["safe_sharded", "reencode_h264"] = "safe_sharded"
    camera_remaps: dict[str, dict[str, str]] | None = None
    task_overrides: dict[str, str] | None = None
    min_frames: int = Field(default=1, ge=1, le=10000)
    skip_short: bool = False
    val_ratio: float = Field(default=0.0, ge=0.0, lt=0.5)
    target_width: int | None = Field(default=None, ge=16, le=4096)
    target_height: int | None = Field(default=None, ge=16, le=4096)


def _guard_local_path(raw: str | None) -> Path:
    if not is_remote_browse_allowed():
        raise PermissionError("远程监听模式下默认禁止访问或写入服务端任意本地路径（可通过 --allow-remote-browse 开启）")
    validate_local_or_nas_path(str(raw or ""))
    resolved = normalize_user_path(str(raw or ""))
    validate_local_or_nas_path(str(resolved))
    return resolved


def _scrub_session_paths(payload: dict) -> dict:
    if is_remote_browse_allowed() or not isinstance(payload, dict):
        return payload
    out = dict(payload)
    for k in ("root_path", "repo_or_path"):
        raw_v = out.get(k)
        if isinstance(raw_v, str) and raw_v and (k == "root_path" or out.get("source_kind") != "hf_repo"):
            out[k] = Path(raw_v.replace("\\", "/")).name or "remote_dataset"
    if isinstance(out.get("recipe"), dict):
        rec = dict(out["recipe"])
        sr = rec.get("source_root")
        if isinstance(sr, str) and sr:
            rec["source_root"] = Path(sr.replace("\\", "/")).name or "remote_dataset"
        out["recipe"] = rec
    if isinstance(out.get("recipe_handoff"), dict):
        rh = dict(out["recipe_handoff"])
        if rh.get("sidecar_path"):
            rh["sidecar_path"] = ".robodata_recipe.json"
        out["recipe_handoff"] = rh
    if isinstance(out.get("summary"), dict):
        sm = dict(out["summary"])
        cmd = sm.get("lerobot_edit_command")
        if isinstance(cmd, str) and "--root " in cmd:
            sm["lerobot_edit_command"] = ""
        out["summary"] = sm
    return out
