"""Persistent local runs, supervised child processes, and append-only node events.

Only the coordinator writes state.json. Workers publish atomic progress/checkpoints;
the UI can disappear without owning process lifetime. No private data is sent anywhere.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config
from .config import DEFAULT_DATA_ROOT, runtime_home

DEFAULT_RUNS_ROOT = runtime_home() / "runs"
ACTIVE_STATUSES = frozenset({"queued", "running"})
TERMINAL_STATUSES = frozenset({"completed", "completed_with_errors", "failed", "interrupted"})
NODE_LABELS = {"input_validation": "输入核验", "table_read": "任务表读取",
               "table_checks": "表格质检", "video_decode": "视频解码",
               "video_checks": "视频帧数与时间对应检查", "report": "汇总报告"}
EPISODE_NODES = ("table_read", "table_checks", "video_decode", "video_checks")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        # A reader briefly holding the file on Windows must not break a run.
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.025)
    finally:
        temporary.unlink(missing_ok=True)


def _read_json(path: Path, default=None):
    # Windows may briefly deny readers while another process atomically replaces
    # a checkpoint. A transient sharing violation is not a failed run.
    for attempt in range(20):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.025)


def _root(runs_root=None) -> Path:
    if runs_root is not None:
        return Path(runs_root).expanduser().resolve()
    env_runs = os.environ.get("ROBODATA_RUNS_ROOT", "").strip()
    if env_runs:
        return Path(env_runs).expanduser().resolve()
    if not config.IS_SOURCE_CHECKOUT:
        return (config.runtime_home() / "runs").resolve()
    return Path(DEFAULT_RUNS_ROOT).resolve()


def _run_dir(run_id: str, runs_root=None) -> Path:
    if (not isinstance(run_id, str) or not run_id or Path(run_id).name != run_id
            or "/" in run_id or "\\" in run_id or run_id in {".", ".."}
            or run_id.startswith(".") or len(run_id) > 128):
        raise ValueError("运行编号无效")
    path = _root(runs_root) / run_id
    if path.parent != _root(runs_root):
        raise ValueError("运行编号不能越过运行目录")
    return path


def _identity(pid: int | None) -> str | None:
    """Creation identity avoids treating a recycled PID as the same coordinator."""
    if not pid or pid < 1:
        return None
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
        if not handle:
            return None
        try:
            if kernel.WaitForSingleObject(handle, 0) != 0x102:
                return None
            created, exited, kernel_time, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user)):
                return None
            return str((created.dwHighDateTime << 32) | created.dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["ps", "-o", "state=,lstart=", "-p", str(int(pid))],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode != 0:
                return None
            line = proc.stdout.strip()
            if not line:
                return None
            parts = line.split(None, 1)
            if not parts or "Z" in parts[0]:
                return None
            return parts[1].strip() if len(parts) > 1 else line
        except (OSError, subprocess.SubprocessError):
            return None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        parts = stat[stat.rfind(")") + 2:].split()
        return None if parts[0] == "Z" else parts[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def _alive(pid, identity=None) -> bool:
    current = _identity(pid)
    return current is not None and (identity is None or current == identity)


def _event(directory: Path, stage: str, event: str, message: str, episode_index=None,
           level="INFO", **details) -> None:
    record = {"run_id": directory.name, "timestamp": utc_now(), "episode_index": episode_index,
              "node_id": stage, "event": event, "level": level, "message": message, **details}
    line = (json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    descriptor = os.open(directory / "events.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, line)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _node(stage: str, episode_index=None) -> dict:
    return {"id": f"{episode_index}:{stage}" if episode_index is not None else stage,
            "node_id": stage, "label": NODE_LABELS.get(stage, stage), "episode_index": episode_index,
            "status": "pending", "started_at": None, "completed_at": None,
            "elapsed_seconds": 0, "message": "等待执行", "data_issue_count": 0}


def _set_node(node: dict, status: str, message: str, **details) -> None:
    now = utc_now()
    node.update(status=status, message=message, **details)
    if status == "running":
        node["started_at"] = now
    elif status != "pending":
        node["completed_at"] = now
        if node["started_at"]:
            node["elapsed_seconds"] = round((datetime.fromisoformat(now) - datetime.fromisoformat(node["started_at"])).total_seconds(), 4)


def _node_for(state: dict, stage: str, index=None) -> dict:
    return next(n for n in state["nodes"] if n["node_id"] == stage and n["episode_index"] == index)


def _save_state(directory: Path, state: dict) -> None:
    state["updated_at"] = utc_now()
    running = [n for n in state["nodes"] if n["status"] == "running"]
    state["current_node"] = running[-1]["id"] if running else None
    state["elapsed_seconds"] = round((datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"])).total_seconds(), 3)
    _atomic_json(directory / "state.json", state)


def _normalize_request(request: dict) -> dict:
    from .quality import normalize_params
    request = dict(request)
    kind = request.setdefault("kind", "quality")
    if kind not in {"quality", "conversion"}:
        raise ValueError("运行类型必须为 quality 或 conversion")
    default_data = DEFAULT_DATA_ROOT if config.IS_SOURCE_CHECKOUT else config.default_data_root()
    request["data_root"] = str(Path(request.get("data_root", default_data)).resolve())
    request["params"] = normalize_params(request.get("params"))
    indices = request.get("episode_indices") if kind == "quality" else []
    if indices is not None and kind == "quality" and (not indices or any(isinstance(i, bool) or not isinstance(i, int) or i < 0 for i in indices) or len(indices) != len(set(indices))):
        raise ValueError("任务编号必须是非空且不重复的非负整数列表")
    request["episode_indices"] = list(indices) if indices is not None else None
    request["check_video"] = bool(request.get("check_video", True))
    request.setdefault("source_kind", "original_public")
    defaults = {"default": 60.0, "video_decode": 120.0}
    if kind == "conversion":
        from .conversion import STAGE_TIMEOUTS
        defaults.update(STAGE_TIMEOUTS)
    limits = {**defaults, **request.get("timeouts", {})}
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in limits.values()):
        raise ValueError("节点超时必须是大于零的有限秒数")
    request["timeouts"] = limits
    request.setdefault("execution_demo", "none")
    if request["execution_demo"] not in {"none", "video_timeout"}:
        raise ValueError("仅支持正常运行或人为视频节点超时演示")
    if request.get("output_dir"):
        request["output_dir"] = str(Path(request["output_dir"]).resolve())
    return request


def _worker_cwd() -> Path:
    if config.IS_SOURCE_CHECKOUT:
        return config.PROJECT_ROOT
    home = config.runtime_home()
    home.mkdir(parents=True, exist_ok=True)
    return home


def _spawn(command: list[str], stdout, stderr, env_overrides=None, **kwargs) -> subprocess.Popen:
    environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", **(env_overrides or {})}
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(command, cwd=_worker_cwd(), env=environment, stdin=subprocess.DEVNULL,
                            stdout=stdout, stderr=stderr, close_fds=True, **options, **kwargs)


class _ProcessTree:
    """Windows kill-on-close job owns the worker and every encoder descendant.

    The coordinator holds the only job handle. An abrupt coordinator exit closes
    it in the OS, so cleanup does not depend on a UI poll or a Python finally.
    Unix workers already start in their own session and use the process group.
    """
    def __init__(self):
        self.handle = None
        self.pid = None
        if os.name != "nt":
            return
        from ctypes import wintypes
        class BasicLimits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
                        ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]
        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]
        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", IoCounters),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def attach(self, process: subprocess.Popen):
        self.pid = process.pid
        if os.name == "nt" and not self.kernel.AssignProcessToJobObject(self.handle, process._handle):
            error = ctypes.WinError(ctypes.get_last_error())
            process.kill()
            process.wait()
            raise error

    def close(self):
        if os.name == "nt":
            if self.handle:
                self.kernel.CloseHandle(self.handle)
                self.handle = None
        elif self.pid:
            import signal
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self.pid = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@contextmanager
def _startup_guard(root: Path):
    """OS byte lock serializes stale-lock recovery as well as process creation."""
    guard = (root / ".startup.guard").open("a+b")
    acquired = False
    try:
        if guard.seek(0, 2) == 0:
            guard.write(b"0")
            guard.flush()
        deadline = time.monotonic() + 10
        while True:
            guard.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("另一个操作正在登记运行，请稍后查看运行记录") from None
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            guard.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(guard.fileno(), fcntl.LOCK_UN)
        guard.close()


def start_run(request: dict, runs_root: Path | None = None) -> str:
    root = _root(runs_root)
    root.mkdir(parents=True, exist_ok=True)
    with _startup_guard(root):
        return _start_run_locked(request, root)


def _start_run_locked(request: dict, runs_root: Path) -> str:
    request = _normalize_request(request)
    root = _root(runs_root)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".active.lock"
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:12]
    for _ in range(3):
        try:
            handle = lock_path.open("x", encoding="utf-8")
        except FileExistsError:
            try:
                lock = _read_json(lock_path, {})
            except json.JSONDecodeError:
                raise RuntimeError("另一个运行正在启动，请稍后重试") from None
            prior = _read_json(root / str(lock.get("run_id", "")) / "state.json", {})
            if prior and prior.get("status") in ACTIVE_STATUSES:
                prior = get_run(lock["run_id"], root)
            if _alive(lock.get("pid"), lock.get("identity")) and prior.get("status") not in TERMINAL_STATUSES:
                raise RuntimeError(f"已有处理运行 {lock.get('run_id', '')}，请先查看运行记录")
            if lock.get("run_id") and prior:
                get_run(lock["run_id"], root)
            # 锁持有者已退出。文件可能在检查与本行之间被其他进程清理，
            # 先判断存在再删除，避免在受限的删除实现下抛出不相关的错误。
            if lock_path.exists():
                lock_path.unlink()
        else:
            with handle:
                json.dump({"pid": os.getpid(), "identity": _identity(os.getpid()), "run_id": run_id}, handle)
            break
    else:
        raise RuntimeError("无法获取本机运行锁，请稍后重试")
    directory = root / run_id
    try:
        directory.mkdir()
        if request["kind"] == "conversion":
            from .conversion import CONVERSION_STAGES
            stages = ("file_validation", "official_verify", "output_quality") if request.get("verify_only") else tuple(CONVERSION_STAGES)
            nodes = []
            for stage in stages:
                node = _node(stage)
                node["label"] = CONVERSION_STAGES[stage]
                nodes.append(node)
        else:
            nodes = [_node("input_validation")]
            for index in request["episode_indices"] or []:
                nodes.extend(_node(stage, index) for stage in EPISODE_NODES)
            nodes.append(_node("report"))
        state = {"run_id": run_id, "status": "queued", "request": request, "nodes": nodes,
                 "started_at": utc_now(), "completed_at": None, "coordinator_pid": None,
                 "launcher_pid": os.getpid(), "launcher_identity": _identity(os.getpid()),
                 "report_path": None, "artifacts": {}, "episode_completed": 0,
                 "episode_total": len(request["episode_indices"] or []), "current_node": None,
                 "message": "等待后台协调进程启动"}
        _atomic_json(directory / "request.json", request)
        _save_state(directory, state)
        _event(directory, "run", "created", "已创建独立运行；关闭浏览器不会停止后台处理")
        with (directory / "coordinator.stdout.log").open("ab") as out, (directory / "coordinator.stderr.log").open("ab") as err:
            process = _spawn([sys.executable, "-m", "robodata.runtime", "--coordinate", str(directory)], out, err)
        _atomic_json(lock_path, {"run_id": run_id, "pid": process.pid, "identity": _identity(process.pid)})
        # The child owns subsequent state and lock updates.
        return run_id
    except BaseException:
        if _read_json(lock_path, {}).get("run_id") == run_id and lock_path.exists():
            lock_path.unlink()
        raise


def _terminate_identity(pid: int, identity: str | None) -> None:
    # 没有创建身份就无法排除 PID 复用，宁可不终止也不误杀无关进程。
    if not identity or not _alive(pid, identity):
        return
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(1, False, pid)
        if handle:
            try:
                kernel.TerminateProcess(handle, 137)
            finally:
                kernel.CloseHandle(handle)
    else:
        import signal
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _state_from_directory(directory: Path, *, mark_interrupted: bool = True) -> dict:
    """Read one run directory without re-resolving the runs root per item."""
    try:
        state = _read_json(directory / "state.json")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"运行记录损坏，请保留该目录排查：{directory.name}") from exc
    if state is None:
        raise FileNotFoundError(f"运行记录不存在：{directory.name}")
    if state["status"] in ACTIVE_STATUSES:
        pid = state.get("coordinator_pid")
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"])).total_seconds()
        dead = not _alive(pid, state.get("coordinator_identity")) if pid else age > 20
        if dead:
            latest = _read_json(directory / "state.json")
            if isinstance(latest, dict) and latest.get("status") not in ACTIVE_STATUSES:
                return latest
            message = "后台协调进程已退出；此前完成的阶段结果和日志仍保留"
            if mark_interrupted:
                _terminate_identity(state.get("worker_pid"), state.get("worker_identity"))
                state.update(status="interrupted", completed_at=utc_now(), message=message)
                for node in state["nodes"]:
                    if node["status"] == "running":
                        _set_node(node, "interrupted", "协调进程退出，节点中断")
                    elif node["status"] == "pending":
                        _set_node(node, "skipped", "运行中断，未执行")
                _event(directory, "run", "interrupted", state["message"], level="ERROR")
                _save_state(directory, state)
            else:
                nodes = []
                for node in state["nodes"]:
                    item = dict(node)
                    if item["status"] == "running":
                        item.update(status="interrupted", message="协调进程退出，节点中断")
                    elif item["status"] == "pending":
                        item.update(status="skipped", message="运行中断，未执行")
                    nodes.append(item)
                state = {**state, "status": "interrupted", "message": message, "nodes": nodes}
    return state


def get_run(run_id: str, runs_root: Path | None = None, *, mark_interrupted: bool = True) -> dict:
    """读取运行状态。

    mark_interrupted=False 供只读接口（/api/runs、SSE）使用：对已死亡的协调进程
    返回「中断」的派生视图，但绝不写盘、绝不杀进程。写盘清理只在启动新运行和
    显式恢复登记时进行，避免一次 GET 改变系统状态。
    """
    return _state_from_directory(_run_dir(run_id, runs_root), mark_interrupted=mark_interrupted)


def list_runs(runs_root: Path | None = None, *, mark_interrupted: bool = True) -> list[dict]:
    root = _root(runs_root)
    result = []
    for path in sorted(root.glob("*/state.json"), reverse=True):
        try:
            result.append(_state_from_directory(path.parent, mark_interrupted=mark_interrupted))
        except (OSError, ValueError):
            continue
    return result


def read_events(run_id: str, runs_root: Path | None = None, *, episode_index=None,
                node_id=None, level=None, **filters) -> list[dict]:
    path = _run_dir(run_id, runs_root) / "events.jsonl"
    if not path.is_file():
        return []
    for attempt in range(20):
        try:
            contents = path.read_bytes()
            break
        except FileNotFoundError:
            return []
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.025)
    result = []
    # A killed writer can leave an incomplete JSON record or even half a UTF-8
    # character. Decode complete records independently so earlier logs survive.
    for line in contents.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue  # A concurrent writer may not yet have completed its last line.
        if not isinstance(record, dict):
            continue
        if episode_index is not None and record.get("episode_index") != episode_index:
            continue
        if node_id is not None and record.get("node_id") != node_id:
            continue
        if level is not None and record.get("level") != level:
            continue
        result.append(record)
    return result


def wait_run(run_id: str, runs_root: Path | None = None, timeout: float = 600) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = get_run(run_id, runs_root)
        if state["status"] in TERMINAL_STATUSES:
            return state
        time.sleep(0.2)
    raise TimeoutError("等待运行结果超时；后台运行仍可从运行记录查看")


from .runtime_worker import (
    Progress,
    _parent_watchdog,
    _supervise,
    _worker,
    coordinate,
    run_command_step,
)

__all__ = [
    "Progress",
    "_parent_watchdog",
    "_supervise",
    "_worker",
    "coordinate",
    "get_run",
    "list_runs",
    "read_events",
    "run_command_step",
    "start_run",
    "wait_run",
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--coordinate", type=Path)
    parser.add_argument("--worker", choices=["prepare", "episode", "report"])
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--index", type=int)
    args = parser.parse_args()
    if args.coordinate:
        coordinate(args.coordinate)
    elif args.worker and args.directory:
        raise SystemExit(_worker(args.directory, args.worker, args.index))
    else:
        parser.error("请选择后台协调或工作进程入口")


if __name__ == "__main__":
    main()
