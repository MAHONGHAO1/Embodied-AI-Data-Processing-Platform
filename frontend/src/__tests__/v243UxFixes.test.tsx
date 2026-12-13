import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App, { resetStudioQueryCache } from '../App';
import { I18nProvider } from '../studio/i18n';
import type { ExportResponse, StudioSessionSnapshot } from '../studio/types';
import { EpisodeListRail } from '../studio/components/EpisodeListRail';
import { ExportModal } from '../studio/components/ExportModal';
import { MergeModal } from '../studio/components/MergeModal';
import { StepExportPage } from '../studio/components/StepExportPage';
import { StepInspectOverview } from '../studio/components/StepInspectOverview';
import { StepVideoReview } from '../studio/components/StepVideoReview';
import { VlmAssistantModal } from '../studio/components/VlmAssistantModal';
import { jsonResp, makeEpisodeDetail, makeMockSession } from './testFixtures';

function makeExportResp(output_dir: string, session: StudioSessionSnapshot): ExportResponse {
  return {
    output_dir,
    mode: 'logical',
    episodes_exported: 2,
    frames_exported: 100,
    elapsed_ms: 18,
    video_link_modes: ['hardlink'],
    summary: session.summary,
    timestamp_verification: { ok: true, checked_segments: 2, max_duration_drift_s: 0, issues: [] },
  };
}

describe('RoboData v2.4.3 Frontend UX & Logic Fixes', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState({}, '', '/');
    resetStudioQueryCache();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('passes single-use open_token to /api/studio/health while preserving unrelated query params', async () => {
    const openBodies: Array<Record<string, unknown>> = [];
    const healthUrls: string[] = [];
    const mockSession = makeMockSession();
    window.history.replaceState({}, '', '/?open_token=tok_single_use_99&lang=en');

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/studio/health')) {
        healthUrls.push(url);
        return jsonResp({ ok: true, version: '2.4.3', desktop_app: false, initial_open: { kind: 'local', target: '/data/handoff_ds' }, default_export_root: '/tmp/exports' });
      }
      if (url.endsWith('/api/studio/open')) {
        openBodies.push(JSON.parse(String(init?.body || '{}')) as Record<string, unknown>);
        return jsonResp(mockSession);
      }
      if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(mockSession, 0));
      if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
      return jsonResp({});
    }));

    render(<App />);
    await waitFor(() => expect(openBodies).toHaveLength(1));
    expect(healthUrls[0]).toBe('/api/studio/health?open_token=tok_single_use_99');
    expect(openBodies[0]).toMatchObject({ kind: 'local', path: '/data/handoff_ds' });
    expect(window.location.search).toBe('?lang=en');
  });

  it('shows Quit confirmation, handles 409 busy warning, and sends force=true on Force Quit', async () => {
    const shutdownPayloads: Array<{ confirm?: boolean; force?: boolean }> = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/studio/health')) {
        return jsonResp({ ok: true, version: '2.4.3', desktop_app: true, initial_open: null, default_export_root: '/tmp/exports' });
      }
      if (url.endsWith('/api/studio/desktop/heartbeat')) return jsonResp({ ok: true, active_clients: 1, desktop_app: true });
      if (url.endsWith('/api/studio/desktop/shutdown')) {
        const body = JSON.parse(String(init?.body || '{}')) as { confirm?: boolean; force?: boolean };
        shutdownPayloads.push(body);
        if (!body.force) {
          return new Response(JSON.stringify({ detail: '后台导出任务运行中' }), { status: 409, headers: { 'Content-Type': 'application/json' } });
        }
        return jsonResp({ ok: true, shutting_down: true });
      }
      if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
      return jsonResp({});
    }));

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: '退出软件' }));
    fireEvent.click(await screen.findByTestId('confirm-quit-btn'));
    expect(await screen.findByTestId('quit-busy-warning')).toBeTruthy();
    expect(shutdownPayloads[0]).toEqual({ confirm: true, force: false });

    fireEvent.click(screen.getByTestId('confirm-force-quit-btn'));
    await waitFor(() => expect(shutdownPayloads).toHaveLength(2));
    expect(shutdownPayloads[1]).toEqual({ confirm: true, force: true });
    expect(await screen.findByText('RoboData 本地工作台已安全退出')).toBeTruthy();
  });

  it('runs VLM triage and auto-segment independently and resets spinners on episode switch', async () => {
    const session = makeMockSession();
    let resolveTriage!: (r: Response) => void;
    let resolveSeg!: (r: Response) => void;
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/vlm/triage')) return new Promise<Response>((res) => { resolveTriage = res; });
      if (url.includes('/vlm/auto-segment')) return new Promise<Response>((res) => { resolveSeg = res; });
      return Promise.resolve(jsonResp({}));
    }));

    const { rerender } = render(
      <I18nProvider>
        <VlmAssistantModal open onOpenChange={() => {}} session={session} selectedEp={0} onJumpToEpisodeFrame={() => {}} onApplySegments={async () => {}} onOpenSettingsClick={() => {}} />
      </I18nProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: '开始复核' }));
    fireEvent.click(screen.getByRole('button', { name: '生成建议' }));
    resolveTriage(jsonResp({ episode_index: 0, verdict: 'success', confidence: 0.9, mode: 'heuristic', model: 'offline', reason_zh: '正常抓取', reason_en: 'ok', sampled_frames: [0] }));
    resolveSeg(jsonResp({ episode_index: 0, mode: 'heuristic', model: 'offline', sampled_frames: [0], segments: [{ start: 0, end: 20, task: 'reach' }] }));
    expect(await screen.findByText('正常抓取')).toBeTruthy();
    expect(await screen.findByText('reach')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '开始复核' }));
    expect(screen.getByRole('button', { name: '开始复核' }).hasAttribute('disabled')).toBe(true);
    rerender(
      <I18nProvider>
        <VlmAssistantModal open onOpenChange={() => {}} session={session} selectedEp={1} onJumpToEpisodeFrame={() => {}} onApplySegments={async () => {}} onOpenSettingsClick={() => {}} />
      </I18nProvider>,
    );
    await waitFor(() => expect(screen.getByRole('button', { name: '开始复核' }).hasAttribute('disabled')).toBe(false));
  });

  it('requires inline confirmation before executing Reset All in StepInspectOverview and EpisodeListRail', () => {
    const session = makeMockSession();
    session.recipe.decisions = { '0': 'drop' };
    const onResetOverview = vi.fn();
    const onBatchRail = vi.fn();

    render(
      <I18nProvider>
        <StepInspectOverview
          session={session} insights={null} insightsLoading={false} busy={false} canUndo={false}
          onAutoClean={async () => {}} onDropDuplicates={async () => {}} onResetAll={onResetOverview}
          onUndo={() => {}} onOpenVideoReview={() => {}} onNextStep={() => {}}
        />
        <EpisodeListRail
          episodes={session.episodes} recipe={session.recipe} selectedIndex={0}
          onSelect={() => {}} onPrefetch={() => {}} onBatchAction={onBatchRail} onOpenRelabelClick={() => {}}
        />
      </I18nProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: '一键还原' }));
    expect(onResetOverview).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('confirm-reset-all-btn'));
    expect(onResetOverview).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '重置全部筛选与裁剪标记' }));
    expect(onBatchRail).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('rail-confirm-reset-all-btn'));
    expect(onBatchRail).toHaveBeenCalledWith('reset_all');
  });

  it('uses current checkboxes instead of stale pendingCleanOpts after unchecking dropBad', async () => {
    const session = makeMockSession();
    session.episodes = session.episodes.map((e, idx) => ({
      ...e,
      grade: idx === 0 ? 'error' : 'good',
      score: idx === 0 ? 40 : 96,
      metrics: { ...e.metrics, head_tail_idle_flagged: true, suggested_trim_in: 2, suggested_trim_out: 40 },
    }));
    const onAutoClean = vi.fn().mockResolvedValue(undefined);

    render(
      <I18nProvider>
        <StepInspectOverview
          session={session} insights={null} insightsLoading={false} busy={false} canUndo={false}
          onAutoClean={onAutoClean} onDropDuplicates={async () => {}} onResetAll={() => {}}
          onUndo={() => {}} onOpenVideoReview={() => {}} onNextStep={() => {}}
        />
      </I18nProvider>,
    );

    const dropCheckbox = screen.getByLabelText(/剔除异常/);
    const runBtn = screen.getByRole('button', { name: '一键自动修好' });
    fireEvent.click(dropCheckbox);
    fireEvent.click(runBtn);
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    fireEvent.click(dropCheckbox);
    fireEvent.click(runBtn);
    await waitFor(() => expect(onAutoClean).toHaveBeenCalledTimes(1));
    expect(onAutoClean.mock.calls[0][0].dropBad).toBe(false);
    expect(onAutoClean.mock.calls[0][0].trimIdle).toBe(true);
  });

  it('does not auto-advance StepVideoReview when un-toggling keep/drop and disables Issues(0)', () => {
    const session = makeMockSession();
    session.episodes = session.episodes.map((e) => ({
      ...e, grade: 'good', score: 98, issues: [],
      metrics: { ...e.metrics, suggested_trim_in: null, suggested_trim_out: null, head_tail_idle_flagged: false },
    }));
    session.recipe.decisions = { '0': 'keep' };
    const onSetDecision = vi.fn();

    render(
      <I18nProvider>
        <StepVideoReview
          session={session} episodeDetail={makeEpisodeDetail(session, 0)} selectedEp={0} initialFilter="all"
          currentFrame={0} playing={false} playbackRate={1} canUndo={false}
          onSelectEpisode={() => {}} onPrefetchEpisode={() => {}} onFrameChange={() => {}} onSeekFrame={() => {}}
          onTogglePlay={() => {}} onPlaybackRateChange={() => {}} onSetDecision={onSetDecision}
          onAdoptSuggestedTrim={() => {}} onClearTrim={() => {}} onSetTrimIn={() => {}} onSetTrimOut={() => {}}
          onUndo={() => {}} onBackToOverview={() => {}} onNextStep={() => {}}
        />
      </I18nProvider>,
    );

    expect(screen.getByRole('button', { name: '异常 (0)' }).hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '已保留' }));
    expect(onSetDecision).toHaveBeenLastCalledWith('unreviewed', false);
    fireEvent.click(screen.getByRole('button', { name: '剔除' }));
    expect(onSetDecision).toHaveBeenLastCalledWith('drop', true);
  });

  it('shows clipboard fallback error and provides Open Folder in ExportModal and MergeModal', async () => {
    const session = makeMockSession();
    const openedFolders: string[] = [];
    Object.defineProperty(window.navigator, 'clipboard', { value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) }, configurable: true });
    Object.defineProperty(document, 'execCommand', { value: vi.fn(() => false), configurable: true });

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/studio/fs/open-folder')) {
        openedFolders.push((JSON.parse(String(init?.body || '{}')) as { path: string }).path);
        return jsonResp({ ok: true, path: '/tmp/out' });
      }
      if (url.endsWith('/api/studio/merge/probe')) {
        return jsonResp({
          can_merge: true, total_episodes: 4, total_frames: 200, canonical_fps: 30, canonical_state_dim: 6,
          canonical_action_dim: 6, canonical_cameras: ['observation.images.top'], blocking_errors: [], warnings: [], suggested_camera_remaps: {},
          sources: [
            { path: '/d/a', name: 'a', codebase_version: 'v3.0', total_episodes: 2, total_frames: 100, fps: 30, cameras: ['observation.images.top'] },
            { path: '/d/b', name: 'b', codebase_version: 'v3.0', total_episodes: 2, total_frames: 100, fps: 30, cameras: ['observation.images.top'] },
          ],
        });
      }
      if (url.endsWith('/api/studio/merge/run')) {
        return jsonResp({
          output_dir: '/tmp/merged_out', episodes_merged: 4, frames_merged: 200, elapsed_ms: 42,
          cross_device_copy: false, stats_warnings: [], timestamp_verification: { ok: true, checked_segments: 2, max_duration_drift_s: 0.001, issues: [] },
        });
      }
      return jsonResp({});
    }));

    const onNotify = vi.fn();
    render(
      <I18nProvider>
        <StepExportPage
          session={session} defaultExportRoot="/tmp/exports" exportResult={makeExportResp('/tmp/step_out', session)}
          onNotify={onNotify} onExport={async () => makeExportResp('/tmp/step_out', session)}
          onResetAll={() => {}} onOpenExportedDataset={() => {}} onBack={() => {}}
        />
      </I18nProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '复制保存路径' }));
    await waitFor(() => expect(onNotify).toHaveBeenCalledWith('复制失败，请手动选中路径复制'));

    cleanup();
    render(
      <I18nProvider>
        <ExportModal open onOpenChange={() => {}} session={session} defaultExportRoot="/tmp/exports" onExport={async () => makeExportResp('/tmp/pro_out', session)} />
      </I18nProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: /一键导出/ }));
    fireEvent.click(await screen.findByRole('button', { name: '打开文件夹' }));
    await waitFor(() => expect(openedFolders).toContain('/tmp/pro_out'));

    cleanup();
    render(
      <I18nProvider>
        <MergeModal open onOpenChange={() => {}} initialSourcePath="/d/a" defaultExportRoot="/tmp/exports" onOpenMergedDataset={() => {}} />
      </I18nProvider>,
    );
    const inputs = screen.getAllByPlaceholderText(/数据集目录路径/);
    fireEvent.change(inputs[1], { target: { value: '/d/b' } });
    fireEvent.click(screen.getByRole('button', { name: /预检 FPS/ }));
    fireEvent.click(await screen.findByRole('button', { name: /一键安全合并/ }));
    fireEvent.click(await screen.findByRole('button', { name: '打开文件夹' }));
    await waitFor(() => expect(openedFolders).toContain('/tmp/merged_out'));
  });
});
