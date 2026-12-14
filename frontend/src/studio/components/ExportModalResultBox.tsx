import { useEffect, useState } from 'react';
import { AlertTriangle, Check, Copy, FolderOpen, Loader2, ShieldCheck, Sparkles, Zap } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { ExportProgressResponse, ExportResponse } from '../types';
import { copyTextToClipboard } from './RecipeHandoffPopover';

interface ExportProgressBannerProps {
  exportProg: ExportProgressResponse | null;
  isFrameSource: boolean;
  mode: 'logical' | 'physical';
  onCancel?: () => void;
  cancelling?: boolean;
}

export function ExportProgressBanner({ exportProg, isFrameSource, mode, onCancel, cancelling = false }: ExportProgressBannerProps) {
  const { lang, t } = useI18n();
  const exportPct =
    exportProg && exportProg.total_frames > 0
      ? Math.min(100, Math.round((exportProg.completed_frames / exportProg.total_frames) * 100))
      : exportProg && exportProg.total > 0
        ? Math.min(100, Math.round((exportProg.completed / exportProg.total) * 100))
        : 0;

  const stage = exportProg?.stage || 'preparing';
  const stageText =
    stage === 'preparing'
      ? t('准备导出计划…', 'Preparing export plan…')
      : stage === 'exporting'
        ? isFrameSource || mode === 'physical'
          ? t('并行编码视频…', 'Encoding videos in parallel…')
          : t('写入轨迹文件…', 'Writing episodes…')
        : stage === 'writing_parquet'
          ? t('写入 Parquet 与元数据…', 'Writing Parquet & metadata…')
          : stage === 'computing_stats'
            ? t('计算统计量 stats.json…', 'Computing stats.json…')
            : stage === 'verifying'
              ? t('校验视频 PTS 时间戳…', 'Verifying video PTS…')
              : t('正在打包导出…', 'Exporting…');

  return (
    <div className="rounded-lg border border-indigo-200/80 bg-indigo-50/40 dark:border-indigo-500/30 dark:bg-indigo-500/10 px-3.5 py-2.5 space-y-1.5">
      <div className="flex items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-medium text-[var(--fg-primary)] truncate">{stageText}</span>
          {(exportProg?.accel_label || exportProg?.accel_label_en) && (
            <span className="shrink-0 rounded bg-indigo-100/80 dark:bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] text-indigo-700 dark:text-indigo-200">
              {lang === 'en' ? exportProg.accel_label_en || exportProg.accel_label : exportProg.accel_label}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <span className="font-mono text-[11px] text-indigo-700 dark:text-indigo-300">{exportPct}%</span>
          {onCancel && (
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={cancelling}
              onClick={onCancel}
              data-testid="cancel-export-btn"
            >
              {cancelling ? t('正在取消…', 'Cancelling…') : t('取消导出', 'Cancel')}
            </Button>
          )}
        </div>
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
  );
}

interface ExportModalResultBoxProps {
  result: ExportResponse;
  formatLabel: string;
}

export function ExportModalResultBox({ result, formatLabel }: ExportModalResultBoxProps) {
  const { lang, t } = useI18n();
  const [openingFolder, setOpeningFolder] = useState(false);
  const [openedFolderOk, setOpenedFolderOk] = useState(false);
  const [copiedPath, setCopiedPath] = useState(false);
  const [copiedHfCmd, setCopiedHfCmd] = useState(false);
  const [actionErr, setActionErr] = useState('');

  useEffect(() => {
    setOpeningFolder(false);
    setOpenedFolderOk(false);
    setCopiedPath(false);
    setCopiedHfCmd(false);
    setActionErr('');
  }, [result.output_dir]);

  const handleOpenFolder = async () => {
    if (openingFolder) return;
    setOpeningFolder(true);
    setActionErr('');
    try {
      await studioApi.openFolder(result.output_dir);
      setOpenedFolderOk(true);
      window.setTimeout(() => setOpenedFolderOk(false), 1800);
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : t('无法打开本地文件夹', 'Failed to open local folder'));
    } finally {
      setOpeningFolder(false);
    }
  };

  const handleCopyPath = async () => {
    setActionErr('');
    const ok = await copyTextToClipboard(result.output_dir);
    if (ok) {
      setCopiedPath(true);
      window.setTimeout(() => setCopiedPath(false), 1800);
    } else {
      setActionErr(t('复制失败，请手动选中路径复制', 'Copy failed — please select and copy manually'));
    }
  };

  const handleCopyHf = async () => {
    setActionErr('');
    const ok = await copyTextToClipboard(result.hf_upload_command || '');
    if (ok) {
      setCopiedHfCmd(true);
      window.setTimeout(() => setCopiedHfCmd(false), 1800);
    } else {
      setActionErr(t('复制失败，请手动选中路径复制', 'Copy failed — please select and copy manually'));
    }
  };

  return (
    <div className="mb-3 space-y-2 rounded-lg border border-[var(--ok)]/35 bg-[var(--ok-soft)] p-3 text-xs text-[var(--ok)]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold">
          <Sparkles className="h-4 w-4" />
          <span>
            {t(
              `导出成功！（${result.mode === 'logical' ? '极速逻辑' : '物理瘦身'} · 耗时 ${result.elapsed_ms} ms）`,
              `Export succeeded! (${result.mode === 'logical' ? 'Logical' : 'Physical'} · ${result.elapsed_ms} ms)`,
            )}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <Button type="button" variant="outline" size="xs" disabled={openingFolder} onClick={() => void handleOpenFolder()}>
            {openingFolder ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : openedFolderOk ? (
              <Check className="h-3 w-3 text-[var(--ok)]" />
            ) : (
              <FolderOpen className="h-3 w-3" />
            )}
            <span>{openedFolderOk ? t('已打开 ✓', 'Opened ✓') : t('打开文件夹', 'Open Folder')}</span>
          </Button>
          <Button type="button" variant="outline" size="xs" onClick={() => void handleCopyPath()}>
            {copiedPath ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
            <span>{copiedPath ? t('已复制 ✓', 'Copied ✓') : t('复制保存路径', 'Copy Path')}</span>
          </Button>
        </div>
      </div>
      <div className="font-mono text-[11px] text-[var(--fg-primary)] break-all">{result.output_dir}</div>
      {result.acceleration && (
        <div className="inline-flex items-center gap-1.5 rounded border border-emerald-500/25 bg-[var(--bg-elevated)] px-2 py-0.5 font-mono text-[10px] text-[var(--fg-secondary)]">
          <Zap className="h-3 w-3 text-sky-400" />
          <span>{lang === 'en' ? result.acceleration.label_en || result.acceleration.label_zh : result.acceleration.label_zh}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--fg-secondary)]">
        <span>
          {t(
            `已写出 ${result.episodes_exported} 条轨迹 / ${result.frames_exported} 帧 / ${result.tasks_exported ?? 1} 个任务`,
            `Wrote ${result.episodes_exported} episodes / ${result.frames_exported} frames / ${result.tasks_exported ?? 1} tasks`,
          )}
        </span>
        <span>·</span>
        <span className="inline-flex items-center gap-1 text-[var(--ok)]">
          <ShieldCheck className="h-3.5 w-3.5" />
          {result.timestamp_verification?.skipped_format
            ? t(`格式 ${result.export_format || formatLabel} · 时间戳校验 SKIPPED`, `Format ${result.export_format || formatLabel} · Timestamp check SKIPPED`)
            : t(
                `meta/stats.json 已重算 · 时间戳自检 ${result.timestamp_verification?.ok ? 'PASS' : 'WARN'}`,
                `meta/stats.json recomputed · Timestamp check ${result.timestamp_verification?.ok ? 'PASS' : 'WARN'}`,
              )}
        </span>
      </div>
      {result.hf_upload_command && (
        <div className="mt-1 flex items-center justify-between gap-2 rounded border border-emerald-500/25 bg-[var(--bg-elevated)] px-2 py-1">
          <code className="truncate font-mono text-[10px] text-[var(--fg-secondary)]">{result.hf_upload_command}</code>
          <Button type="button" variant="ghost" size="xs" onClick={() => void handleCopyHf()}>
            {copiedHfCmd ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
            <span>{copiedHfCmd ? t('已复制', 'Copied') : t('复制上传命令', 'Copy Upload Cmd')}</span>
          </Button>
        </div>
      )}
      {result.cross_device_copy && (
        <div className="text-[11px] text-amber-700 dark:text-amber-300">
          {t(
            'ℹ 检测到跨磁盘导出，无法使用硬链接，已自动切换为安全文件拷贝（原目录仍 100% 只读）。',
            'ℹ Cross-device export detected; fell back from hard links to safe file copy (source stays 100% read-only).',
          )}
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
      {actionErr && (
        <div role="alert" className="rounded bg-[var(--danger-soft)] px-2 py-1 text-[11px] text-[var(--danger)]">
          {actionErr}
        </div>
      )}
    </div>
  );
}
