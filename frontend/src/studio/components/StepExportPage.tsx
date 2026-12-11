import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Download,
  FolderSearch,
  Loader2,
  RotateCcw,
  ShieldCheck,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import { generateHtmlQualityReport } from '../quality';
import type { AccelModeOption, DatasetInsights, ExportFormatOption, ExportProgressResponse, ExportResponse, StudioSessionSnapshot, StudioSettings, TransformSpec } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';
import { ExportResultCard } from './ExportResultCard';
import { StepExportAdvancedOptions } from './StepExportAdvancedOptions';
import { StepExportDeliverables, StepExportPipelineBar } from './StepExportDeliverables';
import { validateTransformSpec } from './TransformToolboxPanel';

interface StepExportPageProps {
  session: StudioSessionSnapshot;
  insights?: DatasetInsights | null;
  defaultExportRoot: string;
  browseEnabled?: boolean;
  globalSettings?: StudioSettings | null;
  exportResult: ExportResponse | null;
  onExport: (payload: {
    output_dir?: string;
    export_format?: ExportFormatOption;
    mode: 'logical' | 'physical';
    subtask_mode: 'split_episodes' | 'dense_task_index';
    min_frames: number;
    skip_short: boolean;
    val_ratio: number;
    accel_mode?: AccelModeOption;
    transforms?: TransformSpec;
  }) => Promise<ExportResponse>;
  onAlignTailMismatches?: () => Promise<number>;
  onResetAll: () => void;
  onOpenExportedDataset: (outputDir: string) => void;
  onOpenSettingsClick?: () => void;
  onBack: () => void;
}

export function StepExportPage({
  session,
  insights,
  defaultExportRoot,
  browseEnabled = true,
  globalSettings,
  exportResult,
  onExport,
  onAlignTailMismatches,
  onResetAll,
  onOpenExportedDataset,
  onOpenSettingsClick,
  onBack,
}: StepExportPageProps) {
  const { lang, t } = useI18n();
  const isFrameSource = session.media_kind === 'frames';
  const [outputDir, setOutputDir] = useState('');
  const [exportFormat, setExportFormat] = useState<ExportFormatOption>('lerobot_v3');
  const [transforms, setTransforms] = useState<TransformSpec>({ crop_mode: 'none', unit_convert: 'none', action_mode: 'keep' });
  const [mode, setMode] = useState<'logical' | 'physical'>(isFrameSource ? 'physical' : 'logical');
  const [accelMode, setAccelMode] = useState<AccelModeOption>(() => globalSettings?.accel_mode || 'auto');
  const [subtaskMode, setSubtaskMode] = useState<'split_episodes' | 'dense_task_index'>('split_episodes');
  const [minFrames, setMinFrames] = useState(() => String(globalSettings?.default_min_frames ?? 16));
  const accelDirtyRef = useRef(false);
  const minFramesDirtyRef = useRef(false);

  useEffect(() => {
    if (!globalSettings) return;
    if (!accelDirtyRef.current && globalSettings.accel_mode) {
      setAccelMode(globalSettings.accel_mode);
    }
    if (!minFramesDirtyRef.current && globalSettings.default_min_frames != null) {
      setMinFrames(String(globalSettings.default_min_frames));
    }
  }, [globalSettings]);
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
  const hasActiveTransform = Boolean(
    transforms.target_fps != null ||
      transforms.resize_width != null ||
      transforms.resize_height != null ||
      (transforms.unit_convert && transforms.unit_convert !== 'none') ||
      (transforms.action_mode && transforms.action_mode !== 'keep'),
  );
  const requiresPhysical = isFrameSource || exportFormat !== 'lerobot_v3' || hasActiveTransform;
  const extractWinDrive = (p: string): string | null => {
    const m = /^([a-zA-Z]):[\\/]/.exec(p.trim());
    return m ? m[1].toUpperCase() : null;
  };
  const srcDrive = extractWinDrive(session.root_path || '');
  const dstDrive = extractWinDrive(effectiveTargetPath || '');
  const willCrossDriveCopy = !requiresPhysical && mode === 'logical' && Boolean(srcDrive && dstDrive && srcDrive !== dstDrive);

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
  const plannedEpisodes =
    subtaskMode === 'split_episodes' && s.exported_episodes_split != null
      ? s.exported_episodes_split
      : s.episodes_after;

  const handleRunExport = async () => {
    const trErr = validateTransformSpec(transforms, lang);
    if (trErr) {
      setError(trErr);
      return;
    }
    const parsedMinFrames = Number(minFrames);
    if (!minFrames.trim() || !Number.isInteger(parsedMinFrames) || parsedMinFrames < 1 || parsedMinFrames > 10000) {
      setError(t('最短帧数 (min_frames) 必须是 1 到 10000 之间的整数', 'Min frames must be an integer between 1 and 10000'));
      return;
    }
    const parsedValRatio = Number(valRatio);
    if (!valRatio.trim() || !Number.isFinite(parsedValRatio) || parsedValRatio < 0 || parsedValRatio >= 0.5) {
      setError(t('验证集比例 (val_ratio) 必须在 0 到 0.49 之间', 'Validation split ratio must be between 0 and 0.49'));
      return;
    }
    setExporting(true);
    setError('');
    try {
      await onExport({
        output_dir: outputDir.trim() || undefined,
        export_format: exportFormat,
        mode: requiresPhysical ? 'physical' : mode,
        subtask_mode: subtaskMode,
        min_frames: parsedMinFrames,
        skip_short: skipShort,
        val_ratio: parsedValRatio,
        accel_mode: accelMode,
        transforms,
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
          <StepExportPipelineBar summary={s} exportResult={exportResult} />

          {/* 16:9 Widescreen 2-Column Layout (Stacks cleanly on 9:16 mobile) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-start">
            {/* LEFT (5 cols): Before / After Clean Metrics & Deliverable Structure */}
            <StepExportDeliverables
              summary={s}
              plannedEpisodes={plannedEpisodes}
              hasSegments={hasSegments}
              exportFormat={exportFormat}
              requiresPhysical={requiresPhysical}
              mode={mode}
              exportResult={exportResult}
            />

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
                        disabled={exporting || !browseEnabled}
                        onClick={() => setBrowseOpen(true)}
                        className="h-10 shrink-0 px-3.5 text-sm"
                      >
                        <FolderSearch className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                        <span>{t('浏览…', 'Browse…')}</span>
                      </Button>
                    </div>
                  </div>

                  {/* Collapsed Advanced Settings */}
                  <StepExportAdvancedOptions
                    advancedOpen={advancedOpen}
                    onToggleOpen={() => setAdvancedOpen((v) => !v)}
                    requiresPhysical={requiresPhysical}
                    mode={mode}
                    onModeChange={setMode}
                    exportFormat={exportFormat}
                    onExportFormatChange={(fmt) => {
                      setExportFormat(fmt);
                      if (fmt !== 'lerobot_v3') setMode('physical');
                    }}
                    transforms={transforms}
                    onTransformsChange={(next) => {
                      setTransforms(next);
                      if (
                        next.target_fps != null ||
                        next.resize_width != null ||
                        next.resize_height != null ||
                        (next.unit_convert && next.unit_convert !== 'none') ||
                        (next.action_mode && next.action_mode !== 'keep')
                      ) {
                        setMode('physical');
                      }
                    }}
                    sourceFps={session.fps}
                    accelMode={accelMode}
                    onAccelModeChange={(next) => {
                      accelDirtyRef.current = true;
                      setAccelMode(next);
                    }}
                    onOpenSettingsClick={onOpenSettingsClick}
                    minFrames={minFrames}
                    onMinFramesChange={(val) => {
                      minFramesDirtyRef.current = true;
                      setMinFrames(val);
                    }}
                    skipShort={skipShort}
                    onSkipShortChange={setSkipShort}
                    valRatio={valRatio}
                    onValRatioChange={setValRatio}
                    hasSegments={hasSegments}
                    subtaskMode={subtaskMode}
                    onSubtaskModeChange={setSubtaskMode}
                    lerobotEditCommand={s.lerobot_edit_command}
                    copiedCli={copiedCli}
                    onCopyCli={() => void handleCopyCli()}
                  />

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
                      {onAlignTailMismatches && (s.tail_mismatch_unaligned ?? 0) > 0 && /帧数|frame/i.test(error) && (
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

              {/* Post-Export Result Card + 4 Closure Actions */}
              {exportResult && (
                <ExportResultCard
                  exportResult={exportResult}
                  copiedPath={copiedPath}
                  onCopyPath={(text) => void handleCopyPath(text)}
                  onOpenExportedDataset={onOpenExportedDataset}
                  onDownloadHtmlReport={handleDownloadHtmlReport}
                />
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
