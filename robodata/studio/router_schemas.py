"""Pydantic request schemas for RoboData Studio FastAPI router (/api/studio/*)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class OpenDatasetRequest(BaseModel):
    kind: Literal["local", "hf_repo", "demo"] = "local"
    path: str | None = None
    hf_repo: str | None = None
    hf_revision: str = "main"
    max_episodes: int | None = Field(default=None, ge=1, le=5000)
    mapping: dict[str, object] | None = None
    force_probe: bool = False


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
    window: Literal[5, 7, 9] = 5
    polyorder: int = Field(default=2, ge=1, le=2)
    columns: list[Literal["action", "observation.state"]] = Field(default_factory=lambda: ["action"])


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


class SettingsPatchRequest(BaseModel):
    accel_mode: Literal["auto", "gpu", "cpu_mp", "cpu_compat", "compat"] | None = None
    video_preset: Literal["ultrafast", "veryfast", "fast"] | None = None
    video_crf: int | None = Field(default=None, ge=18, le=28)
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
