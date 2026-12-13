import {
  computeDatasetOverviewStats,
  computeDimensionScores,
  formatDurationCN,
  formatSessionLabel,
  getPlainRuleLabel,
} from './quality';
import type { DatasetInsights, ExportResponse, StudioSessionSnapshot } from './types';

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Generates a self-contained, printable warm-white HTML quality certificate report
 * (Chinese or English) that engineers/students can open directly in any browser or save as PDF.
 */
export function generateHtmlQualityReport(
  session: StudioSessionSnapshot,
  exportResult?: ExportResponse | null,
  insights?: DatasetInsights | null,
  lang: 'zh' | 'en' = 'zh',
): string {
  const isEn = lang === 'en';
  const tx = (zh: string, en: string) => (isEn ? en : zh);
  const s = session.summary;
  const stats = computeDatasetOverviewStats(session, lang);
  const displayLabel = formatSessionLabel(session, lang);
  const dims = computeDimensionScores(session.episodes, session.recipe, lang, insights);
  const nowStr = new Date().toLocaleString(isEn ? 'en-US' : 'zh-CN', { hour12: false });
  const scoreColor =
    s.avg_score_after >= 85 ? '#16a34a' : s.avg_score_after >= 70 ? '#d97706' : '#dc2626';

  const dimRows = dims
    .map(
      (d) => `
      <div class="dim-row">
        <div class="dim-head">
          <div>
            <div class="dim-title">${escapeHtml(d.title)}</div>
            <div class="dim-sub">${escapeHtml(d.subtitle)}</div>
          </div>
          <div class="dim-score">${d.before} → <strong>${d.after}</strong>${tx(' 分', '')}</div>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${d.after}%;background:${d.after >= 85 ? '#16a34a' : d.after >= 70 ? '#d97706' : '#dc2626'}"></div>
        </div>
      </div>`,
    )
    .join('');

  const issueRows =
    stats.issueBreakdown.length > 0
      ? stats.issueBreakdown
          .map(
            (item) =>
              `<span class="pill ${item.severity === 'error' ? 'pill-red' : 'pill-amber'}">${escapeHtml(getPlainRuleLabel(item.rule, item.label, lang))}${tx(`：${item.count} 条`, `: ${item.count} eps`)}</span>`,
          )
          .join('')
      : `<span class="pill pill-green">${tx('原数据集未检出任何异常项', 'No anomalies detected in source dataset')}</span>`;

  const annotatedCount = (s.relabeled_episodes ?? 0) + (s.segmented_episodes ?? 0);
  const outcome = insights?.outcome_triage;

  return `<!DOCTYPE html>
<html lang="${isEn ? 'en' : 'zh-CN'}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${tx('RoboData 数据体检与清洗报告', 'RoboData Dataset Quality & Curation Report')} — ${escapeHtml(displayLabel)}</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; padding: 32px 20px; background: #f7f6f2; color: #111827; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; line-height: 1.6; }
    .sheet { max-width: 820px; margin: 0 auto; background: #ffffff; border: 1px solid rgba(15,23,42,0.10); border-radius: 16px; padding: 36px; box-shadow: 0 8px 28px rgba(15,23,42,0.05); }
    .header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; border-bottom: 1px solid rgba(15,23,42,0.08); padding-bottom: 20px; }
    .brand { font-size: 13px; font-weight: 600; color: #0284c7; letter-spacing: 0.04em; text-transform: uppercase; }
    h1 { margin: 6px 0 4px; font-size: 24px; color: #111827; }
    .meta { font-size: 13px; color: #64748b; }
    .score-box { text-align: right; flex-shrink: 0; }
    .score-num { font-size: 40px; font-weight: 800; line-height: 1; color: ${scoreColor}; }
    .score-sub { font-size: 12px; color: #64748b; margin-top: 4px; }
    .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 22px 0; }
    .card { background: #f8fafc; border: 1px solid rgba(15,23,42,0.08); border-radius: 12px; padding: 14px; }
    .card-k { font-size: 12px; color: #64748b; }
    .card-v { font-size: 20px; font-weight: 700; margin-top: 4px; color: #111827; }
    .section-title { font-size: 15px; font-weight: 700; margin: 26px 0 12px; color: #111827; }
    .dim-row { margin-bottom: 14px; }
    .dim-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
    .dim-title { font-size: 14px; font-weight: 600; }
    .dim-sub { font-size: 12px; color: #64748b; }
    .dim-score { font-size: 13px; color: #475569; }
    .bar-track { height: 8px; border-radius: 99px; background: #e2e8f0; overflow: hidden; }
    .bar-fill { height: 100%; border-radius: 99px; }
    .pipeline { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
    .step { border: 1px solid rgba(15,23,42,0.08); border-radius: 10px; padding: 12px; background: #ffffff; }
    .tag { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 99px; margin-bottom: 6px; }
    .tag-auto { background: rgba(37,99,235,0.1); color: #2563eb; }
    .tag-human { background: rgba(234,88,12,0.1); color: #ea580c; }
    .step-t { font-size: 13px; font-weight: 700; }
    .step-d { font-size: 12px; color: #475569; margin-top: 4px; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; }
    .pill { font-size: 12px; padding: 4px 10px; border-radius: 99px; font-weight: 500; }
    .pill-red { background: rgba(220,38,38,0.1); color: #dc2626; }
    .pill-amber { background: rgba(217,119,6,0.12); color: #b45309; }
    .pill-green { background: rgba(22,163,74,0.1); color: #15803d; }
    .export-box { margin-top: 22px; background: rgba(22,163,74,0.07); border: 1px solid rgba(22,163,74,0.22); border-radius: 12px; padding: 16px; font-size: 13px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; word-break: break-all; color: #0f172a; }
    .footer { margin-top: 26px; padding-top: 14px; border-top: 1px solid rgba(15,23,42,0.08); font-size: 12px; color: #64748b; display: flex; justify-content: space-between; }
    @media print { body { background: #fff; padding: 0; } .sheet { box-shadow: none; border: none; padding: 12px; } }
    @media (max-width: 640px) { .grid-4, .pipeline { grid-template-columns: repeat(2, 1fr); } }
  </style>
</head>
<body>
  <div class="sheet">
    <div class="header">
      <div>
        <div class="brand">${tx('RoboData Studio · 具身数据体检报告', 'RoboData Studio · Embodied Dataset Quality Report')}</div>
        <h1>${escapeHtml(displayLabel)}</h1>
        <div class="meta">${tx(
          `生成时间：${escapeHtml(nowStr)} · 格式：${escapeHtml(session.format_version)} · 相机：${stats.cameraCount} 路 · 任务：${stats.uniqueTasksCount} 种 · 总时长：${escapeHtml(formatDurationCN(stats.totalDurationS, lang))}`,
          `Generated: ${escapeHtml(nowStr)} · Format: ${escapeHtml(session.format_version)} · Cameras: ${stats.cameraCount} · Tasks: ${stats.uniqueTasksCount} · Duration: ${escapeHtml(formatDurationCN(stats.totalDurationS, lang))}`,
        )}</div>
      </div>
      <div class="score-box">
        <div class="score-num">${s.avg_score_after}</div>
        <div class="score-sub">${tx(`清洗后综合健康分（原 ${s.avg_score_before} 分）`, `Curated Health Score (was ${s.avg_score_before})`)}</div>
      </div>
    </div>

    <div class="grid-4">
      <div class="card">
        <div class="card-k">${tx('有效轨迹数', 'Kept Episodes')}</div>
        <div class="card-v">${s.episodes_before} → ${exportResult ? exportResult.episodes_exported : s.episodes_after}${tx(' 条', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('已剔除坏数据', 'Dropped Episodes')}</div>
        <div class="card-v">${s.dropped_count}${tx(' 条', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('已剪掉发呆废帧', 'Trimmed Idle Frames')}</div>
        <div class="card-v">${s.trimmed_frames}${tx(' 帧', 'f')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('硬故障残留', 'Remaining Hard Errors')}</div>
        <div class="card-v">${s.hard_errors_before} → ${s.hard_errors_after}${tx(' 条', '')}</div>
      </div>
    </div>

    <div class="section-title">${tx('四维具身数据健康评分（结构 · 物理控制 · 视觉可用性 · 多样性与一致性）', '4D Embodied Data Health Scores (Schema · Physics/Control · Vision · Diversity/Consistency)')}</div>
    ${dimRows}

    <div class="section-title">${tx('原数据检出问题分布', 'Detected Source Anomalies')}</div>
    <div class="pills">${issueRows}</div>

    ${
      insights
        ? `<div class="section-title">${tx('数据集分布洞察与任务成败初筛（第 3 / 4 层）', 'Dataset Distribution & Layer-3 Task Outcome Triage')}</div>
    <div class="grid-4">
      <div class="card">
        <div class="card-k">${tx('分布健康度', 'Diversity Score')}</div>
        <div class="card-v">${insights.diversity_score}${tx(' 分', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('任务均衡', 'Task Balance')}</div>
        <div class="card-v">${tx(`${insights.task_balance.unique_tasks} 种（比值 ${insights.task_balance.imbalance_ratio}×）`, `${insights.task_balance.unique_tasks} (${insights.task_balance.imbalance_ratio}×)`)}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('第 3 层成败完成率', 'Layer-3 Completion')}</div>
        <div class="card-v">${outcome ? `${outcome.completion_rate_pct}%` : '100%'}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('疑似重复轨迹', 'Near-Duplicates')}</div>
        <div class="card-v">${insights.duplicate_clusters.duplicate_episode_count}${tx(' 条', '')}</div>
      </div>
    </div>
    <div class="grid-4" style="margin-top:12px;">
      <div class="card">
        <div class="card-k">${tx('状态-动作多模态冲突', 'Action Conflicts')}</div>
        <div class="card-v">${insights.action_conflicts ? `${insights.action_conflicts.conflict_pair_count}${tx(' 组', ' pairs')} (${insights.action_conflicts.conflict_rate_pct}%)` : '0'}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('工作空间覆盖率', 'Workspace Coverage')}</div>
        <div class="card-v">${insights.workspace_coverage ? `${insights.workspace_coverage.grid_coverage_pct}%` : 'N/A'}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('控制滞后对齐', 'Lag Aligned')}</div>
        <div class="card-v">${s.lag_aligned_episodes ?? 0}${tx(' 条', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('几何保真平滑', 'Geometry Smoothed')}</div>
        <div class="card-v">${s.smoothed_episodes ?? 0}${tx(' 条', '')}</div>
      </div>
    </div>`
        : ''
    }

    <div class="section-title">${tx('后处理四步流水线执行记录', '4-Step Curation Pipeline Summary')}</div>
    <div class="pipeline">
      <div class="step">
        <span class="tag tag-auto">${tx('机器自动', 'Auto')}</span>
        <div class="step-t">${tx('① 导入与对齐', '① Import & Align')}</div>
        <div class="step-d">${tx(`✓ 已完成格式识别与 ${stats.totalEpisodes} 条轨迹对齐扫描`, `✓ Schema detected across ${stats.totalEpisodes} episodes`)}</div>
      </div>
      <div class="step">
        <span class="tag tag-auto">${tx('自动 + 人工', 'Auto + Human')}</span>
        <div class="step-t">${tx('② 体检与洗片', '② Inspect & Clean')}</div>
        <div class="step-d">${tx(`✓ 剔除 ${s.dropped_count} 条坏片，裁剪 ${s.trimmed_episodes} 条头尾发呆`, `✓ Dropped ${s.dropped_count}, trimmed ${s.trimmed_episodes} episodes`)}</div>
      </div>
      <div class="step">
        <span class="tag tag-human">${tx('人工介入', 'Human')}</span>
        <div class="step-t">${tx('③ 标注与切段', '③ Relabel & Split')}</div>
        <div class="step-d">${annotatedCount > 0 ? tx(`✓ 已修改/切段 ${annotatedCount} 条轨迹`, `✓ Relabeled/split ${annotatedCount} episodes`) : tx('○ 已跳过（保留原始任务标注）', '○ Skipped (kept original task labels)')}</div>
      </div>
      <div class="step">
        <span class="tag tag-auto">${tx('机器自动', 'Auto')}</span>
        <div class="step-t">${tx('④ 终检与导出', '④ Verify & Export')}</div>
        <div class="step-d">${exportResult ? tx(`✓ 已导出标准 LeRobot v3（${exportResult.episodes_exported} 条）`, `✓ Exported LeRobot v3 (${exportResult.episodes_exported} eps)`) : tx('● 已完成预检', '● Preflight passed')}</div>
      </div>
    </div>

    ${
      exportResult
        ? `<div class="export-box">
            <div><strong>${tx('导出结果已验证通过', 'Export Verified')}</strong>${tx('（原目录 100% 只读未改动，已重算完整统计参数）', ' (100% read-only source; meta/stats.json recomputed)')}</div>
            <div class="mono" style="margin-top:6px;">${tx('输出位置：', 'Output: ')}${escapeHtml(exportResult.output_dir)}</div>
            <div style="margin-top:4px;color:#475569;">${tx(`导出条数：${exportResult.episodes_exported} 条 · 导出帧数：${exportResult.frames_exported} 帧 · 耗时：${exportResult.elapsed_ms} ms`, `Episodes: ${exportResult.episodes_exported} · Frames: ${exportResult.frames_exported} · Time: ${exportResult.elapsed_ms} ms`)}${exportResult.acceleration ? ` · ${escapeHtml(lang === 'en' ? exportResult.acceleration.label_en : exportResult.acceleration.label_zh)}` : ''}</div>
          </div>`
        : ''
    }

    <div class="footer">
      <span>${tx('由 RoboData Studio 自动生成（可在浏览器按 Ctrl+P / ⌘+P 另存为 PDF）', 'Generated by RoboData Studio (Press Ctrl+P / ⌘+P to save as PDF)')}</span>
      <span>${tx('原始路径：', 'Source: ')}${escapeHtml(session.root_path)}</span>
    </div>
  </div>
</body>
</html>`;
}
