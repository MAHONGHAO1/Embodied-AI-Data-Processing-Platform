import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResp, makeEpisodeDetail, makeMockSession, makeSyntheticEpisodes } from '../__tests__/testFixtures';
import { studioApi } from './api';
import { BatchPipelineModal } from './components/BatchPipelineModal';
import { DirectoryBrowserModal } from './components/DirectoryBrowserModal';
import { MergeModal } from './components/MergeModal';
import { StepAnnotatePage } from './components/StepAnnotatePage';
import { StepVideoReview } from './components/StepVideoReview';
import { validateTransformSpec } from './components/TransformToolboxPanel';
import { I18nProvider } from './i18n';
import { useStudioShortcuts } from './useStudioShortcuts';
import { renderHook } from '@testing-library/react';

describe('Studio Annotate, VideoReview, Modals, Shortcuts & API Client Unit Suite', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('StepAnnotatePage saves single task instruction on Enter', () => {
    const session = makeMockSession();
    const onTaskChange = vi.fn();
    render(
      <I18nProvider>
        <StepAnnotatePage
          session={session}
          episodeDetail={makeEpisodeDetail(session, 1)}
          selectedEp={1}
          currentFrame={15}
          playing={false}
          playbackRate={1}
          canUndo={true}
          onSelectEpisode={vi.fn()}
          onPrefetchEpisode={vi.fn()}
          onFrameChange={vi.fn()}
          onSeekFrame={vi.fn()}
          onTogglePlay={vi.fn()}
          onPlaybackRateChange={vi.fn()}
          onTaskChange={onTaskChange}
          onBatchRelabel={vi.fn()}
          onSplitSubtask={vi.fn()}
          onUpdateSegmentTask={vi.fn()}
          onDeleteSegment={vi.fn()}
          onClearSegments={vi.fn()}
          onUndo={vi.fn()}
          onBack={vi.fn()}
          onNextStep={vi.fn()}
        />
      </I18nProvider>,
    );

    const singleInput = screen.getByDisplayValue(/Pick cube/);
    fireEvent.change(singleInput, { target: { value: 'Stack red cube' } });
    fireEvent.keyDown(singleInput, { key: 'Enter' });
    expect(onTaskChange).toHaveBeenCalledWith('Stack red cube');
  });

  it('StepAnnotatePage validates and executes batch uniform task and find/replace relabeling', async () => {
    const session = makeMockSession();
    const onBatchRelabel = vi.fn().mockResolvedValue(undefined);
    render(
      <I18nProvider>
        <StepAnnotatePage
          session={session}
          episodeDetail={makeEpisodeDetail(session, 1)}
          selectedEp={1}
          currentFrame={0}
          playing={false}
          playbackRate={1}
          canUndo={false}
          onSelectEpisode={vi.fn()}
          onPrefetchEpisode={vi.fn()}
          onFrameChange={vi.fn()}
          onSeekFrame={vi.fn()}
          onTogglePlay={vi.fn()}
          onPlaybackRateChange={vi.fn()}
          onTaskChange={vi.fn()}
          onBatchRelabel={onBatchRelabel}
          onSplitSubtask={vi.fn()}
          onUpdateSegmentTask={vi.fn()}
          onDeleteSegment={vi.fn()}
          onClearSegments={vi.fn()}
          onUndo={vi.fn()}
          onBack={vi.fn()}
          onNextStep={vi.fn()}
        />
      </I18nProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: /批量修改指令/ }));
    fireEvent.click(screen.getByRole('button', { name: '应用全部' }));
    expect(await screen.findByText('请输入新指令')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/输入统一的新任务指令/), { target: { value: 'Clean desk' } });
    fireEvent.click(screen.getByRole('button', { name: '应用全部' }));
    await waitFor(() => {
      expect(onBatchRelabel).toHaveBeenCalledWith({ task_text: 'Clean desk' });
    });

    fireEvent.click(screen.getByRole('button', { name: /批量修改指令/ }));
    fireEvent.click(screen.getByRole('button', { name: '查找替换' }));
    fireEvent.click(screen.getByRole('button', { name: '替换' }));
    expect(await screen.findByText('请输入要查找的词')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('旧词'), { target: { value: 'cube' } });
    fireEvent.change(screen.getByPlaceholderText('新词'), { target: { value: 'cup' } });
    fireEvent.click(screen.getByRole('button', { name: '替换' }));
    await waitFor(() => {
      expect(onBatchRelabel).toHaveBeenCalledWith({ find_text: 'cube', replace_text: 'cup' });
    });
  });

  it('StepAnnotatePage renders empty state when all episodes are dropped', () => {
    const session = makeMockSession();
    session.recipe.decisions = { '1': 'drop', '3': 'drop', '7': 'drop' };
    const onBack = vi.fn();
    render(
      <I18nProvider>
        <StepAnnotatePage
          session={session}
          episodeDetail={undefined}
          selectedEp={1}
          currentFrame={0}
          playing={false}
          playbackRate={1}
          canUndo={false}
          onSelectEpisode={vi.fn()}
          onPrefetchEpisode={vi.fn()}
          onFrameChange={vi.fn()}
          onSeekFrame={vi.fn()}
          onTogglePlay={vi.fn()}
          onPlaybackRateChange={vi.fn()}
          onTaskChange={vi.fn()}
          onBatchRelabel={vi.fn()}
          onSplitSubtask={vi.fn()}
          onUpdateSegmentTask={vi.fn()}
          onDeleteSegment={vi.fn()}
          onClearSegments={vi.fn()}
          onUndo={vi.fn()}
          onBack={onBack}
          onNextStep={vi.fn()}
        />
      </I18nProvider>,
    );
    expect(screen.getByText('暂无保留数据')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /返回洗片/ }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it('StepVideoReview caps mobile pill strip on 5,000 episodes to prevent hidden DOM explosion', () => {
    const session = makeMockSession();
    session.episodes = makeSyntheticEpisodes(5000);
    const { container } = render(
      <I18nProvider>
        <StepVideoReview
          session={session}
          episodeDetail={makeEpisodeDetail(session, 0)}
          selectedEp={0}
          initialFilter="all"
          currentFrame={10}
          playing={false}
          playbackRate={1}
          canUndo={true}
          onSelectEpisode={vi.fn()}
          onPrefetchEpisode={vi.fn()}
          onFrameChange={vi.fn()}
          onSeekFrame={vi.fn()}
          onTogglePlay={vi.fn()}
          onPlaybackRateChange={vi.fn()}
          onSetDecision={vi.fn()}
          onAdoptSuggestedTrim={vi.fn()}
          onClearTrim={vi.fn()}
          onSetTrimIn={vi.fn()}
          onSetTrimOut={vi.fn()}
          onUndo={vi.fn()}
          onBackToOverview={vi.fn()}
          onNextStep={vi.fn()}
        />
      </I18nProvider>,
    );
    expect(container.querySelectorAll('button').length).toBeLessThanOrEqual(150);
  });

  it('DirectoryBrowserModal browses entries, displays format badge, and selects dataset folder or file', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes('/api/studio/fs/browse')) {
          return jsonResp({
            current_path: '/data/robots',
            parent_path: '/data',
            roots: [{ label: 'Data', path: '/data' }],
            truncated: false,
            entries: [
              { name: 'so101_set', path: '/data/robots/so101_set', kind: 'dir', badge: 'lerobot' },
              { name: 'aloha.hdf5', path: '/data/robots/aloha.hdf5', kind: 'file', badge: 'hdf5', size_mb: 14.2 },
            ],
          });
        }
        return jsonResp({});
      }),
    );

    const onSelect = vi.fn();
    render(
      <I18nProvider>
        <DirectoryBrowserModal open={true} onOpenChange={vi.fn()} mode="open" onSelect={onSelect} />
      </I18nProvider>,
    );

    expect(await screen.findByText('so101_set')).toBeInTheDocument();
    expect(screen.getByText('LeRobot')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '选定' }));
    expect(onSelect).toHaveBeenCalledWith('/data/robots/so101_set');
  });

  it('MergeModal probes two sources, shows preflight badge, and runs safe_sharded merge', async () => {
    let mergeRunCalled = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/merge/probe')) {
          return jsonResp({
            can_merge: true,
            blocking_errors: [],
            warnings: [],
            canonical_fps: 30,
            canonical_state_dim: 6,
            canonical_action_dim: 6,
            canonical_cameras: ['top'],
            suggested_camera_remaps: {},
            time_base_heterogeneous: false,
            time_bases_seen: ['1/30'],
            codecs_seen: ['h264'],
            total_episodes: 9,
            total_frames: 900,
            sources: [
              { path: '/a', name: 'a', codebase_version: 'v3.0', robot_type: 'so101', fps: 30, total_episodes: 5, total_frames: 500, state_dim: 6, action_dim: 6, cameras: ['top'], camera_details: {}, tasks_sample: ['pick'] },
              { path: '/b', name: 'b', codebase_version: 'v3.0', robot_type: 'so101', fps: 30, total_episodes: 4, total_frames: 400, state_dim: 6, action_dim: 6, cameras: ['top'], camera_details: {}, tasks_sample: ['pick'] },
            ],
          });
        }
        if (url.endsWith('/api/studio/merge/run')) {
          mergeRunCalled = true;
          return jsonResp({
            output_dir: '/exports/merged_v3',
            mode: 'safe_sharded',
            elapsed_ms: 82.0,
            sources_count: 2,
            episodes_merged: 9,
            frames_merged: 900,
            tasks_merged: 1,
            splits: { train: '0:9' },
            skipped_short: [],
            stats_warnings: [],
            timestamp_verification: { ok: true, checked_segments: 9, max_duration_drift_s: 0.001 },
            video_link_modes: ['hardlink'],
          });
        }
        return jsonResp({});
      }),
    );

    const onOpenMerged = vi.fn();
    render(
      <I18nProvider>
        <MergeModal
          open={true}
          onOpenChange={vi.fn()}
          initialSourcePath="/a"
          defaultExportRoot="/exports"
          onOpenMergedDataset={onOpenMerged}
        />
      </I18nProvider>,
    );

    fireEvent.change(screen.getByPlaceholderText(/第 2 个待合并数据集目录路径/), { target: { value: '/b' } });
    fireEvent.click(screen.getByRole('button', { name: /预检 FPS/ }));

    expect(await screen.findByText('可安全合并')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /一键安全合并 LeRobot v3\.0/ }));
    await waitFor(() => {
      expect(mergeRunCalled).toBe(true);
    });
    expect(await screen.findByText(/合并成功/)).toBeInTheDocument();
  });

  it('BatchPipelineModal loads default template, adds source path, and runs batch queue', async () => {
    let startedSources: string[] = [];
    const defaultTpl = {
      name: 'Standard Clean',
      schema_version: '1.0',
      auto_clean: { drop_bad: false, trim_idle: true, repair_spikes: true, align_tail: true, max_drop_ratio: 0.3 },
      export: {
        export_format: 'lerobot_v3' as const,
        mode: 'logical' as const,
        subtask_mode: 'split_episodes' as const,
        min_frames: 16,
        skip_short: true,
        val_ratio: 0,
        accel_mode: 'auto' as const,
        transforms: { target_fps: null, resize_width: null, resize_height: null, crop_mode: 'none' as const, unit_convert: 'none' as const, action_mode: 'keep' as const },
      },
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/batch-queue/template-default')) {
          return jsonResp({ template: defaultTpl });
        }
        if (url.endsWith('/api/studio/batch-queue/start') && init?.method === 'POST') {
          const body = JSON.parse(String(init.body || '{}')) as { sources: string[] };
          startedSources = body.sources;
          return jsonResp({
            job_id: 'job-1',
            status: 'done',
            created_at: '2026-12-13T00:00:00Z',
            finished_at: '2026-12-13T00:00:02Z',
            output_root: '/exports/batch',
            template: defaultTpl,
            total: 1,
            completed: 1,
            succeeded: 1,
            failed: 0,
            cancelled: false,
            items: [
              {
                index: 0,
                source: '/raw/day1',
                name: 'day1',
                status: 'done',
                output_dir: '/exports/batch/day1',
                episodes_before: 10,
                episodes_after: 10,
                frames_exported: 400,
                avg_score_before: 85,
                avg_score_after: 98,
                elapsed_ms: 120,
                error: '',
              },
            ],
          });
        }
        return jsonResp({ jobs: [] });
      }),
    );

    render(
      <I18nProvider>
        <BatchPipelineModal open={true} onOpenChange={vi.fn()} defaultExportRoot="/exports" />
      </I18nProvider>,
    );

    const input = await screen.findByPlaceholderText(/粘贴本地数据集目录路径后回车添加/);
    fireEvent.change(input, { target: { value: '/raw/day1' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText('/raw/day1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /启动批量清洗/ }));
    await waitFor(() => {
      expect(startedSources).toEqual(['/raw/day1']);
    });
    expect(await screen.findByText(/队列进度：1\/1/)).toBeInTheDocument();
  });

  it('validateTransformSpec enforces paired resize dimensions and valid FPS bounds', () => {
    expect(validateTransformSpec({ resize_width: 224, resize_height: null }, 'zh')).toMatch(/同时填写/);
    expect(validateTransformSpec({ resize_width: 224, resize_height: 224, target_fps: 30 }, 'zh')).toBeNull();
  });

  it('useStudioShortcuts ignores Space on focused button and dispatches Pro navigation, trim, speed, and undo keys', () => {
    const onTogglePlay = vi.fn();
    const onStepEpisode = vi.fn();
    const onStepFrame = vi.fn();
    const onPlaybackRate = vi.fn();
    const onSetTrimIn = vi.fn();
    const onSetTrimOut = vi.fn();
    const onSetDecision = vi.fn();
    const onUndo = vi.fn();
    renderHook(() =>
      useStudioShortcuts({
        enabled: true,
        uiMode: 'pro',
        wizardStep: 2,
        reviewSubView: 'video',
        onStepEpisode,
        onTogglePlay,
        onStepFrame,
        onPlaybackRate,
        onUndo,
        onSetTrimIn,
        onSetTrimOut,
        onAdoptSuggestedTrim: vi.fn(),
        onSplitSubtask: vi.fn(),
        onSetDecision,
      }),
    );

    const btn = document.createElement('button');
    document.body.appendChild(btn);
    btn.focus();
    fireEvent.keyDown(btn, { key: ' ' });
    expect(onTogglePlay).not.toHaveBeenCalled();
    btn.blur();
    document.body.removeChild(btn);

    fireEvent.keyDown(window, { key: 'ArrowDown' });
    fireEvent.keyDown(window, { key: 'ArrowUp' });
    fireEvent.keyDown(window, { key: 'ArrowLeft' });
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    fireEvent.keyDown(window, { key: '4' });
    fireEvent.keyDown(window, { key: '[' });
    fireEvent.keyDown(window, { key: ']' });
    fireEvent.keyDown(window, { key: 'k' });
    expect(onStepEpisode).toHaveBeenCalledWith(1);
    expect(onStepEpisode).toHaveBeenCalledWith(-1);
    expect(onStepFrame).toHaveBeenCalledWith(-1);
    expect(onStepFrame).toHaveBeenCalledWith(1);
    expect(onPlaybackRate).toHaveBeenCalledWith(4);
    expect(onSetTrimIn).toHaveBeenCalledTimes(1);
    expect(onSetTrimOut).toHaveBeenCalledTimes(1);
    expect(onSetDecision).toHaveBeenCalledWith('keep', true);

    fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
    expect(onUndo).toHaveBeenCalledTimes(1);
  });

  it('studioApi handles non-JSON errors in EN', async () => {
    window.localStorage.setItem('robodata-studio-lang', 'en');
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>502</html>', { status: 502 })));
    await expect(studioApi.health()).rejects.toThrow('Server returned non-JSON response (502)');
  });

  it('studioApi translates FastAPI Pydantic array validation details into English', async () => {
    window.localStorage.setItem('robodata-studio-lang', 'en');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResp({ detail: [{ loc: ['body', 'path'], msg: '会话不存在或已过期' }] }, 422)),
    );
    await expect(studioApi.getSession('s1')).rejects.toThrow(/path: Session not found or expired/);
  });

  it('studioApi translates remote-mode string error details into English', async () => {
    window.localStorage.setItem('robodata-studio-lang', 'en');
    vi.stubGlobal('fetch', vi.fn(async () => jsonResp({ detail: '远程模式下目录浏览已禁用' }, 403)));
    await expect(studioApi.browseFs('/etc')).rejects.toThrow(/disabled on remote hosts/);
  });

  it('studioApi builds colormap frame URLs with rounded frame index', () => {
    expect(studioApi.colormapFrameUrl('s1', 2, 'cam_top', 14.6, 'inferno')).toBe(
      '/api/studio/sessions/s1/episodes/2/frame-colormap?camera=cam_top&frame=15&colormap=inferno',
    );
  });

  it('studioApi routes advanced export and catalog/VLM/batch-queue endpoints accurately', async () => {
    const calledUrls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        calledUrls.push(String(input));
        return jsonResp({ ok: true });
      }),
    );

    await studioApi.robotProfiles();
    await studioApi.clearCache();
    await studioApi.openFolder('/exports/out');
    await studioApi.openProgress();
    await studioApi.discoverFs('/work', 3);
    await studioApi.deepVisualScan('s1', 0, 2.0);
    await studioApi.batchAction('s1', { action: 'adopt_all_trims' });
    await studioApi.exportProgress('s1');
    await studioApi.exportDataset('s1', { mode: 'physical', export_format: 'aloha_hdf5' });
    await studioApi.validateBatchTemplate({});
    await studioApi.listBatchQueue();
    await studioApi.getBatchQueueJob('j1');
    await studioApi.cancelBatchQueueJob('j1');
    await studioApi.getTrajectory3D('s1', 1, { source: 'action', dims: [0, 1, 2] });
    await studioApi.scanCatalog({ root_path: '/work' });
    await studioApi.listCatalog({ q: 'so101', fmt: 'lerobot_v3', kind: 'raw', tag: 'clean' });
    await studioApi.deleteCatalogAsset('a1');
    await studioApi.testVlm();
    await studioApi.vlmAutoSegment('s1', 1, 'cam_top');
    await studioApi.vlmSearch('s1', 'drop cube', 10);
    await studioApi.saveRecipeSidecar('s1');

    expect(calledUrls).toContain('/api/studio/sessions/s1/export-advanced');
    expect(calledUrls).toContain('/api/studio/sessions/s1/episodes/1/trajectory3d?source=action&dims=0%2C1%2C2');
    expect(calledUrls.length).toBe(21);
  });
});
