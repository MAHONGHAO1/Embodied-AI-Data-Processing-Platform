import { useCallback, useEffect, useRef, useState } from 'react';
import { studioApi } from './api';

function makeClientId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `win-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function useDesktopLifecycle(onErrorToast?: (msg: string) => void, tr?: (zh: string, en: string) => string) {
  const [desktopApp, setDesktopApp] = useState<boolean>(false);
  const [quitting, setQuitting] = useState<boolean>(false);
  const [hasQuit, setHasQuit] = useState<boolean>(false);
  const [confirmQuitOpen, setConfirmQuitOpen] = useState<boolean>(false);
  const [confirmQuitBusyWarning, setConfirmQuitBusyWarning] = useState<string>('');
  const clientIdRef = useRef<string>(makeClientId());
  const closeTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (!desktopApp || hasQuit) return;
    const cid = clientIdRef.current;

    const sendPing = () => {
      void studioApi.desktopHeartbeat({ client_id: cid, event: 'ping' }).catch(() => {});
    };

    sendPing();
    const timer = window.setInterval(sendPing, 5000);

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        sendPing();
      }
    };

    const handlePageHide = () => {
      const body = JSON.stringify({ client_id: cid, event: 'closing' });
      try {
        if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
          const blob = new Blob([body], { type: 'application/json' });
          if (navigator.sendBeacon('/api/studio/desktop/heartbeat', blob)) {
            return;
          }
        }
      } catch {
        // fallback to keepalive fetch
      }
      try {
        void fetch('/api/studio/desktop/heartbeat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body,
          keepalive: true,
        }).catch(() => {});
      } catch {
        // ignore unload transport errors
      }
    };

    window.addEventListener('pagehide', handlePageHide);
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('pagehide', handlePageHide);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [desktopApp, hasQuit]);

  const requestQuitDesktopApp = useCallback(
    (hasLocalBusyJob: boolean) => {
      if (quitting || hasQuit) return;
      const busyMsg = hasLocalBusyJob
        ? tr
          ? tr(
              '当前有导出、合并或数据加载任务正在执行，立即退出可能中断磁盘写入。',
              'An export, merge, or dataset load job is currently running. Quitting now may interrupt disk writes.',
            )
          : '当前有导出、合并或数据加载任务正在执行，立即退出可能中断磁盘写入。'
        : '';
      setConfirmQuitBusyWarning(busyMsg);
      setConfirmQuitOpen(true);
    },
    [quitting, hasQuit, tr],
  );

  const cancelQuitDesktopApp = useCallback(() => {
    if (quitting) return;
    setConfirmQuitOpen(false);
    setConfirmQuitBusyWarning('');
  }, [quitting]);

  const confirmQuitDesktopApp = useCallback(
    async (force = false) => {
      if (quitting || hasQuit) return;
      setQuitting(true);
      try {
        await studioApi.desktopShutdown(force);
        setConfirmQuitOpen(false);
        setConfirmQuitBusyWarning('');
        setHasQuit(true);
        if (closeTimerRef.current !== null) {
          window.clearTimeout(closeTimerRef.current);
        }
        closeTimerRef.current = window.setTimeout(() => {
          closeTimerRef.current = null;
          try {
            window.close();
          } catch {
            // Non-app fallback tabs ignore window.close(); DesktopStoppedOverlay stays visible.
          }
        }, 120);
      } catch (err) {
        setQuitting(false);
        const status = (err as { status?: number } | null)?.status;
        if (status === 409) {
          const busyFallback = tr
            ? tr(
                '后台检测到正在运行的导出 / 合并 / 批处理任务，强行退出可能中断写入。',
                'A background export, merge, or batch job is still active. Force-quitting may interrupt writes.',
              )
            : '后台检测到正在运行的任务，强行退出可能中断写入。';
          setConfirmQuitBusyWarning(err instanceof Error && err.message ? err.message : busyFallback);
          setConfirmQuitOpen(true);
          return;
        }
        setConfirmQuitOpen(false);
        setConfirmQuitBusyWarning('');
        const fallback = tr ? tr('退出后台服务失败', 'Failed to stop local desktop server') : '退出后台服务失败';
        onErrorToast?.(err instanceof Error ? err.message : fallback);
      }
    },
    [quitting, hasQuit, onErrorToast, tr],
  );

  return {
    desktopApp,
    setDesktopApp,
    quitting,
    hasQuit,
    confirmQuitOpen,
    confirmQuitBusyWarning,
    requestQuitDesktopApp,
    cancelQuitDesktopApp,
    confirmQuitDesktopApp,
  };
}
