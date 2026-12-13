"""Loopback-only JSON bridge and static frontend host for RoboData Studio."""

from __future__ import annotations

import os
import re
from pathlib import Path

try:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse
    from fastapi.staticfiles import StaticFiles
    from starlette.middleware.trustedhost import TrustedHostMiddleware
except ImportError as exc:
    raise ImportError(
        "The local web workbench requires optional web dependencies. "
        "Install with: pip install 'robodata-workbench[web]' (or uv sync --extra web)"
    ) from exc

from . import __version__
from .config import PROJECT_ROOT
from .quality import json_safe

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
BUNDLED_FRONTEND_DIST = Path(__file__).resolve().parent / "_frontend_dist"
ALLOWED_ORIGINS = {
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:8765",
    "http://127.0.0.1:8765",
}
_LOOPBACK_ORIGIN_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?/?$")
PRIVATE_KEYS = {
    "input_path", "data_root", "hdf5_path", "output_path",
    "manifest_path", "artifact_path", "report_path", "quality_report_path",
    "request_path", "dataset_path", "log_path",
    "traceback", "exception_message", "stderr", "stdout",
}
TEXT_KEYS = {
    "detail", "message", "message_zh", "error", "original_message", "diagnostics",
    "reason", "selection_reason", "notes", "task", "limitations", "mapping_claim",
    "diagnostic", "hint", "warning",
}
_POSIX_ROOTS = r"(?:Users|home|root|tmp|var|mnt|opt|srv|data|workspace|Volumes|private)"
_LOCAL_PATH = re.compile(rf"^(?:[A-Za-z]:[\\/]|\\\\[^\s\\]+[\\/]|/{_POSIX_ROOTS}/)")
_INLINE_PATH = re.compile(
    rf"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/][^\s\"'<>]*|\\\\[^\s\"'<>]+|/{_POSIX_ROOTS}/[^\s\"'<>]*)"
)


def _safe_path_name(value: str) -> str:
    return Path(value.replace("\\", "/")).name or "本机文件"


def _scrub_inline(value: str) -> str:
    return _INLINE_PATH.sub("[本机路径已省略]", value)


def _public_value(value, parent_key: str = ""):
    if isinstance(value, dict):
        return {
            str(key): _public_value(item, str(key))
            for key, item in value.items()
            if str(key) not in PRIVATE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_public_value(item, parent_key) for item in value]
    if isinstance(value, Path):
        return value.name
    if isinstance(value, str):
        if _LOCAL_PATH.match(value):
            return _safe_path_name(value)
        if parent_key in TEXT_KEYS:
            return _scrub_inline(value)
    return json_safe(value)


class _IPv6SafeTrustedHostMiddleware(TrustedHostMiddleware):
    """TrustedHostMiddleware with RFC 3986 IPv6 bracket parsing so `Host: [::1]:8765` is accepted."""

    async def __call__(self, scope, receive, send) -> None:
        if self.allow_any or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        raw_host = ""
        for k, v in scope.get("headers") or ():
            if k == b"host":
                raw_host = v.decode("latin-1").strip()
                break
        if raw_host.startswith("["):
            end = raw_host.find("]")
            rest = raw_host[end + 1 :] if end != -1 else "invalid"
            valid_port = rest == "" or (rest.startswith(":") and rest[1:].isdigit() and 1 <= int(rest[1:]) <= 65535)
            host = raw_host[: end + 1].lower() if (end != -1 and valid_port) else ""
        else:
            parts = raw_host.split(":")
            valid_port = len(parts) == 1 or (len(parts) == 2 and parts[1].isdigit() and 1 <= int(parts[1]) <= 65535)
            host = parts[0].lower() if valid_port else ""
        if host in self.allowed_hosts:
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def create_app() -> FastAPI:
    bind_host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    scope = "loopback" if bind_host in {"127.0.0.1", "localhost", "::1"} else "container"
    app = FastAPI(
        title="RoboData local workbench",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        redirect_slashes=False,
    )
    allowed_hosts = ["127.0.0.1", "localhost", "::1", "[::1]", "testserver"] if scope == "loopback" else ["*"]
    app.add_middleware(_IPv6SafeTrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware("http")
    async def reject_nonlocal_origins(request, call_next):
        origin = (request.headers.get("origin") or "").strip()
        if (
            scope == "loopback"
            and origin
            and origin.rstrip("/") not in ALLOWED_ORIGINS
            and not _LOOPBACK_ORIGIN_RE.match(origin)
        ):
            return JSONResponse({"detail": "仅允许本机工作台来源访问"}, status_code=403)
        response = await call_next(request)
        path = request.url.path or ""
        if path in {"", "/"} or path.endswith(".html"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(ALLOWED_ORIGINS),
        allow_origin_regex=_LOOPBACK_ORIGIN_RE.pattern,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "app": "RoboData Workbench", "version": __version__, "scope": scope}

    @app.get("/api/status")
    def status_endpoint():
        from .status import status
        return _public_value(status())

    from .studio.router import router as studio_router
    from .studio.router_catalog_spatial import router_catalog_spatial
    from .studio.router_qc import router_qc
    from .studio.router_transforms_batch import router_transforms_batch
    from .studio.router_vlm import router_vlm

    app.include_router(studio_router)
    app.include_router(router_qc)
    app.include_router(router_transforms_batch)
    app.include_router(router_catalog_spatial)
    app.include_router(router_vlm)

    static_root = (
        FRONTEND_DIST
        if FRONTEND_DIST.is_dir() and (FRONTEND_DIST / "index.html").is_file()
        else BUNDLED_FRONTEND_DIST
    )
    if static_root.is_dir() and (static_root / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_root, html=True), name="frontend")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    from .config import ensure_clean_runtime_caches

    ensure_clean_runtime_caches()
    host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    uvicorn.run(
        "robodata.web:app",
        host=host,
        port=int(os.getenv("ROBODATA_WEB_PORT", "8765")),
        reload=False,
    )
