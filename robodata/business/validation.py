"""Quality, final-quality, output, and archive evidence validation."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from robodata_business import ConflictError, WorkflowError

from ..config import RULE_VERSION
from .constants import (
    BUSINESS_LABELS,
    FINAL_RULES,
    FINAL_RULE_VERSION,
    MATCHING_SOURCE_KIND,
    business_stages,
    get_store,
)
from .requests import _candidate_snapshot, _snapshot_digest


def validate_quality_report(batch, report, request, run_id):
    """Reject incomplete or misbound coverage even if a worker reports passed."""
    required = set(batch["source"].get("required_rules", []))
    if not required or report.get("input_fingerprint") != request["input_fingerprint"] or report.get("run_id") != run_id:
        raise WorkflowError("质检报告的输入指纹、运行编号或必需规则配置不一致")
    if report.get("rule_version") != request["rule_version"]:
        raise WorkflowError("质检报告的规则版本与本次请求不一致")
    expected = {e["episode_index"]: e["row_count"] for e in request["inventory"]}
    results = report.get("episodes", [])
    if len(results) != len(expected) or {e.get("episode_index") for e in results} != set(expected):
        raise WorkflowError("质检报告任务范围与导入清单不一致")
    for result in results:
        coverage = result.get("coverage", [])
        rules = [c.get("rule") for c in coverage]
        if len(rules) != len(set(rules)) or set(rules) != required:
            raise WorkflowError(f"任务 {result['episode_index']} 的必需规则覆盖缺失、重复或不一致")
        if result.get("status") != "load_failed" and result.get("row_count") != expected[result["episode_index"]]:
            raise WorkflowError("质检记录数与导入清单不一致")
        if any(c.get("status") not in {"performed", "unavailable", "not_checked"} for c in coverage):
            raise WorkflowError("质检覆盖状态无效")
        if result.get("status") == "passed" and (result.get("issues") or any(c["status"] != "performed" for c in coverage)):
            raise WorkflowError("未完整执行或仍有问题的任务不能标为通过")
    return report


def _assert_frozen_batch(request):
    batch = get_store(request["business_root"]).get_batch(request["batch_id"])
    if (
        batch["revision"] != request["expected_revision"]
        or batch["content_version"] != request["content_version"]
        or _candidate_snapshot(batch) != request["snapshot"]
    ):
        raise ConflictError("处理期间数据选择、标注或审核已变化，本次旧快照不能继续流转")
    return batch


def _final_quality(directory, request):
    """Recheck real source bytes and annotation semantics without resetting review."""
    from ..importing import _quality, verify_managed_source
    from ..reports import report_html, report_json
    from ..runtime import _read_json, utc_now
    from ..source import file_sha256

    batch = _assert_frozen_batch(request)
    verify_managed_source(request["source"])
    checks_dir = directory / "final_checks"
    checks_dir.mkdir(parents=True, exist_ok=True)
    check_request = {**request, "rule_version": "hdf5-preview-0.4.0" if request["source_kind"] == "hdf5" else RULE_VERSION}
    details = _quality(check_request, checks_dir)
    fresh = _read_json(Path(details["report_path"]))
    validate_quality_report(batch, fresh, check_request, checks_dir.name)
    required = set(request["source"]["required_rules"])
    selected = [e for e in batch["episodes"] if e["disposition"] == "keep"]
    indexed = {e["episode_index"]: e for e in fresh["episodes"]}
    report = deepcopy(fresh)
    report.update(
        kind="final_quality",
        run_id=directory.name,
        rule_version=FINAL_RULE_VERSION,
        snapshot_id=request["snapshot"]["snapshot_id"],
        content_version=request["content_version"],
        rules=list(FINAL_RULES),
        basic_rule_version=check_request["rule_version"],
        basic_report_path=details["report_path"],
        started_at_utc=utc_now(),
        basic_report_sha256=file_sha256(Path(details["report_path"])),
        params={"required_basic_rules": sorted(required), "annotation_outcomes": ["success", "failure", "uncertain"]},
        episodes=[],
        issues=[],
        episode_indices=[e["episode_index"] for e in selected],
        limitations=[
            "最终质检检查当前保留任务的数据可读取性与标注完整性，不验证机器人动作是否成功。",
            "合法失败示范可以通过；原始数据保持不变，异常任务必须人工隔离或排除。",
        ],
    )

    def issue(index, rule, message, field=None, evidence=None):
        return {
            "episode_index": index,
            "row_index": None,
            "frame_index": None,
            "rule": rule,
            "node_id": "final_quality",
            "category": "data_issue",
            "message": message,
            "field": field,
            "file": str(get_store(request["business_root"])._path(batch["batch_id"])),
            "evidence": evidence or {},
        }

    mappings = request["snapshot"]["episodes"]
    mapping_ok = (
        len(mappings) == len(selected)
        and [m["source_episode_index"] for m in mappings] == [e["episode_index"] for e in selected]
        and [m["output_episode_index"] for m in mappings] == list(range(len(selected)))
        and sum(m["row_count"] for m in mappings) == sum(e["row_count"] for e in selected)
    )
    if not selected:
        report["issues"].append(issue(None, "candidate_nonempty", "没有保留任务，最终质检不通过"))
    for episode in selected:
        result = indexed[episode["episode_index"]]
        annotation = episode.get("annotation", {})
        coverage = result.get("coverage", [])
        checks = {
            "candidate_nonempty": (True, "候选集包含此任务", None),
            "selection_confirmed": (batch["cleaning_confirmed"] is True, "人工筛选尚未确认", "cleaning_confirmed"),
            "basic_coverage": (
                len(coverage) == len(required)
                and {c["rule"] for c in coverage} == required
                and all(c["status"] == "performed" for c in coverage),
                "保留任务未执行完整基础规则",
                "quality.coverage",
            ),
            "basic_result": (
                result["status"] == "passed" and not result["issues"] and episode["quality"]["status"] == "passed",
                "保留任务存在数据问题或缺少已登记的基础检查",
                "quality.status",
            ),
            "task_text": (
                isinstance(annotation.get("task"), str) and bool(annotation["task"].strip()),
                "任务描述不能为空",
                "annotation.task",
            ),
            "outcome": (
                isinstance(annotation.get("outcome"), str)
                and annotation["outcome"] in {"success", "failure", "uncertain"},
                "任务执行结果未标注或取值无效",
                "annotation.outcome",
            ),
            "tags": (
                isinstance(annotation.get("tags"), list)
                and all(isinstance(t, str) and t.strip() for t in annotation["tags"]),
                "问题标签必须为非空文本列表（无标签可为空列表）",
                "annotation.tags",
            ),
            "review_approved": (
                episode.get("review", {}).get("status") == "approved",
                "保留任务的标注尚未通过人工审核",
                "review.status",
            ),
            "mapping_count": (mapping_ok, "候选任务、导出索引或映射数量不一致", "episodes"),
        }
        own_issues = [
            issue(
                episode["episode_index"],
                rule,
                reason,
                field,
                {"actual": annotation.get(field.split(".")[-1]) if field and field.startswith("annotation.") else None},
            )
            for rule, (passed, reason, field) in checks.items()
            if not passed
        ]
        own_issues.extend(result["issues"])
        report["episodes"].append(
            {
                "episode_index": episode["episode_index"],
                "row_count": episode["row_count"],
                "expected_length": episode["row_count"],
                "status": "issues" if own_issues else "passed",
                "issues": own_issues,
                "coverage": [
                    {"rule": rule, "status": "performed", "detail": "通过" if values[0] else values[1]}
                    for rule, values in checks.items()
                ],
            }
        )
        report["issues"].extend(own_issues)
    report["summary"] = {
        "episode_count": len(selected),
        "row_count": sum(e["row_count"] for e in selected),
        "issue_count": len(report["issues"]),
        "data_issue_count": sum(i["category"] == "data_issue" for i in report["issues"]),
        "load_failure_count": sum(i["category"] == "load_failure" for i in report["issues"]),
        "not_checked_count": sum(i["category"] == "not_checked" for i in report["issues"]),
        "passed_episode_count": sum(e["status"] == "passed" for e in report["episodes"]),
        "coverage_total": len(selected) * len(FINAL_RULES),
        "coverage_performed": len(selected) * len(FINAL_RULES),
    }
    report["outcome"] = "passed" if not report["issues"] and selected else "rejected"
    report["result_digest"] = _snapshot_digest(
        {
            "snapshot_id": report["snapshot_id"],
            "rule_version": FINAL_RULE_VERSION,
            "episodes": report["episodes"],
            "issues": report["issues"],
        }
    )
    destination = directory / "reports"
    destination.mkdir(exist_ok=True)
    path = destination / "final_quality.json"
    path.write_text(report_json(report), encoding="utf-8")
    path.with_suffix(".html").write_text(report_html(report), encoding="utf-8")
    verify_managed_source(request["source"])
    _assert_frozen_batch(request)
    return {
        "report_path": str(path),
        "report_sha256": file_sha256(path),
        "outcome": report["outcome"],
        "snapshot_id": report["snapshot_id"],
        "rule_version": FINAL_RULE_VERSION,
        "summary": report["summary"],
    }


def _final_evidence_path(request, run_id):
    return get_store(request["business_root"]).root / "final_quality" / request["batch_id"] / f"{run_id}.json"


def _register_final_quality(directory, request):
    from ..importing import verify_managed_source
    from ..runtime import _atomic_json, _read_json, utc_now
    from ..source import file_sha256

    batch = _assert_frozen_batch(request)
    verify_managed_source(request["source"])
    details = _read_step(directory, "final_quality")["details"]
    path = Path(details["report_path"])
    report = _read_json(path)
    expected = {e["source_episode_index"]: e["row_count"] for e in request["snapshot"]["episodes"]}
    results = report.get("episodes", [])
    if (
        file_sha256(path) != details.get("report_sha256")
        or report.get("run_id") != directory.name
        or report.get("rule_version") != FINAL_RULE_VERSION
        or report.get("snapshot_id") != request["snapshot"]["snapshot_id"]
        or report.get("input_fingerprint") != batch["source"]["input_fingerprint"]
        or report.get("content_version") != request["content_version"]
        or len(results) != len(expected)
        or {e["episode_index"] for e in results} != set(expected)
        or any(e["row_count"] != expected[e["episode_index"]] for e in results)
        or report["summary"]["episode_count"] != len(expected)
        or report["summary"]["row_count"] != sum(expected.values())
        or file_sha256(Path(report["basic_report_path"])) != report["basic_report_sha256"]
    ):
        raise WorkflowError("最终质检报告未绑定本次运行、版本和实际输入")
    accepted = report.get("outcome") == "passed" and not report["issues"] and bool(report["episodes"])
    if accepted and any(
        e["status"] != "passed"
        or len(e["coverage"]) != len(FINAL_RULES)
        or {c["rule"] for c in e["coverage"]} != set(FINAL_RULES)
        or any(c["status"] != "performed" for c in e["coverage"])
        for e in report["episodes"]
    ):
        raise WorkflowError("最终质检报告覆盖不完整，不能登记为通过")
    evidence = {
        "schema_version": 1,
        "batch_id": batch["batch_id"],
        "run_id": directory.name,
        "content_version": batch["content_version"],
        "snapshot_id": report["snapshot_id"],
        "report_path": str(path),
        "report_sha256": file_sha256(path),
        "rule_version": FINAL_RULE_VERSION,
        "report_html_sha256": file_sha256(path.with_suffix(".html")),
        "accepted": accepted,
        "outcome": "passed" if accepted else "rejected",
        "updated_at": utc_now(),
    }
    evidence_path = _final_evidence_path(request, directory.name)
    prior = _read_json(evidence_path)
    if prior:
        if {k: v for k, v in prior.items() if k != "updated_at"} != {
            k: v for k, v in evidence.items() if k != "updated_at"
        }:
            raise WorkflowError("相同运行不能登记不同的最终质检证据")
        return prior
    _atomic_json(evidence_path, evidence)
    return evidence


def get_final_quality(batch_id, business_root=None):
    from ..runtime import _read_json
    from ..source import file_sha256

    store = get_store(business_root)
    batch = store.get_batch(batch_id)
    paths = sorted((store.root / "final_quality" / batch_id).glob("*.json"), reverse=True)
    if not paths:
        return None
    result = _read_json(paths[0])
    result["current"] = (
        result.get("content_version") == batch["content_version"]
        and result.get("snapshot_id") == _candidate_snapshot(batch)["snapshot_id"]
    )
    path = Path(result["report_path"])
    result["evidence_valid"] = path.is_file() and file_sha256(path) == result["report_sha256"]
    result["html_evidence_valid"] = (
        bool(result.get("report_html_sha256"))
        and path.with_suffix(".html").is_file()
        and file_sha256(path.with_suffix(".html")) == result["report_html_sha256"]
    )
    report = _read_json(path, {}) if result["evidence_valid"] else {}
    basic_path = Path(report.get("basic_report_path", ""))
    result["basic_evidence_valid"] = (
        bool(report.get("basic_report_sha256"))
        and basic_path.is_file()
        and file_sha256(basic_path) == report["basic_report_sha256"]
    )
    result["current"] = (
        result["current"]
        and result["evidence_valid"]
        and result["html_evidence_valid"]
        and result["basic_evidence_valid"]
    )
    return result


def _require_final_quality(directory, request):
    from ..runtime import _read_json
    from ..source import file_sha256

    evidence = _read_json(_final_evidence_path(request, directory.name), {})
    if (
        not evidence.get("accepted")
        or evidence.get("snapshot_id") != request["snapshot"]["snapshot_id"]
        or evidence.get("content_version") != request["content_version"]
        or file_sha256(Path(evidence["report_path"])) != evidence["report_sha256"]
        or not Path(evidence["report_path"]).with_suffix(".html").is_file()
        or file_sha256(Path(evidence["report_path"]).with_suffix(".html")) != evidence.get("report_html_sha256")
    ):
        raise WorkflowError("当前快照尚未通过最终数据与标注质检，不能进入转换")
    report = _read_json(Path(evidence["report_path"]), {})
    basic_path = Path(report.get("basic_report_path", ""))
    if not basic_path.is_file() or file_sha256(basic_path) != report.get("basic_report_sha256"):
        raise WorkflowError("最终质检引用的基础检查报告缺失或已变化，不能继续流转")
    return evidence


def _read_step(directory, stage):
    from ..runtime import _read_json

    result = _read_json(directory / "steps" / f"{stage}.json", {})
    if result.get("stage") != stage or result.get("status") != "passed" or not isinstance(result.get("details"), dict):
        raise WorkflowError(f"{BUSINESS_LABELS[stage]}缺少有效结果，不能把进程退出当作验证成功")
    return result


def _validated_output(directory, request):
    from ..dataset import dataset_fingerprint
    from ..quality import RULES
    from ..runtime import _atomic_json, _read_json
    from ..source import file_sha256

    snapshot = request["snapshot"]
    final_evidence = _require_final_quality(directory, request)
    expected_episodes, expected_rows = len(snapshot["episodes"]), sum(e["row_count"] for e in snapshot["episodes"])
    official = _read_step(directory, "official_verify")
    details = official["details"]
    source_kind = request["source"]["kind"]
    camera_count = len(request["source"].get("cameras") or [request["source"].get("camera", "camera")])
    expected_samples = (
        3 * expected_episodes * camera_count
        if source_kind in {MATCHING_SOURCE_KIND, "lerobot_v21"}
        else 3 * expected_episodes
    )
    if (
        details.get("format_version") != "v3.0"
        or details.get("checked_numeric_frames") != expected_rows
        or details.get("sample_count") != expected_samples
        or details.get("batch_size") != 2
        or details.get("offline") is not True
        or details.get("snapshot_id") != snapshot["snapshot_id"]
    ):
        raise WorkflowError("官方验证证据缺少全量数值、每任务首中末帧或离线批量加载")
    if source_kind == "hdf5":
        if details.get("source_numeric_consistency_rechecked") is not True:
            raise WorkflowError("HDF5 官方验证缺少源数值一致性重核")
        source_sha = file_sha256(Path(request["source"]["hdf5_path"]))
        if official.get("input_sha256") != source_sha or details.get("source_sha256") != source_sha:
            raise WorkflowError("官方验证所对应的源文件哈希不一致")
    elif source_kind == MATCHING_SOURCE_KIND:
        if details.get("output_loader_consistency_checked") is not True:
            raise WorkflowError("Matching Cable 官方验证缺少输出与官方加载器一致性检查")
        if details.get("source_numeric_consistency_rechecked") is not False:
            raise WorkflowError("Matching Cable 官方验证不应声称重新核对了源 HDF5")
        if details.get("source_fingerprint") != request["source"].get("input_fingerprint"):
            raise WorkflowError("Matching Cable 官方验证所对应的源指纹不一致")
        strategy = details.get("conversion_strategy") or {}
        if strategy:
            if strategy.get("source_numeric_consistency_rechecked") is not True:
                raise WorkflowError("Matching Cable 转换缺少源数值一致性证据")
            name = strategy.get("name")
            if name not in {"preview_video_reuse", "legacy_reencode"}:
                raise WorkflowError("Matching Cable 转换策略未知或未记录")
            if name == "preview_video_reuse":
                if strategy.get("preview_video_hashes_verified") is not True:
                    raise WorkflowError("Matching Cable 复用视频哈希未核验")
                if strategy.get("preview_data_hashes_verified") is not True:
                    raise WorkflowError("Matching Cable 复用数值 parquet 哈希未核验")
                if strategy.get("video_files_reused") != expected_episodes * camera_count:
                    raise WorkflowError("Matching Cable 复用视频数量与候选集不一致")
            format_write = _read_step(directory, "format_write")["details"]
            if format_write.get("strategy") != name:
                raise WorkflowError("Matching Cable format_write 与官方验证记录的策略不一致")
            if format_write.get("source_numeric_consistency_rechecked") is not True:
                raise WorkflowError("Matching Cable format_write 缺少源数值一致性证据")
            if format_write.get("source_fingerprint") != request["source"].get("input_fingerprint"):
                raise WorkflowError("Matching Cable format_write 绑定的源指纹不一致")
        details = {
            **details,
            "manifest_sha256": file_sha256(Path(request["output_path"]) / "source_manifest.json"),
            "source_repo": request["source"].get("repo_id"),
            "source_revision": request["source"].get("revision"),
        }
        _atomic_json(directory / "steps" / "official_verify.json", {**official, "details": details})
    else:
        if details.get("output_numeric_frames_checked") != expected_rows:
            raise WorkflowError("SO-100 官方验证未核对全量数值帧数")
        # 把来源版本与 manifest 哈希补进 details，便于后续交付包沿用。
        if source_kind == "aloha" and details.get("camera_features") != request["source"].get("cameras"):
            raise WorkflowError("ALOHA official verification must cover every declared camera feature")
        details = {
            **details,
            "manifest_sha256": file_sha256(Path(request["output_path"]) / "source_manifest.json"),
            "source_repo": details.get("source_repo") or request["source"].get("repo_id"),
            "source_revision": details.get("source_revision") or request["source"].get("revision"),
        }
        _atomic_json(directory / "steps" / "official_verify.json", {**official, "details": details})
    quality = _read_step(directory, "output_quality")["details"]
    if quality.get("workbench_official_frames_matched") != expected_episodes * 3 * camera_count:
        raise WorkflowError("工作台与官方加载器的任务视频偏移交叉验证不完整")
    report_path = Path(quality["report_path"])
    report = _read_json(report_path)
    summary = report["summary"]
    episodes = report.get("episodes", [])
    if (
        len(episodes) != expected_episodes
        or summary.get("row_count") != expected_rows
        or summary.get("issue_count") != 0
        or summary.get("coverage_total") != expected_episodes * len(RULES)
        or summary.get("coverage_performed") != summary["coverage_total"]
        or any(e.get("status") != "passed" or {c["rule"] for c in e["coverage"]} != set(RULES) for e in episodes)
    ):
        raise WorkflowError("输出质检未完整通过或数量与审核候选集不一致")
    fingerprint = dataset_fingerprint(Path(request["output_path"]))
    if report["input_fingerprint"] != fingerprint or report.get("run_id") != directory.name:
        raise WorkflowError("转换输出在质检后发生变化或报告绑定错误")
    matching_numeric = bool((details.get("conversion_strategy") or {}).get("source_numeric_consistency_rechecked"))
    return {
        "official_loader_passed": True,
        "numeric_consistency_passed": True,
        "source_numeric": source_kind != MATCHING_SOURCE_KIND or matching_numeric,
        "source_numeric_scope": (
            "official_verify"
            if source_kind != MATCHING_SOURCE_KIND
            else "format_write"
            if matching_numeric
            else None
        ),
        "episode_count": expected_episodes,
        "row_count": expected_rows,
        "snapshot_id": snapshot["snapshot_id"],
        "format_version": "v3.0",
        "output_fingerprint": fingerprint,
        "final_quality_required": True,
        "final_quality_sha256": final_evidence["report_sha256"],
        "official_evidence_sha256": file_sha256(directory / "steps/official_verify.json"),
        "report_sha256": file_sha256(report_path),
        "quality_report_path": str(report_path),
        "source_kind": source_kind,
    }


def _validate_archive(directory, request):
    from ..delivery import _validate_payload
    from ..source import file_sha256

    verified = _read_step(directory, "verify")["details"]
    official = _read_step(directory, "archive_verify")["details"]
    if verified.get("manifest_verified") is not True:
        raise WorkflowError("交付包清单与文件校验尚未通过")
    count, rows = verified["episode_count"], verified["row_count"]
    camera_count = len(request.get("source", {}).get("cameras") or [request.get("source", {}).get("camera", "camera")])
    if (
        official.get("format_version") != "v3.0"
        or official.get("episode_count") != count
        or official.get("row_count") != rows
        or official.get("sample_count") != count * 3 * camera_count
        or official.get("offline") is not True
        or official.get("batch_size") != 2
    ):
        raise WorkflowError("交付包官方加载证据不完整或数量不一致")
    if request.get("snapshot") and official.get("snapshot_id") != request["snapshot"]["snapshot_id"]:
        raise WorkflowError("交付包官方加载证据的业务快照不一致")
    actual = file_sha256(Path(verified["zip_path"]))
    if actual != verified["zip_sha256"]:
        raise WorkflowError("交付 ZIP 在验证后发生变化，不能登记")
    if request.get("snapshot"):
        episodes = request["snapshot"]["episodes"]
        if count != len(episodes) or rows != sum(e["row_count"] for e in episodes):
            raise WorkflowError("交付包数量与冻结的审核候选集不一致")
    _validate_payload(Path(verified["unpacked_path"]), request.get("snapshot", {}).get("snapshot_id"))
    return verified


def _evidence_hashes(directory, operation, registration_stage="registration", request=None, request_path=None):
    from ..source import file_sha256

    request_path = Path(request_path) if request_path else directory / "request.json"
    records = {request_path.relative_to(directory).as_posix(): file_sha256(request_path)}
    for stage in business_stages(operation, request):
        if stage == registration_stage:
            break
        if stage in {"registration", "import_registration", "conversion_registration"}:
            continue
        _read_step(directory, stage)
        path = directory / "steps" / f"{stage}.json"
        records[path.relative_to(directory).as_posix()] = file_sha256(path)
    for path in (directory / "reports").glob("*"):
        if path.is_file():
            records[path.relative_to(directory).as_posix()] = file_sha256(path)
    return records
