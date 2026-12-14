"""Background async job runner for long-running Studio open and export operations.

Eliminates browser `Failed to fetch` long-HTTP timeouts on multi-minute NAS per-frame HDF5
indexing or multi-camera video encoding, and supports clean cooperative export cancellation.
"""

from __future__ import annotations

import threading
from typing import Any, Callable
import uuid

import av
import pyarrow as pa
import requests

from ..errors import explain_error
from .desktop_lifecycle import get_desktop_lifecycle
from .export_pipeline import format_export_progress, idle_export_progress
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


class ExportCancelledError(RuntimeError):
    """Raised inside an export progress callback when the user requests cancellation."""


def classify_open_error(exc: Exception) -> tuple[int, str]:
    """Map an open_dataset exception to `(http_status_code, user_message)` matching `/api/studio/open`."""
    from .formats import MissingFormatDependencyError

    if isinstance(exc, MissingFormatDependencyError):
        return 422, str(exc)
    if isinstance(exc, FileNotFoundError):
        return 404, explain_error(exc)
    if isinstance(exc, PermissionError):
        return 403, explain_error(exc)
    if isinstance(exc, requests.exceptions.HTTPError):
        status = getattr(getattr(exc, "response", None), "status_code", None)
        return (status if status in {401, 403, 404, 429} else 502), explain_error(exc)
    if isinstance(exc, requests.exceptions.RequestException):
        return 503, explain_error(exc)
    if isinstance(exc, (ValueError, KeyError, OSError, pa.ArrowException, av.error.FFmpegError, RuntimeError)):
        return 422, explain_error(exc)
    return 500, explain_error(exc)


class StudioAsyncJobRegistry:
    """Tracks in-flight background open & export jobs with cooperative cancellation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open_job: dict[str, Any] | None = None
        self._export_jobs: dict[str, dict[str, Any]] = {}
        self._export_cancel_events: dict[str, threading.Event] = {}

    def start_open_job(
        self,
        *,
        run_open_fn: Callable[[], dict[str, Any]],
        detail: str = "",
    ) -> dict[str, Any]:
        job_id = f"open_{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._open_job = {
                "job_id": job_id,
                "status": "running",
                "detail": detail,
                "result": None,
                "error": None,
                "error_status": None,
            }

        def _worker() -> None:
            from .engine import NeedsMappingError

            try:
                with get_desktop_lifecycle().busy_job_guard():
                    result = run_open_fn()
                with self._lock:
                    if self._open_job and self._open_job.get("job_id") == job_id:
                        self._open_job["status"] = str(result.get("status") or "ready")
                        self._open_job["result"] = result
            except NeedsMappingError as exc:
                payload = {"status": "needs_mapping", "path": exc.probe.get("path") or detail, "probe": exc.probe}
                with self._lock:
                    if self._open_job and self._open_job.get("job_id") == job_id:
                        self._open_job["status"] = "needs_mapping"
                        self._open_job["result"] = payload
            except Exception as exc:
                status_code, msg = classify_open_error(exc)
                logger.warning("Async open job %s failed (%d): %s", job_id, status_code, msg)
                with self._lock:
                    if self._open_job and self._open_job.get("job_id") == job_id:
                        self._open_job["status"] = "error"
                        self._open_job["error"] = msg
                        self._open_job["error_status"] = status_code

        threading.Thread(target=_worker, name=f"robodata-{job_id}", daemon=True).start()
        return {"status": "pending", "job_id": job_id}

    def merge_open_progress(self, base_progress: dict[str, Any]) -> dict[str, Any]:
        out = dict(base_progress)
        with self._lock:
            job = dict(self._open_job) if self._open_job is not None else None
        if job is None:
            return out
        status = str(job.get("status") or "idle")
        out["job_id"] = job["job_id"]
        out["status"] = status
        if status == "running":
            out["active"] = True
        elif status in {"ready", "needs_mapping"}:
            out["active"] = False
            out["result"] = job.get("result")
        elif status == "error":
            out["active"] = False
            out["error"] = job.get("error")
            out["error_status"] = job.get("error_status")
        return out

    def start_export_job(
        self,
        *,
        manager: Any,
        session_id: str,
        total_steps: int,
        run_export_fn: Callable[[Callable[[dict[str, Any]], None]], dict[str, Any]],
        detail: str = "",
    ) -> dict[str, Any]:
        job_id = f"exp_{uuid.uuid4().hex[:10]}"
        cancel_ev = threading.Event()
        with self._lock:
            existing = self._export_jobs.get(session_id)
            if existing is not None and existing.get("status") == "running":
                raise RuntimeError("该会话已有正在进行的导出任务，请等待完成或先取消")
            self._export_jobs[session_id] = {
                "job_id": job_id,
                "status": "running",
                "result": None,
                "error": None,
                "cancelled": False,
            }
            self._export_cancel_events[session_id] = cancel_ev

        def _on_progress(prog: dict[str, Any]) -> None:
            if cancel_ev.is_set():
                raise ExportCancelledError("已取消导出")
            formatted = format_export_progress(prog)
            formatted["job_id"] = job_id
            formatted["status"] = "running"
            formatted["cancellable"] = True
            with manager._progress_lock:
                manager._export_progress[session_id] = formatted

        _on_progress({"stage": "preparing", "total": total_steps, "detail": detail})

        def _worker() -> None:
            try:
                with get_desktop_lifecycle().busy_job_guard():
                    res = run_export_fn(_on_progress)
                if cancel_ev.is_set():
                    raise ExportCancelledError("已取消导出")
                with self._lock:
                    if (self._export_jobs.get(session_id) or {}).get("job_id") == job_id:
                        self._export_jobs[session_id].update({"status": "done", "result": res, "error": None})
                with manager._progress_lock:
                    cur = dict(manager._export_progress.get(session_id) or idle_export_progress())
                    cur.update({
                        "active": False,
                        "stage": "done",
                        "status": "done",
                        "job_id": job_id,
                        "cancellable": False,
                        "result": res,
                        "error": None,
                    })
                    manager._export_progress[session_id] = cur
            except ExportCancelledError:
                logger.info("Async export job %s cancelled for session %s", job_id, session_id)
                with self._lock:
                    if (self._export_jobs.get(session_id) or {}).get("job_id") == job_id:
                        self._export_jobs[session_id].update({"status": "cancelled", "cancelled": True, "error": None})
                with manager._progress_lock:
                    cur = dict(manager._export_progress.get(session_id) or idle_export_progress())
                    cur.update({
                        "active": False,
                        "stage": "cancelled",
                        "status": "cancelled",
                        "job_id": job_id,
                        "cancellable": False,
                        "result": None,
                        "error": None,
                    })
                    manager._export_progress[session_id] = cur
            except Exception as exc:
                msg = explain_error(exc)
                logger.warning("Async export job %s failed for session %s: %s", job_id, session_id, msg)
                with self._lock:
                    if (self._export_jobs.get(session_id) or {}).get("job_id") == job_id:
                        self._export_jobs[session_id].update({"status": "error", "error": msg})
                with manager._progress_lock:
                    cur = dict(manager._export_progress.get(session_id) or idle_export_progress())
                    cur.update({
                        "active": False,
                        "stage": "error",
                        "status": "error",
                        "job_id": job_id,
                        "cancellable": False,
                        "result": None,
                        "error": msg,
                    })
                    manager._export_progress[session_id] = cur
            finally:
                with self._lock:
                    if self._export_cancel_events.get(session_id) is cancel_ev:
                        self._export_cancel_events.pop(session_id, None)

        threading.Thread(target=_worker, name=f"robodata-{job_id}", daemon=True).start()
        return {"status": "pending", "job_id": job_id, "session_id": session_id}

    def cancel_export(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._export_cancel_events.get(session_id)
            job = self._export_jobs.get(session_id)
            if ev is not None:
                ev.set()
            if job is not None and job.get("status") == "running":
                job["cancelled"] = True
            return {
                "ok": True,
                "cancelled": ev is not None,
                "session_id": session_id,
                "job_id": job.get("job_id") if job else None,
            }

    def cancel_all_exports(self) -> None:
        with self._lock:
            for ev in self._export_cancel_events.values():
                ev.set()

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            ev = self._export_cancel_events.pop(session_id, None)
            if ev is not None:
                ev.set()
            self._export_jobs.pop(session_id, None)


_ASYNC_JOBS = StudioAsyncJobRegistry()


def get_async_job_registry() -> StudioAsyncJobRegistry:
    return _ASYNC_JOBS
