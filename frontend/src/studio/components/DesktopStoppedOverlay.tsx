import { CheckCircle2 } from 'lucide-react';
import { useI18n } from '../i18n';

interface DesktopStoppedOverlayProps {
  visible: boolean;
}

export function DesktopStoppedOverlay({ visible }: DesktopStoppedOverlayProps) {
  const { t } = useI18n();
  if (!visible) return null;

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
