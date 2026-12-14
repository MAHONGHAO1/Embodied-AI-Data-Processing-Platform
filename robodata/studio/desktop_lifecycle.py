"""Idle-heartbeat auto-shutdown controller, background worker cancellation, and loopback CSRF guards."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import signal
import threading
import time
from typing import Any, Iterator
from urllib.parse import urlparse

from ..config import runtime_home
from .fs import is_loopback_host
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


def is_desktop_app_mode() -> bool:
    return os.getenv("ROBODATA_DESKTOP_APP", "").strip() == "1"


def cancel_active_studio_work() -> None:
    """Cancel queued Stage-2 video scan futures and shard pools so `pythonw.exe` exits with zero zombie CPU."""
    try:
        from .engine import get_studio_manager

        mgr = get_studio_manager()
        with mgr._lock:
            sessions = list(mgr._sessions.values())
        for sess in sessions:
            sess._cancelled = True
    except (RuntimeError, AttributeError) as exc:
        logger.debug("Cancelling active Studio sessions skipped: %s", exc)

    try:
        from . import engine_loaders

        with engine_loaders._POOL_LOCK:
            pool = engine_loaders._SHARD_PROC_POOL
            engine_loaders._SHARD_PROC_POOL = None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
    except (RuntimeError, AttributeError, OSError) as exc:
        logger.debug("Shutting down shard process pool skipped: %s", exc)

    try:
        from .async_jobs import get_async_job_registry

        get_async_job_registry().cancel_all_exports()
    except (RuntimeError, AttributeError) as exc:
        logger.debug("Cancelling active async export jobs skipped: %s", exc)

    try:
        from .batch_queue import get_batch_queue_manager

        bq = get_batch_queue_manager()
        for job in bq.list_jobs():
            if job.get("status") in {"queued", "running"}:
                bq.cancel_job(str(job["job_id"]))
    except (RuntimeError, KeyError, AttributeError) as exc:
        logger.debug("Cancelling active batch queue jobs skipped: %s", exc)


class DesktopLifecycleController:
    """Tracks active app-window heartbeats and triggers graceful shutdown after 15s of zero windows & zero jobs.

    Separates `grace_seconds` (15s after `pagehide` explicitly removes the last open client) from
    `stale_client_seconds` (90s > Chromium's 60s Intensive Wake-Up Throttling for minimized windows),
    so minimizing an app window never falsely terminates the live session.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[str, float] = {}
        self._ever_connected = False
        self._boot_mono = time.monotonic()
        self._last_activity_mono = self._boot_mono
        self._busy_ops = 0
        self._shutdown_requested = False
        self._server: Any = None
        self._epoch = 0

    def reset_for_server(self, server: Any = None) -> None:
        with self._lock:
            now = time.monotonic()
            self._clients.clear()
            self._ever_connected = False
            self._boot_mono = now
            self._last_activity_mono = now
            self._shutdown_requested = False
            self._server = server
            self._epoch += 1

    def is_shutting_down(self) -> bool:
        with self._lock:
            return self._shutdown_requested or bool(self._server is not None and getattr(self._server, "should_exit", False))

    def touch_wakeup(self, *, now_mono: float | None = None) -> bool:
        """Reset idle clock when a second double-click reuses an existing instance near the end of its grace window."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._shutdown_requested or bool(self._server is not None and getattr(self._server, "should_exit", False)):
                return False
            self._last_activity_mono = now
            return True

    def record_heartbeat(
        self,
        client_id: str,
        event: str = "ping",
        *,
        now_mono: float | None = None,
        stale_client_seconds: float = 90.0,
    ) -> dict[str, Any]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        cid = str(client_id or "default").strip()[:80] or "default"
        ev = str(event or "ping").strip().lower()
        with self._lock:
            if ev == "closing":
                if cid in self._clients:
                    self._ever_connected = True
                self._clients.pop(cid, None)
                self._last_activity_mono = now
            else:
                self._ever_connected = True
                self._clients[cid] = now
                self._last_activity_mono = now
            stale = [k for k, ts in self._clients.items() if (now - ts) > stale_client_seconds]
            for k in stale:
                self._clients.pop(k, None)
            active_cnt = len(self._clients)
        return {"ok": True, "active_clients": active_cnt, "desktop_app": is_desktop_app_mode()}

    @contextmanager
    def busy_job_guard(self) -> Iterator[None]:
        with self._lock:
            self._busy_ops += 1
        try:
            yield
        finally:
            with self._lock:
                self._busy_ops = max(0, self._busy_ops - 1)
                self._last_activity_mono = time.monotonic()

    def has_active_background_work(self) -> bool:
        with self._lock:
            if self._busy_ops > 0:
                return True
        try:
            from .engine import get_studio_manager

            mgr = get_studio_manager()
            with mgr._progress_lock:
                if any(bool(p.get("active")) for p in mgr._export_progress.values() if isinstance(p, dict)):
                    return True
        except (RuntimeError, KeyError, AttributeError) as exc:
            logger.debug("Export progress probe skipped: %s", exc)
        try:
            from .batch_queue import get_batch_queue_manager

            jobs = get_batch_queue_manager().list_jobs()
            if any(j.get("status") in {"queued", "running"} for j in jobs):
                return True
        except (RuntimeError, KeyError, AttributeError) as exc:
            logger.debug("Batch queue probe skipped: %s", exc)
        return False

    def should_auto_shutdown(
        self,
        *,
        now_mono: float | None = None,
        grace_seconds: float = 15.0,
        stale_client_seconds: float = 90.0,
        boot_grace_seconds: float = 90.0,
    ) -> bool:
        if not is_desktop_app_mode():
            return False
        now = time.monotonic() if now_mono is None else float(now_mono)
        if self.has_active_background_work():
            with self._lock:
                self._last_activity_mono = now
            return False

        with self._lock:
            if self._shutdown_requested:
                return False
            evict_after = max(stale_client_seconds, grace_seconds)
            stale = [k for k, ts in self._clients.items() if (now - ts) > evict_after]
            for k in stale:
                self._clients.pop(k, None)
            if self._clients:
                return False
            if not self._ever_connected:
                return (now - max(self._boot_mono, self._last_activity_mono)) >= boot_grace_seconds
            return (now - self._last_activity_mono) >= grace_seconds

    def trigger_shutdown(self) -> dict[str, Any]:
        with self._lock:
            self._shutdown_requested = True
            srv = self._server
        cancel_active_studio_work()

        def _do_stop() -> None:
            time.sleep(0.15)
            if srv is not None and hasattr(srv, "should_exit"):
                srv.should_exit = True
            else:
                try:
                    os.kill(os.getpid(), signal.SIGINT)
                except OSError:
                    pass

        threading.Thread(target=_do_stop, name="robodata-desktop-stop", daemon=True).start()
        return {"ok": True, "shutting_down": True}

    def start_watchdog(
        self,
        *,
        grace_seconds: float = 15.0,
        stale_client_seconds: float = 90.0,
        boot_grace_seconds: float = 90.0,
        poll_interval: float = 2.0,
    ) -> None:
        with self._lock:
            self._epoch += 1
            my_epoch = self._epoch

        def _loop() -> None:
            while True:
                time.sleep(poll_interval)
                with self._lock:
                    if self._epoch != my_epoch:
                        return
                    srv = self._server
                    already = self._shutdown_requested
                if already or (srv is not None and getattr(srv, "should_exit", False)):
                    return
                if self.should_auto_shutdown(
                    grace_seconds=grace_seconds,
                    stale_client_seconds=stale_client_seconds,
                    boot_grace_seconds=boot_grace_seconds,
                ):
                    self.trigger_shutdown()
                    return

        threading.Thread(target=_loop, name="robodata-desktop-watchdog", daemon=True).start()


_LIFECYCLE = DesktopLifecycleController()


def get_desktop_lifecycle() -> DesktopLifecycleController:
    return _LIFECYCLE


_ALLOWED_LOOPBACK_ORIGINS = {"127.0.0.1", "localhost", "::1", "testserver"}


def require_loopback_desktop_control(
    *,
    origin: str | None = None,
    client_host: str | None = None,
    sec_fetch_site: str | None = None,
    referer: str | None = None,
) -> None:
    bind_host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    if not is_loopback_host(bind_host):
        raise PermissionError("远程监听模式下禁止调用本地桌面生命周期接口")
    if client_host and client_host != "testclient" and not is_loopback_host(client_host):
        raise PermissionError("非本机回环客户端禁止调用桌面生命周期接口")
    if sec_fetch_site and sec_fetch_site.strip().lower() == "cross-site":
        raise PermissionError("禁止跨站请求调用本地桌面生命周期接口")
    if origin:
        parsed_host = (urlparse(origin).hostname or "").strip().lower()
        if parsed_host not in _ALLOWED_LOOPBACK_ORIGINS:
            raise PermissionError("禁止跨站来源调用本地桌面生命周期接口")
    elif referer:
        ref_host = (urlparse(referer).hostname or "").strip().lower()
        if ref_host not in _ALLOWED_LOOPBACK_ORIGINS:
            raise PermissionError("禁止非本机来源引用调用本地桌面生命周期接口")


_OPEN_TOKENS_LOCK = threading.Lock()
_VALID_OPEN_KINDS = frozenset({"demo", "hf_repo", "local"})


def _open_tokens_path() -> Path:
    return runtime_home() / "desktop_open_tokens.json"


def _load_open_tokens_unlocked(path: Path, now: float) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    live: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        exp = float(v.get("expires_at") or 0.0)
        kind = str(v.get("kind") or "")
        target = str(v.get("target") or "")
        if exp > now and kind in _VALID_OPEN_KINDS and target:
            live[k] = {"kind": kind, "target": target, "expires_at": exp}
    return live


def _save_open_tokens_unlocked(path: Path, data: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def issue_desktop_open_token(kind: str, target: str, *, ttl_seconds: float = 60.0) -> str:
    """Issue a short-lived single-use local handoff token so remote web pages cannot forge `?open_*` URLs."""
    if kind not in _VALID_OPEN_KINDS:
        raise ValueError(f"Unsupported desktop open kind: {kind}")
    clean_target = str(target).strip()
    if not clean_target:
        raise ValueError("Desktop open target cannot be empty")
    now = time.time()
    token = secrets.token_urlsafe(24)
    path = _open_tokens_path()
    with _OPEN_TOKENS_LOCK:
        live = _load_open_tokens_unlocked(path, now)
        if len(live) >= 16:
            oldest = sorted(live.items(), key=lambda kv: float(kv[1].get("expires_at") or 0.0))
            for k, _ in oldest[: len(live) - 15]:
                live.pop(k, None)
        live[token] = {"kind": kind, "target": clean_target, "expires_at": now + max(5.0, float(ttl_seconds))}
        _save_open_tokens_unlocked(path, live)
    return token


def consume_desktop_open_token(token: str) -> dict[str, str] | None:
    """Atomically consume a valid, unexpired local open token once and return `{kind, target}`."""
    clean = (token or "").strip()
    if not clean or len(clean) > 128:
        return None
    now = time.time()
    path = _open_tokens_path()
    with _OPEN_TOKENS_LOCK:
        live = _load_open_tokens_unlocked(path, now)
        entry = live.pop(clean, None)
        if entry is None:
            return None
        try:
            _save_open_tokens_unlocked(path, live)
        except OSError as exc:
            logger.debug("Persisting consumed desktop open token failed: %s", exc)
        return {"kind": str(entry["kind"]), "target": str(entry["target"])}
