import { useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  CopyCheck,
  GitFork,
  Grid2x2,
  Layers,
  Loader2,
  Target,
  Trash2,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { DatasetInsights } from '../types';

interface DatasetInsightsPanelProps {
  insights: DatasetInsights | null;
  loading: boolean;
  error?: string | null;
  busy: boolean;
  onJumpEpisode: (episodeIndex: number) => void;
  onDropDuplicates: (episodeIndices: number[]) => Promise<void>;
}

function formatNum(val: number): string {
  if (!Number.isFinite(val)) return '0';
  const abs = Math.abs(val);
  if (abs >= 100) return val.toFixed(0);
  if (abs >= 10) return val.toFixed(1);
  return val.toFixed(2);
}

export function DatasetInsightsPanel({
  insights,
  loading,
  error = null,
  busy,
  onJumpEpisode,
  onDropDuplicates,
}: DatasetInsightsPanelProps) {
  const { lang, t } = useI18n();
  const [showAllChannels, setShowAllChannels] = useState(false);

  if (!insights && !loading && !error) {
    return null;
  }

  const channels = insights?.channel_coverage.channels ?? [];
  const visibleChannels = showAllChannels ? channels : channels.slice(0, 6);
  const dup = insights?.duplicate_clusters;
  const outcome = insights?.outcome_triage;
  const conflicts = insights?.action_conflicts;
  const coverage = insights?.workspace_coverage;
  const divSel = insights?.diversity_selection;
  const dedupTargets =
    divSel && divSel.recommended_drop_indices.length > 0
      ? divSel.recommended_drop_indices
      : (dup?.redundant_episode_indices ?? []);
  const tasks = insights?.task_balance.tasks ?? [];
  const dur = insights?.duration_stats;

  return (
    <section
      aria-label={t('数据集分布洞察', 'Dataset Distribution Insights')}
      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs space-y-3.5"
    >
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
          <h2 className="text-sm font-bold text-[var(--fg-primary)]">{t('数据集分布洞察', 'Dataset Distribution Insights')}</h2>
          {insights && (
            <span className="rounded-md bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--fg-muted)]">
              {t(`当前有效 ${insights.active_episodes} 条`, `${insights.active_episodes} active`)} · {insights.elapsed_ms.toFixed(0)}ms
            </span>
          )}
        </div>

        {loading && !insights ? (
          <div className="inline-flex items-center gap-1.5 text-xs text-[var(--fg-muted)]">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <span>{t('分析分布中…', 'Analyzing…')}</span>
          </div>
        ) : insights ? (
          <div className="flex items-center gap-2">
            <span
              className={cn(
                'inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-mono text-xs font-semibold',
                insights.status === 'good'
                  ? 'bg-[var(--ok-soft)] text-[var(--ok)]'
                  : 'bg-[var(--warn-soft)] text-[var(--warn)]',
              )}
            >
              {insights.status === 'good' ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : (
                <AlertTriangle className="h-3.5 w-3.5" />
              )}
              <span>{t(`分布健康度 ${insights.diversity_score}`, `Diversity ${insights.diversity_score}`)}</span>
            </span>
          </div>
        ) : null}
      </div>

      {error && !insights && (
        <div
          role="alert"
          className="rounded-lg border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]"
        >
          {t(`分布洞察计算失败：${error}`, `Failed to load distribution insights: ${translateBackendText(error, lang)}`)}
        </div>
      )}

      {/* Actionable Alerts Strip (Only shown when real dataset-level anomalies exist) */}
      {insights && insights.alerts.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {insights.alerts.map((alert) => {
            const enTitle =
              alert.kind === 'duplicate_trajectories'
                ? `${dup?.clusters.length ?? 1} duplicate trajectory group(s) (${alert.episodes.length} droppable)`
                : alert.kind === 'task_imbalance'
                  ? `Task distribution skew (${insights.task_balance.imbalance_ratio}× max/min)`
                  : alert.kind === 'constant_channels'
                    ? `${insights.channel_coverage.constant_channels} zero-variance channel(s)`
                    : alert.kind === 'outlier_squeezed_channels' || alert.kind === 'outlier_squeezed'
                      ? `${insights.channel_coverage.squeezed_channels} long-tail outlier channel(s)`
                      : alert.kind === 'suspected_task_failures'
                        ? `Layer-3 outcome triage: ${outcome?.suspected_failure_count ?? alert.episodes.length} suspected incomplete/failed episode(s)`
                        : alert.kind === 'action_conflicts'
                          ? `${conflicts?.conflict_pair_count ?? 1} state-action conflict pair(s) (${conflicts?.conflict_rate_pct ?? 0}%)`
                          : alert.kind === 'workspace_hotspot'
                            ? `Workspace over-concentrated (top-2 cells ${coverage?.top2_cell_concentration_pct ?? 0}%)`
                            : alert.title;
            return (
              <span
                key={alert.kind}
                title={t(alert.detail, enTitle)}
                className="inline-flex items-center gap-1.5 rounded-md border border-amber-300/70 bg-[var(--warn-soft)] px-2.5 py-1 text-xs font-medium text-[var(--warn)]"
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                <span>{t(alert.title, enTitle)}</span>
              </span>
            );
          })}
        </div>
      )}

      {/* 3-Column Bento Grid: Task & Duration | Channel Coverage | Duplicate Detection */}
      {insights && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
          {/* 1. Task Balance & Duration Distribution (4 cols) */}
          <div className="lg:col-span-4 flex flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2.5">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <Layers className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                  <span>{t(`任务均衡（${insights.task_balance.unique_tasks} 种）`, `Task Balance (${insights.task_balance.unique_tasks})`)}</span>
                </span>
                {insights.task_balance.imbalance_flagged && (
                  <span className="rounded bg-[var(--warn-soft)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--warn)]">
                    {t(`偏科 ${insights.task_balance.imbalance_ratio}×`, `Skew ${insights.task_balance.imbalance_ratio}×`)}
                  </span>
                )}
              </div>

              {tasks.length === 0 ? (
                <div className="py-3 text-center text-xs text-[var(--fg-muted)]">{t('暂无有效轨迹', 'No active episodes')}</div>
              ) : (
                <div className="space-y-1.5">
                  {tasks.slice(0, 5).map((item) => (
                    <div key={item.task} className="space-y-0.5" title={`${translateBackendText(item.task, lang)}: ${item.episodes} eps / ${item.frames}f`}>
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="truncate text-[var(--fg-secondary)]">{translateBackendText(item.task, lang)}</span>
                        <span className="shrink-0 font-mono text-[var(--fg-primary)]">
                          {t(`${item.episodes}条`, `${item.episodes} ep`)} ({item.pct}%)
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-slate-800">
                        <div
                          className="h-full rounded-full bg-indigo-600 dark:bg-indigo-400 transition-all"
                          style={{ width: `${Math.max(4, Math.min(100, item.pct))}%` }}
                        />
                      </div>
                    </div>
                  ))}
                  {tasks.length > 5 && (
                    <div className="text-[11px] text-[var(--fg-muted)]">{t(`另有 ${tasks.length - 5} 项任务`, `+${tasks.length - 5} more tasks`)}</div>
                  )}
                </div>
              )}
            </div>

            {dur && (
              <div className="grid grid-cols-3 gap-1.5 border-t border-[var(--border-subtle)] pt-2 text-center">
                <div className="rounded bg-[var(--bg-panel)] px-1.5 py-1">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('最短', 'Min')}</div>
                  <div className="font-mono text-xs font-semibold text-[var(--fg-primary)]">{dur.min_s}s</div>
                </div>
                <div className="rounded bg-[var(--bg-panel)] px-1.5 py-1">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('中位时长', 'Median')}</div>
                  <div className="font-mono text-xs font-semibold text-[var(--fg-primary)]">{dur.p50_s}s</div>
                </div>
                <div className="rounded bg-[var(--bg-panel)] px-1.5 py-1">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('最长', 'Max')}</div>
                  <div className="font-mono text-xs font-semibold text-[var(--fg-primary)]">{dur.max_s}s</div>
                </div>
              </div>
            )}
          </div>

          {/* 2. Per-Channel Action / Joint Coverage Sparkbars (4 cols) */}
          <div className="lg:col-span-4 flex flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-[var(--fg-primary)]">
                {t(
                  `动作覆盖分布（${insights.channel_coverage.source_field} · ${channels.length} 维）`,
                  `Action Coverage (${insights.channel_coverage.source_field} · ${channels.length}D)`,
                )}
              </span>
              {channels.length > 6 && (
                <button
                  type="button"
                  onClick={() => setShowAllChannels((v) => !v)}
                  className="text-[11px] font-medium text-indigo-600 hover:underline dark:text-indigo-400 cursor-pointer"
                >
                  {showAllChannels ? t('收起', 'Collapse') : t(`展开全部 ${channels.length} 维`, `Show all ${channels.length}D`)}
                </button>
              )}
            </div>

            {channels.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--fg-muted)]">{t('无可分析的数值通道', 'No numeric channels')}</div>
            ) : (
              <div className="grid grid-cols-2 gap-1.5">
                {visibleChannels.map((ch) => (
                  <div
                    key={ch.index}
                    title={`${ch.name}：min=${ch.min}, q01=${ch.q01}, q50=${ch.q50}, q99=${ch.q99}, max=${ch.max}, std=${ch.std}`}
                    className={cn(
                      'rounded-md border px-2 py-1.5 space-y-1',
                      ch.is_constant
                        ? 'border-rose-200 bg-rose-50/50 dark:border-rose-500/30 dark:bg-rose-500/10'
                        : ch.outlier_squeezed
                          ? 'border-amber-200 bg-amber-50/50 dark:border-amber-500/30 dark:bg-amber-500/10'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                    )}
                  >
                    <div className="flex items-center justify-between gap-1 text-[10px]">
                      <span className="truncate font-mono font-semibold text-[var(--fg-primary)]">{ch.name}</span>
                      {ch.is_constant ? (
                        <span className="shrink-0 font-semibold text-[var(--danger)]">{t('零方差', 'Zero Var')}</span>
                      ) : ch.outlier_squeezed ? (
                        <span className="shrink-0 font-semibold text-[var(--warn)]">{t('长尾', 'Outlier')}</span>
                      ) : (
                        <span className="shrink-0 font-mono text-[var(--fg-muted)]">
                          {formatNum(ch.q01)}~{formatNum(ch.q99)}
                        </span>
                      )}
                    </div>
                    <div className="flex h-6 items-end gap-[2px]">
                      {ch.bins.map((h, i) => (
                        <div
                          key={i}
                          style={{ height: `${Math.max(h > 0 ? 12 : 4, h)}%` }}
                          className={cn(
                            'flex-1 rounded-t-[1px]',
                            ch.is_constant
                              ? 'bg-rose-500/80'
                              : ch.outlier_squeezed
                                ? 'bg-amber-500/85'
                                : h > 0
                                  ? 'bg-indigo-600/80 dark:bg-indigo-400/80'
                                  : 'bg-slate-200/70 dark:bg-slate-800',
                          )}
                        />
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 3. Near-Duplicate / Repeated Trajectory Detection (4 cols) */}
          <div className="lg:col-span-4 flex flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2.5">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <CopyCheck className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                  <span>{t('相似/重复轨迹', 'Near-Duplicate Trajectories')}</span>
                </span>
                <span className="font-mono text-[11px] text-[var(--fg-muted)]">
                  {t(`已比对 ${dup?.checked_episodes ?? 0} 条`, `${dup?.checked_episodes ?? 0} checked`)}
                </span>
              </div>

              {!dup || dup.clusters.length === 0 ? (
                <div className="flex flex-col items-center justify-center rounded-md border border-dashed border-emerald-300/70 bg-[var(--ok-soft)]/50 px-3 py-5 text-center">
                  <CheckCircle2 className="mb-1 h-4 w-4 text-[var(--ok)]" />
                  <div className="text-xs font-semibold text-[var(--ok)]">{t('未发现重复或高度雷同轨迹', 'No duplicate trajectories found')}</div>
                  <div className="mt-0.5 text-[11px] text-[var(--fg-muted)]">{t('轨迹动作曲线相互独立', 'All action trajectories are distinct')}</div>
                </div>
              ) : (
                <div className="space-y-1.5 max-h-36 overflow-y-auto pr-0.5">
                  {dup.clusters.slice(0, 6).map((cluster) => (
                    <div
                      key={cluster.cluster_id}
                      className="rounded-md border border-amber-200/80 bg-[var(--bg-panel)] px-2.5 py-1.5 space-y-1 dark:border-amber-500/30"
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="font-semibold text-[var(--warn)]">
                          {cluster.kind === 'exact_duplicate' ? t('完全重复', 'Exact dup') : t('高度相似', 'Near dup')} · {t('相似度', 'Sim')} {cluster.similarity_pct}%
                        </span>
                        <span className="font-mono text-[10px] text-[var(--fg-muted)]">
                          {t(`${cluster.episodes.length} 条`, `${cluster.episodes.length} eps`)}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {cluster.episodes.map((epIdx, idxPos) => (
                          <button
                            key={epIdx}
                            type="button"
                            onClick={() => onJumpEpisode(epIdx)}
                            title={
                              idxPos === 0
                                ? t(`点击查看 #${epIdx}（首条保留基准）`, `Inspect #${epIdx} (primary kept reference)`)
                                : t(`点击查看 #${epIdx}（疑似重复）`, `Inspect #${epIdx} (suspected duplicate)`)
                            }
                            className={cn(
                              'rounded border px-1.5 py-0.5 font-mono text-[11px] transition-colors cursor-pointer hover:border-indigo-400',
                              idxPos === 0
                                ? 'border-indigo-200 bg-indigo-50/70 text-indigo-800 dark:border-indigo-500/30 dark:bg-indigo-500/15 dark:text-indigo-200'
                                : 'border-amber-200 bg-amber-50/70 text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/15 dark:text-amber-200',
                            )}
                          >
                            #{epIdx}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {dedupTargets.length > 0 && (
              <Button
                variant="warning"
                size="sm"
                disabled={busy}
                onClick={() => void onDropDuplicates(dedupTargets)}
                className="w-full h-8 text-xs font-semibold"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>{t(`按多样性保留高分代表，剔除 ${dedupTargets.length} 条重复`, `Keep best reps, drop ${dedupTargets.length} duplicates`)}</span>
              </Button>
            )}
          </div>
        </div>
      )}

      {/* v2.2 Training Toxicity Row: State-Action Multi-Modal Conflicts + 8x8 Workspace Coverage Heatmap */}
      {insights && (conflicts || coverage) && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
          {/* State-Action Conflict Card (7 cols) */}
          {conflicts && (
            <div className="lg:col-span-7 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <GitFork className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                  <span>{t('状态-动作多模态冲突体检', 'State-Action Multi-Modal Conflicts')}</span>
                </span>
                <span
                  className={cn(
                    'rounded px-2 py-0.5 font-mono text-[11px] font-semibold',
                    conflicts.flagged
                      ? 'bg-[var(--warn-soft)] text-[var(--warn)]'
                      : 'bg-[var(--ok-soft)] text-[var(--ok)]',
                  )}
                >
                  {conflicts.flagged
                    ? t(`${conflicts.conflict_pair_count} 组冲突 · ${conflicts.conflict_rate_pct}%`, `${conflicts.conflict_pair_count} pairs · ${conflicts.conflict_rate_pct}%`)
                    : t(`动作一致 (${conflicts.checked_anchors} 锚点)`, `Consistent (${conflicts.checked_anchors} anchors)`)}
                </span>
              </div>

              {conflicts.top_conflicts.length === 0 ? (
                <div className="text-[11px] text-[var(--fg-muted)]">
                  {t('同任务相似物理状态下未检测到相反动作冲突，适合直接训练 BC / ACT。', 'No opposing actions detected at matching physical states across episodes.')}
                </div>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {conflicts.top_conflicts.slice(0, 8).map((item) => (
                    <button
                      key={`${item.episode_a}-${item.episode_b}-${item.frame_a}`}
                      type="button"
                      onClick={() => onJumpEpisode(item.episode_a)}
                      title={t(
                        `#${item.episode_a}@${item.frame_a}f 与 #${item.episode_b}@${item.frame_b}f 动作余弦 ${item.cosine_sim}（点击复核）`,
                        `#${item.episode_a}@${item.frame_a}f vs #${item.episode_b}@${item.frame_b}f cos=${item.cosine_sim}`,
                      )}
                      className="inline-flex items-center gap-1.5 rounded-md border border-amber-300/80 bg-[var(--bg-panel)] px-2 py-1 text-[11px] transition-colors hover:border-indigo-400 cursor-pointer dark:border-amber-500/35"
                    >
                      <span className="font-mono font-bold text-[var(--warn)]">#{item.episode_a} ↔ #{item.episode_b}</span>
                      <span className="font-mono text-[10px] text-[var(--fg-muted)]">cos {item.cosine_sim}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 8x8 Workspace Coverage Heatmap (5 cols) */}
          {coverage && (
            <div className="lg:col-span-5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <Grid2x2 className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                  <span>{t(`工作空间 2D 覆盖 (${coverage.axis_labels.join('×')})`, `Workspace 2D Coverage (${coverage.axis_labels.join('×')})`)}</span>
                </span>
                <span
                  className={cn(
                    'rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold',
                    coverage.hotspot_flagged
                      ? 'bg-[var(--warn-soft)] text-[var(--warn)]'
                      : 'bg-[var(--bg-panel)] text-[var(--fg-secondary)]',
                  )}
                >
                  {t(`覆盖 ${coverage.grid_coverage_pct}% · 熵 ${coverage.spatial_entropy_score}`, `Cov ${coverage.grid_coverage_pct}% · Ent ${coverage.spatial_entropy_score}`)}
                </span>
              </div>

              <div className="flex items-center gap-3">
                <div
                  className="grid gap-[2px] shrink-0"
                  style={{ gridTemplateColumns: `repeat(${coverage.grid_size}, 14px)` }}
                  aria-label={t('工作空间覆盖热力图', 'Workspace coverage heatmap')}
                >
                  {coverage.grid.flatMap((row, rIdx) =>
                    row.map((cnt, cIdx) => {
                      const ratio = coverage.grid_max > 0 ? cnt / coverage.grid_max : 0;
                      const opacity = cnt === 0 ? 0.08 : Math.min(1, 0.22 + ratio * 0.78);
                      return (
                        <div
                          key={`${rIdx}-${cIdx}`}
                          title={`${cnt}`}
                          className="h-3.5 w-3.5 rounded-[2px] bg-indigo-600 dark:bg-indigo-400"
                          style={{ opacity }}
                        />
                      );
                    }),
                  )}
                </div>
                <div className="space-y-1 text-[11px] text-[var(--fg-secondary)]">
                  <div>{t(`占格：${coverage.occupied_cells}/${coverage.grid_size * coverage.grid_size}`, `Cells: ${coverage.occupied_cells}/${coverage.grid_size * coverage.grid_size}`)}</div>
                  <div>{t(`前 2 热点集中度：${coverage.top2_cell_concentration_pct}%`, `Top-2 hotspot: ${coverage.top2_cell_concentration_pct}%`)}</div>
                  <div className="text-[10px] text-[var(--fg-muted)]">
                    {coverage.hotspot_flagged
                      ? t('提示：样本扎堆狭窄区域，建议补充边缘位姿采集', 'Tip: Samples cluster tightly; add edge poses')
                      : t('空间分布健康，颜色越深代表采样越密', 'Balanced coverage; darker = denser samples')}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Layer-3 Task Outcome & Suspected Failure Triage Strip */}
      {outcome && outcome.evaluated_episodes > 0 && (
        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
              <Target className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              <span>{t('第 3 层 · 任务成败语义初筛（不自动误删，点击直达视频复核）', 'Layer-3 · Task Outcome Triage (Non-destructive; click episode to review)')}</span>
            </span>
            <span
              className={cn(
                'rounded px-2 py-0.5 font-mono text-[11px] font-semibold',
                outcome.suspected_failure_count === 0
                  ? 'bg-[var(--ok-soft)] text-[var(--ok)]'
                  : 'bg-[var(--warn-soft)] text-[var(--warn)]',
              )}
            >
              {outcome.suspected_failure_count === 0
                ? t(`全数动作完整 (${outcome.evaluated_episodes}/${outcome.evaluated_episodes})`, `All complete (${outcome.evaluated_episodes}/${outcome.evaluated_episodes})`)
                : t(
                    `疑似未完成 ${outcome.suspected_failure_count} 条 · 完成度 ${outcome.completion_rate_pct}%`,
                    `${outcome.suspected_failure_count} suspected fail · ${outcome.completion_rate_pct}% complete`,
                  )}
            </span>
          </div>

          {outcome.flagged_episodes.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-0.5">
              {outcome.flagged_episodes.slice(0, 12).map((item) => (
                <button
                  key={item.episode_index}
                  type="button"
                  onClick={() => onJumpEpisode(item.episode_index)}
                  title={t(item.summary_zh, item.summary_en)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-amber-300/80 bg-[var(--bg-panel)] px-2.5 py-1 text-xs transition-colors hover:border-indigo-400 cursor-pointer dark:border-amber-500/35"
                >
                  <span className="font-mono font-bold text-[var(--warn)]">#{item.episode_index}</span>
                  <span className="max-w-[240px] truncate text-[11px] text-[var(--fg-secondary)]">
                    {t(item.summary_zh, item.summary_en)}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
