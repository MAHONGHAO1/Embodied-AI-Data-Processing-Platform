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
  const clientIdRef = useRef<string>(makeClientId());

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

  const quitDesktopApp = useCallback(async () => {
    if (quitting || hasQuit) return;
    setQuitting(true);
    try {
      await studioApi.desktopShutdown();
      setHasQuit(true);
      window.setTimeout(() => {
        try {
          window.close();
        } catch {
          // Non-app fallback tabs ignore window.close(); DesktopStoppedOverlay stays visible.
        }
      }, 120);
    } catch (err) {
      setQuitting(false);
      const fallback = tr ? tr('退出后台服务失败', 'Failed to stop local desktop server') : '退出后台服务失败';
      onErrorToast?.(err instanceof Error ? err.message : fallback);
    }
  }, [quitting, hasQuit, onErrorToast, tr]);

  return {
    desktopApp,
    setDesktopApp,
    quitting,
    hasQuit,
    quitDesktopApp,
  };
}
