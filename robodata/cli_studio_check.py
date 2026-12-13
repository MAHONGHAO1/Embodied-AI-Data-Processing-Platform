"""In-process & universal 6-format CLI check, inspect, and adapter detection helpers.

Unifies the CLI (`robodata check`, `robodata inspect`, `robodata adapters`) with
Studio's zero-copy format loaders (LeRobot v2.0/v2.1/v3.0, HDF5, per-frame HDF5,
ROS 2 MCAP, ROS 1 .bag, RLDS TFRecord) and 23+1 rule engine while preserving 100%
of the existing CI report schema, contract digest, JUnit/SARIF output, run history,
and exit codes (0 clean, 1 runtime error, 2 load failure, 3 data issue, 4 incomplete).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from typing import Any
import uuid

from . import config
from .config import APP_VERSION, RULE_VERSION, parse_episode_range
from .quality import RULES, json_safe, normalize_params

STUDIO_UNIVERSAL_FORMATS = (
    {"format": "lerobot", "description": "LeRobot v2.0 / v2.1 / v3.0 directory (meta/info.json)"},
    {"format": "hdf5", "description": "Robomimic / ALOHA HDF5 file or per-frame HDF5 directory"},
    {"format": "mcap", "description": "ROS 2 MCAP recording file or directory"},
    {"format": "rosbag", "description": "ROS 1 .bag recording file or directory"},
    {"format": "rlds", "description": "RLDS / Open X-Embodiment TFRecord directory"},
)

_LOAD_FAILURE_RULES = frozenset({"episode_load", "video_decode", "image_read"})


def _safe_detect_format(path: Path) -> str:
    from .studio.formats import detect_local_format

    try:
        return detect_local_format(path)
    except (ValueError, OSError):
        return "unknown"


def run_universal_adapters_cli(args: argparse.Namespace) -> int:
    """Handle `robodata adapters list|detect|inspect` with Studio 6-format fallback."""
    from .adapters import ADAPTER_CONTRACT_VERSION, descriptors, get_adapter
    from .adapters import detect as detect_sources
    from .studio.formats import FRAME_NATIVE_FORMATS

    if args.adapters_command == "list":
        payload = {
            "contract_version": ADAPTER_CONTRACT_VERSION,
            "adapters": descriptors(),
            "studio_universal_formats": list(STUDIO_UNIVERSAL_FORMATS),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    path = args.input.expanduser().resolve()
    candidates = detect_sources(path, test_label=args.test_label)
    chosen = next((item for item in candidates if item["supported"]), None)

    universal_preflight: dict[str, Any] | None = None
    if chosen is None and path.exists():
        fmt = _safe_detect_format(path)
        if fmt == "lerobot":
            chosen, universal_preflight = _probe_universal_lerobot(path)
            if chosen is not None:
                candidates = [chosen, *candidates]
        elif fmt in FRAME_NATIVE_FORMATS:
            chosen, universal_preflight = _probe_universal_frame_format(fmt, path)
            if chosen is not None:
                candidates = [chosen, *candidates]

    if args.adapters_command == "detect":
        print(json.dumps({"input": str(path), "detected": chosen, "candidates": candidates}, ensure_ascii=False, indent=2))
        return 0 if chosen else 3

    if chosen is None:
        print(json.dumps({"input": str(path), "supported": False, "candidates": candidates}, ensure_ascii=False, indent=2))
        return 3

    if universal_preflight is not None:
        print(json.dumps({"input": str(path), "detection": chosen, "preflight": universal_preflight}, ensure_ascii=False, indent=2))
        return 0 if universal_preflight.get("supported", False) else 3

    preflight = get_adapter(chosen["adapter_id"]).preflight(path, test_label=args.test_label)
    print(json.dumps({"input": str(path), "detection": chosen, "preflight": preflight.to_dict()}, ensure_ascii=False, indent=2))
    return 0 if preflight.supported else 3


def _probe_universal_lerobot(path: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from .dataset import load_metadata

    try:
        meta = load_metadata(path, allow_generic_v2=True, allow_no_video=True)
    except Exception:
        return None, None
    info = meta["info"]
    ver = str(info.get("codebase_version") or "v2.0")
    source = meta["source"]
    det = {
        "adapter_id": "studio_lerobot",
        "supported": True,
        "detected_version": f"lerobot-{ver}",
        "confidence": 0.95,
        "evidence": ["meta/info.json present", f"codebase_version={ver}"],
        "unsupported_reason": None,
    }
    preflight = {
        "adapter_id": "studio_lerobot",
        "supported": True,
        "detected_version": f"lerobot-{ver}",
        "summary": {
            "format": "lerobot",
            "codebase_version": ver,
            "episodes": len(meta["episode_indices"]),
            "fps": float(info.get("fps") or 0.0),
            "cameras": list(source.get("cameras") or []),
            "robot": str(source.get("robot") or info.get("robot_type") or "LeRobot"),
        },
        "unsupported_reason": None,
    }
    return det, preflight


def _probe_universal_frame_format(fmt: str, path: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from .studio.formats import probe_frame_format

    try:
        probe = probe_frame_format(fmt, path)
    except Exception:
        return None, None
    layout = str(probe.get("layout") or fmt)
    det = {
        "adapter_id": f"studio_{fmt}",
        "supported": True,
        "detected_version": layout,
        "confidence": 0.95,
        "evidence": [f"format={fmt}", f"layout={layout}"],
        "unsupported_reason": None,
    }
    preflight = {
        "adapter_id": f"studio_{fmt}",
        "supported": True,
        "detected_version": layout,
        "summary": {
            "format": fmt,
            "layout": layout,
            "episode_count": probe.get("episode_count"),
            "confident": bool(probe.get("confident")),
            "suggested_mapping": probe.get("suggested_mapping"),
        },
        "unsupported_reason": None,
    }
    return det, preflight


def inspect_universal_episode(data_root: Path, episode_idx: int) -> dict[str, Any] | None:
    """Inspect a single episode from HDF5 / MCAP / ROS 1 .bag / RLDS when not LeRobot."""
    from .studio.formats import FRAME_NATIVE_FORMATS

    root = Path(data_root).resolve()
    fmt = _safe_detect_format(root)
    if fmt not in FRAME_NATIVE_FORMATS:
        return None
    loaded, mapping = _load_frame_dataset_auto(fmt, root, max_episodes=None)
    ep = next((item for item in loaded["episodes"] if int(item["episode_index"]) == int(episode_idx)), None)
    if ep is None:
        available = [int(item["episode_index"]) for item in loaded["episodes"]]
        raise ValueError(f"未找到 episode {episode_idx}（可用：{available[:20]}）")
    state = ep.get("state")
    rows = int(state.shape[0]) if hasattr(state, "shape") and len(state.shape) >= 1 else int(ep.get("row_count") or 0)
    return {
        "episode_index": int(ep["episode_index"]),
        "rows": rows,
        "expected_length": rows,
        "fps": float(loaded["fps"]),
        "format": fmt,
        "format_version": loaded["format_version"],
        "state_names": list(loaded["feature_names"]),
        "action_names": list(loaded["feature_names"]),
        "cameras": list(loaded["cameras"]),
        "mapping": mapping,
        "task": ep.get("task") or "",
        "source_path": str(root),
    }


def _load_frame_dataset_auto(
    fmt: str,
    root: Path,
    *,
    max_episodes: int | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from .studio.formats import load_frame_format, load_saved_mapping, probe_frame_format

    probe = probe_frame_format(fmt, root)
    mapping_cache = config.runtime_home() / "studio_mappings"
    saved = load_saved_mapping(root, mapping_cache)
    suggested = probe.get("suggested_mapping") if isinstance(probe.get("suggested_mapping"), dict) else {}
    active_mapping = saved if saved is not None else {**dict(suggested), "_layout": str(probe.get("layout") or "")}
    loaded = load_frame_format(fmt, root, active_mapping, max_episodes=max_episodes)
    return loaded, active_mapping


def _persist_inprocess_run(
    *,
    runs_root: Path | None,
    output_dir: Path,
    request: dict[str, Any],
    report: dict[str, Any],
    started_iso: str,
    elapsed_s: float,
) -> tuple[str, Path]:
    from .reports import write_report
    from .runtime import _atomic_json, _root, utc_now

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:12]
    run_dir = _root(runs_root) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    run_paths = write_report(report, run_dir)
    run_report_path = run_paths["json"]
    if output_dir.resolve() != run_dir.resolve():
        out_paths = write_report(report, output_dir)
    else:
        out_paths = run_paths
    out_report_path = out_paths["json"]

    summary = report.get("summary") or {}
    has_errors = bool(summary.get("data_issue_count", 0) or summary.get("load_failure_count", 0))
    status = "completed_with_errors" if has_errors else "completed"
    msg = (
        f"已完成 {summary.get('episode_count', 0)} 条轨迹质检"
        f"（异常 {summary.get('data_issue_count', 0)}，加载失败 {summary.get('load_failure_count', 0)}）"
    )
    state = {
        "run_id": run_id,
        "status": status,
        "request": request,
        "nodes": [],
        "started_at": started_iso,
        "updated_at": utc_now(),
        "completed_at": utc_now(),
        "elapsed_seconds": round(elapsed_s, 3),
        "report_path": str(run_report_path),
        "artifacts": {"quality_report": str(out_report_path), "html_report": str(out_paths["html"])},
        "episode_completed": int(summary.get("episode_count", 0)),
        "episode_total": int(summary.get("episode_count", 0)),
        "current_node": None,
        "message": msg,
    }
    _atomic_json(run_dir / "request.json", request)
    _atomic_json(run_dir / "state.json", state)
    return run_id, run_report_path


def _attach_lerobot_studio_summary(
    data_root: Path,
    episode_indices: list[int],
    report: dict[str, Any],
) -> None:
    """Attach lightweight 23+1 Studio kinematic quality score summary to LeRobot CLI reports."""
    from .dataset import load_metadata
    from .studio.engine_loaders import collect_lerobot_shard_plan, scan_lerobot_shards
    from .studio.session import _extract_feature_names
    from .studio.settings import load_settings

    try:
        meta = load_metadata(data_root, allow_generic_v2=True, allow_no_video=True)
        info = meta["info"]
        source = meta["source"]
        fps = float(source.get("fps") or info.get("fps") or 30.0)
        cameras = list(source.get("cameras") or ([source["camera"]] if source.get("camera") else []))
        feat_names = _extract_feature_names(info)
        shard_to_eps, ep_cam_paths, ep_cam_segments, header_cache = collect_lerobot_shard_plan(
            data_root, meta, episode_indices, cameras, fps
        )
        cfg = load_settings(sync_env=False)
        ep_summaries, _ = scan_lerobot_shards(
            shard_to_eps,
            meta,
            ep_cam_paths=ep_cam_paths,
            ep_cam_segments=ep_cam_segments,
            header_cache=header_cache,
            cameras=cameras,
            fps=fps,
            feature_names=feat_names,
            inspect_profile=str(cfg.get("inspect_profile") or "balanced"),
            idle_trim_sensitivity=str(cfg.get("idle_trim_sensitivity") or "normal"),
            total_eps_to_scan=len(episode_indices),
            progress_cb=lambda *_a: None,
            custom_rules=cfg.get("custom_rules"),
            robot_profile=str(cfg.get("robot_profile") or "auto"),
        )
        scores = [int(ep["score"]) for ep in ep_summaries.values()]
        rule_counts: dict[str, int] = {}
        for ep in ep_summaries.values():
            for iss in ep.get("issues") or []:
                if iss.get("severity") in {"error", "warning"}:
                    rk = str(iss.get("rule") or "unknown")
                    rule_counts[rk] = rule_counts.get(rk, 0) + 1
        report["studio_summary"] = {
            "engine": "studio_23_plus_1",
            "mean_score": round(sum(scores) / len(scores), 1) if scores else 100.0,
            "min_score": min(scores) if scores else 100,
            "flagged_episode_count": sum(1 for ep in ep_summaries.values() if ep.get("grade") != "good"),
            "rule_counts": rule_counts,
        }
    except Exception:
        # Never block core Contract v1 report assembly if optional Studio telemetry fails on intentionally corrupt fixtures
        return


def _check_frame_native_dataset(
    fmt: str,
    data_root: Path,
    *,
    episodes_arg: str | None,
    max_episodes: int | None,
    check_video: bool,
    options: dict[str, float],
) -> dict[str, Any]:
    """Run Studio's 23+1 quality engine on HDF5 / MCAP / ROS 1 .bag / RLDS and emit Contract v1 report."""
    from .studio.engine_loaders import analyze_frame_episodes
    from .studio.formats import inspect_frame_provider_deep
    from .studio.metrics import compute_quality_score
    from .studio.settings import load_settings

    started_iso = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()
    loaded, mapping = _load_frame_dataset_auto(fmt, data_root, max_episodes=None if episodes_arg else max_episodes)
    all_items = list(loaded["episodes"])
    all_indices = [int(item["episode_index"]) for item in all_items]
    if episodes_arg:
        wanted = set(parse_episode_range(episodes_arg, all_indices))
        all_items = [item for item in all_items if int(item["episode_index"]) in wanted]
    if max_episodes is not None:
        all_items = all_items[:max_episodes]
    if not all_items:
        raise ValueError(f"数据源未匹配到任何可检查轨迹：{data_root}")

    fps = float(loaded["fps"])
    cameras = list(loaded["cameras"])
    feature_names = list(loaded["feature_names"])
    cfg = load_settings(sync_env=False)
    profile = str(cfg.get("inspect_profile") or "balanced")
    _, ep_summaries, ep_cache = analyze_frame_episodes(
        all_items,
        cameras=cameras,
        fps=fps,
        feature_names=feature_names,
        inspect_profile=profile,
        idle_trim_sensitivity=str(cfg.get("idle_trim_sensitivity") or "normal"),
        progress_cb=lambda *_a: None,
        custom_rules=cfg.get("custom_rules"),
        robot_profile=str(cfg.get("robot_profile") or "auto"),
    )

    report_episodes: list[dict[str, Any]] = []
    all_contract_issues: list[dict[str, Any]] = []
    rule_counts: dict[str, int] = {}
    scores: list[int] = []

    for ep_idx in sorted(ep_summaries):
        ep_sum = ep_summaries[ep_idx]
        cached = ep_cache[ep_idx]
        providers = cached.get("frame_providers") or {}
        extra_video_issues: list[dict[str, Any]] = []
        if check_video and providers:
            state_mat = cached.get("state")
            for cam_name, provider in providers.items():
                deep = inspect_frame_provider_deep(
                    provider,
                    camera_name=cam_name,
                    expected_frames=int(ep_sum["row_count"]),
                    fps=fps,
                    has_robot_motion=bool(ep_sum.get("metrics", {}).get("active_ratio", 1.0) > 0.02),
                    state_matrix=state_mat,
                    inspect_profile=profile,
                )
                extra_video_issues.extend(deep["issues"])
            if extra_video_issues:
                merged_issues = list(ep_sum.get("issues") or []) + extra_video_issues
                new_score, new_grade = compute_quality_score(merged_issues, ep_sum.get("metrics") or {})
                ep_sum = {**ep_sum, "issues": merged_issues, "score": new_score, "grade": new_grade}

        scores.append(int(ep_sum["score"]))
        ep_contract_issues: list[dict[str, Any]] = []
        for iss in ep_sum.get("issues") or []:
            sev = str(iss.get("severity") or "info")
            rk = str(iss.get("rule") or "studio_rule")
            if sev in {"error", "warning"}:
                rule_counts[rk] = rule_counts.get(rk, 0) + 1
            if sev != "error":
                continue
            category = "load_failure" if rk in _LOAD_FAILURE_RULES else "data_issue"
            item = {
                "episode_index": ep_idx,
                "row_index": iss.get("frame_index"),
                "frame_index": iss.get("frame_index"),
                "rule": rk,
                "severity": "error",
                "category": category,
                "message": str(iss.get("message") or rk),
                "evidence": iss.get("evidence") or {},
            }
            ep_contract_issues.append(item)

        coverage: list[dict[str, Any]] = []
        for rule_name in RULES:
            is_video_rule = rule_name.startswith("video_")
            if is_video_rule and (not check_video or not providers):
                reason = "此次运行未启用视频检查" if not check_video else "数据源未包含图像相机通道"
                coverage.append({"rule": rule_name, "status": "unavailable", "detail": reason})
                ep_contract_issues.append({
                    "episode_index": ep_idx,
                    "row_index": None,
                    "frame_index": None,
                    "rule": rule_name,
                    "severity": "info",
                    "category": "not_checked",
                    "message": reason,
                    "evidence": {},
                })
            else:
                coverage.append({"rule": rule_name, "status": "performed", "detail": f"Studio {fmt} 检查已执行"})

        data_issue_cnt = sum(1 for x in ep_contract_issues if x["category"] == "data_issue")
        load_fail_cnt = sum(1 for x in ep_contract_issues if x["category"] == "load_failure")
        all_performed = all(c["status"] == "performed" for c in coverage)
        if load_fail_cnt > 0 and int(ep_sum["row_count"]) == 0:
            ep_status = "load_failed"
        elif data_issue_cnt > 0:
            ep_status = "issues"
        elif load_fail_cnt > 0 or not all_performed:
            ep_status = "incomplete"
        else:
            ep_status = "passed"
        report_episodes.append({
            "episode_index": ep_idx,
            "row_count": int(ep_sum["row_count"]),
            "expected_length": int(ep_sum["row_count"]),
            "status": ep_status,
            "studio_score": int(ep_sum["score"]),
            "issues": ep_contract_issues,
            "coverage": coverage,
            "video": {
                "status": (
                    ("passed" if (data_issue_cnt == 0 and load_fail_cnt == 0) else "failed")
                    if (check_video and providers)
                    else "not_checked"
                )
            },
        })
        all_contract_issues.extend(ep_contract_issues)

    all_cov = [c for ep in report_episodes for c in ep["coverage"]]
    summary = {
        "episode_count": len(report_episodes),
        "row_count": sum(ep["row_count"] for ep in report_episodes),
        "issue_count": len(all_contract_issues),
        "data_issue_count": sum(1 for x in all_contract_issues if x["category"] == "data_issue"),
        "load_failure_count": sum(1 for x in all_contract_issues if x["category"] == "load_failure"),
        "not_checked_count": sum(1 for x in all_contract_issues if x["category"] == "not_checked"),
        "passed_episode_count": sum(1 for ep in report_episodes if ep["status"] == "passed"),
        "coverage_performed": sum(1 for c in all_cov if c["status"] == "performed"),
        "coverage_total": len(all_cov),
    }
    fp_seed = f"{fmt}:{data_root}:{summary['episode_count']}:{summary['row_count']}"
    fingerprint = hashlib.sha256(fp_seed.encode("utf-8")).hexdigest()
    report: dict[str, Any] = json_safe({
        "schema_version": "1.0",
        "app_version": APP_VERSION,
        "source": {
            "repo_id": f"local/{fmt}",
            "revision": "local-source",
            "license": "由数据提供方确认",
            "robot": str(loaded.get("robot") or fmt.upper()),
            "format": fmt,
            "format_version": str(loaded.get("format_version") or fmt),
            "cameras": cameras,
            "fps": fps,
            "mapping": mapping,
            "source_kind": "local_universal",
            "manifest": {},
            "input_files": [],
            "demo_manifest": None,
            "integrity_status": "unverified",
            "integrity_note": f"Studio 零拷贝原生格式检查（{fmt}）",
        },
        "input_fingerprint": fingerprint,
        "rule_version": RULE_VERSION,
        "params": options,
        "check_video": check_video,
        "episode_indices": [ep["episode_index"] for ep in report_episodes],
        "summary": summary,
        "studio_summary": {
            "engine": "studio_23_plus_1",
            "format": fmt,
            "mean_score": round(sum(scores) / len(scores), 1) if scores else 100.0,
            "min_score": min(scores) if scores else 100,
            "flagged_episode_count": sum(1 for ep in ep_summaries.values() if ep.get("grade") != "good"),
            "rule_counts": rule_counts,
        },
        "episodes": report_episodes,
        "issues": all_contract_issues,
        "limitations": [
            "仅检查记录及图像/视频流帧级对应，不代表硬件同步时钟校准",
            "未判断动作控制策略安全性或闭环训练成功率",
        ],
    })
    stable_str = json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    report["result_digest"] = hashlib.sha256(stable_str.encode("utf-8")).hexdigest()
    report["started_at_utc"] = started_iso
    report["runtime_seconds"] = round(time.perf_counter() - t0, 6)
    return report


def run_inprocess_or_universal_check(
    args: argparse.Namespace,
    *,
    selected_indices: list[int] | None,
    output_dir: Path,
) -> tuple[str, dict[str, Any], Path] | None:
    """Execute `robodata check` in-process across all 6 formats when execution_demo == 'none'.

    Returns `(run_id, report, report_path)`, or `None` when multi-process supervisor is explicitly requested.
    """
    if getattr(args, "execution_demo", "none") != "none":
        return None

    from .quality import run_batch
    from .studio.formats import FRAME_NATIVE_FORMATS

    data_root = Path(args.data_root).resolve()
    check_video = not args.skip_video
    raw_params = {"max_step_delta": args.max_step_delta} if args.max_step_delta is not None else None
    options = normalize_params(raw_params)
    fmt = _safe_detect_format(data_root)
    started_iso = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()

    if fmt in FRAME_NATIVE_FORMATS:
        report = _check_frame_native_dataset(
            fmt,
            data_root,
            episodes_arg=args.episodes,
            max_episodes=args.max_episodes,
            check_video=check_video,
            options=options,
        )
    else:
        report = run_batch(
            data_root,
            episode_indices=selected_indices,
            params=raw_params,
            check_video=check_video,
        )
        _attach_lerobot_studio_summary(data_root, list(report.get("episode_indices") or []), report)

    elapsed_s = time.perf_counter() - t0
    request = {
        "kind": "quality",
        "data_root": str(data_root),
        "format": fmt,
        "check_video": check_video,
        "output_dir": str(output_dir),
        "episode_indices": list(report.get("episode_indices") or []),
        "params": options,
        "execution_demo": "none",
    }
    run_id, report_path = _persist_inprocess_run(
        runs_root=args.runs_root,
        output_dir=output_dir,
        request=request,
        report=report,
        started_iso=started_iso,
        elapsed_s=elapsed_s,
    )
    return run_id, report, report_path
