"""Standalone HTML quality report generator for RoboData Studio exports."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any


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
) -> Path:
    """Save a standalone printable QUALITY_REPORT.html next to QUALITY_REPORT.json/md."""
    esc = html.escape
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
    <div class="grid">
      <div class="kpi"><div class="k">保留轨迹</div><div class="v">{summary.get('episodes_before', 0)} → {exported_episodes}</div></div>
      <div class="kpi"><div class="k">总帧数（精简 {summary.get('frame_savings_pct', 0)}%）</div><div class="v">{summary.get('frames_before', 0)} → {global_frame}</div></div>
      <div class="kpi"><div class="k">综合评分</div><div class="v">{summary.get('avg_score_before', 0)} → {summary.get('avg_score_after', 0)}</div></div>
    </div>
  </div>
  <div class="card">
    <div><strong>导出模式：</strong>{esc(effective_mode)} · <strong>加速引擎：</strong>{esc(accel_label)} · <strong>耗时：</strong>{elapsed_ms} ms</div>
    <div style="margin-top:8px;"><strong>非破坏性信号治理：</strong>毛刺几何修复 {summary.get('repaired_spike_count', 0)} 处 · 控制滞后对齐 {summary.get('lag_aligned_episodes', 0)} 条 · 几何保真平滑 {summary.get('smoothed_episodes', 0)} 条</div>
    <div style="margin-top:8px;"><strong>PTS 容差自检：</strong>{'SKIPPED（非 LeRobot v3 格式）' if ts_verify.get('skipped_format') else ('PASS' if ts_verify.get('ok') else 'WARN')}（校验 {ts_verify.get('checked_segments', 0)} 段，最大漂移 {ts_verify.get('max_duration_drift_s', 0)} s）</div>
  </div>
</body>
</html>
"""
    out = target / "QUALITY_REPORT.html"
    out.write_text(doc, encoding="utf-8")
    return out
