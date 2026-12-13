"""Automated architecture & anti-regression guards for RoboData Studio.

Prevents regressions across:
  1. StudioSettings end-to-end wiring (backend runtime reads + frontend UI controls)
  2. Frontend studioApi <-> FastAPI /api/studio/* route contract parity
  3. Clean _frontend_dist asset purity (no stale hashed duplicate chunks)
  4. 100% bilingual i18n coverage across all Studio UI components
  5. Studio module boundaries (< 600 LOC, zero bare `except Exception: pass`, zero legacy imports)
  6. Structured logging & secret redaction
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
import re

from robodata.studio.logging_utils import configure_studio_logging, get_studio_logger, redact_secrets
from robodata.studio.settings import DEFAULT_SETTINGS
from robodata.web import create_app

ROOT = Path(__file__).resolve().parents[1]
STUDIO_PY_DIR = ROOT / "robodata" / "studio"
FRONTEND_SRC = ROOT / "frontend" / "src"
FRONTEND_STUDIO = FRONTEND_SRC / "studio"
BUNDLED_DIST = ROOT / "robodata" / "_frontend_dist"


def test_every_studio_setting_is_wired_backend_and_frontend():
    """Guard 1: Every DEFAULT_SETTINGS key must be consumed in backend runtime AND exposed in frontend Settings UI."""
    backend_corpus = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in sorted(STUDIO_PY_DIR.glob("*.py"))
        if p.name != "settings.py"
    )
    settings_py = (STUDIO_PY_DIR / "settings.py").read_text(encoding="utf-8", errors="ignore")
    frontend_settings_corpus = "\n".join(
        (FRONTEND_STUDIO / "components" / name).read_text(encoding="utf-8", errors="ignore")
        for name in ("SettingsModal.tsx", "SettingsGeneralTab.tsx", "SettingsCustomRulesTab.tsx", "SettingsAdvancedTab.tsx")
    ) + "\n" + (FRONTEND_SRC / "App.tsx").read_text(encoding="utf-8", errors="ignore")

    # Keys that are applied via settings.py env sync or frontend-only UX behavior
    backend_self_applied = {"hf_endpoint", "hf_token", "vlm_api_key", "default_ui_mode", "auto_open_export_folder"}
    frontend_ui_only = {"default_ui_mode", "auto_open_export_folder"}

    missing_backend: list[str] = []
    missing_frontend: list[str] = []
    for key in DEFAULT_SETTINGS:
        in_backend = (key in backend_corpus) or (key in backend_self_applied and key in settings_py)
        if not in_backend:
            missing_backend.append(key)
        in_frontend = (key in frontend_settings_corpus) or (
            key in {"hf_token", "vlm_api_key"} and f"{key}_set" in frontend_settings_corpus
        )
        if not in_frontend and key not in frontend_ui_only:
            missing_frontend.append(key)

    assert not missing_backend, f"Unwired backend settings keys: {missing_backend}"
    assert not missing_frontend, f"Unwired frontend settings keys: {missing_frontend}"


def _normalize_route_template(path: str) -> str:
    """Normalize FastAPI `{param}` and JS `${...}` placeholders to `{}` for parity comparison."""
    path = re.sub(r"\$\{[^}]*\?\s*[^}]*$", "", path)
    path = path.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]+\}", "{}", path)
    path = re.sub(r"\{[^}]+\}", "{}", path)
    return path.rstrip("/")


def test_frontend_studio_api_matches_fastapi_routes():
    """Guard 2: Every /api/studio/* URL in frontend studioApi must hit a real FastAPI route (and vice versa)."""
    app = create_app()
    openapi_paths = (app.openapi() or {}).get("paths") or {}
    backend_routes = {
        _normalize_route_template(raw_path)
        for raw_path in openapi_paths
        if isinstance(raw_path, str) and raw_path.startswith("/api/studio")
    }
    assert backend_routes, "Expected FastAPI OpenAPI schema to expose /api/studio/* routes"

    # Scan api.ts and components for direct /api/studio/... references (SSE, img/video URLs)
    frontend_files = [FRONTEND_STUDIO / "api.ts", *(FRONTEND_STUDIO / "components").glob("*.tsx")]
    frontend_routes: set[str] = set()
    url_patterns = [
        re.compile(r"`(\/api\/studio\/[^`]+)`"),
        re.compile(r"'(\/api\/studio\/[^']+)'"),
        re.compile(r'"(\/api\/studio\/[^"]+)"'),
    ]
    for fp in frontend_files:
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        for pat in url_patterns:
            for m in pat.finditer(txt):
                frontend_routes.add(_normalize_route_template(m.group(1)))

    # Every frontend studio endpoint MUST exist on FastAPI backend
    missing_on_backend = sorted(frontend_routes - backend_routes)
    assert not missing_on_backend, f"Frontend calls non-existent backend routes: {missing_on_backend}"

    # Allowlisted backend routes consumed dynamically via URLs returned by the backend (e.g. stream/frame URLs, probes)
    backend_dynamic_allowlist = {
        "/api/studio/probe",
        "/api/studio/sessions",
        "/api/studio/sessions/{}/frames/{}/{}/{}",
        "/api/studio/sessions/{}/video-frame/{}/{}/{}",
        "/api/studio/sessions/{}/videos/{}/{}",
    }
    orphan_backend = sorted(backend_routes - frontend_routes - backend_dynamic_allowlist)
    assert not orphan_backend, f"Orphan backend /api/studio routes unused by frontend: {orphan_backend}"


def test_bundled_frontend_dist_has_no_stale_duplicate_chunks():
    """Guard 3: robodata/_frontend_dist/assets must not accumulate stale hashed bundles from past builds."""
    assets_dir = BUNDLED_DIST / "assets"
    if not assets_dir.is_dir():
        return
    files = [p for p in assets_dir.iterdir() if p.is_file()]
    by_prefix: dict[str, list[str]] = defaultdict(list)
    for f in files:
        # Vite emits `<chunkName>-<hash>.<ext>`
        stem_base = f.stem.rsplit("-", 1)[0]
        by_prefix[f"{stem_base}{f.suffix}"].append(f.name)
    dups = {k: v for k, v in by_prefix.items() if len(v) > 1}
    assert not dups, f"Stale duplicate hashed chunks in robodata/_frontend_dist/assets: {dups}"
    assert len(files) <= 40, f"Unexpectedly high chunk count ({len(files)}) in _frontend_dist/assets"


def test_all_studio_components_with_chinese_text_use_i18n():
    """Guard 4: Every Studio TSX component containing Chinese text must import and call useI18n."""
    comp_dir = FRONTEND_STUDIO / "components"
    cn_re = re.compile(r"[\u4e00-\u9fff]")
    missing: list[str] = []
    for tsx in sorted(comp_dir.glob("*.tsx")):
        txt = tsx.read_text(encoding="utf-8", errors="ignore")
        if cn_re.search(txt) and "useI18n" not in txt:
            missing.append(tsx.name)
    assert not missing, f"Components with hardcoded Chinese missing useI18n: {missing}"


def test_studio_module_size_error_handling_and_legacy_isolation():
    """Guard 5: All robodata/**/*.py & frontend/src/**/*.{ts,tsx,css} files < 600 LOC, zero bare `except Exception: pass/continue`, zero removed-legacy imports."""
    removed_legacy = (
        "robodata_business",
        "robodata.business",
        "robodata.delivery",
        "robodata.importing",
        "robodata.jobs",
        "robodata.worker",
        "robodata.registry",
        "robodata.ui_runs",
        "robodata.workflow",
        "robodata.process_plan",
        "robodata.journal",
        "robodata.dataset_card",
    )
    oversized: list[tuple[str, int]] = []
    bare_broad_excepts: list[str] = []
    legacy_leaks: list[str] = []
    unscoped_proc_pools: list[str] = []

    for py in sorted((ROOT / "robodata").rglob("*.py")):
        src = py.read_text(encoding="utf-8", errors="ignore")
        lines = src.splitlines()
        rel = py.relative_to(ROOT).as_posix()
        if len(lines) >= 600:
            oversized.append((rel, len(lines)))
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn_name = node.func.id if isinstance(node.func, ast.Name) else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
                if fn_name == "ProcessPoolExecutor" and not any(kw.arg == "mp_context" for kw in node.keywords):
                    unscoped_proc_pools.append(f"{rel}:{node.lineno}")
            if py.parent == STUDIO_PY_DIR and isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and isinstance(node.body[0], (ast.Pass, ast.Continue)):
                    if "Exception" in lines[node.lineno - 1]:
                        bare_broad_excepts.append(f"{py.name}:{node.lineno}")

    for test_py in sorted((ROOT / "tests").rglob("*.py")):
        t_lines = test_py.read_text(encoding="utf-8", errors="ignore").splitlines()
        if len(t_lines) >= 600:
            oversized.append((test_py.relative_to(ROOT).as_posix(), len(t_lines)))

    scan_dirs = [ROOT / "robodata", ROOT / "scripts", ROOT / "tools" / "conversion"]
    for scan_root in scan_dirs:
        if not scan_root.is_dir():
            continue
        for py in sorted(scan_root.rglob("*.py")):
            if ".venv" in py.parts:
                continue
            src = py.read_text(encoding="utf-8", errors="ignore")
            rel = py.relative_to(ROOT).as_posix()
            for mod in removed_legacy:
                if mod in src:
                    legacy_leaks.append(f"{rel} -> {mod}")

    oversized_frontend: list[tuple[str, int]] = []
    for ts_file in sorted(FRONTEND_SRC.rglob("*")):
        if not ts_file.is_file() or ts_file.suffix not in {".ts", ".tsx", ".css"}:
            continue
        ts_lines = ts_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        if len(ts_lines) >= 600:
            oversized_frontend.append((ts_file.relative_to(ROOT).as_posix(), len(ts_lines)))

    assert not oversized, f"Python modules or tests >= 600 LOC: {oversized}"
    assert not oversized_frontend, f"Studio Frontend modules >= 600 LOC: {oversized_frontend}"
    assert not bare_broad_excepts, f"Bare `except Exception: pass/continue` found: {bare_broad_excepts}"
    assert not legacy_leaks, f"Removed legacy modules referenced: {legacy_leaks}"
    assert not unscoped_proc_pools, f"ProcessPoolExecutor missing explicit mp_context (Linux fork deadlock hazard): {unscoped_proc_pools}"


def test_structured_logging_writes_file_and_redacts_secrets(tmp_path: Path):
    """Guard 6: Studio logger creates rotating studio.log and redacts API keys / HF tokens / Bearer / Exception secrets."""
    import logging
    from robodata.studio import logging_utils

    prev_dir = logging_utils._CONFIGURED_LOG_DIR
    root_logger = logging.getLogger("robodata.studio")
    try:
        configure_studio_logging(tmp_path)
        log = get_studio_logger("robodata.studio.guard_test")
        log.info("Testing token hf_secretToken123456 and sk-superSecretKey9999 and Bearer tok_abc+/=123456")
        log.warning('JSON secret {"api_key": "mySecretJsonKey88"} err=%s', RuntimeError("token='excSecretVal99'"))
        for handler in list(root_logger.handlers):
            handler.flush()

        log_file = tmp_path / "studio.log"
        assert log_file.is_file()
        content = log_file.read_text(encoding="utf-8")
        assert "hf_secretToken123456" not in content
        assert "sk-superSecretKey9999" not in content
        assert "tok_abc+/=123456" not in content
        assert "mySecretJsonKey88" not in content
        assert "excSecretVal99" not in content
        assert "***REDACTED***" in content
        assert "sk-***REDACTED***" in redact_secrets("key=sk-1234567890abcdef")
        assert "mySecret999" not in redact_secrets('{"api_key": "mySecret999"}')
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            try:
                handler.close()
            except OSError:
                pass
        logging_utils._CONFIGURED_LOG_DIR = prev_dir
        if prev_dir is not None:
            configure_studio_logging(prev_dir)
