import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  FileText,
  FolderSearch,
  HardDrive,
  Loader2,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import { generateHtmlQualityReport } from '../quality';
import type { DatasetInsights, ExportProgressResponse, ExportResponse, StudioSessionSnapshot } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface StepExportPageProps {
  session: StudioSessionSnapshot;
  insights?: DatasetInsights | null;
  defaultExportRoot: string;
  exportResult: ExportResponse | null;
  onExport: (payload: {
    output_dir?: string;
    mode: 'logical' | 'physical';
    subtask_mode: 'split_episodes' | 'dense_task_index';
    min_frames: number;
    skip_short: boolean;
    val_ratio: number;
    accel_mode?: 'auto' | 'compat';
  }) => Promise<ExportResponse>;
  onAlignTailMismatches?: () => Promise<number>;
  onResetAll: () => void;
  onOpenExportedDataset: (outputDir: string) => void;
  onBack: () => void;
}

export function StepExportPage({
  session,
  insights,
  defaultExportRoot,
  exportResult,
  onExport,
  onAlignTailMismatches,
  onResetAll,
  onOpenExportedDataset,
  onBack,
}: StepExportPageProps) {
  const { lang, t } = useI18n();
  const isFrameSource = session.media_kind === 'frames';
  const [outputDir, setOutputDir] = useState('');
  const [mode, setMode] = useState<'logical' | 'physical'>(isFrameSource ? 'physical' : 'logical');
  const [accelMode, setAccelMode] = useState<'auto' | 'compat'>('auto');
  const [subtaskMode, setSubtaskMode] = useState<'split_episodes' | 'dense_task_index'>('split_episodes');
  const [minFrames, setMinFrames] = useState('16');
  const [skipShort, setSkipShort] = useState(true);
  const [valRatio, setValRatio] = useState('0');
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [browseOpen, setBrowseOpen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportProg, setExportProg] = useState<ExportProgressResponse | null>(null);
  const [error, setError] = useState('');
  const [copiedPath, setCopiedPath] = useState(false);
  const [copiedCli, setCopiedCli] = useState(false);

  useEffect(() => {
    if (!exporting) {
      setExportProg(null);
      return;
    }
    let alive = true;
    let sawActive = false;
    const poll = () => {
      studioApi
        .exportProgress(session.session_id)
        .then((p) => {
          if (!alive || !p || typeof p.active !== 'boolean') return;
          // Ignore stale inactive snapshot from a previous completed export before new POST /export starts
          if (!p.active && !sawActive) return;
          if (p.active) sawActive = true;
          setExportProg(p);
        })
        .catch(() => {});
    };
    poll();
    const timer = window.setInterval(poll, 400);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [exporting, session.session_id]);

  const effectiveTargetPath = outputDir.trim() || defaultExportRoot;
  const extractWinDrive = (p: string): string | null => {
    const m = /^([a-zA-Z]):[\\/]/.exec(p.trim());
    return m ? m[1].toUpperCase() : null;
  };
  const srcDrive = extractWinDrive(session.root_path || '');
  const dstDrive = extractWinDrive(effectiveTargetPath || '');
  const willCrossDriveCopy = !isFrameSource && mode === 'logical' && Boolean(srcDrive && dstDrive && srcDrive !== dstDrive);

  const exportPct =
    exportProg && exportProg.total_frames > 0
      ? Math.min(100, Math.round((exportProg.completed_frames / exportProg.total_frames) * 100))
      : exportProg && exportProg.total > 0
        ? Math.min(100, Math.round((exportProg.completed / exportProg.total) * 100))
        : 0;

  const formatExportStage = (stage: string): string => {
    if (stage === 'preparing') return t('准备导出计划…', 'Preparing export plan…');
    if (stage === 'exporting') return isFrameSource || mode === 'physical' ? t('并行编码视频…', 'Encoding videos in parallel…') : t('写入轨迹文件…', 'Writing episodes…');
    if (stage === 'writing_parquet') return t('写入 Parquet 与元数据…', 'Writing Parquet & metadata…');
    if (stage === 'computing_stats') return t('计算统计量 stats.json…', 'Computing stats.json…');
    if (stage === 'verifying') return t('校验视频 PTS 时间戳…', 'Verifying video PTS…');
    return t('正在打包导出…', 'Exporting…');
  };

  const s = session.summary;
  const hasSegments = (s.segmented_episodes ?? 0) > 0;
  const annotatedCount = (s.relabeled_episodes ?? 0) + (s.segmented_episodes ?? 0);
  const plannedEpisodes =
    subtaskMode === 'split_episodes' && s.exported_episodes_split != null
      ? s.exported_episodes_split
      : s.episodes_after;

  const handleRunExport = async () => {
    setExporting(true);
    setError('');
    try {
      await onExport({
        output_dir: outputDir.trim() || undefined,
        mode,
        subtask_mode: subtaskMode,
        min_frames: Math.max(1, Math.min(10000, Number(minFrames) || 1)),
        skip_short: skipShort,
        val_ratio: Math.max(0, Math.min(0.45, Number(valRatio) || 0)),
        accel_mode: accelMode,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : t('导出失败', 'Export failed'));
    } finally {
      setExporting(false);
    }
  };

  const handleCopyPath = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedPath(true);
      window.setTimeout(() => setCopiedPath(false), 1800);
    } catch {
      // clipboard unavailable
    }
  };

  const handleCopyCli = async () => {
    try {
      await navigator.clipboard.writeText(s.lerobot_edit_command);
      setCopiedCli(true);
      window.setTimeout(() => setCopiedCli(false), 1800);
    } catch {
      // clipboard unavailable
    }
  };

  const handleDownloadHtmlReport = () => {
    const html = generateHtmlQualityReport(session, exportResult, insights, lang);
    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const safeName = session.label.replace(/[^\w\u4e00-\u9fa5-]+/g, '_').slice(0, 40) || 'dataset';
    a.download = t(`robodata-体检报告-${safeName}.html`, `robodata-report-${safeName}.html`);
    a.click();
    URL.revokeObjectURL(url);
  };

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
      stat:
        s.dropped_count === 0 && s.trimmed_episodes === 0 && (s.repaired_spike_count ?? 0) === 0
          ? t('未修改（0 项）', 'Unmodified (0)')
          : t(
              `删${s.dropped_count} · 剪${s.trimmed_episodes}${(s.repaired_spike_count ?? 0) > 0 ? ` · 修${s.repaired_spike_count}点` : ''}`,
              `-${s.dropped_count} drop · ${s.trimmed_episodes} trim${(s.repaired_spike_count ?? 0) > 0 ? ` · ${s.repaired_spike_count} fix` : ''}`,
            ),
    },
    {
      num: '03',
      title: t('标注切段', 'Relabel'),
      isHuman: true,
      done: annotatedCount > 0,
      stat: annotatedCount > 0 ? t(`改 ${annotatedCount} 条`, `${annotatedCount} edited`) : t('跳过', 'Skipped'),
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
    <>
      <main className="flex-1 overflow-y-auto px-3 py-4 sm:px-6 lg:flex lg:items-center lg:py-6">
        <div className="mx-auto w-full max-w-6xl space-y-4">
          {/* Header Row */}
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <h1 className="text-lg sm:text-xl font-bold text-[var(--fg-primary)]">{t('终检与导出', 'Verify & Export')}</h1>
              <span
                className="hidden sm:inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 py-0.5 text-[11px] text-[var(--fg-secondary)]"
                title={t('原始目录 100% 只读，不会被修改', 'Original dataset directory is 100% read-only')}
              >
                <ShieldCheck className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                <span>{t('原文件只读', 'Read-Only Source')}</span>
              </span>
            </div>
            <Button variant="ghost" size="sm" onClick={onBack}>
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>{t('返回', 'Back')}</span>
            </Button>
          </div>

          {/* Compact 4-Node Pipeline Acceptance Bar (Indigo=Auto / Amber=Human) */}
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

          {/* 16:9 Widescreen 2-Column Layout (Stacks cleanly on 9:16 mobile) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-start">
            {/* LEFT (5 cols): Before / After Clean Metrics */}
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

              {/* LeRobot v3.0 Deliverable Structure Self-Check */}
              <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-[var(--fg-primary)]">{t('LeRobot v3.0 交付包结构', 'LeRobot v3.0 Deliverable Structure')}</span>
                  <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
                    {exportResult ? t('已验证 ✓', 'Verified ✓') : t('就绪', 'Ready')}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {[
                    { name: 'meta/info.json', label: t('格式元数据', 'Schema info') },
                    { name: 'meta/stats.json', label: t('q01/q99 统计', 'q01/q99 stats') },
                    { name: 'meta/tasks.parquet', label: t('任务指令表', 'Task table') },
                    { name: 'data/chunk-*', label: t('Parquet 轨迹', 'Parquet data') },
                    { name: 'videos/', label: mode === 'logical' ? t('零拷贝硬链接', 'Zero-copy link') : t('重切 H.264', 'Re-cut H.264') },
                    {
                      name: t('PTS 时间戳容差', 'PTS Tolerance'),
                      label: exportResult
                        ? exportResult.timestamp_verification?.ok
                          ? 'PASS'
                          : 'WARN'
                        : t('导出时自检', 'Auto-verify'),
                    },
                  ].map((item) => (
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

            {/* RIGHT (7 cols): Output Path + Export Button + Success Closure */}
            <div className="lg:col-span-7 space-y-4">
              {s.episodes_after === 0 ? (
                <section className="rounded-xl border border-amber-300/70 bg-[var(--warn-soft)] p-6 text-center space-y-3">
                  <div className="text-sm font-bold text-[var(--fg-primary)]">{t('所有数据均已剔除，无法导出空集', 'All episodes dropped — cannot export an empty dataset')}</div>
                  <Button variant="default" size="md" onClick={onResetAll}>
                    <RotateCcw className="h-4 w-4" />
                    <span>{t('一键还原全部数据', 'Restore All Episodes')}</span>
                  </Button>
                </section>
              ) : (
                <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs space-y-3.5">
                  <div className="space-y-1.5">
                    <label className="text-xs font-semibold text-[var(--fg-secondary)]">{t('导出目录', 'Export Directory')}</label>
                    <div className="flex items-center gap-2">
                      <Input
                        value={outputDir}
                        onChange={(e) => setOutputDir(e.target.value)}
                        placeholder={t(`默认自动保存到：${defaultExportRoot}`, `Default output: ${defaultExportRoot}`)}
                        className="h-10 text-sm"
                      />
                      <Button
                        type="button"
                        variant="outline"
                        size="md"
                        disabled={exporting}
                        onClick={() => setBrowseOpen(true)}
                        className="h-10 shrink-0 px-3.5 text-sm"
                      >
                        <FolderSearch className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                        <span>{t('浏览…', 'Browse…')}</span>
                      </Button>
                    </div>
                  </div>

                  {/* Collapsed Advanced Settings */}
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60">
                    <button
                      type="button"
                      onClick={() => setAdvancedOpen((v) => !v)}
                      className="flex w-full items-center justify-between px-3.5 py-2 text-xs font-medium text-[var(--fg-secondary)] hover:text-[var(--fg-primary)] cursor-pointer"
                    >
                      <span>{t('更多高级设置', 'Advanced Options')}</span>
                      {advancedOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                    </button>

                    {advancedOpen && (
                      <div className="border-t border-[var(--border-subtle)] p-3.5 space-y-3 text-xs">
                        <div className="grid grid-cols-2 gap-2">
                          <button
                            type="button"
                            disabled={isFrameSource}
                            onClick={() => setMode('logical')}
                            className={cn(
                              'flex items-center gap-1.5 rounded-lg border px-3 py-2 text-left font-medium',
                              isFrameSource ? 'opacity-45 cursor-not-allowed' : 'cursor-pointer',
                              mode === 'logical'
                                ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                                : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                            )}
                          >
                            <Zap className="h-3.5 w-3.5 shrink-0" />
                            <span>{t('极速硬链接', 'Zero-Copy Hardlink')}</span>
                          </button>

                          <button
                            type="button"
                            onClick={() => setMode('physical')}
                            className={cn(
                              'flex items-center gap-1.5 rounded-lg border px-3 py-2 text-left font-medium cursor-pointer',
                              mode === 'physical'
                                ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                                : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                            )}
                          >
                            <HardDrive className="h-3.5 w-3.5 shrink-0" />
                            <span>{t('物理重切打包', 'Physical Re-Cut H.264')}</span>
                          </button>
                        </div>

                        {(isFrameSource || mode === 'physical') && (
                          <div className="space-y-1.5">
                            <div className="flex items-center justify-between text-[11px] text-[var(--fg-muted)]">
                              <span>{t('加速引擎', 'Acceleration Engine')}</span>
                              <span>
                                {accelMode === 'auto'
                                  ? t('按本机多核/显卡自动择优，失败无缝回退', 'Auto-adapt CPU/GPU, safe fallback')
                                  : t('强制单进程 CPU 线程编码（最高兼容性）', 'Force CPU threads (max compatibility)')}
                              </span>
                            </div>
                            <div className="grid grid-cols-2 gap-2">
                              <button
                                type="button"
                                onClick={() => setAccelMode('auto')}
                                className={cn(
                                  'rounded-lg border px-3 py-1.5 text-left font-medium cursor-pointer',
                                  accelMode === 'auto'
                                    ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                                    : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                                )}
                              >
                                {t('自动自适应（推荐）', 'Auto Adaptive (Recommended)')}
                              </button>
                              <button
                                type="button"
                                onClick={() => setAccelMode('compat')}
                                className={cn(
                                  'rounded-lg border px-3 py-1.5 text-left font-medium cursor-pointer',
                                  accelMode === 'compat'
                                    ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                                    : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                                )}
                              >
                                {t('纯 CPU 兼容模式', 'CPU Compat Mode')}
                              </button>
                            </div>
                          </div>
                        )}

                        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                          <div className="space-y-1">
                            <label className="text-[11px] text-[var(--fg-muted)]">{t('最短帧数', 'Min Frames')}</label>
                            <Input
                              type="number"
                              min={1}
                              max={10000}
                              value={minFrames}
                              onChange={(e) => setMinFrames(e.target.value)}
                              className="h-8 text-xs"
                            />
                            <label className="inline-flex items-center gap-1 text-[11px] text-[var(--fg-muted)] cursor-pointer">
                              <input
                                type="checkbox"
                                checked={skipShort}
                                onChange={(e) => setSkipShort(e.target.checked)}
                              />
                              <span>{t('跳过过短', 'Skip short')}</span>
                            </label>
                          </div>

                          <div className="space-y-1">
                            <label className="text-[11px] text-[var(--fg-muted)]">{t('验证集比例', 'Val Split Ratio')}</label>
                            <Input
                              type="number"
                              min={0}
                              max={0.45}
                              step={0.05}
                              value={valRatio}
                              onChange={(e) => setValRatio(e.target.value)}
                              className="h-8 text-xs"
                            />
                          </div>

                          {hasSegments && (
                            <div className="space-y-1">
                              <label className="text-[11px] text-[var(--fg-muted)]">{t('子任务模式', 'Subtask Mode')}</label>
                              <div className="flex gap-1">
                                <Button
                                  variant={subtaskMode === 'split_episodes' ? 'default' : 'secondary'}
                                  size="xs"
                                  onClick={() => setSubtaskMode('split_episodes')}
                                >
                                  {t('拆分', 'Split')}
                                </Button>
                                <Button
                                  variant={subtaskMode === 'dense_task_index' ? 'default' : 'secondary'}
                                  size="xs"
                                  onClick={() => setSubtaskMode('dense_task_index')}
                                >
                                  {t('稠密', 'Dense')}
                                </Button>
                              </div>
                            </div>
                          )}
                        </div>

                        <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2.5">
                          <div className="flex items-center justify-between">
                            <span className="text-[11px] text-[var(--fg-muted)]">LeRobot CLI</span>
                            <Button variant="ghost" size="xs" onClick={handleCopyCli}>
                              {copiedCli ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
                              <span>{copiedCli ? t('已复制', 'Copied') : t('复制', 'Copy')}</span>
                            </Button>
                          </div>
                          <pre className="overflow-x-auto rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2 font-mono text-[11px] text-[var(--fg-secondary)]">
                            {s.lerobot_edit_command}
                          </pre>
                        </div>
                      </div>
                    )}
                  </div>

                  {(s.tail_mismatch_unaligned ?? 0) > 0 && onAlignTailMismatches && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/80 bg-[var(--warn-soft)] px-3.5 py-2 text-xs text-[var(--warn)]">
                      <span>
                        {t(
                          `仍有 ${s.tail_mismatch_unaligned} 条轨迹存在相机/表格尾部帧数差，建议先一键截齐再导出`,
                          `${s.tail_mismatch_unaligned} episode(s) have camera/tabular tail frame mismatch`,
                        )}
                      </span>
                      <Button
                        type="button"
                        variant="warning"
                        size="xs"
                        disabled={exporting}
                        onClick={() => {
                          setError('');
                          void onAlignTailMismatches();
                        }}
                      >
                        {t('一键截齐尾差', '1-Click Align Tail Frames')}
                      </Button>
                    </div>
                  )}

                  {error && (
                    <div
                      role="alert"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-3.5 py-2 text-xs text-[var(--danger)]"
                    >
                      <span>{error}</span>
                      {onAlignTailMismatches && /帧数|frame/i.test(error) && (
                        <Button
                          type="button"
                          variant="outline"
                          size="xs"
                          disabled={exporting}
                          onClick={async () => {
                            const fixed = await onAlignTailMismatches();
                            if (fixed > 0) await handleRunExport();
                          }}
                        >
                          {t('截齐尾差并重试导出', 'Align Tail Frames & Retry')}
                        </Button>
                      )}
                    </div>
                  )}

                  {willCrossDriveCopy && (
                    <div className="flex items-start gap-2 rounded-lg border border-amber-300/70 bg-[var(--warn-soft)] px-3 py-2 text-[11px] text-[var(--warn)]">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>
                        {t(
                          `源数据位于 ${srcDrive}: 盘，导出目录位于 ${dstDrive}: 盘：跨盘无法使用零拷贝硬链接，将自动回退为安全文件拷贝；如需秒级导出请将导出目录选在 ${srcDrive}: 盘。`,
                          `Source is on ${srcDrive}: while export target is on ${dstDrive}: — cross-drive hardlinks fall back to full file copy. Pick a folder on ${srcDrive}: for instant export.`,
                        )}
                      </span>
                    </div>
                  )}

                  <Button
                    variant="default"
                    size="lg"
                    disabled={exporting || s.episodes_after === 0}
                    onClick={() => void handleRunExport()}
                    className="h-11 w-full text-sm font-bold"
                  >
                    {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                    <span>
                      {exporting
                        ? exportPct > 0
                          ? `${formatExportStage(exportProg?.stage || 'exporting')} (${exportPct}%)`
                          : t('正在打包导出…', 'Exporting…')
                        : t(`一键导出 ${plannedEpisodes} 条干净数据集`, `Export ${plannedEpisodes} Clean Episodes`)}
                    </span>
                  </Button>

                  {exporting && (
                    <div className="rounded-lg border border-indigo-200/80 bg-indigo-50/40 dark:border-indigo-500/30 dark:bg-indigo-500/10 px-3.5 py-2.5 space-y-1.5">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-medium text-[var(--fg-primary)] truncate">
                            {formatExportStage(exportProg?.stage || 'preparing')}
                          </span>
                          {(exportProg?.accel_label || exportProg?.accel_label_en) && (
                            <span className="shrink-0 rounded bg-indigo-100/80 dark:bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] text-indigo-700 dark:text-indigo-200">
                              {lang === 'en' ? exportProg.accel_label_en || exportProg.accel_label : exportProg.accel_label}
                            </span>
                          )}
                        </div>
                        <span className="font-mono text-[11px] text-indigo-700 dark:text-indigo-300">
                          {exportPct}%
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-indigo-200/60 dark:bg-indigo-950/60">
                        <div
                          className="h-full rounded-full bg-indigo-600 dark:bg-indigo-400 transition-all duration-300"
                          style={{ width: `${Math.max(4, exportPct)}%` }}
                        />
                      </div>
                      {exportProg && (exportProg.total_frames > 0 || exportProg.total > 0) && (
                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] text-[var(--fg-muted)]">
                          <span>
                            {t(
                              `轨迹 ${exportProg.completed}/${exportProg.total} · 帧 ${exportProg.completed_frames}/${exportProg.total_frames}`,
                              `Eps ${exportProg.completed}/${exportProg.total} · Frames ${exportProg.completed_frames}/${exportProg.total_frames}`,
                            )}
                          </span>
                          <span>
                            {exportProg.fps > 0
                              ? t(
                                  `${exportProg.fps} 帧/秒${exportProg.eta_seconds > 0.5 ? ` · 预计剩 ${Math.ceil(exportProg.eta_seconds)} 秒` : ''}`,
                                  `${exportProg.fps} fps${exportProg.eta_seconds > 0.5 ? ` · ETA ${Math.ceil(exportProg.eta_seconds)}s` : ''}`,
                                )
                              : ''}
                          </span>
                        </div>
                      )}
                    </div>
                  )}
                </section>
              )}

              {/* Post-Export Result Card + 3 Closure Actions */}
              {exportResult && (
                <section className="rounded-xl border border-emerald-500/30 bg-[var(--ok-soft)] p-4 space-y-3">
                  <div className="flex items-start gap-2.5">
                    <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-[var(--ok)]" />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="text-sm font-bold text-[var(--ok)]">
                        {t(
                          `导出成功！已生成 ${exportResult.episodes_exported} 条干净训练集（${exportResult.frames_exported} 帧 · ${exportResult.elapsed_ms} ms）`,
                          `Export complete! Generated ${exportResult.episodes_exported} clean episodes (${exportResult.frames_exported} frames · ${exportResult.elapsed_ms} ms)`,
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-[var(--fg-primary)] break-all">
                        {exportResult.output_dir}
                      </div>
                      {exportResult.acceleration && (
                        <div className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/25 bg-[var(--bg-panel)] px-2 py-0.5 font-mono text-[10px] text-[var(--fg-secondary)]">
                          <Zap className="h-3 w-3 text-indigo-600 dark:text-indigo-400" />
                          <span>
                            {lang === 'en'
                              ? exportResult.acceleration.label_en
                              : exportResult.acceleration.label_zh}
                          </span>
                        </div>
                      )}
                      {exportResult.cross_device_copy && (
                        <div className="text-[11px] text-[var(--warn)]">
                          {t('跨盘导出已自动切换为安全文件拷贝', 'Cross-drive export automatically fell back to safe file copy')}
                        </div>
                      )}
                      {exportResult.stats_warnings && exportResult.stats_warnings.length > 0 && (
                        <div className="space-y-0.5 pt-1 text-[11px] text-[var(--warn)]">
                          {exportResult.stats_warnings.map((w, i) => (
                            <div key={i} className="flex items-start gap-1">
                              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                              <span>{w.message}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    <Button
                      variant="default"
                      size="md"
                      onClick={() => onOpenExportedDataset(exportResult.output_dir)}
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      <span>{t('打开洗完的数据再看一眼', 'Reopen Exported Dataset')}</span>
                    </Button>

                    <Button
                      variant="outline"
                      size="md"
                      onClick={() => void handleCopyPath(exportResult.output_dir)}
                      className="bg-[var(--bg-panel)]"
                    >
                      {copiedPath ? <Check className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Copy className="h-3.5 w-3.5" />}
                      <span>{copiedPath ? t('已复制 ✓', 'Copied ✓') : t('复制保存路径', 'Copy Output Path')}</span>
                    </Button>

                    <Button
                      variant="outline"
                      size="md"
                      onClick={handleDownloadHtmlReport}
                      className="bg-[var(--bg-panel)]"
                    >
                      <FileText className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                      <span>{t('下载体检报告', 'Download HTML Report')}</span>
                    </Button>
                  </div>
                </section>
              )}
            </div>
          </div>
        </div>
      </main>

      <DirectoryBrowserModal
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        mode="output_dir"
        initialPath={outputDir || defaultExportRoot}
        title={t('选择导出目录', 'Select Export Directory')}
        onSelect={(selected) => setOutputDir(selected)}
      />
    </>
  );
}
