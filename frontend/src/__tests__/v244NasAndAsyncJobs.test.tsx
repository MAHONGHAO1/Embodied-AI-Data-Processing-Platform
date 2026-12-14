import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { computePollDelayMs, studioApi } from '../studio/api';
import { I18nProvider } from '../studio/i18n';
import { StepExportPage } from '../studio/components/StepExportPage';
import { useDesktopLifecycle } from '../studio/useDesktopLifecycle';
import { jsonResp, makeMockSession } from './testFixtures';

describe('RoboData v2.4.4 Async Open/Export Polling, Cancel, NAS Notice & Lifecycle Cleanup', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('backs off poll intervals and slows down when tab is hidden', () => {
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
    expect(computePollDelayMs(0)).toBe(500);
    expect(computePollDelayMs(5)).toBe(900);
    expect(computePollDelayMs(12)).toBe(1500);
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
    expect(computePollDelayMs(0)).toBe(3000);
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
  });

  it('polls async open and export jobs across transient errors without Failed to fetch', async () => {
    const mockSession = makeMockSession();
    let openPolls = 0;
    let exportPolls = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/open')) {
          return jsonResp({ status: 'pending', job_id: 'open_abc' });
        }
        if (url.endsWith('/api/studio/open-progress')) {
          openPolls += 1;
          if (openPolls === 1) throw new TypeError('Failed to fetch');
          if (openPolls === 2) return jsonResp({ active: true, stage: 'indexing_hdf5', completed: 5, total: 10, detail: 'ep5', job_id: 'open_abc', status: 'running' });
          return jsonResp({ active: false, stage: 'idle', completed: 10, total: 10, detail: '', job_id: 'open_abc', status: 'ready', result: mockSession });
        }
        if (url.endsWith(`/api/studio/sessions/${mockSession.session_id}/export`)) {
          return jsonResp({ status: 'pending', job_id: 'exp_xyz', session_id: mockSession.session_id });
        }
        if (url.endsWith(`/api/studio/sessions/${mockSession.session_id}/export-progress`)) {
          exportPolls += 1;
          if (exportPolls === 1) throw new TypeError('Failed to fetch');
          return jsonResp({
            active: false,
            stage: 'done',
            status: 'done',
            job_id: 'exp_xyz',
            completed: 2,
            total: 2,
            completed_frames: 100,
            total_frames: 100,
            fps: 25,
            eta_seconds: 0,
            detail: 'done',
            result: { output_dir: '/tmp/out', mode: 'logical', episodes_exported: 2, frames_exported: 100, elapsed_ms: 42 },
          });
        }
        return jsonResp({});
      }),
    );

    vi.useFakeTimers();
    const openPromise = studioApi.open({ kind: 'local', path: 'W:\\nas\\ds' });
    await vi.advanceTimersByTimeAsync(2500);
    const opened = await openPromise;
    expect('session_id' in opened && opened.session_id).toBe(mockSession.session_id);
    expect(openPolls).toBe(3);

    const exportPromise = studioApi.exportDataset(mockSession.session_id, { mode: 'logical' });
    await vi.advanceTimersByTimeAsync(2000);
    const exported = await exportPromise;
    expect(exported.output_dir).toBe('/tmp/out');
    expect(exportPolls).toBe(2);
  });

  it('renders NAS frame-native hint and calls /export-cancel when Cancel Export is clicked', async () => {
    const session = { ...makeMockSession(), media_kind: 'frames' as const, is_network_source: true };
    const cancelledUrls: string[] = [];
    let rejectExport!: (err: Error) => void;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/export-cancel')) {
          cancelledUrls.push(url);
          rejectExport(new Error('已取消导出'));
          return jsonResp({ ok: true, cancelled: true, session_id: session.session_id });
        }
        if (url.endsWith('/export-progress')) {
          return jsonResp({ active: true, stage: 'exporting', completed: 1, total: 2, completed_frames: 50, total_frames: 100, fps: 12, eta_seconds: 4, detail: '' });
        }
        return jsonResp({});
      }),
    );

    render(
      <I18nProvider>
        <StepExportPage
          session={session}
          defaultExportRoot="D:\\exports"
          exportResult={null}
          onExport={() => new Promise((_, rej) => { rejectExport = rej; })}
          onResetAll={() => {}}
          onOpenExportedDataset={() => {}}
          onBack={() => {}}
        />
      </I18nProvider>,
    );

    expect(screen.getByText(/检测到源数据位于 NAS/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /一键导出/ }));
    const cancelBtn = await screen.findByTestId('cancel-export-btn');
    fireEvent.click(cancelBtn);
    await waitFor(() => expect(cancelledUrls).toHaveLength(1));
  });

  it('clears the 120ms window.close() timer on unmount in useDesktopLifecycle', async () => {
    vi.useFakeTimers();
    const closeSpy = vi.spyOn(window, 'close').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn(async () => jsonResp({ ok: true, shutting_down: true })));

    const { result, unmount } = renderHook(() => useDesktopLifecycle());
    await act(async () => {
      await result.current.confirmQuitDesktopApp(false);
    });
    unmount();
    await vi.advanceTimersByTimeAsync(250);
    expect(closeSpy).not.toHaveBeenCalled();
  });
});
