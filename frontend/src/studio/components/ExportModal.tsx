import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, Copy, Download, FileJson, FolderSearch, HardDrive, Layers, Loader2, ShieldCheck, Sparkles, Zap } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { AccelModeOption, ExportFormatOption, ExportResponse, StudioSessionSnapshot, StudioSettings, TransformSpec } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';
import { copyTextToClipboard, triggerJsonDownload } from './RecipeHandoffPopover';
import { TransformToolboxPanel, validateTransformSpec } from './TransformToolboxPanel';

interface ExportModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  session: StudioSessionSnapshot;
  defaultExportRoot: string;
  browseEnabled?: boolean;
  globalSettings?: StudioSettings | null;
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
}

export function ExportModal({
  open,
  onOpenChange,
  session,
  defaultExportRoot,
  browseEnabled = true,
  globalSettings,
  onExport,
}: ExportModalProps) {
  const { lang, t } = useI18n();
  const isFrameSource = session.media_kind === 'frames';
  const [exportFormat, setExportFormat] = useState<ExportFormatOption>('lerobot_v3');
  const [transforms, setTransforms] = useState<TransformSpec>({ crop_mode: 'none', unit_convert: 'none', action_mode: 'keep' });
  const [mode, setMode] = useState<'logical' | 'physical'>(isFrameSource ? 'physical' : 'logical');
  const hasActiveTransform = Boolean(
    transforms.target_fps != null ||
      transforms.resize_width != null ||
      transforms.resize_height != null ||
      (transforms.unit_convert && transforms.unit_convert !== 'none') ||
      (transforms.action_mode && transforms.action_mode !== 'keep'),
  );
  const requiresPhysical = isFrameSource || exportFormat !== 'lerobot_v3' || hasActiveTransform;
  const [accelMode, setAccelMode] = useState<AccelModeOption>(() => globalSettings?.accel_mode || 'auto');
  const [subtaskMode, setSubtaskMode] = useState<'split_episodes' | 'dense_task_index'>('split_episodes');
  const [minFrames, setMinFrames] = useState(() => String(globalSettings?.default_min_frames ?? 16));
  const [skipShort, setSkipShort] = useState(true);
  const [valRatio, setValRatio] = useState('0');
  const [outputDir, setOutputDir] = useState('');
  const [exporting, setExporting] = useState(false);
  const [result, setResult] = useState<ExportResponse | null>(null);
  const [error, setError] = useState('');
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [copiedHfCmd, setCopiedHfCmd] = useState(false);
  const [browseOpen, setBrowseOpen] = useState(false);
  const accelDirtyRef = useRef(false);
  const minFramesDirtyRef = useRef(false);

  useEffect(() => {
    if (open) {
      setResult(null);
      setError('');
      accelDirtyRef.current = false;
      minFramesDirtyRef.current = false;
      if (globalSettings?.accel_mode) setAccelMode(globalSettings.accel_mode);
      if (globalSettings?.default_min_frames != null) setMinFrames(String(globalSettings.default_min_frames));
    }
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!globalSettings) return;
    if (!accelDirtyRef.current && globalSettings.accel_mode) setAccelMode(globalSettings.accel_mode);
    if (!minFramesDirtyRef.current && globalSettings.default_min_frames != null) {
      setMinFrames(String(globalSettings.default_min_frames));
    }
  }, [globalSettings]);

  const s = session.summary;
  const hasSegments = (s.segmented_episodes ?? 0) > 0;
  const plannedEpisodes =
    subtaskMode === 'split_episodes' && s.exported_episodes_split != null
      ? s.exported_episodes_split
      : s.episodes_after;
  const formatLabel =
    exportFormat === 'lerobot_v21' ? 'LeRobot v2.1' : exportFormat === 'aloha_hdf5' ? 'ALOHA HDF5' : 'LeRobot v3.0';

  const handleRunExport = async () => {
    const trErr = validateTransformSpec(transforms, lang);
    if (trErr) {
      setError(trErr);
      return;
    }
    const parsedMinFrames = Number(minFrames);
    if (!minFrames.trim() || !Number.isInteger(parsedMinFrames) || parsedMinFrames < 1 || parsedMinFrames > 10000) {
      setError(t('最短帧保护 (min_frames) 必须是 1 到 10000 之间的整数', 'Min frames guard (min_frames) must be an integer between 1 and 10000'));
      return;
    }
    const parsedValRatio = Number(valRatio);
    if (!valRatio.trim() || !Number.isFinite(parsedValRatio) || parsedValRatio < 0 || parsedValRatio >= 0.5) {
      setError(t('验证集切分比例 (val_ratio) 必须在 0 到 0.49 之间', 'Validation split ratio (val_ratio) must be between 0 and 0.49'));
      return;
    }
    setExporting(true);
    setError('');
    setResult(null);
    try {
      const res = await onExport({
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
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('导出失败', 'Export failed'));
    } finally {
      setExporting(false);
    }
  };

  const handleCopyCli = async () => {
    const ok = await copyTextToClipboard(s.lerobot_edit_command);
    if (ok) {
      setCopiedCmd(true);
      window.setTimeout(() => setCopiedCmd(false), 1800);
    }
  };

  const handleDownloadRecipe = () => {
    const safeName = (session.label || 'dataset').replace(/[^a-zA-Z0-9_\u4e00-\u9fa5.-]+/g, '_');
    triggerJsonDownload(`${safeName}.robodata_recipe.json`, session.recipe);
  };

  return (
    <>
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {t(`清洗前后对比战报 & 导出标准 ${formatLabel}`, `Before / After Summary & Export Standard ${formatLabel}`)}
          </DialogTitle>
          <DialogDescription>
            {exportFormat === 'aloha_hdf5'
              ? t('原目录 100% 只读；自动按清洗配方重切图像与关节序列，打包逐条 ALOHA episode_*.hdf5 及质检报告。', 'Source directory stays 100% read-only; re-cuts image & joint arrays into per-episode ALOHA episode_*.hdf5 files with quality reports.')
              : exportFormat === 'lerobot_v21'
                ? t('原目录 100% 只读；自动生成逐条 Parquet / H.264 MP4 与 meta/episodes_stats.jsonl，兼容传统 ACT / Diffusion Policy。', 'Source directory stays 100% read-only; writes per-episode Parquet / H.264 MP4 and meta/episodes_stats.jsonl for legacy ACT / Diffusion Policy.')
                : t('原目录 100% 只读；自动重算完整 meta/stats.json（含 q01/q99）并校验视频时间戳容差，直接喂给 lerobot-train / OpenPI。', 'Source directory stays 100% read-only; automatically recomputes full meta/stats.json (including q01/q99) and verifies video timestamp tolerance for lerobot-train / OpenPI.')}
          </DialogDescription>
        </DialogHeader>

        {/* Before / After Summary Hero Card */}
        <div className="mb-3 grid grid-cols-4 gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3">
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">{t('有效轨迹数', 'Valid Episodes')}</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.episodes_before} → <span className="text-sky-400">{plannedEpisodes}</span>
            </div>
            <div className="text-[10px] text-[var(--danger)]">
              {t(`剔除 ${s.dropped_count} 坏片`, `Dropped ${s.dropped_count}`)}
              {hasSegments ? t(` · 切段 ${s.subtask_segments_total}`, ` · ${s.subtask_segments_total} segs`) : ''}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">{t('总训练帧数', 'Total Training Frames')}</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.frames_before} → <span className="text-sky-400">{s.frames_after}</span>
            </div>
            <div className="text-[10px] text-[var(--warn)]">
              {t(`裁剪 ${s.trimmed_episodes} 条 · 省 ${s.frame_savings_pct}% 脏帧`, `Trimmed ${s.trimmed_episodes} · Saved ${s.frame_savings_pct}% frames`)}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">{t('平均质量分', 'Avg Quality Score')}</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--ok)]">
              {s.avg_score_before} → {s.avg_score_after}
            </div>
            <div className="text-[10px] text-[var(--ok)]">
              {t(`${s.score_delta >= 0 ? `+${s.score_delta}` : s.score_delta} 分提升`, `${s.score_delta >= 0 ? `+${s.score_delta}` : s.score_delta} pts gain`)}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">{t('硬故障 / 重标', 'Hard Errors / Relabeled')}</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.hard_errors_before} →{' '}
              <span className={s.hard_errors_after === 0 ? 'text-[var(--ok)]' : 'text-[var(--danger)]'}>
                {s.hard_errors_after}
              </span>
            </div>
            <div className="text-[10px] text-[var(--fg-muted)]">
              {(s.relabeled_episodes ?? 0) > 0
                ? t(`已重标 ${s.relabeled_episodes} 条指令`, `Relabeled ${s.relabeled_episodes}`)
                : s.hard_errors_after === 0
                  ? t('硬故障已清零', 'Zero hard errors')
                  : t('仍有未剔除故障', 'Unresolved errors left')}
            </div>
          </div>
        </div>

        {/* Subtask Export Mode (shown prominently whenever user split any episode into subtasks) */}
        {hasSegments && (
          <div className="mb-3 rounded-lg border border-sky-500/35 bg-sky-500/5 p-2.5">
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
              <Layers className="h-3.5 w-3.5 text-sky-400" />
              <span>{t(`子任务切段导出模式（已切分 ${s.segmented_episodes} 条轨迹 / ${s.subtask_segments_total} 段）`, `Subtask Segment Export Mode (${s.segmented_episodes} episodes / ${s.subtask_segments_total} segments)`)}</span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setSubtaskMode('split_episodes')}
                className={cn(
                  'rounded-md border px-2.5 py-2 text-left text-[11px] cursor-pointer',
                  subtaskMode === 'split_episodes'
                    ? 'border-sky-500 bg-sky-500/15 text-[var(--fg-primary)]'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-secondary)]',
                )}
              >
                <div className="font-semibold">{t('拆成独立子轨迹（默认 · 通用兼容）', 'Split into Independent Episodes (Default · Universal)')}</div>
                <div className="mt-0.5 text-[10px] text-[var(--fg-muted)]">{t('每段成为独立 Episode，兼容全部 ACT / Diffusion / VLA', 'Each segment becomes its own episode, compatible with all ACT / Diffusion / VLA')}</div>
              </button>
              <button
                type="button"
                onClick={() => setSubtaskMode('dense_task_index')}
                className={cn(
                  'rounded-md border px-2.5 py-2 text-left text-[11px] cursor-pointer',
                  subtaskMode === 'dense_task_index'
                    ? 'border-sky-500 bg-sky-500/15 text-[var(--fg-primary)]'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-secondary)]',
                )}
              >
                <div className="font-semibold">{t('保留连续长轨迹按帧写 task_index', 'Keep Continuous Episode with Per-Frame task_index')}</div>
                <div className="mt-0.5 text-[10px] text-[var(--fg-muted)]">{t('动作不断开，按帧切换子任务指令（长程 VLA 模式）', 'Continuous actions with per-frame subtask instructions (long-horizon VLA)')}</div>
              </button>
            </div>
          </div>
        )}

        {/* Dual Export Mode Selection */}
        {isFrameSource ? (
          <div className="mb-3 rounded-lg border border-sky-500/40 bg-sky-500/10 p-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
                <Sparkles className="h-3.5 w-3.5 text-sky-400" />
                {t(`统一洗练转码导出标准 ${formatLabel}`, `Unified Curation & Transcode to Standard ${formatLabel}`)}
              </span>
              <Badge variant="accent">
                {session.format_version} → {exportFormat === 'lerobot_v21' ? 'v2.1' : exportFormat === 'aloha_hdf5' ? 'HDF5' : 'v3.0'}
              </Badge>
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
              {t('一步完成「剔除坏片 + 首尾裁剪 + 改指令 + 格式转换 + 重算统计量」。', 'One-step drop bad episodes + head/tail trim + relabel + format conversion + stats recomputation.')}
            </p>
          </div>
        ) : (
          <div className="mb-3 grid grid-cols-2 gap-2.5">
            <button
              type="button"
              disabled={requiresPhysical}
              onClick={() => !requiresPhysical && setMode('logical')}
              className={cn(
                'rounded-lg border p-2.5 text-left transition-all',
                requiresPhysical ? 'opacity-45 cursor-not-allowed' : 'cursor-pointer',
                !requiresPhysical && mode === 'logical'
                  ? 'border-sky-500/60 bg-sky-500/10'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]',
              )}
            >
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <Zap className="h-3.5 w-3.5 text-sky-400" />
                  {t('极速逻辑导出 (默认)', 'Fast Logical Export (Default)')}
                </span>
                <Badge variant="accent">~0.2s</Badge>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
                {requiresPhysical
                  ? t('已启用跨格式或后处理变换，必须使用物理重切编码。', 'Cross-format or post-processing transforms enabled; physical re-encoding is required.')
                  : t('硬链接原 MP4 零重编码损耗，精准收紧 v3.0 起止时间戳与干净 Parquet。', 'Hard-links source MP4s with zero re-encoding loss, tightening v3.0 timestamps and clean Parquet.')}
              </p>
            </button>

            <button
              type="button"
              onClick={() => setMode('physical')}
              className={cn(
                'rounded-lg border p-2.5 text-left transition-all cursor-pointer',
                requiresPhysical || mode === 'physical'
                  ? 'border-sky-500/60 bg-sky-500/10'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]',
              )}
            >
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                  <HardDrive className="h-3.5 w-3.5 text-amber-400" />
                  {t('物理瘦身导出', 'Physical Slim Export')}
                </span>
                <Badge variant="warn">{t('省磁盘', 'Saves Disk')}</Badge>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
                {t('用 PyAV 物理重切重编码视频，把剔除的坏片和裁掉的发呆帧彻底移除。', 'Physically trims and re-encodes video with PyAV, removing dropped episodes and trimmed idle frames.')}
              </p>
            </button>
          </div>
        )}

        <div className="mb-3">
          <TransformToolboxPanel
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
          />
        </div>

        {(requiresPhysical || mode === 'physical') && (
          <div className="mb-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-2.5 text-xs space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-[var(--fg-muted)]">
              <span>{t('加速引擎', 'Acceleration Engine')}</span>
              <span>{t('默认继承全局设置，可单次临时覆盖', 'Inherits global settings; override for this run')}</span>
            </div>
            <div className="grid grid-cols-4 gap-1.5">
              {([
                { id: 'auto', label: t('自动自适应', 'Auto Adaptive') },
                { id: 'gpu', label: t('优先 GPU', 'Prefer GPU') },
                { id: 'cpu_mp', label: t('CPU 多进程', 'CPU Multi-Proc') },
                { id: 'cpu_compat', label: t('CPU 兼容', 'CPU Compat') },
              ] as const).map((opt) => {
                const active = accelMode === opt.id || (opt.id === 'cpu_compat' && accelMode === 'compat');
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => {
                      accelDirtyRef.current = true;
                      setAccelMode(opt.id);
                    }}
                    className={cn(
                      'rounded-md border px-2 py-1.5 text-center font-medium cursor-pointer text-[11px]',
                      active
                        ? 'border-sky-500/60 bg-sky-500/10 text-[var(--fg-primary)]'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-secondary)]',
                    )}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Zero-Crash Training Guardrails */}
        {(s.short_episodes_count ?? 0) > 0 && (
          <div className="mb-3 flex items-center gap-2 rounded-md border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-700 dark:text-amber-300">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>
              {lang === 'en' ? (
                <>Detected <strong>{s.short_episodes_count}</strong> episode(s)/segment(s) shorter than 16 frames (below typical ACT/Diffusion chunk_size); enable &quot;Auto-skip short segments&quot; to prevent sampling crashes.</>
              ) : (
                <>检测到 <strong>{s.short_episodes_count}</strong> 条轨迹或切段短于 16 帧（低于常见 ACT/Diffusion chunk_size），勾选“自动跳过过短片段”可防训练采样崩溃。</>
              )}
            </span>
          </div>
        )}
        <div className="mb-3 grid grid-cols-3 gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-2.5 text-xs">
          <div className="space-y-1">
            <label className="text-[11px] text-[var(--fg-muted)]" title={t('防 ACT/Diffusion chunk_size 采样崩溃', 'Prevent ACT/Diffusion chunk_size sampling crashes')}>
              {t('最短帧保护 (min_frames)', 'Min Frames Guard (min_frames)')}
            </label>
            <Input type="number" min={1} max={10000} aria-label={t('最短帧保护', 'Min frames guard')} value={minFrames} onChange={(e) => { minFramesDirtyRef.current = true; setMinFrames(e.target.value); }} />
          </div>
          <div className="space-y-1">
            <label className="text-[11px] text-[var(--fg-muted)]">{t('验证集切分比例 (val_ratio)', 'Validation Split Ratio (val_ratio)')}</label>
            <Input type="number" step="0.05" min={0} max={0.45} aria-label={t('验证集切分比例', 'Validation split ratio')} value={valRatio} onChange={(e) => setValRatio(e.target.value)} />
          </div>
          <div className="flex items-end pb-2">
            <label className="inline-flex items-center gap-1.5 text-[11px] text-[var(--fg-secondary)] cursor-pointer">
              <input type="checkbox" checked={skipShort} onChange={(e) => setSkipShort(e.target.checked)} className="accent-sky-500" />
              <span>{t('自动跳过过短片段', 'Auto-skip short segments')}</span>
            </label>
          </div>
        </div>

        {/* Target Directory */}
        <div className="mb-3 space-y-1">
          <label className="text-xs font-medium text-[var(--fg-secondary)]">
            {t('目标导出目录（留空则自动生成在默认导出目录）', 'Target Export Directory (blank uses default export root)')}
          </label>
          <div className="flex items-center gap-1.5">
            <Input value={outputDir} onChange={(e) => setOutputDir(e.target.value)} placeholder={t(`留空默认写入 ${defaultExportRoot}`, `Blank defaults to ${defaultExportRoot}`)} />
            <Button type="button" variant="secondary" size="sm" disabled={!browseEnabled} onClick={() => setBrowseOpen(true)}>
              <FolderSearch className="h-3.5 w-3.5 text-sky-400" />
              <span>{t('浏览…', 'Browse…')}</span>
            </Button>
          </div>
        </div>

        {/* Official CLI Command Copy Box */}
        <div className="mb-3 space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium text-[var(--fg-muted)]">{t('官方 lerobot-edit-dataset 等效命令', 'Equivalent official lerobot-edit-dataset CLI')}</span>
            <div className="flex items-center gap-1.5">
              <Button variant="ghost" size="xs" onClick={handleDownloadRecipe}>
                <FileJson className="h-3 w-3" />
                <span>{t('下载 JSON 配方', 'Download JSON Recipe')}</span>
              </Button>
              <Button variant="ghost" size="xs" onClick={handleCopyCli}>
                {copiedCmd ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
                <span>{copiedCmd ? t('已复制', 'Copied') : t('复制命令', 'Copy Command')}</span>
              </Button>
            </div>
          </div>
          <pre className="overflow-x-auto rounded-md border border-[var(--border-subtle)] bg-black/30 p-2 font-mono text-[11px] text-[var(--fg-secondary)]">
            {translateBackendText(s.lerobot_edit_command, lang)}
          </pre>
        </div>

        {error && (
          <div className="mb-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        {result && (
          <div className="mb-3 space-y-1.5 rounded-lg border border-[var(--ok)]/35 bg-[var(--ok-soft)] p-3 text-xs text-[var(--ok)]">
            <div className="flex items-center gap-1.5 font-semibold">
              <Sparkles className="h-4 w-4" />
              <span>{t(`导出成功！（${result.mode === 'logical' ? '极速逻辑' : '物理瘦身'} · 耗时 ${result.elapsed_ms} ms）`, `Export succeeded! (${result.mode === 'logical' ? 'Logical' : 'Physical'} · ${result.elapsed_ms} ms)`)}</span>
            </div>
            <div className="font-mono text-[11px] text-[var(--fg-primary)] break-all">{result.output_dir}</div>
            {result.acceleration && (
              <div className="inline-flex items-center gap-1.5 rounded border border-emerald-500/25 bg-[var(--bg-elevated)] px-2 py-0.5 font-mono text-[10px] text-[var(--fg-secondary)]">
                <Zap className="h-3 w-3 text-sky-400" />
                <span>{lang === 'en' ? (result.acceleration.label_en || result.acceleration.label_zh) : result.acceleration.label_zh}</span>
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--fg-secondary)]">
              <span>{t(`已写出 ${result.episodes_exported} 条轨迹 / ${result.frames_exported} 帧 / ${result.tasks_exported ?? 1} 个任务`, `Wrote ${result.episodes_exported} episodes / ${result.frames_exported} frames / ${result.tasks_exported ?? 1} tasks`)}</span>
              <span>·</span>
              <span className="inline-flex items-center gap-1 text-[var(--ok)]">
                <ShieldCheck className="h-3.5 w-3.5" />
                {result.timestamp_verification?.skipped_format
                  ? t(`格式 ${result.export_format || formatLabel} · 时间戳校验 SKIPPED`, `Format ${result.export_format || formatLabel} · Timestamp check SKIPPED`)
                  : t(`meta/stats.json 已重算 · 时间戳自检 ${result.timestamp_verification?.ok ? 'PASS' : 'WARN'}`, `meta/stats.json recomputed · Timestamp check ${result.timestamp_verification?.ok ? 'PASS' : 'WARN'}`)}
              </span>
            </div>
            {result.hf_upload_command && (
              <div className="mt-1 flex items-center justify-between gap-2 rounded border border-emerald-500/25 bg-[var(--bg-elevated)] px-2 py-1">
                <code className="truncate font-mono text-[10px] text-[var(--fg-secondary)]">{result.hf_upload_command}</code>
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  onClick={() => {
                    void copyTextToClipboard(result.hf_upload_command || '').then((ok) => {
                      if (!ok) return;
                      setCopiedHfCmd(true);
                      window.setTimeout(() => setCopiedHfCmd(false), 1800);
                    });
                  }}
                >
                  {copiedHfCmd ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
                  <span>{copiedHfCmd ? t('已复制', 'Copied') : t('复制上传命令', 'Copy Upload Cmd')}</span>
                </Button>
              </div>
            )}
            {result.cross_device_copy && (
              <div className="text-[11px] text-amber-700 dark:text-amber-300">
                {t('ℹ 检测到跨磁盘导出，无法使用硬链接，已自动切换为安全文件拷贝（原目录仍 100% 只读）。', 'ℹ Cross-device export detected; fell back from hard links to safe file copy (source stays 100% read-only).')}
              </div>
            )}
            {result.stats_warnings && result.stats_warnings.length > 0 && (
              <div className="mt-1 space-y-0.5 rounded bg-amber-500/15 px-2 py-1.5 text-[11px] text-amber-700 dark:text-amber-300">
                {result.stats_warnings.map((w, i) => (
                  <div key={i} className="flex items-start gap-1">
                    <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                    <span>{translateBackendText(w.message, lang)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="md" onClick={() => onOpenChange(false)}>
            {t('关闭', 'Close')}
          </Button>
          <Button variant="default" size="md" disabled={exporting || s.episodes_after === 0} onClick={handleRunExport}>
            {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
            <span>{exporting ? t(`正在导出 ${formatLabel}…`, `Exporting ${formatLabel}…`) : t(`一键导出 ${plannedEpisodes} 条干净 ${formatLabel}`, `Export ${plannedEpisodes} Clean ${formatLabel} Episodes`)}</span>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
    <DirectoryBrowserModal
      open={browseOpen}
      onOpenChange={setBrowseOpen}
      mode="output_dir"
      initialPath={outputDir || defaultExportRoot}
      title={t('选择清洗数据集导出目录', 'Select Curated Dataset Export Directory')}
      onSelect={(selected) => setOutputDir(selected)}
    />
    </>
  );
}
