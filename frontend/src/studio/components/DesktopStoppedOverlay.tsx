import { useEffect } from 'react';
import { AlertTriangle, CheckCircle2, Loader2, Power } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { useI18n } from '../i18n';

interface DesktopStoppedOverlayProps {
  visible: boolean;
  confirmOpen?: boolean;
  busyWarning?: string;
  quitting?: boolean;
  onCancelQuit?: () => void;
  onConfirmQuit?: (force?: boolean) => void;
}

export function DesktopStoppedOverlay({
  visible,
  confirmOpen = false,
  busyWarning = '',
  quitting = false,
  onCancelQuit,
  onConfirmQuit,
}: DesktopStoppedOverlayProps) {
  const { t } = useI18n();

  useEffect(() => {
    if (!confirmOpen || visible || quitting) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCancelQuit?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [confirmOpen, visible, quitting, onCancelQuit]);

  if (visible) {
    return (
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('RoboData 已安全退出', 'RoboData Stopped Safely')}
        className="fixed inset-0 z-[100] flex items-center justify-center bg-[var(--bg-canvas)]/95 p-6 backdrop-blur-sm"
      >
        <div className="w-full max-w-md rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-7 text-center shadow-xl">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
            <CheckCircle2 className="h-6 w-6" />
          </div>
          <h2 className="text-lg font-bold text-[var(--fg-primary)]">
            {t('RoboData 本地工作台已安全退出', 'RoboData Workbench Stopped Safely')}
          </h2>
          <p className="mt-2 text-xs leading-relaxed text-[var(--fg-secondary)]">
            {t(
              '后台服务已干净停止，内存与端口已全部释放，零后台残留。现在可以直接关闭此窗口；下次双击桌面图标即可再次秒开。',
              'The local background server has shut down cleanly and released all memory and ports. You can safely close this window now.',
            )}
          </p>
        </div>
      </div>
    );
  }

  if (!confirmOpen) return null;

  const hasBusy = Boolean(busyWarning);

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label={t('确认退出 RoboData？', 'Quit RoboData?')}
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/55 p-6 backdrop-blur-xs"
    >
      <div className="w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-6 shadow-2xl space-y-4">
        <div className="flex items-start gap-3">
          <div
            className={
              hasBusy
                ? 'flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-amber-500/15 text-amber-600 dark:text-amber-400'
                : 'flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-rose-500/15 text-rose-600 dark:text-rose-400'
            }
          >
            {hasBusy ? <AlertTriangle className="h-5 w-5" /> : <Power className="h-5 w-5" />}
          </div>
          <div className="min-w-0 flex-1 space-y-1">
            <h2 className="text-base font-bold text-[var(--fg-primary)]">
              {t('确认退出 RoboData 本地工作台？', 'Quit RoboData Workbench?')}
            </h2>
            <p className="text-xs leading-relaxed text-[var(--fg-secondary)]">
              {t(
                '退出后将安全停止本地后台服务并释放内存与端口；筛选标记进度已自动保存在本机，下次打开会自动恢复。',
                'This will cleanly stop the local background server and release memory and ports. Your curation progress is saved locally and restores automatically next time.',
              )}
            </p>
          </div>
        </div>

        {hasBusy && (
          <div
            role="alert"
            data-testid="quit-busy-warning"
            className="flex items-start gap-2 rounded-lg border border-amber-500/45 bg-amber-500/12 px-3 py-2.5 text-xs text-amber-800 dark:text-amber-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
            <span className="leading-relaxed">{busyWarning}</span>
          </div>
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <Button type="button" variant="outline" size="sm" disabled={quitting} onClick={onCancelQuit}>
            {t('取消', 'Cancel')}
          </Button>
          {hasBusy ? (
            <Button
              type="button"
              variant="warning"
              size="sm"
              data-testid="confirm-force-quit-btn"
              disabled={quitting}
              onClick={() => onConfirmQuit?.(true)}
            >
              {quitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Power className="h-3.5 w-3.5" />}
              <span>{quitting ? t('正在强制退出…', 'Force Quitting…') : t('仍然强制退出', 'Force Quit')}</span>
            </Button>
          ) : (
            <Button
              type="button"
              variant="danger"
              size="sm"
              data-testid="confirm-quit-btn"
              disabled={quitting}
              onClick={() => onConfirmQuit?.(false)}
            >
              {quitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Power className="h-3.5 w-3.5" />}
              <span>{quitting ? t('正在退出…', 'Quitting…') : t('确认退出', 'Confirm Quit')}</span>
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
