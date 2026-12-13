import { useEffect, useRef, useState } from 'react';
import { Download, FolderCheck, HardDriveDownload, Share2, ShieldAlert, SlidersHorizontal, Upload, X } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { useI18n } from '../i18n';
import type { StudioRecipe, StudioSessionSnapshot } from '../types';

export function triggerBlobDownload(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export function triggerJsonDownload(filename: string, payload: unknown): void {
  triggerBlobDownload(filename, JSON.stringify(payload, null, 2), 'application/json;charset=utf-8');
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to execCommand fallback
  }
  try {
    if (typeof document !== 'undefined') {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = typeof document.execCommand === 'function' && document.execCommand('copy');
      document.body.removeChild(ta);
      return Boolean(ok);
    }
  } catch {
    return false;
  }
  return false;
}

interface RecipeHandoffButtonProps {
  session: StudioSessionSnapshot | null;
  onSaveSidecar: () => Promise<void>;
  onImportRecipe: (raw: unknown) => Promise<boolean | void>;
  onDownloadRecipe: () => void;
}

export function RecipeHandoffButton({
  session,
  onSaveSidecar,
  onImportRecipe,
  onDownloadRecipe,
}: RecipeHandoffButtonProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [inlineErr, setInlineErr] = useState('');
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (!session) return null;

  const isLocal = session.source_kind === 'local';
  const hasSidecar = Boolean(session.recipe_handoff?.has_sidecar);

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      setBusy(true);
      setInlineErr('');
      const parsed = JSON.parse(await file.text());
      const ok = await onImportRecipe(parsed);
      if (ok === false) {
        setInlineErr(t('进度文件导入失败，请检查文件格式是否匹配', 'Failed to import progress file'));
        return;
      }
      setOpen(false);
    } catch (err) {
      setInlineErr(
        err instanceof Error
          ? t(`进度文件读取失败：${err.message}`, `Failed to parse progress file: ${err.message}`)
          : t('进度文件格式无效，请选择正确的 .json 文件', 'Invalid progress JSON file'),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div ref={wrapRef} className="relative">
      <Button
        type="button"
        variant="outline"
        size="xs"
        data-testid="recipe-handoff-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => {
          setInlineErr('');
          setOpen((v) => !v);
        }}
        className="gap-1.5"
        title={t('保存或传给同事接着标数据（默认绝不自动改动原数据目录）', 'Save or share curation progress with teammates')}
      >
        <Share2 className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
        <span className="hidden sm:inline">{t('保存/接力进度', 'Share Progress')}</span>
        {hasSidecar && <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />}
      </Button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 top-full z-50 mt-1.5 w-72 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-2.5 shadow-xl space-y-1.5 text-xs"
        >
          <div className="px-2 py-1 font-semibold text-[var(--fg-primary)]">
            {t('团队接力与进度备份', 'Team Handoff & Progress Backup')}
          </div>
          <p className="px-2 pb-1 text-[11px] text-[var(--fg-muted)] leading-relaxed">
            {t(
              '默认只保存在本机，绝不偷偷往原数据目录塞文件。需要换人接着干时可任选下面一种方式：',
              'Saved locally by default (source folder stays 100% untouched). Pick a handoff option below:',
            )}
          </p>

          <button
            type="button"
            role="menuitem"
            data-testid="recipe-download-btn"
            onClick={() => {
              onDownloadRecipe();
              setOpen(false);
            }}
            className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-muted)] cursor-pointer"
          >
            <Download className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
            <div>
              <div className="font-medium text-[var(--fg-primary)]">{t('下载进度小文件（微信发同事）', 'Download Progress File (.json)')}</div>
              <div className="text-[11px] text-[var(--fg-muted)]">{t('仅几 KB，发给同事导入即可接着标', 'Send to teammates to continue reviewing')}</div>
            </div>
          </button>

          <button
            type="button"
            role="menuitem"
            data-testid="recipe-import-btn"
            disabled={busy}
            onClick={() => fileRef.current?.click()}
            className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-muted)] cursor-pointer disabled:opacity-50"
          >
            <Upload className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <div>
              <div className="font-medium text-[var(--fg-primary)]">{t('载入同事发来的进度文件', 'Import Colleague Progress (.json)')}</div>
              <div className="text-[11px] text-[var(--fg-muted)]">{t('载入后不满意可随时按 Ctrl+Z 撤销', 'Supports Ctrl+Z undo after loading')}</div>
            </div>
          </button>

          <button
            type="button"
            role="menuitem"
            data-testid="recipe-save-sidecar-btn"
            disabled={busy || !isLocal}
            onClick={async () => {
              setBusy(true);
              setInlineErr('');
              try {
                await onSaveSidecar();
                setOpen(false);
              } catch (err) {
                setInlineErr(err instanceof Error ? err.message : t('保存进度失败', 'Failed to save progress'));
              } finally {
                setBusy(false);
              }
            }}
            className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-muted)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
          >
            {hasSidecar ? (
              <FolderCheck className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            ) : (
              <HardDriveDownload className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
            )}
            <div>
              <div className="font-medium text-[var(--fg-primary)]">
                {t('存一份跟数据文件夹放一起', 'Save Next to Dataset Folder')}
              </div>
              <div className="text-[11px] text-[var(--fg-muted)]">
                {isLocal
                  ? t('拔硬盘插别的电脑会自动识别；只读盘会自动转成下载', 'Auto-detected on USB/NAS handoff; falls back to download if read-only')
                  : t('仅打开本地文件夹时可用', 'Available for local folders only')}
              </div>
            </div>
          </button>

          {inlineErr && (
            <div role="alert" className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-2.5 py-1.5 text-[11px] text-[var(--danger)]">
              {inlineErr}
            </div>
          )}

          <input ref={fileRef} type="file" accept=".json,application/json" className="hidden" onChange={(e) => void handleFileChange(e)} />
        </div>
      )}
    </div>
  );
}

interface StudioGlobalNoticeBarProps {
  session: StudioSessionSnapshot | null;
  conflictDismissedFor: string | null;
  activeCustomRulesCount: number;
  onAcceptSidecarConflict: (recipe: StudioRecipe) => Promise<void>;
  onKeepLocalConflict: () => void;
  onOpenCustomRulesSettings: () => void;
  onDisableCustomRules: () => Promise<void>;
}

export function StudioGlobalNoticeBar({
  session,
  conflictDismissedFor,
  activeCustomRulesCount,
  onAcceptSidecarConflict,
  onKeepLocalConflict,
  onOpenCustomRulesSettings,
  onDisableCustomRules,
}: StudioGlobalNoticeBarProps) {
  const { t } = useI18n();
  const [conflictBusy, setConflictBusy] = useState(false);
  const [disableBusy, setDisableBusy] = useState(false);
  const conflict =
    session && conflictDismissedFor !== session.session_id ? session.recipe_handoff?.conflict ?? null : null;

  if (!conflict && activeCustomRulesCount <= 0) return null;

  return (
    <div className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 sm:px-5 py-1.5 space-y-1.5 text-xs">
      {conflict && (
        <div
          data-testid="recipe-conflict-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2"
        >
          <div className="flex items-center gap-2 text-[var(--fg-primary)]">
            <ShieldAlert className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
            <span>
              {t(
                '检测到该数据文件夹旁带有同事保存的进度，且与你电脑上之前的标记不同。为防误覆盖，请选择要用哪一份：',
                'A teammate saved progress next to this folder that differs from your local history. Choose which one to use:',
              )}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="xs"
              variant="default"
              data-testid="conflict-use-sidecar"
              disabled={conflictBusy}
              onClick={async () => {
                setConflictBusy(true);
                try {
                  await onAcceptSidecarConflict(conflict.sidecar_recipe);
                } finally {
                  setConflictBusy(false);
                }
              }}
            >
              {t('用硬盘里同事的进度', 'Use Folder Progress')}
            </Button>
            <Button
              type="button"
              size="xs"
              variant="outline"
              data-testid="conflict-keep-local"
              disabled={conflictBusy}
              onClick={onKeepLocalConflict}
            >
              {t('保留我本机的进度', 'Keep My Local Progress')}
            </Button>
          </div>
        </div>
      )}

      {activeCustomRulesCount > 0 && (
        <div
          data-testid="active-custom-rules-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-indigo-500/35 bg-indigo-500/10 px-3 py-1.5"
        >
          <div className="flex items-center gap-2 text-[var(--fg-primary)]">
            <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" />
            <span>
              {t(
                `当前已启用 ${activeCustomRulesCount} 条自定义检查规矩（换其他型号机械臂时若不适用可随时一键关闭）`,
                `${activeCustomRulesCount} custom team rule(s) active (disable anytime when switching robot models)`,
              )}
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <Button type="button" size="xs" variant="ghost" disabled={disableBusy} onClick={onOpenCustomRulesSettings}>
              {t('修改规矩', 'Edit Rules')}
            </Button>
            <Button
              type="button"
              size="xs"
              variant="outline"
              data-testid="disable-custom-rules-btn"
              disabled={disableBusy}
              onClick={async () => {
                setDisableBusy(true);
                try {
                  await onDisableCustomRules();
                } finally {
                  setDisableBusy(false);
                }
              }}
              className="gap-1"
            >
              <X className="h-3 w-3" />
              <span>{t('点此关闭', 'Disable')}</span>
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
