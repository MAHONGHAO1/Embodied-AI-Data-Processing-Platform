"""Standalone HTML quality report generator for RoboData Studio exports."""

from __future__ import annotations

from datetime import datetime
import html
import os
from pathlib import Path
import shutil
from typing import Any

from ..config import APP_VERSION, RULE_VERSION, _UI_CLEARABLE_CACHE_ENTRIES, runtime_home


def _path_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return int(path.stat().st_size)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += int((Path(root) / fname).stat().st_size)
            except OSError:
                continue
    return total


def inspect_cache_usage(base_dir: Path | None = None) -> dict[str, Any]:
    """Report disk footprint of rebuildable runtime caches (strictly excluding exports/, recipes, mappings & settings)."""
    home = (base_dir or runtime_home()).resolve()
    items: list[dict[str, Any]] = []
    total_bytes = 0
    for entry in _UI_CLEARABLE_CACHE_ENTRIES:
        p = home / entry
        sz = _path_size_bytes(p)
        total_bytes += sz
        items.append({"name": entry, "size_mb": round(sz / (1024.0 ** 2), 2), "exists": p.exists()})
    return {
        "cache_root": str(home),
        "total_mb": round(total_bytes / (1024.0 ** 2), 2),
        "items": items,
    }


def _clear_in_memory_media_caches(mgr: Any) -> None:
    if mgr is not None:
        try:
            with mgr._video_frame_lock:
                mgr._video_frame_cache.clear()
        except (RuntimeError, AttributeError):
            pass
    try:
        from . import router_catalog_spatial

        with router_catalog_spatial._COLORMAP_CACHE_LOCK:
            router_catalog_spatial._COLORMAP_CACHE.clear()
    except (ImportError, RuntimeError, AttributeError):
        pass
    try:
        from . import video_probe

        video_probe._cached_video_header.cache_clear()
        video_probe._cached_packet_pts.cache_clear()
    except (ImportError, RuntimeError, AttributeError):
        pass


def clear_ephemeral_caches(base_dir: Path | None = None) -> dict[str, Any]:
    """Safely clear rebuildable caches without touching exports/, recipes, mappings, active sessions or settings."""
    home = (base_dir or runtime_home()).resolve()
    before_bytes = sum(_path_size_bytes(home / entry) for entry in _UI_CLEARABLE_CACHE_ENTRIES)
    active_roots: list[Path] = []
    mgr: Any = None
    try:
        from .engine import get_studio_manager

        mgr = get_studio_manager()
        with mgr._lock:
            for sess in mgr._sessions.values():
                try:
                    active_roots.append(Path(sess.root_path).resolve())
                except OSError:
                    continue
    except (ImportError, RuntimeError, AttributeError):
        mgr = None

    removed: list[str] = []
    skipped_in_use: list[str] = []
    for entry in _UI_CLEARABLE_CACHE_ENTRIES:
        target = home / entry
        if not target.exists() and not target.is_symlink():
            continue
        try:
            resolved_target = target.resolve()
            if any(root == resolved_target or root.is_relative_to(resolved_target) for root in active_roots):
                skipped_in_use.append(entry)
                continue
        except OSError:
            pass
        try:
            if target.is_symlink():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
            if not target.exists() and not target.is_symlink():
                removed.append(entry)
        except OSError:
            continue

    _clear_in_memory_media_caches(mgr)
    after_bytes = sum(_path_size_bytes(home / entry) for entry in _UI_CLEARABLE_CACHE_ENTRIES)
    after = inspect_cache_usage(home)
    freed_mb = round(max(0, before_bytes - after_bytes) / (1024.0 ** 2), 2)
    return {"removed": removed, "skipped_in_use": skipped_in_use, "freed_mb": freed_mb, "cache": after}


def write_export_html_report(
    target: Path,
    *,
    effective_mode: str,
    accel_label: str,
    elapsed_ms: float,
    exported_episodes: int,
    global_frame: int,
    summary: dict[str, Any],
    ts_verify: dict[str, Any],
    skipped_short: list[str] | None = None,
) -> Path:
    """Save a standalone printable QUALITY_REPORT.html next to QUALITY_REPORT.json/md."""
    esc = html.escape
    frames_before = int(summary.get("frames_before") or 0)
    actual_removed_frames = max(0, frames_before - int(global_frame))
    actual_savings_pct = round(actual_removed_frames * 100.0 / frames_before, 1) if frames_before > 0 else 0.0
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    skipped_cnt = len(skipped_short or [])
    skipped_note = f"（含跳过过短片段 {skipped_cnt} 条）" if skipped_cnt > 0 else ""
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>RoboData Studio 导出验收报告</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 860px; margin: 32px auto; padding: 0 20px; color: #0f172a; background: #f8fafc; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
  h1 {{ font-size: 20px; margin: 0 0 8px; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 14px; }}
  .kpi {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; }}
  .kpi .k {{ font-size: 12px; color: #64748b; }}
  .kpi .v {{ font-size: 18px; font-weight: 700; margin-top: 4px; }}
  .mono {{ font-family: ui-monospace, monospace; font-size: 12px; color: #334155; word-break: break-all; }}
</style>
</head>
<body>
  <div class="card">
    <h1>RoboData Studio 清洗导出验收报告</h1>
    <div class="mono">输出目录：{esc(str(target))}</div>
    <div class="mono" style="margin-top:4px;">版本：v{esc(APP_VERSION)}（规则 {esc(RULE_VERSION)}） · 生成时间：{esc(generated_at)}</div>
    <div class="grid">
      <div class="kpi"><div class="k">保留轨迹{esc(skipped_note)}</div><div class="v">{summary.get('episodes_before', 0)} → {exported_episodes}</div></div>
      <div class="kpi"><div class="k">总帧数（净省 {actual_removed_frames} 帧 / {actual_savings_pct}%）</div><div class="v">{frames_before} → {global_frame}</div></div>
      <div class="kpi"><div class="k">综合评分</div><div class="v">{summary.get('avg_score_before', 0)} → {summary.get('avg_score_after', 0)}</div></div>
    </div>
  </div>
  <div class="card">
    <div><strong>导出模式：</strong>{esc(effective_mode)} · <strong>加速引擎：</strong>{esc(accel_label)} · <strong>耗时：</strong>{elapsed_ms} ms</div>
    <div style="margin-top:8px;"><strong>跳过过短片段：</strong>{skipped_cnt} 条</div>
    <div style="margin-top:8px;"><strong>非破坏性信号治理：</strong>毛刺几何修复 {summary.get('repaired_spike_count', 0)} 处 · 控制滞后对齐 {summary.get('lag_aligned_episodes', 0)} 条 · 几何保真平滑 {summary.get('smoothed_episodes', 0)} 条</div>
    <div style="margin-top:8px;"><strong>PTS 容差自检：</strong>{'SKIPPED（非 LeRobot v3 格式）' if ts_verify.get('skipped_format') else ('PASS' if ts_verify.get('ok') else 'WARN')}（校验 {ts_verify.get('checked_segments', 0)} 段，最大漂移 {ts_verify.get('max_duration_drift_s', 0)} s）</div>
  </div>
</body>
</html>
"""
    out = target / "QUALITY_REPORT.html"
    out.write_text(doc, encoding="utf-8")
    return out
