"""Business run coordination, registration reconciliation, and stage CLI."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import sys

from robodata_business import ConflictError, WorkflowError

from ..config import RULE_VERSION
from .constants import (
    BUSINESS_LABELS,
    MATCHING_SOURCE_KIND,
    _aloha_worker_path,
    _lerobot_v21_worker_path,
    _matching_worker_path,
    _so100_worker_path,
    business_stages,
    get_store,
)
from .requests import _snapshot_digest
from .validation import (
    _assert_frozen_batch,
    _evidence_hashes,
    _final_quality,
    _read_step,
    _register_final_quality,
    _require_final_quality,
    _validate_archive,
    _validated_output,
    validate_quality_report,
)


def registration_operation_of(run_dir: Path) -> str | None:
    """与 _register 完全同口径解析待恢复登记的业务操作。

    历史 / 手工修复的 registration.json 可能没有 registration_operation 字段，
    此时必须回退到 request.json 的 operation；破坏性确认门禁若只看显式字段，
    这类旧记录就能无声绕过。此函数只读，不产生任何回写。
    """
    from ..runtime import _read_json

    pending = _read_json(run_dir / "registration.json", {})
    if pending.get("registration_operation"):
        return pending["registration_operation"]
    try:
        request = _read_json(Path(pending.get("request_path", run_dir / "request.json")))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return request.get("operation") if isinstance(request, dict) else None


def _register(directory):
    from ..importing import verify_managed_source
    from ..runtime import _atomic_json, _read_json, utc_now

    pending = _read_json(directory / "registration.json", {})
    request = _read_json(Path(pending.get("request_path", directory / "request.json")))
    store = get_store(request["business_root"])
    operation = request["operation"]
    registration_stage = pending.get("stage", "registration")
    expected = pending.get("evidence_sha256")
    if not expected or expected != _evidence_hashes(
        directory, operation, registration_stage, request, pending.get("request_path")
    ):
        raise WorkflowError("登记证据不完整或处理产物证据已变化，请保留该运行排查")
    registration_operation = registration_operation_of(directory) or operation
    registry = None
    if registration_operation == "import":
        details = _read_step(directory, "inventory")["details"]
        verify_managed_source(details["source"])
        state = store.create_batch(details["label"], details["source"], details["episodes"], run_id=directory.name)
    else:
        verify_managed_source(request["source"])
        state = store.get_batch(request["batch_id"])
        if registration_operation == "quality":
            details = _read_step(directory, "quality")["details"]
            report = _read_json(Path(details["report_path"]))
            validate_quality_report(state, report, request, directory.name)
            state = store.apply_quality_report(
                state["batch_id"],
                report,
                run_id=directory.name,
                expected_revision=request["expected_revision"],
                snapshot_id=request["snapshot_id"],
            )
        elif registration_operation == "conversion":
            validation = _validated_output(directory, request)
            state = store.register_verified_output(
                state["batch_id"],
                request["snapshot"],
                run_id=directory.name,
                artifact_path=request["output_path"],
                validation=validation,
                expected_revision=request["expected_revision"],
            )
        elif registration_operation == "delivery":
            verified = _validate_archive(directory, request)
            card_path = Path(verified["dataset_path"]) / "dataset_card.json"
            if card_path.is_file():
                from ..registry import register_card_file

                registry = register_card_file(
                    card_path,
                    root=store.root,
                    zip_path=Path(verified["zip_path"]),
                    artifact_path=Path(request["snapshot"]["artifact_path"]),
                )
            else:
                registry = {"status": "skipped_no_card"}
            state = store.register_delivery(
                state["batch_id"],
                request["snapshot"]["output_id"],
                snapshot_id=request["snapshot"]["snapshot_id"],
                zip_path=verified["zip_path"],
                zip_sha256=verified["zip_sha256"],
                packaging_run_id=directory.name,
                archive_verified=True,
                expected_revision=request["expected_revision"],
            )
        else:
            raise WorkflowError("此操作无需业务回写")
    result = {
        **pending,
        "status": "registered",
        "batch_id": state["batch_id"],
        "run_id": directory.name,
        "revision": state["revision"],
        "message": "处理证据与业务版本已核对，结果已登记",
        "updated_at": utc_now(),
    }
    if registry is not None:
        result["registry"] = registry
    _atomic_json(directory / "registration.json", result)
    _atomic_json(directory / "registrations" / f"{registration_stage}.json", result)
    return result


def reconcile_run(run_id, runs_root=None, *, force=False):
    """Retry only a pending completed artifact registration, without rerunning work.

    force=True 仅由用户显式点击「恢复登记」时传入；失败记录默认不再自动重试，
    避免读路径或轮询把同一份过期证据反复回写。
    """
    from .. import ui_runs
    from ..runtime import (
        ACTIVE_STATUSES,
        _atomic_json,
        _event,
        _read_json,
        _run_dir,
        _save_state,
        _set_node,
        _startup_guard,
        get_run,
        utc_now,
    )

    # 与 /api/runs 使用同一运行根目录，避免环境变量生效时读到默认目录。
    root = runs_root or ui_runs.runs_root()
    directory = _run_dir(run_id, root)
    # 终态读是非常高频的路径（SSE 重连、轮询、列表）：已登记的运行直接在锁外返回，
    # 既避免无谓的锁竞争，也保证「读不会改写业务状态」。
    registration = _read_json(directory / "registration.json", {})
    if registration.get("status") in {"registered", "stale"}:
        return registration
    attempts = int(registration.get("recovery_attempts") or 0)
    # 硬上限连 force 也不能绕过：避免用户反复点击把同一份过期证据无限重放。
    if attempts >= 3:
        return registration
    if not force and registration.get("status") == "failed":
        return registration  # 失败登记只在用户显式要求时重试，杜绝后台静默重放
    with _startup_guard(directory.parent):
        # 判断「后台是否仍在运行」必须看磁盘原始状态，不能用会被 get_run
        # 派生覆盖的视图；否则恢复登记可能提前打断一个还活着的协调进程。
        raw = _read_json(directory / "state.json", {})
        if raw.get("status") in ACTIVE_STATUSES:
            raise WorkflowError("后台仍在运行，请等待结果回写")
        state = get_run(run_id, root, mark_interrupted=False)
        registration = _read_json(directory / "registration.json", {})
        if registration.get("status") in {"registered", "stale"}:
            return registration
        if registration.get("status") not in {"pending", "failed"}:
            raise WorkflowError("本次运行尚未产生可恢复登记的完整处理产物")
        try:
            result = _register(directory)
            recovered_stage = registration.get("stage", "registration")
            _atomic_json(
                directory / "steps" / f"{recovered_stage}.json",
                {"stage": recovered_stage, "status": "passed", "details": result},
            )
            for node in state["nodes"]:
                if node["node_id"] == recovered_stage:
                    _set_node(node, "completed", "已核对保留证据并恢复业务登记", evidence=result)
                elif node["status"] == "pending":
                    _set_node(node, "skipped", "协调器中断后未执行此步骤；本次仅恢复已完成产物的登记")
            state.update(
                batch_id=result["batch_id"],
                status="completed",
                completed_at=utc_now(),
                message="已核对保留的处理证据并恢复业务登记；中断时尚未执行的步骤须重新运行",
            )
        except ConflictError as exc:
            result = {
                **registration,
                "status": "stale",
                "message": str(exc),
                "recovery_attempts": attempts + 1,
            }
        except Exception as exc:
            result = {
                **registration,
                "status": "failed",
                "message": str(exc),
                "recovery_attempts": attempts + 1,
            }
        _atomic_json(directory / "registration.json", result)
        state["business_registration"] = result
        _event(
            directory,
            "registration",
            "reconciled",
            result["message"],
            level="INFO" if result["status"] == "registered" else "WARNING",
            registration_status=result["status"],
        )
        _save_state(directory, state)
        return result


def coordinate_business(directory, state):
    from ..conversion import CONVERSION_PYTHON, CONVERSION_WORKER
    from ..errors import error_details, explain_error
    from ..runtime import _atomic_json, _event, _identity, _node_for, _read_json, _save_state, _set_node, run_command_step

    request = state["request"]
    operation = request["operation"]
    root = Path(request["business_root"])
    request["managed_dir"] = str(root / "managed" / directory.name)
    if operation in {"conversion", "final_quality"} and request.get("auto_continue", True):
        request["output_path"] = str(root / "outputs" / directory.name / "staging")
        # SO-100 需要 v2.1 中间副本目录，与 staging 平行放置
        if request.get("source_kind") == "so100":
            request["v21_work_path"] = str(root / "outputs" / directory.name / "v21_work")
        _atomic_json(directory / "conversion_spec.json", request["snapshot"])
    _atomic_json(directory / "request.json", request)
    state["batch_id"] = request.get("batch_id")
    state["episode_total"] = len(request.get("snapshot", {}).get("episodes", request.get("inventory", [])))
    environment = {
        "HF_HUB_OFFLINE": "1",
        "HF_DATASETS_OFFLINE": "1",
        "ROBODATA_PARENT_PID": str(os.getpid()),
        "ROBODATA_PARENT_IDENTITY": _identity(os.getpid()),
    }
    stages = business_stages(operation, request)
    registration_stages = {"registration", "import_registration", "conversion_registration"}
    stage = stages[0]
    try:
        for stage in stages:
            (directory / "diagnostic.json").unlink(missing_ok=True)
            if stage in registration_stages:
                registration_operation = (
                    "import"
                    if stage == "import_registration"
                    else "conversion"
                    if stage == "conversion_registration"
                    else "quality"
                    if operation == "import"
                    else "delivery"
                    if operation == "final_quality"
                    else operation
                )
                evidence_request = directory / "requests" / f"{stage}.json"
                _atomic_json(evidence_request, request)
                pending = {
                    "status": "pending",
                    "run_id": directory.name,
                    "batch_id": request.get("batch_id"),
                    "stage": stage,
                    "registration_operation": registration_operation,
                    "request_path": str(evidence_request),
                    "operation": operation,
                    "message": "处理产物已保存，等待核对业务版本并登记",
                    "evidence_sha256": _evidence_hashes(directory, operation, stage, request, evidence_request),
                }
                _atomic_json(directory / "registration.json", pending)
                state["business_registration"] = pending
                state["artifacts"]["registration"] = str(directory / "registration.json")
            if stage in {"copy", "preview", "inventory", "quality"}:
                command = [sys.executable, "-m", "robodata.importing", "--stage", stage, "--run-dir", str(directory)]
            elif stage in {"source_verify", "output_quality", "final_quality", "final_registration", *registration_stages}:
                command = [sys.executable, "-m", "robodata.business", "--stage", stage, "--run-dir", str(directory)]
            elif stage in {"package", "verify"}:
                command = [sys.executable, "-m", "robodata.delivery", "--stage", stage, "--run-dir", str(directory)]
            elif stage == "archive_verify":
                unpacked = _read_step(directory, "verify")["details"]["dataset_path"]
                worker = (
                    _so100_worker_path()
                    if request.get("source_kind") == "so100"
                    else _aloha_worker_path()
                    if request.get("source_kind") == "aloha"
                    else _lerobot_v21_worker_path()
                    if request.get("source_kind") == "lerobot_v21"
                    else _matching_worker_path()
                    if request.get("source_kind") == MATCHING_SOURCE_KIND
                    else CONVERSION_WORKER
                )
                command = [str(CONVERSION_PYTHON), str(worker), "--stage", stage, "--output", unpacked, "--artifacts", str(directory)]
            else:
                _assert_frozen_batch(request)
                _require_final_quality(directory, request)
                worker = (
                    _so100_worker_path()
                    if request.get("source_kind") == "so100"
                    else _aloha_worker_path()
                    if request.get("source_kind") == "aloha"
                    else _lerobot_v21_worker_path()
                    if request.get("source_kind") == "lerobot_v21"
                    else _matching_worker_path()
                    if request.get("source_kind") == MATCHING_SOURCE_KIND
                    else CONVERSION_WORKER
                )
                command = [
                    str(CONVERSION_PYTHON),
                    str(worker),
                    "--stage",
                    stage,
                    "--input",
                    request["input_path"],
                    "--output",
                    request["output_path"],
                    "--artifacts",
                    str(directory),
                    "--spec",
                    str(directory / "conversion_spec.json"),
                ]
                if request["source"].get("test_label"):
                    command.extend(["--test-mode", request["source"]["test_label"]])
                if stage in {"metadata_upgrade", "format_write"} and request.get("source_kind") == "so100":
                    # SO-100 worker 两个阶段都需要 v2.1 中间副本目录
                    command.extend(["--work", request["v21_work_path"]])
            success = run_command_step(
                directory,
                state,
                stage,
                command,
                timeout=request["timeouts"].get(stage, request["timeouts"]["default"]),
                env_overrides=environment,
            )
            if stage in registration_stages:
                state["business_registration"] = _read_json(directory / "registration.json", pending)
            if not success:
                node = _node_for(state, stage)
                diagnostic = _read_json(directory / "diagnostic.json", {})
                if diagnostic:
                    node.update(diagnostics=diagnostic, input_path=diagnostic.get("file") or diagnostic.get("input_path"))
                    node["message"] = diagnostic.get("message_zh", node["message"])
                    _event(directory, stage, "diagnostic", node["message"], level="ERROR", diagnostics=diagnostic)
                state.update(status="failed", message=f"{BUSINESS_LABELS[stage]}未完成；此前产物和日志已保留。{node['message']}")
                return
            step = _read_step(directory, stage)
            node = _node_for(state, stage)
            node.update(evidence=step["details"], artifact_path=str(directory / "steps" / f"{stage}.json"))
            state["artifacts"][stage] = node["artifact_path"]
            if stage in {"quality", "final_quality", "output_quality"}:
                report_path = Path(step["details"]["report_path"])
                report = _read_json(report_path)
                state.update(report_path=str(report_path), summary=report["summary"], result_digest=report["result_digest"])
                state["artifacts"].update(json=str(report_path), html=str(report_path.with_suffix(".html")))
                count = report["summary"].get("data_issue_count", 0)
                node.update(data_issue_count=count, message="检查完成，发现数据异常" if count else "检查完成")
                if stage == "final_quality":
                    node["outcome"] = report["outcome"]
                    state["final_quality_outcome"] = report["outcome"]
                    state["artifacts"]["final_quality_report"] = str(report_path)
                for issue in report.get("issues", []):
                    _event(
                        directory,
                        stage,
                        "issue",
                        issue["message"],
                        issue.get("episode_index"),
                        level=(
                            "WARNING"
                            if issue.get("category") == "data_issue"
                            else "ERROR"
                            if issue.get("category") == "load_failure"
                            else "INFO"
                        ),
                        row_index=issue.get("row_index"),
                        rule=issue.get("rule"),
                        source_node_id=issue.get("node_id"),
                        field=issue.get("field"),
                        input_path=issue.get("file") or issue.get("evidence", {}).get("file"),
                        evidence=issue.get("evidence", {}),
                    )
            if stage == "inventory":
                state["episode_total"] = len(step["details"]["episodes"])
            if stage in registration_stages:
                state["batch_id"] = step["details"]["batch_id"]
            if stage == "import_registration":
                batch = get_store(root).get_batch(state["batch_id"])
                from ..importing import verify_managed_source

                verify_managed_source(batch["source"])
                if all(e["quality"]["status"] != "not_checked" for e in batch["episodes"]):
                    for remaining in state["nodes"]:
                        if remaining["status"] == "pending":
                            _set_node(remaining, "skipped", "相同输入已有基础检查，复用原批次且保留已有审核")
                    state.update(
                        status="completed",
                        episode_completed=len(batch["episodes"]),
                        message="相同输入已登记，已打开已有批次；保留既有筛选、审核和交付记录",
                    )
                    return
                request.update(
                    batch_id=batch["batch_id"],
                    expected_revision=batch["revision"],
                    content_version=batch["content_version"],
                    source=batch["source"],
                    source_kind=batch["source"]["kind"],
                    input_fingerprint=batch["source"]["input_fingerprint"],
                    inventory=[{"episode_index": e["episode_index"], "row_count": e["row_count"]} for e in batch["episodes"]],
                    rule_version="hdf5-preview-0.4.0" if batch["source"]["kind"] == "hdf5" else RULE_VERSION,
                )
                request["snapshot_id"] = _snapshot_digest(
                    {k: request[k] for k in ("batch_id", "content_version", "input_fingerprint", "inventory", "rule_version")}
                )
                _atomic_json(directory / "request.json", request)
            if stage == "final_registration" and not step["details"]["accepted"]:
                for remaining in state["nodes"]:
                    if remaining["status"] == "pending":
                        _set_node(remaining, "skipped", "最终数据与标注质检不通过，等待修改并重新审核")
                state.update(
                    status="completed",
                    outcome="rejected",
                    episode_completed=state["episode_total"],
                    message="最终质检执行完成但未通过，问题报告已保存；转换和交付未启动",
                )
                return
            if stage == "conversion_registration":
                batch = get_store(root).get_batch(state["batch_id"])
                if batch["content_version"] != request["content_version"]:
                    raise ConflictError("转换登记后业务版本已变化，不能继续打包")
                output = next(o for o in batch["outputs"] if o["run_id"] == directory.name)
                request.update(
                    expected_revision=batch["revision"],
                    snapshot=get_store(root).delivery_spec(batch["batch_id"], output["output_id"]),
                )
                _atomic_json(directory / "request.json", request)
            if stage == "verify":
                state["artifacts"]["zip"] = step["details"]["zip_path"]
            _event(directory, stage, "evidence", "节点证据已保存", evidence=step["details"])
            _save_state(directory, state)
        if operation == "verify_delivery":
            _validate_archive(directory, request)
        message = (
            "导入及基础清洗检查已完成，等待人工筛选与标注审核"
            if operation == "import"
            else "业务处理已完成，真实处理证据与记录均已保存"
        )
        state.update(status="completed", outcome="passed", episode_completed=state["episode_total"], message=message)
    except Exception as exc:
        diagnostic = error_details(exc, include_traceback=True)
        _set_node(_node_for(state, stage), "failed", explain_error(exc, BUSINESS_LABELS[stage]), diagnostics=diagnostic)
        state.update(status="failed", message=explain_error(exc, BUSINESS_LABELS[stage]))
        _event(directory, stage, "failed", state["message"], level="ERROR", diagnostics=diagnostic)
    finally:
        _save_state(directory, state)


def _output_quality(directory, request):
    from ..dataset import load_episode
    from ..quality import RULES, run_batch
    from ..reports import write_report
    from ..video import episode_camera, read_video_frame

    expected = request["snapshot"]["episodes"]
    report = run_batch(
        Path(request["output_path"]),
        episode_indices=[e["output_episode_index"] for e in expected],
        source_kind="converted_public",
    )
    report["run_id"] = directory.name
    summary = report["summary"]
    paths = write_report(report, directory / "reports")
    if (
        summary["episode_count"] != len(expected)
        or summary["row_count"] != sum(e["row_count"] for e in expected)
        or summary["issue_count"]
        or summary["coverage_performed"] != len(expected) * len(RULES)
    ):
        raise WorkflowError("输出质检未完整通过，不能登记为验证通过的产物")
    official = _read_step(directory, "official_verify")["details"]
    samples = official.get("samples", [])
    cameras = request["source"].get("cameras") or [request["source"].get("camera", "camera")]
    expected_positions = {
        (e["output_episode_index"], row, camera)
        for e in expected
        for row in (0, e["row_count"] // 2, e["row_count"] - 1)
        for camera in cameras
    }
    if {(s["episode"], s["row"], s.get("camera", cameras[0])) for s in samples} != expected_positions:
        raise WorkflowError("官方视频抽查未覆盖候选集中每条任务的首、中、末位置")
    for sample in samples:
        episode = load_episode(Path(request["output_path"]), sample["episode"])
        row = episode.table.iloc[sample["row"]]
        camera = sample.get("camera", cameras[0])
        selected = episode_camera(episode, camera)
        frame = read_video_frame(selected.video_path, float(row["timestamp"]) + selected.video_start_time)
        if (
            int(row["index"]) != sample["global_index"]
            or hashlib.sha256(frame["image"].tobytes()).hexdigest() != sample["decoded_image_sha256"]
        ):
            raise WorkflowError(
                f"Episode {sample['episode']} row {sample['row']} camera {camera}: workbench and official image/index differ"
            )
    return {
        "report_path": str(paths["json"]),
        "fingerprint": report["input_fingerprint"],
        "summary": summary,
        "workbench_official_frames_matched": len(samples),
    }


def main():
    from ..errors import error_details, explain_error
    from ..runtime import _atomic_json, _read_json

    parser = argparse.ArgumentParser(description="受监督的业务结果处理节点")
    parser.add_argument(
        "--stage",
        choices=[
            "source_verify",
            "output_quality",
            "registration",
            "import_registration",
            "conversion_registration",
            "final_quality",
            "final_registration",
        ],
        required=True,
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    directory = args.run_dir.resolve()
    request = _read_json(directory / "request.json")
    try:
        if args.stage in {"registration", "import_registration", "conversion_registration"}:
            details = _register(directory)
        elif args.stage == "final_quality":
            details = _final_quality(directory, request)
        elif args.stage == "final_registration":
            details = _register_final_quality(directory, request)
        elif args.stage == "source_verify":
            from ..importing import verify_managed_source

            details = {"input_fingerprint": verify_managed_source(request["source"])}
        else:
            details = _output_quality(directory, request)
        _atomic_json(directory / "steps" / f"{args.stage}.json", {"stage": args.stage, "status": "passed", "details": details})
        return 0
    except Exception as exc:
        diagnostic = {
            "stage": args.stage,
            "message_zh": explain_error(exc, BUSINESS_LABELS[args.stage]),
            "input_path": request.get("input_path"),
            **error_details(exc, include_traceback=True),
        }
        _atomic_json(directory / "diagnostic.json", diagnostic)
        if args.stage in {"registration", "import_registration", "conversion_registration"}:
            prior = _read_json(directory / "registration.json", {})
            _atomic_json(
                directory / "registration.json",
                {**prior, "status": "stale" if isinstance(exc, ConflictError) else "failed", "message": str(exc)},
            )
        _atomic_json(
            directory / "steps" / f"{args.stage}.json",
            {"stage": args.stage, "status": "failed", "diagnostic": diagnostic},
        )
        return 1
