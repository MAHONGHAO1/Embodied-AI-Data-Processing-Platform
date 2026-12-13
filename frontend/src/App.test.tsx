import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { resetStudioQueryCache } from './App';
import { generateHtmlQualityReport } from './studio/quality';
import type { StudioEpisodeDetail, StudioSessionSnapshot } from './studio/types';

function makeMockSession(): StudioSessionSnapshot {
  return {
    session_id: 'demo-session-1',
    label: 'SO-100 内置坏片演示集 (12 条)',
    source_kind: 'demo',
    root_path: '/tmp/demo',
    repo_or_path: '/tmp/demo',
    format_version: 'v3.0',
    robot: 'SO-100 Studio Demo',
    fps: 20,
    cameras: ['observation.images.cam_high', 'observation.images.cam_wrist'],
    feature_names: ['shoulder_pan', 'shoulder_lift', 'elbow_flex', 'wrist_flex', 'wrist_roll', 'gripper'],
    stage1_ms: 82.4,
    deep_scan: { status: 'completed', completed: 3, total: 3, elapsed_ms: 410 },
    episodes: [
      {
        episode_index: 1,
        task: 'Pick cube [故障: 单帧毛刺]',
        row_count: 90,
        duration_s: 4.5,
        score: 65,
        grade: 'error',
        deep_scanned: true,
        issues: [
          {
            rule: 'signal_step_spike',
            label: '单帧信号毛刺与突变',
            severity: 'error',
            message: 'action[2] 在第 42 帧发生突变',
            frame_index: 42,
            timestamp: 2.1,
            evidence: {},
          },
        ],
        metrics: {
          idle_head_frames: 0,
          idle_tail_frames: 0,
          idle_ratio: 0,
          suggested_trim_in: null,
          suggested_trim_out: null,
          head_tail_idle_flagged: false,
          jerk_index: 0.2,
          jerk_reversal_rate: 0.05,
          jerk_peak_frames: [],
          high_action_jerk_flagged: false,
          gripper_reversals: 1,
          gripper_window_reversals: 1,
          gripper_chatter_flagged: false,
          spike_frames: [42],
          camera_blackout_frames: [],
          camera_freeze_runs: [],
        },
      },
      {
        episode_index: 3,
        task: 'Pick cube [提示: 首尾超长静止死区]',
        row_count: 140,
        duration_s: 7.0,
        score: 78,
        grade: 'warn',
        deep_scanned: true,
        issues: [
          {
            rule: 'head_tail_idle',
            label: '首尾静止死区',
            severity: 'warning',
            message: '首尾静止死区占比 58.6%，建议裁剪至 [45, 104]',
            frame_index: 45,
            timestamp: 2.25,
            evidence: {},
          },
        ],
        metrics: {
          idle_head_frames: 47,
          idle_tail_frames: 35,
          idle_ratio: 0.586,
          suggested_trim_in: 45,
          suggested_trim_out: 104,
          head_tail_idle_flagged: true,
          jerk_index: 0.12,
          jerk_reversal_rate: 0.04,
          jerk_peak_frames: [],
          high_action_jerk_flagged: false,
          gripper_reversals: 1,
          gripper_window_reversals: 1,
          gripper_chatter_flagged: false,
          spike_frames: [],
          camera_blackout_frames: [],
          camera_freeze_runs: [],
        },
      },
      {
        episode_index: 7,
        task: 'Pick cube clean',
        row_count: 90,
        duration_s: 4.5,
        score: 100,
        grade: 'good',
        deep_scanned: true,
        issues: [],
        metrics: {
          idle_head_frames: 0,
          idle_tail_frames: 0,
          idle_ratio: 0,
          suggested_trim_in: null,
          suggested_trim_out: null,
          head_tail_idle_flagged: false,
          jerk_index: 0.1,
          jerk_reversal_rate: 0.02,
          jerk_peak_frames: [],
          high_action_jerk_flagged: false,
          gripper_reversals: 1,
          gripper_window_reversals: 1,
          gripper_chatter_flagged: false,
          spike_frames: [],
          camera_blackout_frames: [],
          camera_freeze_runs: [],
        },
      },
    ],
    recipe: {
      schema_version: 1,
      session_id: 'demo-session-1',
      source_root: '/tmp/demo',
      updated_at: null,
      decisions: {},
      trims: {},
    },
    summary: {
      episodes_before: 3,
      episodes_after: 3,
      dropped_count: 0,
      dropped_indices: [],
      trimmed_episodes: 0,
      trimmed_frames: 0,
      frames_before: 320,
      frames_after: 320,
      removed_frames: 0,
      frame_savings_pct: 0,
      avg_score_before: 81.0,
      avg_score_after: 81.0,
      score_delta: 0,
      hard_errors_before: 1,
      hard_errors_after: 1,
      lerobot_edit_command: '# 当前未标记整条剔除的轨迹',
    },
  };
}

function makeEpisodeDetail(session: StudioSessionSnapshot, epIdx: number): StudioEpisodeDetail {
  const base = session.episodes.find((e) => e.episode_index === epIdx) ?? session.episodes[0];
  return {
    ...base,
    decision: session.recipe.decisions[String(epIdx)] ?? 'unreviewed',
    trim: session.recipe.trims[String(epIdx)] ?? null,
    channel_names: session.feature_names,
    timestamps: Array.from({ length: base.row_count }, (_, i) => i / 20),
    frame_indices: Array.from({ length: base.row_count }, (_, i) => i),
    state_series: [Array.from({ length: base.row_count }, (_, i) => Math.sin(i / 10))],
    action_series: [Array.from({ length: base.row_count }, (_, i) => Math.sin(i / 10))],
    cameras: [
      {
        name: 'observation.images.cam_high',
        short_name: 'cam_high',
        url: `/api/studio/sessions/demo-session-1/videos/${epIdx}/observation.images.cam_high`,
        segment_start: 0,
        segment_end: base.duration_s,
        width: 256,
        height: 160,
        fps: 20,
        codec: 'h264',
        missing: false,
      },
    ],
  };
}

describe('RoboData Studio Single-Screen Workbench', () => {
  let mockSession: StudioSessionSnapshot;

  beforeEach(() => {
    resetStudioQueryCache();
    mockSession = makeMockSession();
    window.localStorage.clear();

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const jsonResponse = (body: unknown) =>
          new Response(JSON.stringify(body), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });

        if (url.endsWith('/api/studio/health')) {
          return jsonResponse({
            ok: true,
            version: '0.19.1',
            rule_version: '0.4.0',
            studio: 'v1',
            initial_open: null,
            default_export_root: '/tmp/exports',
          });
        }
        if (url.endsWith('/api/studio/open')) {
          return jsonResponse(mockSession);
        }
        const epMatch = url.match(/\/episodes\/(\d+)$/);
        if (epMatch) {
          return jsonResponse(makeEpisodeDetail(mockSession, Number(epMatch[1])));
        }
        if (url.endsWith('/insights')) {
          return jsonResponse({
            active_episodes: 3,
            total_episodes: 3,
            diversity_score: 76,
            status: 'warn',
            elapsed_ms: 4.2,
            alerts: [
              {
                kind: 'duplicate_trajectories',
                severity: 'warning',
                title: '发现 1 组高度相似/重复轨迹（可去重 1 条）',
                detail: '多条轨迹动作曲线几乎一致',
                episodes: [7],
              },
            ],
            task_balance: {
              unique_tasks: 2,
              imbalance_ratio: 2.0,
              imbalance_flagged: false,
              tasks: [
                { task: 'Pick cube', episodes: 2, frames: 230, pct: 66.7 },
                { task: 'Place cup', episodes: 1, frames: 90, pct: 33.3 },
              ],
            },
            duration_stats: { min_s: 4.5, p50_s: 4.5, p95_s: 6.75, max_s: 7.0, cv: 0.22 },
            channel_coverage: {
              source_field: 'action',
              total_samples: 320,
              constant_channels: 1,
              squeezed_channels: 0,
              channels: [
                {
                  index: 0,
                  name: 'shoulder_pan',
                  min: -1.0,
                  q01: -0.95,
                  q50: 0.0,
                  q99: 0.95,
                  max: 1.0,
                  std: 0.55,
                  tail_outlier_ratio: 0.05,
                  is_constant: false,
                  outlier_squeezed: false,
                  bins: [20, 40, 60, 80, 100, 90, 80, 60, 50, 40, 30, 20],
                },
                {
                  index: 1,
                  name: 'unused_ch',
                  min: 0.0,
                  q01: 0.0,
                  q50: 0.0,
                  q99: 0.0,
                  max: 0.0,
                  std: 0.0,
                  tail_outlier_ratio: 0.0,
                  is_constant: true,
                  outlier_squeezed: false,
                  bins: [0, 0, 0, 0, 0, 0, 100, 0, 0, 0, 0, 0],
                },
              ],
            },
            duplicate_clusters: {
              checked_episodes: 3,
              capped: false,
              exact_cluster_count: 1,
              near_cluster_count: 0,
              duplicate_episode_count: 1,
              redundant_episode_indices: [7],
              clusters: [
                {
                  cluster_id: 1,
                  kind: 'exact_duplicate',
                  episodes: [3, 7],
                  similarity_pct: 99.8,
                  mean_rms_dist: 0.001,
                },
              ],
            },
          });
        }
        if (url.endsWith('/curation')) {
          const patch = JSON.parse(String(init?.body ?? '{}'));
          if (patch.decisions) {
            Object.entries(patch.decisions).forEach(([k, v]) => {
              if (v === 'unreviewed') delete mockSession.recipe.decisions[k];
              else mockSession.recipe.decisions[k] = v as 'keep' | 'drop';
            });
          }
          if (patch.trims) {
            Object.entries(patch.trims).forEach(([k, v]) => {
              if (v === null) delete mockSession.recipe.trims[k];
              else mockSession.recipe.trims[k] = v as [number, number];
            });
          }
          const dropped = Object.values(mockSession.recipe.decisions).filter((v) => v === 'drop').length;
          return jsonResponse({
            recipe: { ...mockSession.recipe },
            summary: {
              ...mockSession.summary,
              dropped_count: dropped,
              episodes_after: 3 - dropped,
              trimmed_episodes: Object.keys(mockSession.recipe.trims).length,
            },
          });
        }
        if (url.endsWith('/export')) {
          return jsonResponse({
            output_dir: '/tmp/exports/clean_v3',
            mode: 'logical',
            elapsed_ms: 145.2,
            episodes_exported: 2,
            frames_exported: 150,
            video_link_modes: ['hardlink'],
            summary: mockSession.summary,
          });
        }
        return jsonResponse({});
      }),
    );
  });

  it('defaults to light Simple 4-step pipeline: opens demo, auto-cleans, reviews video, skips annotate, and exports with report/reopen', async () => {
    render(<App />);

    // 0. Defaults to warm light mode (not dark)
    expect(document.documentElement.classList.contains('dark')).toBe(false);

    // 1. Step 1 Import Page opens built-in demo in 1 click
    const demoBtn = await screen.findByRole('button', { name: /一键体验演示数据/ });
    fireEvent.click(demoBtn);

    // 2. Step 2 Health Overview shows score ring + 3 aligned quality dimensions + dataset color strip + Layer-4 insights
    expect(await screen.findByText('四维具身数据健康评分')).toBeInTheDocument();
    expect(screen.getByText('视觉感知可用性')).toBeInTheDocument();
    expect(screen.getByText('物理控制与平滑度')).toBeInTheDocument();
    expect(screen.getByText('格式与时序完整度')).toBeInTheDocument();
    expect(screen.getByText(/全集健康色块图/)).toBeInTheDocument();
    expect(await screen.findByText('数据集分布洞察')).toBeInTheDocument();
    expect(screen.getByText(/分布健康度 76/)).toBeInTheDocument();
    expect(screen.getByText('零方差')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /按多样性保留高分代表，剔除 1 条重复/ })).toBeInTheDocument();

    // 3. Click One-Click Auto Clean -> invokes PATCH /curation
    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /已自动修好/ })).toBeInTheDocument();
    });

    // 4. Open Clean Video Review -> shows Smart Color Scrubber (no scary waveform)
    fireEvent.click(screen.getByRole('button', { name: /看视频人工抽查/ }));
    expect(await screen.findByRole('slider', { name: '视频智能彩色进度条' })).toBeInTheDocument();

    // 5. Go to Step 3 Annotate & Skip straight to Step 4 Export
    fireEvent.click(screen.getByRole('button', { name: /下一步：标注与切段/ }));
    expect(await screen.findByText(/人工介入 · 选做步骤/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /无需修改，直接去导出/ }));

    // 6. Step 4 Final Inspection & Export -> shows 4-node pipeline + exports + 3 post-export closure buttons
    expect(await screen.findByText(/后处理流水线执行总览/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /一键导出 .* 条干净数据集/ }));
    expect(await screen.findByText(/导出成功！已生成 .* 条干净训练集/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /打开洗完的数据再看一眼/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /复制保存路径/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /下载体检报告/ })).toBeInTheDocument();
  }, 15000);

  it('switches to Pro Mode and preserves full keyboard drop/trim/undo and Export Modal', async () => {
    render(<App />);

    // Switch to Pro Mode
    fireEvent.click(await screen.findByRole('button', { name: /专业模式/ }));

    // 1. Welcome canvas opens built-in bad-episode demo in 1 click
    const demoBtn = await screen.findByRole('button', { name: /一键体验内置坏片 Demo/ });
    fireEvent.click(demoBtn);

    // 2. First bad episode (#001 with spike at frame 42) renders immediately
    await waitFor(() => {
      expect(screen.getByText('Episode #001')).toBeInTheDocument();
    });
    expect(screen.getByText('单帧数据突然乱飞')).toBeInTheDocument();

    // 3. Press X -> marks #001 as dropped and auto-advances to #003 (head_tail_idle)
    fireEvent.keyDown(window, { key: 'x' });
    await waitFor(() => {
      expect(screen.getByText('Episode #003')).toBeInTheDocument();
    });

    // 4. Press A -> adopts suggested trim [45, 104] (60f)
    fireEvent.keyDown(window, { key: 'a' });
    await waitFor(() => {
      expect(screen.getByText(/裁剪 \[45–104\] \(60f\)/)).toBeInTheDocument();
    });

    // 5. Open Export Modal -> displays Before/After summary and executes logical export
    fireEvent.click(screen.getByRole('button', { name: /导出干净数据集/ }));
    expect(await screen.findByText(/清洗前后对比战报/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /一键导出 .* 条干净 LeRobot v3\.0/ }));
    expect(await screen.findByText(/导出成功！（极速逻辑/)).toBeInTheDocument();
    expect(screen.getByText('/tmp/exports/clean_v3')).toBeInTheDocument();
  });

  it('switches light and dark themes cleanly (defaults to light)', async () => {
    render(<App />);
    const themeBtn = await screen.findByRole('button', { name: '切换主题' });
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    fireEvent.click(themeBtn);
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    fireEvent.click(themeBtn);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
  });

  it('opens 3-second MappingModal when opening custom HDF5/MCAP and renders lazy frame stream', async () => {
    const customSession: StudioSessionSnapshot = {
      ...mockSession,
      session_id: 'mcap-session-1',
      label: 'custom_ros2.mcap',
      format_version: 'ROS 2 MCAP (native)',
      media_kind: 'frames',
      cameras: ['observation.images.cam_eye'],
    };
    let openCalls = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        const jsonResponse = (body: unknown) =>
          new Response(JSON.stringify(body), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        if (url.endsWith('/api/studio/health')) {
          return jsonResponse({
            ok: true,
            version: '0.19.1',
            rule_version: '0.4.0',
            studio: 'v1',
            initial_open: null,
            default_export_root: '/tmp/exports',
          });
        }
        if (url.endsWith('/api/studio/open')) {
          openCalls += 1;
          if (openCalls === 1) {
            return jsonResponse({
              status: 'needs_mapping',
              path: '/tmp/custom_ros2.mcap',
              probe: {
                format_kind: 'mcap',
                layout: 'mcap_single',
                preset: 'custom_mcap',
                episode_count: 1,
                confident: false,
                numeric_candidates: [
                  { key: '/arm/mux_a', schema: 'sensor_msgs/msg/JointState', length: 90 },
                  { key: '/arm/mux_b', schema: 'sensor_msgs/msg/JointState', length: 90 },
                ],
                image_candidates: [
                  { key: '/cam_eye/compressed', schema: 'sensor_msgs/msg/CompressedImage', length: 90, compressed: true },
                ],
                suggested_mapping: {
                  state_key: '/arm/mux_a',
                  action_key: '/arm/mux_b',
                  camera_keys: ['/cam_eye/compressed'],
                  fps: 20,
                },
              },
            });
          }
          return jsonResponse({ status: 'ready', ...customSession });
        }
        if (url.includes('/episodes/')) {
          return jsonResponse({
            ...makeEpisodeDetail(customSession, 1),
            cameras: [
              {
                name: 'observation.images.cam_eye',
                short_name: 'cam_eye',
                media_kind: 'frames',
                url: '/api/studio/sessions/mcap-session-1/frames/1/observation.images.cam_eye',
                segment_start: 0,
                segment_end: null,
                width: 96,
                height: 64,
                fps: 20,
                codec: 'jpeg',
                missing: false,
              },
            ],
          });
        }
        return jsonResponse({});
      }),
    );

    render(<App />);
    const pathInput = await screen.findByPlaceholderText(/选择文件夹/);
    fireEvent.change(pathInput, { target: { value: '/tmp/custom_ros2.mcap' } });
    fireEvent.click(screen.getByRole('button', { name: /开始自动体检/ }));

    // 3-second MappingModal appears automatically
    expect(await screen.findByText(/ROS 2 MCAP Topic 映射确认/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /确认映射并秒开/ }));

    // Enter Simple Video Review -> Lazy frame <img> stream renders cleanly with JPEG 懒流 badge
    fireEvent.click(await screen.findByRole('button', { name: /看视频人工抽查/ }));
    await waitFor(() => {
      expect(screen.getByText('JPEG 懒流')).toBeInTheDocument();
    });
    expect(screen.getByRole('img', { name: 'cam_eye' })).toHaveAttribute(
      'src',
      '/api/studio/sessions/mcap-session-1/frames/1/observation.images.cam_eye/0',
    );
  });

  it('defaults dropBad OFF, shows systemic hard-error alert, requires confirmation on >=20% drop, and repairs isolated spikes', async () => {
    const base = makeMockSession();
    // Simulate a dataset where 2/3 episodes hit the same hard error (systemic >50%) and ep 1 has a repairable spike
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
    const jsonResp = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '1.4.0', rule_version: '1.0.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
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

    // 1. Systemic hard-error (>50%) warning banner appears
    expect(await screen.findByText(/疑似字段映射或目录结构不匹配/)).toBeInTheDocument();

    // 2. dropBad checkbox defaults to UNCHECKED; repairSpikes defaults to CHECKED
    const dropCheckbox = screen.getByLabelText(/剔除异常/) as HTMLInputElement;
    const repairCheckbox = screen.getByLabelText(/修复飞点/) as HTMLInputElement;
    expect(dropCheckbox.checked).toBe(false);
    expect(repairCheckbox.checked).toBe(true);

    // 3. Clicking auto-clean by default ONLY sends spike_repairs, NEVER drops episodes
    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    await waitFor(() => {
      expect(patchedPayloads.length).toBe(1);
    });
    expect(patchedPayloads[0].decisions).toBeUndefined();
    expect(patchedPayloads[0].spike_repairs).toBeTruthy();

    // 4. After ep 1's spike is repaired, ONLY ep 3 remains bad (ep 1 is saved and NOT dropped!)
    fireEvent.click(dropCheckbox);
    expect(dropCheckbox.checked).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    expect(await screen.findByRole('alertdialog', { name: /高比例剔除二次确认/ })).toBeInTheDocument();
    // Still not dropped before confirmation
    expect(patchedPayloads.length).toBe(1);

    // Confirming mass-drop ONLY drops ep 3 (1/3 = 33% >= 20%), preserving repaired ep 1!
    fireEvent.click(screen.getByRole('button', { name: /确认剔除 1 条/ }));
    await waitFor(() => {
      expect(patchedPayloads.length).toBe(2);
    });
    expect(patchedPayloads[1].decisions).toEqual({ '3': 'drop' });
  });

  it('toggles Studio UI cleanly between Chinese and English and persists choice in localStorage', async () => {
    render(<App />);

    // Default UI is Chinese
    expect(await screen.findByText('导入数据')).toBeInTheDocument();
    const langBtn = screen.getByRole('button', { name: '切换语言' });
    expect(langBtn).toHaveTextContent('EN');

    // Switch to English in Step 1
    fireEvent.click(langBtn);
    expect(await screen.findByText('Import Dataset')).toBeInTheDocument();
    expect(window.localStorage.getItem('robodata-studio-lang')).toBe('en');
    expect(screen.getByRole('button', { name: 'Switch language' })).toHaveTextContent('中文');

    // Open built-in demo and verify Step 2 Overview + 17-Rule Board + Dataset Insights render in English
    fireEvent.click(screen.getByRole('button', { name: /Try Built-in SO-101 Demo/i }));
    expect(await screen.findByText('Dataset Distribution Insights')).toBeInTheDocument();
    expect(await screen.findByText('23 Embodied QC Checks Live Board')).toBeInTheDocument();

    // Switch back to Chinese seamlessly
    fireEvent.click(screen.getByRole('button', { name: 'Switch language' }));
    expect(await screen.findByText('23 项具身质检规则实时状态')).toBeInTheDocument();
    expect(window.localStorage.getItem('robodata-studio-lang')).toBe('zh');
  });

  it('auto-detects English on non-zh browsers and generates bilingual HTML quality reports', async () => {
    window.localStorage.removeItem('robodata-studio-lang');
    const prevLang = window.navigator.language;
    Object.defineProperty(window.navigator, 'language', { configurable: true, value: 'en-US' });
    try {
      render(<App />);
      expect(await screen.findByText('Import Dataset')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Switch language' })).toHaveTextContent('中文');

      const session = makeMockSession();
      const htmlEn = generateHtmlQualityReport(session, null, null, 'en');
      expect(htmlEn).toContain('RoboData Dataset Quality & Curation Report');
      expect(htmlEn).toContain('4D Embodied Data Health Scores');
      expect(htmlEn).not.toContain('RoboData 数据体检与清洗报告');

      const htmlZh = generateHtmlQualityReport(session, null, null, 'zh');
      expect(htmlZh).toContain('RoboData 数据体检与清洗报告');
      expect(htmlZh).toContain('四维具身数据健康评分');
    } finally {
      Object.defineProperty(window.navigator, 'language', { configurable: true, value: prevLang });
    }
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
    const jsonResp = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '1.5.0', rule_version: '1.0.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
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
    const jsonResp = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '1.6.0', rule_version: '1.0.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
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
    const jumpPill = await screen.findByRole('button', { name: /全程未触发夹爪开合/ });
    fireEvent.click(jumpPill);
    expect(await screen.findByRole('slider', { name: '视频智能彩色进度条' })).toBeInTheDocument();
  });

  it('validates TransformToolbox inputs, disables hardlink for ALOHA, and edits catalog tags & VLM badges', async () => {
    const base = { ...makeMockSession(), session_id: 'demo-session-v201' };
    const updatedTagCalls: Array<{ id: string; tags: string[] }> = [];
    const settingsPatches: Array<Record<string, unknown>> = [];
    const jsonResp = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.0.1', rule_version: '1.0.0', studio: 'v1', browse_enabled: true, initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/settings')) {
          if (init?.method === 'PATCH') {
            const body = JSON.parse(String(init.body || '{}')) as Record<string, unknown>;
            settingsPatches.push(body);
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

    // 1. Asset Library (via Toolbox dropdown): edit custom tag via PATCH /api/studio/catalog/{id}/tags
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

    // 2. VLM Assistant (via Toolbox dropdown): displays explicit mode badge & localized verdict
    fireEvent.click(screen.getByTestId('toolbox-trigger'));
    fireEvent.click(screen.getByTestId('toolbox-item-vlm'));
    fireEvent.click(await screen.findByRole('button', { name: /开始复核/ }));
    expect(await screen.findByText('离线运动学降级')).toBeInTheDocument();
    expect(screen.getByText(/失败 \(82%\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));

    // 3. Settings Modal (2-tier General / Advanced): clearing HF token sends ONLY { clear_hf_token: true }
    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    fireEvent.click(await screen.findByTestId('settings-tab-advanced'));
    fireEvent.click(await screen.findByRole('button', { name: '清除已存令牌' }));
    await waitFor(() => {
      expect(settingsPatches.length).toBe(1);
    });
    expect(settingsPatches[0]).toEqual({ clear_hf_token: true });
    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));

    // 4. Step 4 Export: selecting ALOHA disables hardlink, and unpaired resize width blocks export
    fireEvent.click(screen.getByRole('button', { name: /终检导出/ }));
    fireEvent.click(await screen.findByRole('button', { name: /更多高级设置/ }));
    fireEvent.click(screen.getByRole('button', { name: /ALOHA HDF5/ }));
    expect(screen.getByRole('button', { name: /极速硬链接/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /后处理变换工具箱/ }));
    const widthInput = screen.getByPlaceholderText('W');
    fireEvent.change(widthInput, { target: { value: '224' } });
    expect(await screen.findByText(/缩放宽度和高度必须同时填写或同时留空/)).toBeInTheDocument();
  });

  it('supports v2.3 hardware lag info banner, 2-choice recipe conflict guard, active custom rules disable, and desktop shortcut', async () => {
    const patches: Array<Record<string, unknown>> = [];
    let importedRecipe: unknown = null;
    let shortcutCalled = 0;

    const sessionWithV23 = makeMockSession();
    sessionWithV23.source_kind = 'local';
    sessionWithV23.episodes[2].metrics = {
      ...sessionWithV23.episodes[2].metrics,
      lag_frames: 3,
      lag_ms: 100,
      lag_flagged: false,
      lag_is_hardware_characteristic: true,
      suggested_lag_shift: 3,
    };
    sessionWithV23.episodes[2].issues = [
      {
        rule: 'state_action_lag',
        label: '控制滞后',
        severity: 'info',
        message: '检测到该机型固有 ~3 帧马达跟随延迟',
        frame_index: 0,
        timestamp: 0,
        evidence: {},
      },
    ];
    sessionWithV23.recipe_handoff = {
      has_sidecar: true,
      sidecar_path: '/tmp/demo/.robodata_recipe.json',
      source: 'conflict_pending',
      conflict: {
        sidecar_updated_at: '2026-12-11T10:00:00Z',
        local_updated_at: '2026-12-11T09:00:00Z',
        sidecar_recipe: {
          ...sessionWithV23.recipe,
          decisions: { '1': 'drop' },
        },
      },
    };

    const jsonResp = (data: unknown) =>
      Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ status: 'ok', version: '2.3.0', default_export_root: '/tmp/exports', browse_enabled: true });
        }
        if (url.endsWith('/api/studio/settings') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body || '{}')) as Record<string, unknown>;
          patches.push(body);
          return jsonResp({
            settings: {
              accel_mode: 'auto',
              video_preset: 'veryfast',
              video_crf: 23,
              default_export_dir: '',
              inspect_profile: 'balanced',
              default_min_frames: 16,
              idle_trim_sensitivity: 'normal',
              hf_endpoint: '',
              hf_token_set: false,
              hf_token_masked: '',
              default_ui_mode: 'simple',
              auto_save_html_report: true,
              auto_open_export_folder: false,
              custom_rules: { enabled: false, min_duration_s: null, max_duration_s: null, min_frames: null, max_frames: null, required_cameras: [], channel_bounds: [] },
              active_custom_rules_count: 0,
            },
            hardware: { os_family: 'windows', platform: 'win32', cpu_count: 8, available_mem_gb: 16, gpu_available: false, gpu_codec: null, gpu_reason_zh: '无', gpu_reason_en: 'None', multiprocess_eligible: true, multiprocess_reason_zh: '可用', multiprocess_reason_en: 'OK' },
            cache: { cache_root: '/tmp', total_mb: 0, items: [] },
          });
        }
        if (url.endsWith('/api/studio/settings')) {
          return jsonResp({
            settings: {
              accel_mode: 'auto',
              video_preset: 'veryfast',
              video_crf: 23,
              default_export_dir: '',
              inspect_profile: 'balanced',
              default_min_frames: 16,
              idle_trim_sensitivity: 'normal',
              hf_endpoint: '',
              hf_token_set: false,
              hf_token_masked: '',
              default_ui_mode: 'simple',
              auto_save_html_report: true,
              auto_open_export_folder: false,
              custom_rules: { enabled: true, min_duration_s: 3, max_duration_s: 15, min_frames: null, max_frames: null, required_cameras: ['top'], channel_bounds: [] },
              active_custom_rules_count: 2,
            },
            hardware: { os_family: 'windows', platform: 'win32', cpu_count: 8, available_mem_gb: 16, gpu_available: false, gpu_codec: null, gpu_reason_zh: '无', gpu_reason_en: 'None', multiprocess_eligible: true, multiprocess_reason_zh: '可用', multiprocess_reason_en: 'OK' },
            cache: { cache_root: '/tmp', total_mb: 0, items: [] },
          });
        }
        if (url.endsWith('/api/studio/open')) return jsonResp(sessionWithV23);
        if (url.endsWith('/recipe/import') && init?.method === 'POST') {
          const body = JSON.parse(String(init.body || '{}')) as { recipe: unknown };
          importedRecipe = body.recipe;
          return jsonResp({
            ...sessionWithV23,
            recipe: { ...sessionWithV23.recipe, decisions: { '1': 'drop' } },
            recipe_handoff: { has_sidecar: true, sidecar_path: '/tmp/demo/.robodata_recipe.json', source: 'imported', conflict: null },
          });
        }
        if (url.endsWith('/api/studio/desktop-shortcut') && init?.method === 'POST') {
          shortcutCalled += 1;
          return jsonResp({
            ok: true,
            os_family: 'windows',
            shortcut_path: 'C:/Users/Demo/Desktop/启动RoboData工作台.bat',
            launcher_path: 'C:/Users/Demo/Desktop/启动RoboData工作台.bat',
            desktop_dir: 'C:/Users/Demo/Desktop',
          });
        }
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(sessionWithV23, 1));
        if (url.endsWith(`/api/studio/sessions/${sessionWithV23.session_id}`)) return jsonResp(sessionWithV23);
        return jsonResp({});
      }),
    );

    render(<App />);
    // Active custom rules banner renders immediately when active_custom_rules_count > 0
    expect(await screen.findByTestId('active-custom-rules-banner')).toBeInTheDocument();

    // Open dataset -> shows blue hardware lag banner & 2-choice recipe conflict banner
    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));
    expect(await screen.findByTestId('hardware-lag-info-banner')).toBeInTheDocument();
    expect(screen.getByTestId('recipe-conflict-banner')).toBeInTheDocument();

    // Accept teammate's folder progress from conflict banner
    fireEvent.click(screen.getByTestId('conflict-use-sidecar'));
    await waitFor(() => {
      expect(importedRecipe).toBeTruthy();
    });

    // 1-click disable custom rules from top notice bar
    fireEvent.click(screen.getByTestId('disable-custom-rules-btn'));
    await waitFor(() => {
      expect(patches.length).toBe(1);
    });
    expect((patches[0].custom_rules as { enabled: boolean }).enabled).toBe(false);

    // Open Settings -> check Custom Rules tab comma input + malformed JSON safety & 1-click Desktop Shortcut
    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    const customTab = await screen.findByTestId('settings-tab-custom-rules');
    fireEvent.click(customTab);
    const camInput = await screen.findByTestId('custom-rule-required-cameras');
    fireEvent.focus(camInput);
    fireEvent.change(camInput, { target: { value: 'top, ' } });
    expect((camInput as HTMLInputElement).value).toBe('top, ');
    fireEvent.change(camInput, { target: { value: 'top, wrist' } });
    fireEvent.blur(camInput);
    expect((camInput as HTMLInputElement).value).toBe('top, wrist');

    fireEvent.click(screen.getByTestId('settings-tab-general'));
    fireEvent.click(screen.getByTestId('create-desktop-shortcut-btn'));
    expect(await screen.findByTestId('desktop-shortcut-feedback')).toHaveTextContent('启动RoboData工作台.bat');
    expect(shortcutCalled).toBe(1);
  });

  it('switches >6 channel banks in TimelinePlot for 14-DoF dual-arm ALOHA and translates diagnostics in EN with zero Chinese leak', async () => {
    const alohaChannels = [
      'left_waist',
      'left_shoulder',
      'left_elbow',
      'left_forearm_roll',
      'left_wrist_angle',
      'left_gripper',
      'right_waist',
      'right_shoulder',
      'right_elbow',
      'right_forearm_roll',
      'right_wrist_angle',
      'right_gripper',
      'base_linear_vel',
      'base_angular_vel',
    ];
    const alohaSession: StudioSessionSnapshot = {
      ...makeMockSession(),
      session_id: 'aloha-14d-session',
      feature_names: alohaChannels,
    };

    const jsonResp = (data: unknown) =>
      Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.0', rule_version: '1.0.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/open')) return jsonResp(alohaSession);
        if (url.includes('/episodes/')) {
          const epIdx = Number(url.split('/').pop()) || 1;
          const baseDetail = makeEpisodeDetail(alohaSession, epIdx);
          const series14 = alohaChannels.map((_, cIdx) =>
            Array.from({ length: baseDetail.row_count }, (__, fIdx) => Math.sin((fIdx + cIdx) / 10)),
          );
          return jsonResp({
            ...baseDetail,
            channel_names: alohaChannels,
            state_series: series14,
            action_series: series14,
          });
        }
        return jsonResp({});
      }),
    );

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /专业模式/ }));
    fireEvent.click(await screen.findByRole('button', { name: /一键体验内置坏片 Demo/ }));
    expect(await screen.findByText('Episode #001')).toBeInTheDocument();

    // Bank 0 (channels 1-6) shown initially
    expect(screen.getByTestId('channel-bank-0')).toHaveTextContent('通道 1–6');
    expect(screen.getByTestId('channel-bank-1')).toHaveTextContent('通道 7–12');
    expect(screen.getByTestId('channel-bank-2')).toHaveTextContent('通道 13–14');
    expect(screen.getByText('left_waist')).toBeInTheDocument();
    expect(screen.queryByText('right_waist')).not.toBeInTheDocument();

    // Switch to Bank 1 (channels 7-12)
    fireEvent.click(screen.getByTestId('channel-bank-1'));
    expect(await screen.findByText('right_waist')).toBeInTheDocument();
    expect(screen.queryByText('left_waist')).not.toBeInTheDocument();

    // Switch to Bank 2 (channels 13-14)
    fireEvent.click(screen.getByTestId('channel-bank-2'));
    expect(await screen.findByText('base_linear_vel')).toBeInTheDocument();
    expect(screen.getByText('base_angular_vel')).toBeInTheDocument();

    // Switch to English AFTER opening dataset -> rule labels, issue messages, fault tags & channel banks translate cleanly
    fireEvent.click(screen.getByRole('button', { name: '切换语言' }));
    expect(await screen.findByTestId('channel-bank-1')).toHaveTextContent('Ch 7–12');
    expect(screen.getByText('Single-frame signal spike')).toBeInTheDocument();
    expect(screen.getByText('action[2] spiked at frame 42')).toBeInTheDocument();
    expect(screen.getByText('Pick cube [Fault: Single-frame spike]')).toBeInTheDocument();
  });

  it('cancels SubtaskBar and CameraStage inline edits cleanly on Escape without saving, and allows LAN http:// VLM & negative decimal custom rules', async () => {
    const curationPatches: Array<Record<string, unknown>> = [];
    const settingsPatches: Array<Record<string, unknown>> = [];
    const base = { ...makeMockSession(), session_id: 'escape-cancel-session' };

    const jsonResp = (data: unknown) =>
      Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.0', rule_version: '1.0.0', studio: 'v1', browse_enabled: true, initial_open: null, default_export_root: '/tmp/exports' });
        }
        if (url.endsWith('/api/studio/open')) return jsonResp(base);
        if (url.includes('/episodes/')) return jsonResp(makeEpisodeDetail(base, 1));
        if (url.endsWith('/curation') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body || '{}')) as Record<string, unknown>;
          curationPatches.push(body);
          if (body.segments) {
            base.recipe.segments = body.segments as StudioSessionSnapshot['recipe']['segments'];
          }
          return jsonResp({ recipe: { ...base.recipe }, summary: { ...base.summary } });
        }
        if (url.endsWith('/api/studio/settings')) {
          if (init?.method === 'PATCH') {
            const body = JSON.parse(String(init.body || '{}')) as Record<string, unknown>;
            settingsPatches.push(body);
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
              hf_token_set: false,
              hf_token_masked: '',
              default_ui_mode: 'pro',
              auto_save_html_report: true,
              auto_open_export_folder: false,
              vlm_enabled: true,
              vlm_base_url: 'http://127.0.0.1:11434/v1',
              vlm_model: 'qwen2.5vl',
              custom_rules: { enabled: true, min_duration_s: null, max_duration_s: null, min_frames: null, max_frames: null, required_cameras: [], channel_bounds: [] },
            },
            hardware: { os_family: 'windows', platform: 'win32', cpu_count: 8, available_mem_gb: 16, gpu_available: false, gpu_codec: null, gpu_reason_zh: '无', gpu_reason_en: 'None', multiprocess_eligible: true, multiprocess_reason_zh: '可用', multiprocess_reason_en: 'OK' },
            cache: { cache_root: '/tmp', total_mb: 0, items: [] },
          });
        }
        if (url.endsWith(`/api/studio/sessions/${base.session_id}`)) return jsonResp(base);
        return jsonResp({});
      }),
    );

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /专业模式/ }));
    fireEvent.click(await screen.findByRole('button', { name: /一键体验内置坏片 Demo/ }));
    expect(await screen.findByText('Episode #001')).toBeInTheDocument();

    // 1. CameraStage inline task edit: typing + Escape cancels without sending task_overrides patch
    fireEvent.click(screen.getByTitle(/点击修改当前轨迹的任务语言指令/));
    const taskInput = await screen.findByRole('textbox', { name: /编辑当前轨迹任务指令/ });
    fireEvent.change(taskInput, { target: { value: 'discarded draft task' } });
    fireEvent.keyDown(taskInput, { key: 'Escape' });
    expect(curationPatches.length).toBe(0);
    expect(screen.queryByText('discarded draft task')).not.toBeInTheDocument();

    // 2. SubtaskBar edit: split with C, type draft, press Escape -> reverts without saving draft
    fireEvent.keyDown(window, { key: 'c' });
    await waitFor(() => {
      expect(curationPatches.length).toBe(1);
    });
    const subInput = await screen.findByRole('textbox', { name: '子任务 1 指令' });
    const originalSubTask = (subInput as HTMLInputElement).value;
    fireEvent.focus(subInput);
    fireEvent.change(subInput, { target: { value: 'accidental subtask edit' } });
    fireEvent.keyDown(subInput, { key: 'Escape' });
    expect((subInput as HTMLInputElement).value).toBe(originalSubTask);
    expect(curationPatches.length).toBe(1);

    // 3. Ctrl+Shift+Z does NOT trigger Undo
    fireEvent.keyDown(window, { key: 'Z', ctrlKey: true, shiftKey: true });
    expect(curationPatches.length).toBe(1);

    // 4. SettingsModal allows LAN RFC1918 http:// VLM URL, negative decimal custom bounds, and strips empty bound rows
    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    fireEvent.click(await screen.findByTestId('settings-tab-advanced'));
    const vlmUrlInput = screen.getByPlaceholderText(/11434/);
    fireEvent.change(vlmUrlInput, { target: { value: 'http://192.168.10.42:8000/v1' } });

    fireEvent.click(screen.getByTestId('settings-tab-custom-rules'));
    fireEvent.click(screen.getByTestId('custom-rule-add-bound'));
    fireEvent.click(screen.getByTestId('custom-rule-add-bound'));
    const minInputs = screen.getAllByPlaceholderText('下限');
    const maxInputs = screen.getAllByPlaceholderText('上限');
    const chanInputs = screen.getAllByPlaceholderText(/关节名或序号/);

    // Type negative decimal smoothly in row 0
    fireEvent.focus(minInputs[0]);
    fireEvent.change(minInputs[0], { target: { value: '-' } });
    expect((minInputs[0] as HTMLInputElement).value).toBe('-');
    fireEvent.change(minInputs[0], { target: { value: '-3.14' } });
    fireEvent.blur(minInputs[0]);

    // Clear row 1 completely ({ channel: '', min: null, max: null }) -> should be stripped on save
    fireEvent.change(chanInputs[1], { target: { value: '' } });
    fireEvent.change(minInputs[1], { target: { value: '' } });
    fireEvent.change(maxInputs[1], { target: { value: '' } });

    fireEvent.click(screen.getByRole('button', { name: '保存设置' }));
    await waitFor(() => {
      expect(settingsPatches.length).toBe(1);
    });
    expect(settingsPatches[0].vlm_base_url).toBe('http://192.168.10.42:8000/v1');
    const savedRules = settingsPatches[0].custom_rules as { channel_bounds: Array<{ channel: string; min: number | null; max: number | null }> };
    expect(savedRules.channel_bounds).toHaveLength(1);
    expect(savedRules.channel_bounds[0].min).toBe(-3.14);
  });
});
