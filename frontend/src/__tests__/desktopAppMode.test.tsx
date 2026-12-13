import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App, { resetStudioQueryCache } from '../App';
import { jsonResp, makeEpisodeDetail, makeMockSession } from './testFixtures';

describe('RoboData v2.4.2 Chromeless Desktop App Lifecycle & Bilingual Quit UI', () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetStudioQueryCache();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('hides Quit button and sends zero heartbeats in standard browser mode (desktop_app: false)', async () => {
    const heartbeats: unknown[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({
            ok: true,
            version: '2.4.2',
            rule_version: '2.4.2',
            studio: 'v1',
            desktop_app: false,
            initial_open: null,
            default_export_root: '/tmp/exports',
          });
        }
        if (url.endsWith('/api/studio/desktop/heartbeat')) {
          heartbeats.push(JSON.parse(String(init?.body || '{}')));
          return jsonResp({ ok: true, active_clients: 1, desktop_app: false });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        return jsonResp({});
      }),
    );

    render(<App />);
    await waitFor(() => expect(screen.getByText('v2.4.2')).toBeTruthy());
    expect(screen.queryByRole('button', { name: /退出软件|Quit/ })).toBeNull();
    expect(heartbeats).toHaveLength(0);
  });

  it('handles visibility wakeup, sendBeacon keepalive fallback, shutdown error recovery, and stopped hotkey lock', async () => {
    const mockSession = makeMockSession();
    const heartbeats: Array<{ client_id: string; event: string }> = [];
    let shutdownAttempts = 0;
    let curationCallsAfterQuit = 0;
    let hasStopped = false;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({
            ok: true,
            version: '2.4.2',
            rule_version: '2.4.2',
            studio: 'v1',
            desktop_app: true,
            initial_open: { kind: 'demo', target: 'demo' },
            default_export_root: '/tmp/exports',
          });
        }
        if (url.endsWith('/api/studio/desktop/heartbeat')) {
          const payload = JSON.parse(String(init?.body || '{}')) as { client_id: string; event: string };
          heartbeats.push(payload);
          return jsonResp({ ok: true, active_clients: 1, desktop_app: true });
        }
        if (url.endsWith('/api/studio/desktop/shutdown')) {
          shutdownAttempts += 1;
          if (shutdownAttempts === 1) {
            return new Response(JSON.stringify({ detail: '模拟临时网络忙碌' }), {
              status: 503,
              headers: { 'Content-Type': 'application/json' },
            });
          }
          hasStopped = true;
          return jsonResp({ ok: true, shutting_down: true });
        }
        if (url.includes('/curation')) {
          if (hasStopped) curationCallsAfterQuit += 1;
          return jsonResp({ recipe: mockSession.recipe, summary: mockSession.summary });
        }
        if (url.endsWith('/api/studio/open')) return jsonResp(mockSession);
        const epMatch = url.match(/\/episodes\/(\d+)$/);
        if (epMatch) return jsonResp(makeEpisodeDetail(mockSession, Number(epMatch[1])));
        if (url.includes('/insights')) {
          return jsonResp({
            health_score: 88,
            total_episodes: 2,
            action_dim: 6,
            state_dim: 6,
            duplicates: [],
            duplicate_episode_count: 0,
            outlier_episodes: [],
            task_distribution: [{ task: 'Pick red cube', count: 2, ratio: 1 }],
            length_stats: { min: 100, median: 110, max: 120, mean: 110 },
          });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        return jsonResp({});
      }),
    );

    // Force sendBeacon to return false on first pagehide so keepalive fetch fallback is also exercised
    const beaconSpy = vi.fn(() => false);
    Object.defineProperty(window.navigator, 'sendBeacon', {
      value: beaconSpy,
      configurable: true,
      writable: true,
    });

    render(<App />);

    // 1. Initial ping + Chinese Quit button in SimpleTopBar
    await waitFor(() => expect(heartbeats.filter((h) => h.event === 'ping').length).toBeGreaterThanOrEqual(1));
    expect(await screen.findByRole('button', { name: '退出软件' })).toBeTruthy();

    // 2. Restoring minimized window (`visibilitychange` -> visible) sends an immediate wakeup ping
    const pingsBeforeRestore = heartbeats.filter((h) => h.event === 'ping').length;
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
    await waitFor(() =>
      expect(heartbeats.filter((h) => h.event === 'ping').length).toBeGreaterThan(pingsBeforeRestore),
    );

    // 3. Switch to Pro Mode + English -> TopBar renders "Quit"
    fireEvent.click(screen.getByRole('button', { name: /专业模式/ }));
    fireEvent.click(screen.getByRole('button', { name: '切换语言' }));
    const quitBtnEn = await screen.findByRole('button', { name: 'Quit' });

    // 4. Pagehide falls back to keepalive fetch when sendBeacon returns false
    window.dispatchEvent(new Event('pagehide'));
    expect(beaconSpy).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(heartbeats.some((h) => h.event === 'closing')).toBe(true));

    // 5. First Quit attempt opens confirm dialog -> fails 503 -> recovers; second confirm succeeds and locks hotkeys
    fireEvent.click(quitBtnEn);
    fireEvent.click(await screen.findByTestId('confirm-quit-btn'));
    await waitFor(() => expect(shutdownAttempts).toBe(1));
    await waitFor(() => expect(quitBtnEn.hasAttribute('disabled')).toBe(false));

    fireEvent.click(quitBtnEn);
    fireEvent.click(await screen.findByTestId('confirm-quit-btn'));
    await waitFor(() => expect(shutdownAttempts).toBe(2));
    expect(await screen.findByText('RoboData Workbench Stopped Safely')).toBeTruthy();

    // Pressing curation hotkeys while stopped must NOT trigger backend calls
    fireEvent.keyDown(window, { key: 'd' });
    expect(curationCallsAfterQuit).toBe(0);
  });
});
