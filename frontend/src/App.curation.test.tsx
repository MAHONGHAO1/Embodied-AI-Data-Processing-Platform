import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { resetStudioQueryCache } from './App';
import { jsonResp, makeEpisodeDetail, makeMockSession } from './__tests__/testFixtures';

describe('RoboData Studio Non-Destructive Curation, Triage & Toolbox', () => {
  beforeEach(() => {
    resetStudioQueryCache();
    window.localStorage.clear();
  });

  it('defaults dropBad OFF, shows systemic hard-error alert, requires confirmation on >=20% drop, and repairs isolated spikes', async () => {
    const base = makeMockSession();
    base.episodes[0].metrics.repairable_spikes = [{ column: 'action', frame: 42, dims: [2], max_delta: 12.0 }];
    base.episodes[0].metrics.repairable_spike_count = 1;
    base.episodes[1].grade = 'error';
    base.episodes[1].score = 45;
    base.episodes[1].issues = [
      {
        rule: 'signal_step_spike',
        label: '单帧信号毛刺与突变',
        severity: 'error',
        message: 'action[1] 在第 10 帧发生突变',
        frame_index: 10,
        timestamp: 0.5,
        evidence: {},
      },
    ];

    const patchedPayloads: Array<Record<string, unknown>> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        if (url.endsWith('/api/studio/open')) return jsonResp({ status: 'ready', ...base });
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(base, 1));
        if (url.endsWith('/insights')) {
          return jsonResp({
            active_episodes: 3,
            total_episodes: 3,
            diversity_score: 90,
            status: 'good',
            elapsed_ms: 1.5,
            alerts: [],
            task_balance: { unique_tasks: 1, imbalance_ratio: 1, imbalance_flagged: false, tasks: [] },
            duration_stats: { min_s: 4.5, p50_s: 4.5, p95_s: 7.0, max_s: 7.0, cv: 0.2 },
            channel_coverage: { source_field: 'action', total_samples: 320, constant_channels: 0, squeezed_channels: 0, channels: [] },
            duplicate_clusters: { checked_episodes: 3, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
          });
        }
        if (url.includes('/curation') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body || '{}')) as Record<string, unknown>;
          patchedPayloads.push(body);
          return jsonResp({
            recipe: { ...base.recipe, ...body },
            summary: { ...base.summary, repaired_spike_episodes: 1, repaired_spike_count: 1 },
          });
        }
        return jsonResp({});
      }),
    );

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));

    expect(await screen.findByText(/疑似字段映射或目录结构不匹配/)).toBeInTheDocument();

    const dropCheckbox = screen.getByLabelText(/剔除异常/) as HTMLInputElement;
    const repairCheckbox = screen.getByLabelText(/修复飞点/) as HTMLInputElement;
    expect(dropCheckbox.checked).toBe(false);
    expect(repairCheckbox.checked).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    await waitFor(() => {
      expect(patchedPayloads.length).toBe(1);
    });
    expect(patchedPayloads[0].decisions).toBeUndefined();
    expect(patchedPayloads[0].spike_repairs).toBeTruthy();

    fireEvent.click(dropCheckbox);
    expect(dropCheckbox.checked).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    expect(await screen.findByRole('alertdialog', { name: /高比例剔除二次确认/ })).toBeInTheDocument();
    expect(patchedPayloads.length).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /确认剔除 1 条/ }));
    await waitFor(() => {
      expect(patchedPayloads.length).toBe(2);
    });
    expect(patchedPayloads[1].decisions).toEqual({ '3': 'drop' });
  });

  it('offers 1-click non-destructive tail-frame mismatch alignment without dropping the episode', async () => {
    const base = makeMockSession();
    base.episodes = [
      {
        ...base.episodes[0],
        episode_index: 0,
        row_count: 30,
        score: 60,
        grade: 'error',
        issues: [
          {
            rule: 'video_frame_count',
            label: '视频与表格帧数不一致',
            severity: 'error',
            message: 'cam_wrist: 图像流 26 帧 < 表格 30 行',
            frame_index: 26,
            timestamp: 1.3,
            evidence: { actual_frames: 26, expected_frames: 30 },
          },
        ],
        metrics: {
          ...base.episodes[0].metrics,
          spike_frames: [],
          repairable_spikes: [],
          repairable_spike_count: 0,
          min_stream_frames: 26,
        },
      },
    ];
    base.summary = {
      ...base.summary,
      episodes_before: 1,
      episodes_after: 1,
      hard_errors_before: 1,
      hard_errors_after: 1,
      tail_mismatch_unaligned: 1,
    };

    let patchedTrims: Record<string, [number, number]> | null = null;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        if (url.endsWith('/api/studio/open-progress')) return jsonResp({ active: false, stage: 'idle', completed: 0, total: 0, detail: '' });
        if (url.endsWith('/api/studio/open')) return jsonResp({ status: 'ready', ...base });
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(base, 0));
        if (url.endsWith('/insights')) {
          return jsonResp({
            active_episodes: 1,
            total_episodes: 1,
            diversity_score: 95,
            status: 'good',
            elapsed_ms: 1.0,
            alerts: [],
            task_balance: { unique_tasks: 1, imbalance_ratio: 1, imbalance_flagged: false, tasks: [] },
            duration_stats: { min_s: 1.5, p50_s: 1.5, p95_s: 1.5, max_s: 1.5, cv: 0 },
            channel_coverage: { source_field: 'action', total_samples: 30, constant_channels: 0, squeezed_channels: 0, channels: [] },
            duplicate_clusters: { checked_episodes: 1, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
          });
        }
        if (url.endsWith('/curation') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body || '{}')) as { trims?: Record<string, [number, number]> };
          patchedTrims = body.trims ?? null;
          return jsonResp({
            recipe: { ...base.recipe, trims: { '0': [0, 25] } },
            summary: {
              ...base.summary,
              trimmed_episodes: 1,
              trimmed_frames: 4,
              frames_after: 26,
              avg_score_after: 100,
              hard_errors_after: 0,
              tail_mismatch_unaligned: 0,
            },
          });
        }
        return jsonResp({});
      }),
    );

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));

    const alignBtn = await screen.findByRole('button', { name: /一键按最短流安全截齐/ });
    fireEvent.click(alignBtn);

    await waitFor(() => {
      expect(patchedTrims).toEqual({ '0': [0, 25] });
    });
    expect(screen.queryByRole('button', { name: /一键按最短流安全截齐/ })).not.toBeInTheDocument();
  });

  it('displays RLDS/ROS1 format badges and Layer-3 Task Outcome Triage jump pills', async () => {
    const base = { ...makeMockSession(), session_id: 'demo-session-layer3' };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        if (url.endsWith('/api/studio/open-progress')) return jsonResp({ active: false, stage: 'idle', completed: 0, total: 0, detail: '' });
        if (url.endsWith('/api/studio/open')) return jsonResp({ status: 'ready', ...base });
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(base, 1));
        if (url.endsWith('/insights')) {
          return jsonResp({
            active_episodes: 3,
            total_episodes: 3,
            diversity_score: 88,
            status: 'warn',
            elapsed_ms: 2.0,
            alerts: [
              {
                kind: 'suspected_task_failures',
                severity: 'warning',
                title: '第 3 层成败初筛发现 1 条疑似未完成/抓空轨迹',
                detail: '疑似未触发夹爪闭合',
                episodes: [1],
              },
            ],
            task_balance: { unique_tasks: 1, imbalance_ratio: 1, imbalance_flagged: false, tasks: [] },
            duration_stats: { min_s: 4.5, p50_s: 4.5, p95_s: 7.0, max_s: 7.0, cv: 0.2 },
            channel_coverage: { source_field: 'action', total_samples: 320, constant_channels: 0, squeezed_channels: 0, channels: [] },
            duplicate_clusters: { checked_episodes: 3, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
            outcome_triage: {
              evaluated_episodes: 3,
              confident_completion_count: 2,
              suspected_failure_count: 1,
              completion_rate_pct: 66.7,
              suspected_episode_indices: [1],
              reason_counts: { missed_grasp: 1 },
              flagged_episodes: [
                {
                  episode_index: 1,
                  task: 'Pick cube',
                  confidence: 0.86,
                  reasons: ['missed_grasp'],
                  summary_zh: '全程未触发夹爪开合（疑似抓空/未交互）',
                  summary_en: 'No gripper actuation (likely missed grasp)',
                },
              ],
            },
          });
        }
        return jsonResp({});
      }),
    );

    render(<App />);
    expect(await screen.findByText('RLDS')).toBeInTheDocument();
    expect(screen.getByText('ROS1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /一键体验演示数据/ }));
    expect(await screen.findByText(/第 3 层 · 任务成败语义初筛/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: /全程未触发夹爪开合/ }));
    expect(await screen.findByRole('slider', { name: '视频智能彩色进度条' })).toBeInTheDocument();
  });

  it('validates TransformToolbox inputs, disables hardlink for ALOHA, and edits catalog tags & VLM badges', async () => {
    const base = { ...makeMockSession(), session_id: 'demo-session-v201' };
    const updatedTagCalls: Array<{ id: string; tags: string[] }> = [];
    const settingsPatches: Array<Record<string, unknown>> = [];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', browse_enabled: true, initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/settings')) {
          if (init?.method === 'PATCH') {
            settingsPatches.push(JSON.parse(String(init.body || '{}')) as Record<string, unknown>);
          }
          return jsonResp({
            settings: {
              accel_mode: 'auto',
              video_preset: 'veryfast',
              video_crf: 23,
              default_export_dir: '',
              effective_export_root: '/tmp/exports',
              inspect_profile: 'balanced',
              default_min_frames: 16,
              idle_trim_sensitivity: 'normal',
              hf_endpoint: '',
              hf_token_set: true,
              hf_token_masked: 'hf_****1234',
              default_ui_mode: 'simple',
              auto_save_html_report: true,
              auto_open_export_folder: false,
              vlm_enabled: false,
              vlm_base_url: 'http://127.0.0.1:11434/v1',
              vlm_model: 'qwen2.5vl',
              vlm_api_key_set: false,
              vlm_api_key_masked: '',
            },
            hardware: {
              os_family: 'windows',
              platform: 'Windows',
              cpu_count: 8,
              available_mem_gb: 16,
              gpu_available: false,
              gpu_codec: null,
              gpu_reason_zh: '无独显',
              gpu_reason_en: 'No GPU',
              multiprocess_eligible: true,
              multiprocess_reason_zh: '可用多进程',
              multiprocess_reason_en: 'MP eligible',
            },
            cache: { cache_root: '/tmp/cache', total_mb: 1.2, items: [] },
          });
        }
        if (url.endsWith('/api/studio/recent')) return jsonResp({ items: [] });
        if (url.endsWith('/api/studio/open')) return jsonResp({ status: 'ready', ...base });
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(base, 1));
        if (url.endsWith('/insights')) {
          return jsonResp({
            active_episodes: 3,
            total_episodes: 3,
            diversity_score: 90,
            status: 'good',
            elapsed_ms: 1.0,
            alerts: [],
            task_balance: { unique_tasks: 1, imbalance_ratio: 1, imbalance_flagged: false, tasks: [] },
            duration_stats: { min_s: 4.5, p50_s: 4.5, p95_s: 7.0, max_s: 7.0, cv: 0.2 },
            channel_coverage: { source_field: 'action', total_samples: 320, constant_channels: 0, squeezed_channels: 0, channels: [] },
            duplicate_clusters: { checked_episodes: 3, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
          });
        }
        if (url.includes('/api/studio/catalog') && url.endsWith('/tags') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body || '{}')) as { tags: string[] };
          updatedTagCalls.push({ id: 'asset_1', tags: body.tags });
          return jsonResp({ asset_id: 'asset_1', tags: body.tags });
        }
        if (url.includes('/api/studio/catalog')) {
          return jsonResp({
            assets: [
              {
                asset_id: 'asset_1',
                path: '/tmp/so101_raw',
                name: 'so101_raw',
                format: 'lerobot_v3',
                kind: 'raw',
                robot_type: 'so101',
                episodes: 8,
                frames: 800,
                fps: 30,
                disk_mb: 12.5,
                avg_score: null,
                avg_score_before: null,
                episodes_before: null,
                source_root: '',
                parent_id: null,
                parent_name: null,
                children_ids: [],
                tags: ['lerobot_v3', 'raw'],
                scanned_at: '2026-12-09T00:00:00Z',
              },
            ],
            edges: [],
            stats: { total_assets: 1, raw_count: 1, curated_count: 0, total_episodes: 8, total_disk_mb: 12.5 },
          });
        }
        if (url.endsWith('/vlm/triage')) {
          return jsonResp({
            episode_index: 1,
            sampled_frames: [0, 30, 60, 89],
            mode: 'offline_heuristic',
            verdict: 'failure',
            confidence: 0.82,
            reason_zh: '离线运动学复核：存在硬故障',
            reason_en: 'Offline heuristic: hard error',
            model: 'offline-kinematics',
          });
        }
        return jsonResp({});
      }),
    );

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));
    expect(await screen.findByText('四维具身数据健康评分')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('toolbox-trigger'));
    fireEvent.click(screen.getByTestId('toolbox-item-catalog'));
    expect(await screen.findByText('so101_raw')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^标签$/ }));
    const tagInput = await screen.findByRole('textbox', { name: /新增资产标签/ });
    fireEvent.change(tagInput, { target: { value: 'pick_cube' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => {
      expect(updatedTagCalls.length).toBe(1);
    });
    expect(updatedTagCalls[0].tags).toContain('pick_cube');
    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));

    fireEvent.click(screen.getByTestId('toolbox-trigger'));
    fireEvent.click(screen.getByTestId('toolbox-item-vlm'));
    fireEvent.click(await screen.findByRole('button', { name: /开始复核/ }));
    expect(await screen.findByText('离线运动学降级')).toBeInTheDocument();
    expect(screen.getByText(/失败 \(82%\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));

    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    fireEvent.click(await screen.findByTestId('settings-tab-advanced'));
    fireEvent.click(await screen.findByRole('button', { name: '清除已存令牌' }));
    await waitFor(() => {
      expect(settingsPatches.length).toBe(1);
    });
    expect(settingsPatches[0]).toEqual({ clear_hf_token: true });
    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));

    fireEvent.click(screen.getByRole('button', { name: /终检导出/ }));
    fireEvent.click(await screen.findByRole('button', { name: /更多高级设置/ }));
    fireEvent.click(screen.getByRole('button', { name: /ALOHA HDF5/ }));
    expect(screen.getByRole('button', { name: /极速硬链接/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /后处理变换工具箱/ }));
    fireEvent.change(screen.getByPlaceholderText('W'), { target: { value: '224' } });
    expect(await screen.findByText(/缩放宽度和高度必须同时填写或同时留空/)).toBeInTheDocument();
  });
});
