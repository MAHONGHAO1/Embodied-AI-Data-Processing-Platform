import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResp, makeMockSession } from '../__tests__/testFixtures';
import { BatchPipelineModal } from './components/BatchPipelineModal';
import { DatasetDiscoverView } from './components/DatasetDiscoverView';
import { DirectoryBrowserModal } from './components/DirectoryBrowserModal';
import { MergeModal } from './components/MergeModal';
import { OpenDatasetModal } from './components/OpenDatasetModal';
import { copyTextToClipboard, RecipeHandoffButton, triggerJsonDownload } from './components/RecipeHandoffPopover';
import { RelabelModal } from './components/RelabelModal';
import { SpatialTrajectory3D } from './components/SpatialTrajectory3D';
import { I18nProvider } from './i18n';
import type { FsDiscoverResponse } from './types';

describe('Studio Modals, Discover View, Recipe Handoff & 3D Trajectory Suite', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('OpenDatasetModal switches across Demo, Local, and HuggingFace tabs and loads recent history', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/studio/recent')) {
          return jsonResp({
            items: [
              {
                kind: 'local',
                target: '/data/so101_day1',
                label: 'so101_day1',
                format_version: 'v3.0',
                episode_count: 25,
                opened_at: '2026-12-13T00:00:00Z',
              },
            ],
          });
        }
        return jsonResp({});
      }),
    );

    const onOpenDataset = vi.fn();
    render(
      <I18nProvider>
        <OpenDatasetModal
          open={true}
          onOpenChange={vi.fn()}
          loading={false}
          error="测试错误提示"
          onOpenDataset={onOpenDataset}
        />
      </I18nProvider>,
    );

    expect(await screen.findByText('so101_day1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /一键秒开内置坏片 Demo/ }));
    expect(onOpenDataset).toHaveBeenCalledWith({ kind: 'demo' });

    // Local tab
    fireEvent.click(screen.getByRole('button', { name: '本地目录' }));
    const localInput = screen.getByPlaceholderText(/datasets\/aloha_hdf5/);
    fireEvent.change(localInput, { target: { value: '/data/custom_bag.bag' } });
    fireEvent.click(screen.getByRole('button', { name: '手动映射' }));
    expect(onOpenDataset).toHaveBeenCalledWith({
      kind: 'local',
      path: '/data/custom_bag.bag',
      force_probe: true,
    });
    fireEvent.click(screen.getByRole('button', { name: /零拷贝秒开本地数据/ }));
    expect(onOpenDataset).toHaveBeenCalledWith({ kind: 'local', path: '/data/custom_bag.bag' });

    // HuggingFace tab
    fireEvent.click(screen.getByRole('button', { name: 'HuggingFace' }));
    const repoInput = screen.getByPlaceholderText('lerobot/aloha_static_coffee');
    fireEvent.change(repoInput, { target: { value: 'lerobot/pusht' } });
    fireEvent.submit(repoInput.closest('form')!);
    expect(onOpenDataset).toHaveBeenCalledWith({
      kind: 'hf_repo',
      hf_repo: 'lerobot/pusht',
      max_episodes: 10,
    });
  });

  it('RelabelModal validates empty fields and submits both uniform set and find/replace modes', async () => {
    const onApply = vi.fn().mockResolvedValue(undefined);
    const onOpenChange = vi.fn();
    render(
      <I18nProvider>
        <RelabelModal open={true} onOpenChange={onOpenChange} keptCount={12} onApply={onApply} />
      </I18nProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: '应用批量改指令' }));
    expect(await screen.findByText('请输入新的统一任务指令')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/pick up the red mug/), { target: { value: 'place cup' } });
    fireEvent.click(screen.getByRole('button', { name: '应用批量改指令' }));
    await waitFor(() => {
      expect(onApply).toHaveBeenCalledWith({ task_text: 'place cup' });
    });

    fireEvent.click(screen.getByRole('button', { name: '查找并替换错别字' }));
    fireEvent.click(screen.getByRole('button', { name: '应用批量改指令' }));
    expect(await screen.findByText('请输入要查找替换的文本')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/Robot Demonstration/), { target: { value: 'mug' } });
    fireEvent.change(screen.getByPlaceholderText(/pick cube into bin/), { target: { value: 'cup' } });
    fireEvent.click(screen.getByRole('button', { name: '应用批量改指令' }));
    await waitFor(() => {
      expect(onApply).toHaveBeenCalledWith({ find_text: 'mug', replace_text: 'cup' });
    });
  });

  it('DatasetDiscoverView filters discovered multi-format datasets by format & keyword and toggles selection', () => {
    const discoverData: FsDiscoverResponse = {
      root_path: '/work',
      total: 4,
      truncated: false,
      counts_by_format: { lerobot: 2, mcap: 1, hdf5: 1 },
      items: [
        { name: 'so101_a', path: '/work/so101_a', rel_path: 'so101_a', format: 'lerobot', version: 'v3.0', episode_count: 10 },
        { name: 'so101_b', path: '/work/so101_b', rel_path: 'so101_b', format: 'lerobot', version: 'v3.0', episode_count: 8 },
        { name: 'arm_bag.mcap', path: '/work/arm_bag.mcap', rel_path: 'arm_bag.mcap', format: 'mcap', version: 'ROS 2 MCAP', episode_count: 1 },
        { name: 'teleop_h5', path: '/work/teleop_h5', rel_path: 'teleop_h5', format: 'hdf5', version: 'HDF5', episode_count: 1 },
      ],
    };
    const onToggle = vi.fn();
    const onReplace = vi.fn();

    render(
      <I18nProvider>
        <DatasetDiscoverView
          data={discoverData}
          loading={false}
          multiSelect={true}
          selectedPaths={['/work/so101_a']}
          onTogglePath={onToggle}
          onReplaceSelected={onReplace}
          onPickSingle={vi.fn()}
        />
      </I18nProvider>,
    );

    expect(screen.getByText('so101_a')).toBeInTheDocument();
    expect(screen.getByText('arm_bag.mcap')).toBeInTheDocument();

    // Filter by keyword
    const searchInput = screen.getByRole('textbox', { name: '筛选发现的数据集' });
    fireEvent.change(searchInput, { target: { value: 'mcap' } });
    expect(screen.queryByText('so101_a')).not.toBeInTheDocument();
    expect(screen.getByText('arm_bag.mcap')).toBeInTheDocument();

    fireEvent.click(screen.getByText('arm_bag.mcap'));
    expect(onToggle).toHaveBeenCalledWith('/work/arm_bag.mcap');
  });

  it('RecipeHandoffButton downloads JSON, saves local sidecar, imports colleague file, and guards invalid JSON', async () => {
    const session = { ...makeMockSession(), source_kind: 'local' as const };
    const onSaveSidecar = vi.fn().mockResolvedValue(undefined);
    const onImportRecipe = vi.fn().mockResolvedValue(true);
    const onDownloadRecipe = vi.fn();

    render(
      <I18nProvider>
        <RecipeHandoffButton
          session={session}
          onSaveSidecar={onSaveSidecar}
          onImportRecipe={onImportRecipe}
          onDownloadRecipe={onDownloadRecipe}
        />
      </I18nProvider>,
    );

    // Open menu -> download
    fireEvent.click(screen.getByTestId('recipe-handoff-trigger'));
    fireEvent.click(screen.getByTestId('recipe-download-btn'));
    expect(onDownloadRecipe).toHaveBeenCalledTimes(1);

    // Reopen -> save sidecar
    fireEvent.click(screen.getByTestId('recipe-handoff-trigger'));
    fireEvent.click(screen.getByTestId('recipe-save-sidecar-btn'));
    await waitFor(() => {
      expect(onSaveSidecar).toHaveBeenCalledTimes(1);
    });

    // Reopen -> import valid & invalid file
    fireEvent.click(screen.getByTestId('recipe-handoff-trigger'));
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const badFile = { text: async () => '{bad-json' } as unknown as File;
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/进度文件读取失败/);

    const goodFile = { text: async () => JSON.stringify({ schema_version: 1, decisions: { '1': 'keep' } }) } as unknown as File;
    fireEvent.change(fileInput, { target: { files: [goodFile] } });
    await waitFor(() => {
      expect(onImportRecipe).toHaveBeenCalledWith({ schema_version: 1, decisions: { '1': 'keep' } });
    });

    // Exercise clipboard & blob download helpers safely
    const prevCreateUrl = URL.createObjectURL;
    const prevRevokeUrl = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => 'blob:mock');
    URL.revokeObjectURL = vi.fn();
    try {
      triggerJsonDownload('recipe.json', { ok: true });
      expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
    } finally {
      URL.createObjectURL = prevCreateUrl;
      URL.revokeObjectURL = prevRevokeUrl;
    }
    expect(await copyTextToClipboard('')).toBe(false);
  });

  it('SpatialTrajectory3D fetches 3D trajectory points, toggles state/action source, and handles camera depth overlay', async () => {
    const requestedUrls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url.includes('/trajectory3d')) {
          return jsonResp({
            source: url.includes('source=action') ? 'action' : 'state',
            mode: 'xyz',
            total_frames: 4,
            dims: [0, 1, 2],
            channel_names: ['eef_x', 'eef_y', 'eef_z'],
            gripper_dim: 5,
            frame_indices: [0, 1, 2, 3],
            points: [
              [0, 0, 0],
              [0.1, 0.1, 0.2],
              [0.2, 0.2, 0.3],
              [0.3, 0.25, 0.1],
            ],
            gripper: [0, 0, 1, 1],
            jump_frames: [2],
            bounds: { min: [0, 0, 0], max: [0.3, 0.25, 0.3] },
          });
        }
        return jsonResp({});
      }),
    );

    const onJump = vi.fn();
    render(
      <I18nProvider>
        <SpatialTrajectory3D
          sessionId="sess-3d"
          episodeIndex={1}
          currentFrame={2}
          cameras={['observation.images.cam_depth']}
          onJumpToFrame={onJump}
        />
      </I18nProvider>,
    );

    expect(await screen.findByText('XYZ')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: /跳至跳变帧 #2/ }));
    expect(onJump).toHaveBeenCalledWith(2);

    // Switch to Action trajectory & depth camera overlay
    fireEvent.click(screen.getByRole('button', { name: 'state' }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('source=action'))).toBe(true);
    });
    const depthSelect = screen.getByRole('combobox');
    fireEvent.change(depthSelect, { target: { value: 'observation.images.cam_depth' } });
    fireEvent.click(screen.getByTitle('重置视角'));
  });

  it('DirectoryBrowserModal browses folders, rejects illegal subfolder names, creates safe output path, and scans nested datasets', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/studio/fs/discover')) {
          return jsonResp({
            root_path: '/work',
            total: 2,
            truncated: false,
            counts_by_format: { lerobot: 2 },
            items: [
              { name: 'day1', path: '/work/day1', rel_path: 'day1', format: 'lerobot', version: 'v3.0', episode_count: 5 },
              { name: 'day2', path: '/work/day2', rel_path: 'day2', format: 'lerobot', version: 'v3.0', episode_count: 6 },
            ],
          });
        }
        return jsonResp({
          current_path: '/work',
          parent_path: '/',
          current_badge: 'lerobot',
          os_family: 'linux',
          platform: 'linux',
          roots: [{ label: 'Workspace', path: '/work' }],
          entries: [
            { name: 'so101_dir', path: '/work/so101_dir', kind: 'dir', badge: 'lerobot' },
            { name: 'capture.mcap', path: '/work/capture.mcap', kind: 'file', badge: 'mcap', size_mb: 12.4 },
          ],
          truncated: true,
        });
      }),
    );

    const onSelectOut = vi.fn();
    const { unmount } = render(
      <I18nProvider>
        <DirectoryBrowserModal
          open={true}
          onOpenChange={vi.fn()}
          mode="output_dir"
          initialPath="/work"
          onSelect={onSelectOut}
        />
      </I18nProvider>,
    );

    expect(await screen.findByText('so101_dir')).toBeInTheDocument();
    const subInput = screen.getByRole('textbox', { name: '新建输出子目录名' });
    fireEvent.change(subInput, { target: { value: '../escape' } });
    fireEvent.click(screen.getByRole('button', { name: '选定并新建子目录' }));
    expect(screen.getByText(/新建子目录名不能包含/)).toBeInTheDocument();

    fireEvent.change(subInput, { target: { value: 'clean_out' } });
    fireEvent.click(screen.getByRole('button', { name: '选定并新建子目录' }));
    expect(onSelectOut).toHaveBeenCalledWith('/work/clean_out');
    unmount();

    const onSelectMany = vi.fn();
    render(
      <I18nProvider>
        <DirectoryBrowserModal
          open={true}
          onOpenChange={vi.fn()}
          mode="open"
          multiSelect={true}
          defaultScanMode={true}
          initialPath="/work"
          onSelect={vi.fn()}
          onSelectMany={onSelectMany}
        />
      </I18nProvider>,
    );

    expect(await screen.findByText('day1')).toBeInTheDocument();
    fireEvent.click(screen.getByText('day1'));
    fireEvent.click(screen.getByRole('button', { name: /批量添加所选 \(1\)/ }));
    expect(onSelectMany).toHaveBeenCalledWith(['/work/day1']);
  });

  it('BatchPipelineModal loads default template, adds/removes dataset queue paths, and runs & cancels batch jobs', async () => {
    const defaultTpl = {
      name: 'Standard SO101',
      schema_version: '1.0',
      auto_clean: { drop_bad: false, trim_idle: true, repair_spikes: true, align_tail: true, max_drop_ratio: 0.2 },
      export: {
        export_format: 'lerobot_v3',
        mode: 'logical',
        subtask_mode: 'split_episodes',
        min_frames: 15,
        skip_short: true,
        val_ratio: 0,
        accel_mode: 'auto',
        transforms: {},
      },
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/batch-queue/template-default') || url.endsWith('/batch-queue/template-validate')) {
          return jsonResp({ template: defaultTpl });
        }
        if (url.endsWith('/batch-queue')) {
          return jsonResp({ jobs: [] });
        }
        if (url.endsWith('/batch-queue/start')) {
          return jsonResp({
            job_id: 'job-1',
            status: 'running',
            created_at: '2026-12-13T00:00:00Z',
            finished_at: null,
            output_root: '/tmp/batch_out',
            template: defaultTpl,
            total: 2,
            completed: 1,
            succeeded: 1,
            failed: 0,
            cancelled: false,
            items: [
              {
                index: 0,
                source: '/data/a',
                name: 'a',
                status: 'done',
                output_dir: '/tmp/batch_out/a',
                episodes_before: 10,
                episodes_after: 10,
                frames_exported: 600,
                avg_score_before: 84,
                avg_score_after: 99,
                elapsed_ms: 120,
                error: '',
              },
              {
                index: 1,
                source: '/data/b',
                name: 'b',
                status: 'running',
                output_dir: '',
                episodes_before: 0,
                episodes_after: 0,
                frames_exported: 0,
                avg_score_before: 0,
                avg_score_after: 0,
                elapsed_ms: 0,
                error: '',
              },
            ],
          });
        }
        if (url.endsWith('/cancel')) {
          return jsonResp({
            job_id: 'job-1',
            status: 'cancelled',
            created_at: '2026-12-13T00:00:00Z',
            finished_at: '2026-12-13T00:01:00Z',
            output_root: '/tmp/batch_out',
            template: defaultTpl,
            total: 2,
            completed: 1,
            succeeded: 1,
            failed: 0,
            cancelled: true,
            items: [],
          });
        }
        return jsonResp({
          job_id: 'job-1',
          status: 'running',
          created_at: '2026-12-13T00:00:00Z',
          finished_at: null,
          output_root: '/tmp/batch_out',
          template: defaultTpl,
          total: 2,
          completed: 1,
          succeeded: 1,
          failed: 0,
          cancelled: false,
          items: [],
        });
      }),
    );

    render(
      <I18nProvider>
        <BatchPipelineModal open={true} onOpenChange={vi.fn()} defaultExportRoot="/tmp/exports" />
      </I18nProvider>,
    );

    expect(await screen.findByText(/2\. 清洗规则与导出模板/)).toBeInTheDocument();
    const pathInput = screen.getByPlaceholderText('粘贴本地数据集目录路径后回车添加');
    fireEvent.change(pathInput, { target: { value: '/data/a' } });
    fireEvent.keyDown(pathInput, { key: 'Enter' });
    fireEvent.change(pathInput, { target: { value: '/data/b' } });
    fireEvent.click(screen.getByRole('button', { name: '添加' }));

    fireEvent.click(screen.getByLabelText('剔除 D 级坏片'));
    fireEvent.click(screen.getByRole('button', { name: /启动批量清洗 \(2 个目录\)/ }));
    expect(await screen.findByText(/队列进度：1\/2/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '停止剩余队列' }));
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: '停止剩余队列' })).not.toBeInTheDocument();
    });
  });

  it('MergeModal validates source paths, runs compatibility probe with camera remap, and executes safe merge', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/merge/probe')) {
          return jsonResp({
            can_merge: true,
            blocking_errors: [],
            warnings: ['Source #1 uses camera cam_front instead of cam_high'],
            canonical_fps: 30,
            canonical_state_dim: 6,
            canonical_action_dim: 6,
            canonical_cameras: ['observation.images.cam_high'],
            suggested_camera_remaps: { '1': { 'observation.images.cam_front': 'observation.images.cam_high' } },
            time_base_heterogeneous: true,
            time_bases_seen: ['1/30', '1/90000'],
            codecs_seen: ['h264'],
            total_episodes: 20,
            total_frames: 1200,
            sources: [
              {
                path: '/data/day1',
                name: 'day1',
                codebase_version: 'v3.0',
                robot_type: 'so101',
                fps: 30,
                total_episodes: 10,
                total_frames: 600,
                state_dim: 6,
                action_dim: 6,
                cameras: ['observation.images.cam_high'],
                camera_details: {},
                tasks_sample: ['pick'],
              },
              {
                path: '/data/day2',
                name: 'day2',
                codebase_version: 'v2.1',
                robot_type: 'so101',
                fps: 30,
                total_episodes: 10,
                total_frames: 600,
                state_dim: 6,
                action_dim: 6,
                cameras: ['observation.images.cam_front'],
                camera_details: {},
                tasks_sample: ['pick'],
              },
            ],
          });
        }
        if (url.endsWith('/api/studio/merge/run')) {
          return jsonResp({
            output_dir: '/exports/merged_v3',
            mode: 'reencode_h264',
            elapsed_ms: 420.5,
            sources_count: 2,
            episodes_merged: 20,
            frames_merged: 1200,
            tasks_merged: 1,
            splits: { train: '0:20' },
            skipped_short: [],
            stats_warnings: [{ kind: 'info', field: 'action', channels: [], message: 'stats recomputed' }],
            timestamp_verification: { ok: true, checked_segments: 20, max_duration_drift_s: 0.001 },
            video_link_modes: ['reencode'],
            cross_device_copy: true,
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
          initialSourcePath="/data/day1"
          defaultExportRoot="/exports"
          onOpenMergedDataset={onOpenMerged}
        />
      </I18nProvider>,
    );

    // Probing with < 2 paths triggers validation error
    fireEvent.click(screen.getByRole('button', { name: /预检 FPS/ }));
    expect(screen.getByText(/请至少填写 2 个本地 LeRobot/)).toBeInTheDocument();

    const src2Input = screen.getByPlaceholderText('第 2 个待合并数据集目录路径');
    fireEvent.change(src2Input, { target: { value: '/data/day2' } });
    fireEvent.click(screen.getByRole('button', { name: /预检 FPS/ }));

    expect(await screen.findByText('可安全合并')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /统一 H\.264 重编码/ }));

    // Validate mismatched target width without height
    fireEvent.change(screen.getByRole('spinbutton', { name: '目标视频宽度' }), { target: { value: '640' } });
    fireEvent.click(screen.getByRole('button', { name: '一键安全合并 LeRobot v3.0' }));
    expect(screen.getByText(/目标视频宽度和高度必须同时填写/)).toBeInTheDocument();

    fireEvent.change(screen.getByRole('spinbutton', { name: '目标视频高度' }), { target: { value: '480' } });
    fireEvent.click(screen.getByRole('button', { name: '一键安全合并 LeRobot v3.0' }));
    expect(await screen.findByText(/合并成功！（20 条 \/ 1200 帧/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '立即在 Studio 打开' }));
    expect(onOpenMerged).toHaveBeenCalledWith('/exports/merged_v3');
  });
});
