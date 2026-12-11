"""Worker process, node supervision, and run coordinator extracted from robodata.runtime."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from typing import Any


class Progress:
    """Worker-local checkpoint writer. All data saved before stage completion event."""

    def __init__(self, directory: Path, index=None):
        self.directory, self.index = directory, index
        self.nodes = {}
        self.current = None

    def __call__(self, stage: str, event: str, details: dict | None = None):
        from . import runtime as rt

        details = details or {}
        node = self.nodes.setdefault(stage, rt._node(stage, self.index))
        status = "running" if event == "started" else event
        result = details.get("result")
        if result is not None and event != "started":
            rt._atomic_json(self.directory / "checkpoints" / f"episode_{self.index}.json", result)
        count = sum(i["category"] == "data_issue" for i in (result or {}).get("issues", []))
        previous = sum(n.get("data_issue_count", 0) for name, n in self.nodes.items() if name != stage)
        count = max(0, count - previous)
        message = details.get("message") or (
            "开始执行" if status == "running" else
            "检查完成，发现数据异常" if count else "节点已完成"
        )
        clean_details = {k: v for k, v in details.items() if k != "result"}
        clean_details.pop("message", None)
        rt._set_node(node, status, message, data_issue_count=count, **clean_details)
        self.current = stage if status == "running" else None
        rt._atomic_json(self.directory / "progress.json", {"nodes": list(self.nodes.values()), "current": self.current})
        rt._event(
            self.directory, stage, event, message, self.index,
            level="ERROR" if status in {"failed", "timed_out"} else "WARNING" if count else "INFO",
            **clean_details,
        )
        if event == "completed" and result:
            for item in result.get("issues", []):
                if item.get("node_id") == stage:
                    rt._event(
                        self.directory, stage, "issue", item["message"], self.index,
                        level="WARNING" if item["category"] == "data_issue" else "INFO",
                        row_index=item.get("row_index"), rule=item["rule"], evidence=item.get("evidence", {}),
                    )


def _parent_watchdog(pid, identity):
    from . import runtime as rt

    while True:
        time.sleep(0.25)
        if not rt._alive(pid, identity):
            os._exit(143)


def _worker(directory: Path, operation: str, index=None) -> int:
    from . import runtime as rt
    from .dataset import load_episode, load_metadata
    from .errors import error_details, explain_error
    from .quality import assemble_report, failed_episode, prepare_batch, run_checks
    from .reports import write_report

    request = rt._read_json(directory / "request.json")
    state = rt._read_json(directory / "state.json")
    threading.Thread(
        target=_parent_watchdog,
        args=(state["coordinator_pid"], state["coordinator_identity"]),
        daemon=True,
    ).start()
    progress = Progress(directory, index)
    stage = {"prepare": "input_validation", "report": "report"}.get(operation, "table_read")
    try:
        if operation == "prepare":
            progress(stage, "started", {"input_path": request["data_root"]})
            load_metadata(Path(request["data_root"]))
            context = prepare_batch(
                Path(request["data_root"]), request["episode_indices"], request["params"],
                request["check_video"], request["source_kind"],
            )
            rt._atomic_json(directory / "context.json", context)
            progress(stage, "completed")
        elif operation == "episode":
            progress(stage, "started", {"input_path": request["data_root"]})
            episode = load_episode(Path(request["data_root"]), index)
            checkpoint = {
                "episode_index": index, "row_count": len(episode.table),
                "expected_length": episode.expected_length, "issues": [], "coverage": [],
                "video": {"status": "not_checked"}, "status": "incomplete",
            }
            progress(stage, "completed", {"result": checkpoint, "input_path": str(episode.data_path)})

            def callback(name, event, details):
                nonlocal stage
                stage = name
                progress(name, event, details)
                if name == "video_decode" and event == "started" and index == 0 and request["execution_demo"] == "video_timeout":
                    rt._event(directory, name, "injected_wait", "人为运行故障演示：主动等待以触发超时，不代表原始视频损坏", index, level="WARNING")
                    time.sleep(30)

            result = run_checks(episode, request["params"], request["check_video"], callback)
            rt._atomic_json(directory / "results" / f"episode_{index}.json", result)
        elif operation == "report":
            progress(stage, "started")
            context = rt._read_json(directory / "context.json")
            episodes = [rt._read_json(directory / "results" / f"episode_{i}.json") for i in request["episode_indices"]]
            elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"])).total_seconds()
            report = assemble_report(context, episodes, elapsed)
            report["run_id"] = directory.name
            report["execution"] = {"nodes": state["nodes"], "events_path": "events.jsonl", "execution_demo": request["execution_demo"]}
            report_node = next(n for n in report["execution"]["nodes"] if n["node_id"] == "report")
            rt._set_node(report_node, "completed", "本报告已生成；最终发布状态以运行记录为准")
            paths = write_report(report, directory / "reports")
            if request.get("output_dir"):
                destination = Path(request["output_dir"])
                destination.mkdir(parents=True, exist_ok=True)
                for path in paths.values():
                    if path.resolve().parent != destination.resolve():
                        shutil.copy2(path, destination / path.name)
            rt._atomic_json(directory / "artifacts.json", {key: str(path) for key, path in paths.items()})
            progress(stage, "completed")
        else:
            raise ValueError("未知后台工作类型")
        return 0
    except Exception as exc:
        diagnostics = error_details(exc, include_traceback=True)
        message = explain_error(exc, rt.NODE_LABELS.get(stage, stage))
        progress(stage, "failed", {"message": message, "diagnostics": diagnostics})
        if operation == "episode":
            result = failed_episode(index, exc, stage, rt._read_json(directory / "checkpoints" / f"episode_{index}.json"))
            rt._atomic_json(directory / "results" / f"episode_{index}.json", result)
        return 1


def _finalize_supervise_result(
    directory: Path,
    state: dict,
    *,
    operation: str,
    stage: str,
    index: Any,
    fixed_stage: str | None,
    output_name: str,
    process: Any,
    failure_status: str | None,
) -> bool:
    from . import runtime as rt

    failure_message = None
    expected_artifact = {
        "prepare": directory / "context.json",
        "episode": directory / "results" / f"episode_{index}.json",
        "report": directory / "artifacts.json",
    }.get(operation)
    if not fixed_stage and failure_status is None and expected_artifact and not expected_artifact.is_file():
        failure_status = "failed"
        failure_message = "工作进程已退出，但没有保存本阶段结果；已保留此前检查并记录为执行失败"
    if fixed_stage and failure_status is None:
        node = rt._node_for(state, fixed_stage, index)
        if node["status"] == "running":
            rt._set_node(node, "completed", "外部工作进程执行完成")
            rt._event(directory, fixed_stage, "completed", node["message"], index)
    state.update(worker_pid=None, worker_identity=None)
    if failure_status:
        node = rt._node_for(state, stage, index)
        if node["status"] not in {"failed", "timed_out"}:
            message = failure_message or f"工作进程意外退出（退出码 {process.returncode}），请查看节点诊断日志"
            rt._set_node(node, "failed", message, exit_code=process.returncode)
            rt._event(
                directory, stage, "failed", message, index, level="ERROR",
                exit_code=process.returncode, stderr_path=str(directory / f"{output_name}.stderr.log"),
            )
        if index is not None:
            from .quality import failed_episode
            result_path = directory / "results" / f"episode_{index}.json"
            if not result_path.is_file():
                checkpoint = rt._read_json(directory / "checkpoints" / f"episode_{index}.json")
                exc = TimeoutError(node["message"]) if failure_status == "timed_out" else RuntimeError(node["message"])
                rt._atomic_json(result_path, failed_episode(index, exc, stage, checkpoint, node["message"]))
    for node in state["nodes"]:
        if node["episode_index"] == index and node["status"] == "pending" and index is not None:
            rt._set_node(node, "skipped", "前置节点未完成，未执行")
            rt._event(directory, node["node_id"], "skipped", node["message"], index)
    rt._save_state(directory, state)
    return failure_status is None


def _supervise(
    directory: Path,
    state: dict,
    operation: str,
    index=None,
    command: list[str] | None = None,
    fixed_stage: str | None = None,
    env_overrides: dict | None = None,
) -> bool:
    """Run one process, track checkpoint transitions, enforce current-node deadline."""
    from . import runtime as rt

    progress_path = directory / "progress.json"
    progress_path.unlink(missing_ok=True)
    stage = fixed_stage or {"prepare": "input_validation", "report": "report"}.get(operation, "table_read")
    command = command or [
        sys.executable, "-m", "robodata.runtime", "--worker", operation,
        "--directory", str(directory), *(["--index", str(index)] if index is not None else []),
    ]
    output_name = f"{operation}_{index}" if index is not None else operation
    initial = rt._node_for(state, stage, index)
    rt._set_node(initial, "running", "正在启动工作进程")
    rt._event(directory, stage, "process_starting", "正在启动受监督的工作进程", index)
    with rt._ProcessTree() as process_tree:
        with (directory / f"{output_name}.stdout.log").open("ab") as out, (directory / f"{output_name}.stderr.log").open("ab") as err:
            process = rt._spawn(command, out, err, env_overrides=env_overrides)
        process_tree.attach(process)
        state.update(worker_pid=process.pid, worker_identity=rt._identity(process.pid))
        start = time.monotonic()
        last_key = None
        failure_status = None
        rt._save_state(directory, state)
        while True:
            progress = rt._read_json(progress_path, {})
            for update in progress.get("nodes", []):
                rt._node_for(state, update["node_id"], update["episode_index"]).update(update)
            failed_nodes = [n for n in progress.get("nodes", []) if n["status"] == "failed"]
            if failed_nodes:
                stage = failed_nodes[-1]["node_id"]
            running = [n for n in state["nodes"] if n["status"] == "running"]
            if running:
                stage = running[-1]["node_id"]
                key = (stage, running[-1]["started_at"])
                if key != last_key:
                    last_key, start = key, time.monotonic()
            exit_code = process.poll()
            if exit_code is not None:
                failure_status = "failed" if exit_code else None
                break
            limit = state["request"]["timeouts"].get(stage, state["request"]["timeouts"]["default"])
            if stage == "video_decode" and index == 0 and state["request"]["execution_demo"] == "video_timeout":
                limit = min(limit, 1.0)
            if time.monotonic() - start > limit:
                process_tree.close()
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)
                failure_status = "timed_out"
                node = rt._node_for(state, stage, index)
                message = f"节点超过 {limit:g} 秒预算，工作进程已终止；保留已完成检查并继续后续任务"
                rt._set_node(node, "timed_out", message, worker_pid=process.pid, worker_terminated=True)
                rt._event(directory, stage, "timed_out", message, index, level="ERROR", worker_pid=process.pid, worker_terminated=True)
                break
            rt._save_state(directory, state)
            time.sleep(0.1)
        process.wait()
        if failure_status != "timed_out":
            for update in rt._read_json(progress_path, {}).get("nodes", []):
                rt._node_for(state, update["node_id"], update["episode_index"]).update(update)
        return _finalize_supervise_result(
            directory, state, operation=operation, stage=stage, index=index,
            fixed_stage=fixed_stage, output_name=output_name, process=process, failure_status=failure_status,
        )


def run_command_step(
    directory: Path,
    state: dict,
    stage: str,
    command: list[str],
    timeout: float | None = None,
    env_overrides: dict | None = None,
) -> bool:
    """Supervise one external-environment step using the same persisted run/logs."""
    from . import runtime as rt

    if not any(n["node_id"] == stage and n["episode_index"] is None for n in state["nodes"]):
        state["nodes"].append(rt._node(stage))
    if timeout is not None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("外部节点超时必须大于零")
        state["request"]["timeouts"][stage] = timeout
    return _supervise(directory, state, stage, command=command, fixed_stage=stage, env_overrides=env_overrides)


def coordinate(directory: Path) -> None:
    from . import runtime as rt
    from .errors import error_details, explain_error

    state = rt._read_json(directory / "state.json")
    state.update(
        status="running", coordinator_pid=os.getpid(),
        coordinator_identity=rt._identity(os.getpid()), message="后台运行中",
    )
    rt._atomic_json(directory.parent / ".active.lock", {"run_id": directory.name, "pid": os.getpid(), "identity": rt._identity(os.getpid())})
    rt._save_state(directory, state)
    try:
        if state["request"]["kind"] != "quality":
            from .conversion import coordinate_conversion
            coordinate_conversion(directory, state, _supervise)
            return
        if not _supervise(directory, state, "prepare"):
            state.update(status="failed", message="输入核验失败，未开始任务检查；请查看输入节点日志")
        else:
            context = rt._read_json(directory / "context.json")
            if state["request"]["episode_indices"] is None:
                state["request"]["episode_indices"] = context["indices"]
                state["episode_total"] = len(context["indices"])
                state["nodes"][1:1] = [rt._node(stage, index) for index in context["indices"] for stage in rt.EPISODE_NODES]
                rt._atomic_json(directory / "request.json", state["request"])
                rt._save_state(directory, state)
            for index in state["request"]["episode_indices"]:
                _supervise(directory, state, "episode", index)
                state["episode_completed"] += 1
                rt._save_state(directory, state)
            if _supervise(directory, state, "report"):
                artifacts = rt._read_json(directory / "artifacts.json", {})
                state.update(artifacts=artifacts, report_path=artifacts.get("json"))
                report = rt._read_json(Path(state["report_path"]))
                state["summary"] = report["summary"]
                state["result_digest"] = report["result_digest"]
                errors = any(n["status"] in {"failed", "timed_out", "interrupted"} for n in state["nodes"])
                state.update(
                    status="completed_with_errors" if errors else "completed",
                    message=(
                        "检查流程已完成，部分节点执行失败；已生成完整性说明和报告" if errors
                        else "检查流程已完成，发现数据异常" if report["summary"]["data_issue_count"]
                        else "检查流程已完成"
                    ),
                )
            else:
                state.update(status="failed", message="报告节点失败；此前的检查结果和日志保留在本次运行目录")
    except BaseException as exc:
        state.update(status="failed", message=explain_error(exc, "协调运行"), diagnostics=error_details(exc, include_traceback=True))
        rt._event(directory, "run", "failed", state["message"], level="ERROR", diagnostics=state["diagnostics"])
    finally:
        for node in state["nodes"]:
            if node["status"] == "pending":
                rt._set_node(node, "skipped", "前置步骤失败，未执行")
            elif node["status"] == "running":
                rt._set_node(node, "failed", "协调运行异常退出；参见运行诊断", diagnostics=state.get("diagnostics", {}))
        state["completed_at"] = rt.utc_now()
        rt._save_state(directory, state)
        rt._event(directory, "run", state["status"], state["message"], level="ERROR" if state["status"] == "failed" else "INFO")
        lock = directory.parent / ".active.lock"
        if rt._read_json(lock, {}).get("run_id") == directory.name:
            lock.unlink(missing_ok=True)
