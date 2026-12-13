import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Check,
  Copy,
  ExternalLink,
  FileText,
  FolderOpen,
  Loader2,
  Sparkles,
  Zap,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { ExportResponse } from '../types';
import { copyTextToClipboard } from './RecipeHandoffPopover';

interface ExportResultCardProps {
  exportResult: ExportResponse;
  opening?: boolean;
  copiedPath: boolean;
  onCopyPath: (text: string) => void;
  onOpenExportedDataset: (outputDir: string) => void;
  onDownloadHtmlReport: () => void;
}

export function ExportResultCard({
  exportResult,
  opening = false,
  copiedPath,
  onCopyPath,
  onOpenExportedDataset,
  onDownloadHtmlReport,
}: ExportResultCardProps) {
  const { lang, t } = useI18n();
  const [openErr, setOpenErr] = useState('');
  const [openingFolder, setOpeningFolder] = useState(false);
  const [openedOk, setOpenedOk] = useState(false);
  const [copiedHf, setCopiedHf] = useState(false);

  useEffect(() => {
    setOpenErr('');
    setOpeningFolder(false);
    setOpenedOk(false);
    setCopiedHf(false);
  }, [exportResult.output_dir]);

  const handleCopyHf = async () => {
    if (!exportResult.hf_upload_command) return;
    setOpenErr('');
    const ok = await copyTextToClipboard(exportResult.hf_upload_command);
    if (ok) {
      setCopiedHf(true);
      window.setTimeout(() => setCopiedHf(false), 1800);
    } else {
      setOpenErr(t('复制失败，请手动选中路径复制', 'Copy failed — please select and copy manually'));
    }
  };

  const handleOpenFolder = async () => {
    if (openingFolder) return;
    setOpeningFolder(true);
    setOpenErr('');
    try {
      await studioApi.openFolder(exportResult.output_dir);
      setOpenedOk(true);
      window.setTimeout(() => setOpenedOk(false), 1800);
    } catch (err) {
      setOpenErr(err instanceof Error ? err.message : t('无法打开本地文件夹', 'Failed to open local folder'));
    } finally {
      setOpeningFolder(false);
    }
  };

  return (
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
                  <span>{translateBackendText(w.message, lang)}</span>
                </div>
              ))}
            </div>
          )}
          {exportResult.hf_upload_command && (
            <div className="flex items-center justify-between gap-2 rounded-md border border-emerald-500/20 bg-[var(--bg-panel)] px-2.5 py-1 text-[10px]">
              <code className="truncate text-[var(--fg-secondary)]">{exportResult.hf_upload_command}</code>
              <button
                type="button"
                onClick={() => void handleCopyHf()}
                className="shrink-0 font-medium text-indigo-600 dark:text-indigo-400 hover:underline cursor-pointer"
              >
                {copiedHf ? t('已复制 HF 命令 ✓', 'Copied HF CLI ✓') : t('复制 HF 上传命令', 'Copy HF Upload')}
              </button>
            </div>
          )}
          {openErr && (
            <div role="alert" className="pt-1 text-[11px] text-[var(--danger)]">
              {openErr}
            </div>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Button
          variant="default"
          size="md"
          disabled={opening}
          onClick={() => onOpenExportedDataset(exportResult.output_dir)}
        >
          {opening ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ExternalLink className="h-3.5 w-3.5" />}
          <span>{opening ? t('正在打开…', 'Opening…') : t('打开洗完的数据再看一眼', 'Reopen Exported')}</span>
        </Button>

        <Button
          variant="outline"
          size="md"
          disabled={openingFolder}
          onClick={() => void handleOpenFolder()}
          className="bg-[var(--bg-panel)]"
        >
          {openingFolder ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : openedOk ? (
            <Check className="h-3.5 w-3.5 text-[var(--ok)]" />
          ) : (
            <FolderOpen className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
          )}
          <span>{openedOk ? t('已打开文件夹 ✓', 'Opened ✓') : t('打开文件夹', 'Open Folder')}</span>
        </Button>

        <Button
          variant="outline"
          size="md"
          onClick={() => onCopyPath(exportResult.output_dir)}
          className="bg-[var(--bg-panel)]"
        >
          {copiedPath ? <Check className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Copy className="h-3.5 w-3.5" />}
          <span>{copiedPath ? t('已复制 ✓', 'Copied ✓') : t('复制保存路径', 'Copy Path')}</span>
        </Button>

        <Button
          variant="outline"
          size="md"
          onClick={onDownloadHtmlReport}
          className="bg-[var(--bg-panel)]"
        >
          <FileText className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
          <span>{t('下载体检报告', 'HTML Report')}</span>
        </Button>
      </div>
    </section>
  );
}
