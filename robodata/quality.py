"""Deterministic, explainable checks on raw demonstration records.

Video timestamps establish file-level sample correspondence only. They do not
establish hardware synchronization, action causality, or motion correctness.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any

import numpy as np

from .config import APP_VERSION, CAMERA, DEFAULT_RULE_PARAMS, EPISODES, REPO_ID, REVISION, RULE_VERSION
from .errors import error_details, explain_error
from .models import Episode
from .quality_checks import (
    CheckContext,
    check_frame_and_timestamps,
    check_signal_non_static,
    check_signal_step_spike,
    check_structure_and_scalars,
    valid_vector_segments,
)
from .quality_video_checks import check_episode_videos
from .video import inspect_video

REQUIRED_FIELDS = ("episode_index", "frame_index", "timestamp", "observation.state", "action")
RULES = (
    "required_fields", "row_count", "episode_identity", "vector_shape", "numeric_finite",
    "frame_index", "timestamp_monotonic", "timestamp_interval",
    "signal_non_static", "signal_step_spike",
    "video_decode", "video_frame_count", "video_timestamp_mapping",
)
RULE_LABELS = {
    "required_fields": "必需字段", "row_count": "任务长度", "episode_identity": "任务编号",
    "vector_shape": "状态与动作维度", "numeric_finite": "数值有效性", "frame_index": "帧索引连续性",
    "timestamp_monotonic": "时间单调性", "timestamp_interval": "采样时间间隔",
    "signal_non_static": "状态与动作非死锁", "signal_step_spike": "单帧信号毛刺与突变",
    "video_decode": "视频完整解码", "video_frame_count": "视频帧数",
    "video_timestamp_mapping": "视频与样本时间对应", "episode_load": "任务读取",
    "table_checks": "表格质检执行", "video_checks": "视频关联检查执行",
    "image_shape": "原始图像形状", "image_frame_count": "图像与记录数量", "image_read": "原始图像读取",
    "candidate_nonempty": "候选集非空", "selection_confirmed": "筛选已确认",
    "basic_coverage": "基础检查完整性", "basic_result": "基础数据检查结论",
    "task_text": "任务描述完整性", "outcome": "执行结果标注", "tags": "标签格式",
    "review_approved": "人工审核状态", "mapping_count": "候选映射与数量",
}


def json_safe(value: Any) -> Any:
    """Keep strict JSON, including evidence about NaN and infinities."""
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, Path):
        return value.name
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def normalize_params(params: dict | None = None) -> dict[str, float]:
    defaults = {**DEFAULT_RULE_PARAMS, "video_timestamp_tolerance_frames": 0.5}
    supplied = params or {}
    unknown = set(supplied) - set(defaults)
    if unknown:
        raise ValueError(f"未知质检参数：{', '.join(sorted(unknown))}")
    try:
        normalized = {key: float(supplied.get(key, value)) for key, value in defaults.items()}
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("质检容差必须是有限且不小于零的数值") from exc
    if any(not math.isfinite(value) or value < 0 for value in normalized.values()):
        raise ValueError("质检容差必须是有限且不小于零的数值")
    return normalized


def _frame_at(episode: Episode, row_index: int | None) -> int | None:
    if row_index is None or "frame_index" not in episode.table:
        return None
    try:
        value = float(episode.table.iloc[row_index]["frame_index"])
        return int(value) if math.isfinite(value) and value.is_integer() else None
    except (TypeError, ValueError, OverflowError):
        return None


def _as_array(value: Any) -> np.ndarray | None:
    try:
        if isinstance(value, np.ndarray) and value.dtype == object:
            value = value.tolist()
        return np.asarray(value)
    except (TypeError, ValueError):
        return None


def _finite_vector(value: Any) -> np.ndarray | None:
    try:
        if isinstance(value, np.ndarray) and value.dtype == object:
            value = value.tolist()
        array = np.asarray(value, dtype=float)
        return array if np.isfinite(array).all() else None
    except (TypeError, ValueError, OverflowError):
        return None


def run_checks(
    episode: Episode,
    params: dict | None = None,
    check_video: bool = True,
    stage_callback=None,
) -> dict:
    """Check one episode without changing its data. Positions are zero-based."""
    ctx = CheckContext(
        episode=episode,
        options=normalize_params(params),
        required_fields=REQUIRED_FIELDS,
        rules=RULES,
        rule_labels=RULE_LABELS,
        json_safe=json_safe,
        frame_at=_frame_at,
        as_array=_as_array,
        finite_vector=_finite_vector,
        stage_callback=stage_callback,
    )
    ctx.stage("table_checks", "started", input_path=str(episode.data_path))
    check_structure_and_scalars(ctx)
    timestamps = check_frame_and_timestamps(ctx)
    state_info = valid_vector_segments(ctx, "observation.state")
    action_info = valid_vector_segments(ctx, "action")
    check_signal_non_static(ctx, state_info, action_info)
    check_signal_step_spike(ctx, state_info)
    ctx.stage("table_checks", "completed")
    check_episode_videos(ctx, check_video, timestamps, inspect_video)
    return ctx.snapshot()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inspect_input_files(
    data_root: Path,
    metadata: dict,
    manifest: dict,
    source: dict,
) -> tuple[list[dict], str]:
    from . import dataset
    from .source import DEMO_MANIFEST_NAME, MANIFEST_NAME, SAMPLE_FILES

    manifest_files = manifest.get("files", [])
    expected_hashes = (
        {item.get("path"): item.get("sha256") for item in manifest_files if isinstance(item, dict)}
        if isinstance(manifest_files, list)
        else {}
    )
    names = (
        dataset.input_relative_paths(data_root, metadata)
        if hasattr(dataset, "input_relative_paths")
        else (*SAMPLE_FILES, MANIFEST_NAME, DEMO_MANIFEST_NAME)
    )
    input_files = []
    for name in names:
        file = data_root / name
        entry: dict[str, Any] = {"path": str(name).replace("\\", "/"), "status": "present" if file.is_file() else "missing"}
        if file.is_file():
            entry.update(size_bytes=file.stat().st_size, sha256=_sha256(file))
        if name not in (MANIFEST_NAME, DEMO_MANIFEST_NAME):
            expected_hash = expected_hashes.get(str(name))
            entry["manifest_sha256"] = expected_hash
            entry["hash_matches_manifest"] = entry.get("sha256") == expected_hash if expected_hash else None
        input_files.append(entry)
    source_inputs = [item for item in input_files if item["path"] not in (MANIFEST_NAME, DEMO_MANIFEST_NAME)]
    manifest_source = manifest.get("source", manifest)
    version_matches = (
        manifest_source.get("repo_id") == source.get("repo_id")
        and manifest_source.get("revision") == source.get("revision")
    )
    if any(item["status"] == "missing" or item.get("hash_matches_manifest") is False for item in source_inputs):
        integrity_status = "differs_from_manifest"
    elif version_matches and all(item.get("hash_matches_manifest") is True for item in source_inputs):
        integrity_status = "matches_manifest"
    else:
        integrity_status = "unverified"
    return input_files, integrity_status


def prepare_batch(
    root: Path,
    episode_indices=None,
    params: dict | None = None,
    check_video: bool = True,
    source_kind: str = "original_public",
) -> dict:
    """Inspect episodes independently and keep provenance and failures visible."""
    from .dataset import dataset_fingerprint, load_metadata
    from .source import DEMO_MANIFEST_NAME

    data_root = Path(root)
    options = normalize_params(params)
    if source_kind not in {"original_public", "injected_test", "converted_public"}:
        raise ValueError("来源类型无效：仅支持公开原始样本、故障注入测试副本或已转换公开样本")
    demo_manifest = None
    if (data_root / DEMO_MANIFEST_NAME).is_file():
        from .demo import read_demo_manifest
        demo_manifest = read_demo_manifest(data_root)
        source_kind = "injected_test"
    started = datetime.now(timezone.utc).isoformat()
    try:
        metadata = load_metadata(data_root)
    except Exception:
        if episode_indices is None:
            raise
        metadata = {}
    chosen = episode_indices if episode_indices is not None else metadata.get("episode_indices", EPISODES)
    indices = tuple(int(index) for index in chosen)
    if not indices or len(indices) != len(set(indices)):
        raise ValueError("任务编号必须非空且不能重复")
    fingerprint = dataset_fingerprint(data_root)
    manifest = metadata.get("manifest", {})
    source = metadata.get("source") or {
        "repo_id": REPO_ID,
        "revision": REVISION,
        "url": f"https://huggingface.co/datasets/{REPO_ID}/tree/{REVISION}",
        "license": "Apache-2.0（来源 README 声明）",
        "camera": CAMERA,
        "format_version": "v2.0",
    }
    if source.get("format_version") == "v3.0" and source_kind == "original_public" and manifest.get("fetched_via") != "hf_hub":
        source_kind = "converted_public"
    input_files, integrity_status = _inspect_input_files(data_root, metadata, manifest, source)
    return {
        "data_root": str(data_root),
        "options": options,
        "indices": indices,
        "check_video": check_video,
        "source_kind": source_kind,
        "manifest": manifest,
        "source": source,
        "input_files": input_files,
        "demo_manifest": demo_manifest,
        "integrity_status": integrity_status,
        "fingerprint": fingerprint,
        "started": started,
    }


def failed_episode(
    index: int,
    exc: BaseException,
    stage: str = "table_read",
    checkpoint: dict | None = None,
    message: str | None = None,
) -> dict:
    """Preserve completed rules after a process/node fails; never mark missing checks passed."""
    from copy import deepcopy

    result = (
        deepcopy(checkpoint)
        if checkpoint
        else {
            "episode_index": index,
            "row_count": 0,
            "expected_length": None,
            "issues": [],
            "coverage": [],
            "video": {"status": "not_checked"},
        }
    )
    context = {
        "table_read": "读取任务数据",
        "table_checks": "执行表格质检",
        "video_decode": "读取主相机视频",
        "video_checks": "执行视频关联检查",
    }.get(stage, "执行任务节点")
    text = message or explain_error(exc, context)
    rule = {
        "table_read": "episode_load",
        "table_checks": "table_checks",
        "video_decode": "video_decode",
        "video_checks": "video_checks",
    }.get(stage, stage)
    result["issues"].append(
        {
            "episode_index": index,
            "row_index": None,
            "frame_index": None,
            "rule": rule,
            "node_id": stage,
            "severity": "error",
            "category": "load_failure",
            "message": text + " 其余任务继续检查。",
            "evidence": {"error": text, "diagnostics": error_details(exc, include_traceback=True)},
        }
    )
    present = {item["rule"] for item in result["coverage"]}
    for item in RULES:
        if item not in present:
            result["coverage"].append({"rule": item, "status": "unavailable", "detail": text})
            if item != rule:
                result["issues"].append(
                    {
                        "episode_index": index,
                        "row_index": None,
                        "frame_index": None,
                        "rule": item,
                        "severity": "info",
                        "category": "not_checked",
                        "message": "前置节点未完成，未执行此项检查",
                        "evidence": {"node_id": stage},
                    }
                )
    result["status"] = "incomplete" if checkpoint else "load_failed"
    if stage in {"video_decode", "video_checks"}:
        result["video"]["status"] = "failed"
    return json_safe(result)


def run_batch(
    root: Path,
    episode_indices=None,
    params: dict | None = None,
    check_video: bool = True,
    source_kind: str = "original_public",
) -> dict:
    """Synchronous compatibility entry point, using the same checks and report assembly."""
    from .dataset import load_episode

    context = prepare_batch(root, episode_indices, params, check_video, source_kind)
    started = time.perf_counter()
    episodes = []
    for index in context["indices"]:
        current = "table_read"
        checkpoint = None

        def callback(stage, event, details):
            nonlocal current, checkpoint
            current = stage
            if event in {"completed", "failed", "skipped"}:
                checkpoint = details["result"]

        try:
            episode = load_episode(Path(root), index)
            episodes.append(run_checks(episode, context["options"], check_video, callback))
        except Exception as exc:
            episodes.append(failed_episode(index, exc, current, checkpoint))
    return assemble_report(context, episodes, runtime_seconds=time.perf_counter() - started)


def _stable_result(value):
    if isinstance(value, dict):
        return {
            key: _stable_result(item)
            for key, item in value.items()
            if key not in {"diagnostics", "traceback", "run_id", "execution", "started_at_utc", "runtime_seconds"}
        }
    if isinstance(value, list):
        return [_stable_result(item) for item in value]
    return value


def assemble_report(context: dict, episodes: list[dict], runtime_seconds: float = 0) -> dict:
    """Assemble only saved results; never reload or recheck any episode."""
    issues = [item for episode in episodes for item in episode["issues"]]
    coverage = [item for episode in episodes for item in episode["coverage"]]
    summary = {
        "episode_count": len(episodes),
        "row_count": sum(item["row_count"] for item in episodes),
        "issue_count": len(issues),
        "data_issue_count": sum(item["category"] == "data_issue" for item in issues),
        "load_failure_count": sum(item["category"] == "load_failure" for item in issues),
        "not_checked_count": sum(item["category"] == "not_checked" for item in issues),
        "passed_episode_count": sum(item["status"] == "passed" for item in episodes),
        "coverage_performed": sum(item["status"] == "performed" for item in coverage),
        "coverage_total": len(coverage),
    }
    report = json_safe(
        {
            "schema_version": "1.0",
            "app_version": APP_VERSION,
            "source": {
                **context.get("source", {}),
                "source_kind": context["source_kind"],
                "manifest": context["manifest"],
                "input_files": context["input_files"],
                "demo_manifest": context["demo_manifest"],
                "integrity_status": context["integrity_status"],
                "integrity_note": "比较当前文件与本地下载清单；本次质检没有重新进行在线来源校验",
            },
            "input_fingerprint": context["fingerprint"],
            "rule_version": RULE_VERSION,
            "params": context["options"],
            "check_video": context["check_video"],
            "episode_indices": context["indices"],
            "summary": summary,
            "episodes": episodes,
            "issues": issues,
            "limitations": [
                "仅检查记录及文件内视频时间对应，不代表硬件同步或双相机同步",
                "未判断动作控制含义、物理安全性、任务成功率或训练适用性",
            ],
        }
    )
    digest_data = json.dumps(
        _stable_result(report), ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    report["result_digest"] = hashlib.sha256(digest_data.encode("utf-8")).hexdigest()
    report["started_at_utc"] = context["started"]
    report["runtime_seconds"] = round(runtime_seconds, 6)
    return report
