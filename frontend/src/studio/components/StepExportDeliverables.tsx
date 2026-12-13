import { CheckCircle2 } from 'lucide-react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { ExportFormatOption, ExportResponse, StudioSessionSnapshot } from '../types';

interface StepExportPipelineBarProps {
  summary: StudioSessionSnapshot['summary'];
  exportResult: ExportResponse | null;
}

export function StepExportPipelineBar({ summary: s, exportResult }: StepExportPipelineBarProps) {
  const { t } = useI18n();
  const repaired = s.repaired_spike_count ?? 0;
  const lagAligned = s.lag_aligned_episodes ?? 0;
  const smoothed = s.smoothed_episodes ?? 0;
  const hasInspectEdits =
    s.dropped_count > 0 || s.trimmed_episodes > 0 || repaired > 0 || lagAligned > 0 || smoothed > 0;
  const inspectZhParts = [
    s.dropped_count > 0 || s.trimmed_episodes > 0 ? `删${s.dropped_count} · 剪${s.trimmed_episodes}` : '',
    repaired > 0 ? `修${repaired}点` : '',
    lagAligned > 0 ? `对齐${lagAligned}` : '',
    smoothed > 0 ? `平滑${smoothed}` : '',
  ].filter(Boolean);
  const inspectEnParts = [
    s.dropped_count > 0 || s.trimmed_episodes > 0 ? `-${s.dropped_count} drop · ${s.trimmed_episodes} trim` : '',
    repaired > 0 ? `${repaired} fix` : '',
    lagAligned > 0 ? `${lagAligned} lag` : '',
    smoothed > 0 ? `${smoothed} smooth` : '',
  ].filter(Boolean);

  const relabeled = s.relabeled_episodes ?? 0;
  const segmented = s.segmented_episodes ?? 0;
  const hasAnnotated = relabeled > 0 || segmented > 0;
  const annotateStat = !hasAnnotated
    ? t('跳过', 'Skipped')
    : relabeled > 0 && segmented > 0
      ? t(`改${relabeled} · 切${segmented}条`, `${relabeled} relabel · ${segmented} split`)
      : relabeled > 0
        ? t(`改 ${relabeled} 条`, `${relabeled} relabeled`)
        : t(`切 ${segmented} 条`, `${segmented} split`);

  const pipelineNodes = [
    {
      num: '01',
      title: t('导入对齐', 'Import'),
      isHuman: false,
      done: true,
      stat: t(`${s.episodes_before} 条`, `${s.episodes_before} eps`),
    },
    {
      num: '02',
      title: t('体检洗片', 'Inspect'),
      isHuman: false,
      done: true,
      stat: !hasInspectEdits ? t('未修改（0 项）', 'Unmodified (0)') : t(inspectZhParts.join(' · '), inspectEnParts.join(' · ')),
    },
    {
      num: '03',
      title: t('标注切段', 'Relabel'),
      isHuman: true,
      done: hasAnnotated,
      stat: annotateStat,
    },
    {
      num: '04',
      title: t('终检导出', 'Export'),
      isHuman: false,
      done: Boolean(exportResult),
      stat: exportResult ? t(`${exportResult.episodes_exported} 条 ✓`, `${exportResult.episodes_exported} eps ✓`) : t('待导出', 'Pending'),
    },
  ];

  return (
    <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 shadow-2xs">
      <div className="mb-2.5 flex items-center justify-between text-xs">
        <span className="font-semibold text-[var(--fg-primary)]">{t('后处理流水线执行总览', 'Post-Processing Pipeline Summary')}</span>
        <div className="flex items-center gap-3 text-[11px] text-[var(--fg-muted)]">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--auto-blue)]" />
            <span>{t('自动', 'Auto')}</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--human-orange)]" />
            <span>{t('人工', 'Human')}</span>
          </span>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {pipelineNodes.map((node) => (
          <div
            key={node.num}
            className={cn(
              'flex items-center justify-between rounded-lg border px-3 py-2',
              node.done
                ? 'border-indigo-200/80 bg-indigo-50/40 dark:border-indigo-500/30 dark:bg-indigo-500/10'
                : 'border-[var(--border-subtle)] bg-[var(--bg-canvas)]',
            )}
          >
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'h-1.5 w-1.5 shrink-0 rounded-full',
                    node.isHuman ? 'bg-[var(--human-orange)]' : 'bg-[var(--auto-blue)]',
                  )}
                />
                <span className="text-xs font-bold text-[var(--fg-primary)] truncate">{node.title}</span>
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[var(--fg-muted)]">{node.stat}</div>
            </div>
            {node.done ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            ) : (
              <span className="h-2 w-2 shrink-0 rounded-full bg-slate-300 dark:bg-slate-600" />
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

interface StepExportDeliverablesProps {
  summary: StudioSessionSnapshot['summary'];
  plannedEpisodes: number;
  hasSegments: boolean;
  exportFormat: ExportFormatOption;
  requiresPhysical: boolean;
  mode: 'logical' | 'physical';
  exportResult: ExportResponse | null;
}

export function StepExportDeliverables({
  summary: s,
  plannedEpisodes,
  hasSegments,
  exportFormat,
  requiresPhysical,
  mode,
  exportResult,
}: StepExportDeliverablesProps) {
  const { t } = useI18n();

  const deliverableItems =
    exportFormat === 'aloha_hdf5'
      ? [
          { name: 'episode_*.hdf5', label: t('逐条 HDF5', 'Per-ep HDF5') },
          { name: 'observations/qpos', label: t('关节状态', 'Joint qpos') },
          { name: 'observations/images', label: t('RGB 相机流', 'RGB streams') },
          { name: 'action', label: t('动作序列', 'Action array') },
          { name: 'QUALITY_REPORT.json', label: t('质检报告', 'Quality JSON') },
          { name: 'QUALITY_REPORT.html', label: t('可视化报告', 'HTML report') },
        ]
      : exportFormat === 'lerobot_v21'
        ? [
            { name: 'meta/info.json', label: t('v2.1 元数据', 'v2.1 info') },
            { name: 'meta/episodes.jsonl', label: t('轨迹索引', 'Episodes JSONL') },
            { name: 'meta/tasks.jsonl', label: t('任务指令', 'Tasks JSONL') },
            { name: 'meta/episodes_stats.jsonl', label: t('逐条统计', 'Episode stats') },
            { name: 'data/chunk-*/episode_*', label: t('逐条 Parquet', 'Per-ep Parquet') },
            { name: 'videos/chunk-*/*.mp4', label: t('重切 H.264', 'Re-cut H.264') },
          ]
        : [
            { name: 'meta/info.json', label: t('格式元数据', 'Schema info') },
            { name: 'meta/stats.json', label: t('q01/q99 统计', 'q01/q99 stats') },
            { name: 'meta/tasks.parquet', label: t('任务指令表', 'Task table') },
            { name: 'data/chunk-*', label: t('Parquet 轨迹', 'Parquet data') },
            { name: 'videos/', label: !requiresPhysical && mode === 'logical' ? t('零拷贝硬链接', 'Zero-copy link') : t('重切 H.264', 'Re-cut H.264') },
            {
              name: t('PTS 时间戳容差', 'PTS Tolerance'),
              label: exportResult
                ? exportResult.timestamp_verification?.skipped_format
                  ? 'SKIPPED'
                  : exportResult.timestamp_verification?.ok
                    ? 'PASS'
                    : 'WARN'
                : t('导出时自检', 'Auto-verify'),
            },
          ];

  return (
    <section className="lg:col-span-5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs space-y-3">
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 lg:grid-cols-1">
        <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3.5 py-3">
          <span className="text-xs font-medium text-[var(--fg-secondary)]">{t('保留条数', 'Kept Episodes')}</span>
          <div className="font-mono text-lg font-bold text-[var(--fg-primary)]">
            <span className="text-[var(--fg-muted)] font-normal">{s.episodes_before} → </span>
            <span className="text-indigo-700 dark:text-indigo-400">{plannedEpisodes}</span>
          </div>
        </div>

        <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3.5 py-3">
          <span className="text-xs font-medium text-[var(--fg-secondary)]">{t('综合评分', 'Overall Score')}</span>
          <div className="font-mono text-lg font-bold text-[var(--fg-primary)]">
            <span className="text-[var(--fg-muted)] font-normal">{Math.round(s.avg_score_before)} → </span>
            <span className="text-emerald-700 dark:text-emerald-400">{Math.round(s.avg_score_after)}</span>
          </div>
        </div>

        <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3.5 py-3">
          <span className="text-xs font-medium text-[var(--fg-secondary)]">{t('精简废帧', 'Trimmed Frames')}</span>
          <div className="font-mono text-lg font-bold text-[var(--fg-primary)]">
            {s.frame_savings_pct > 0 ? `${s.frame_savings_pct}%` : '0%'}
            <span className="ml-1.5 text-xs font-normal text-[var(--fg-muted)]">
              (-{s.removed_frames})
            </span>
          </div>
        </div>
      </div>

      {(s.repaired_spike_count ?? 0) > 0 && (
        <div className="flex items-center justify-between rounded-lg border border-emerald-200/80 bg-emerald-50/40 px-3.5 py-2.5 dark:border-emerald-500/30 dark:bg-emerald-500/10">
          <span className="text-xs font-medium text-emerald-800 dark:text-emerald-200">{t('飞点插值修复', 'Spikes Repaired')}</span>
          <div className="font-mono text-sm font-bold text-emerald-700 dark:text-emerald-300">
            {t(`${s.repaired_spike_count} 处`, `${s.repaired_spike_count}`)}
            <span className="ml-1.5 text-xs font-normal opacity-80">
              ({t(`${s.repaired_spike_episodes} 条轨迹`, `${s.repaired_spike_episodes} eps`)})
            </span>
          </div>
        </div>
      )}

      {hasSegments && (
        <div className="rounded-lg border border-indigo-200/70 bg-indigo-50/40 px-3 py-2 text-xs text-indigo-800 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-200">
          {t(`含 ${s.subtask_segments_total} 段子任务切分`, `Includes ${s.subtask_segments_total} subtask segments`)}
        </div>
      )}

      {/* Deliverable Structure Self-Check (adapts to v3.0 / v2.1 / ALOHA HDF5) */}
      <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
        <div className="flex items-center justify-between text-xs">
          <span className="font-semibold text-[var(--fg-primary)]">
            {exportFormat === 'lerobot_v21'
              ? t('LeRobot v2.1 交付包结构', 'LeRobot v2.1 Deliverable Structure')
              : exportFormat === 'aloha_hdf5'
                ? t('ALOHA HDF5 交付包结构', 'ALOHA HDF5 Deliverable Structure')
                : t('LeRobot v3.0 交付包结构', 'LeRobot v3.0 Deliverable Structure')}
          </span>
          <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
            {exportResult ? t('已验证 ✓', 'Verified ✓') : t('就绪', 'Ready')}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          {deliverableItems.map((item) => (
            <div
              key={item.name}
              className="flex items-center justify-between gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-[11px]"
            >
              <span className="truncate font-mono font-medium text-[var(--fg-primary)]">{item.name}</span>
              <span className="shrink-0 text-[10px] text-[var(--fg-muted)]">{item.label}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
