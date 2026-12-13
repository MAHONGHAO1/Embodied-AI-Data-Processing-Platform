import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  // Catch-all route registered FIRST so Playwright LIFO matching lets test-specific routes override it,
  // while preventing any unmocked /api/studio/* request from hitting Vite's :8765 proxy (0 ECONNREFUSED).
  await page.route('**/api/studio/**', async (route) => {
    const url = route.request().url();
    if (url.endsWith('/api/studio/health')) {
      await route.fulfill({
        json: {
          ok: true,
          version: '2.4.0',
          rule_version: '1.0.0',
          studio: 'v1',
          browse_enabled: true,
          initial_open: null,
          default_export_root: '/tmp/exports',
        },
      });
      return;
    }
    if (url.endsWith('/api/studio/settings')) {
      await route.fulfill({
        json: {
          settings: {
            accel_mode: 'auto',
            video_preset: 'veryfast',
            video_crf: 23,
            default_export_dir: '',
            effective_export_root: '/tmp/exports',
            inspect_profile: 'balanced',
            robot_profile: 'auto',
            default_min_frames: 16,
            idle_trim_sensitivity: 'normal',
            hf_endpoint: '',
            hf_token_set: false,
            hf_token_masked: '',
            default_ui_mode: 'simple',
            auto_save_html_report: true,
            auto_open_export_folder: false,
            vlm_enabled: false,
            vlm_base_url: 'http://127.0.0.1:11434/v1',
            vlm_model: 'qwen2.5vl',
            vlm_api_key_set: false,
            vlm_api_key_masked: '',
            custom_rules: {
              enabled: false,
              min_duration_s: null,
              max_duration_s: null,
              min_frames: null,
              max_frames: null,
              required_cameras: [],
              channel_bounds: [],
            },
            active_custom_rules_count: 0,
          },
          hardware: {
            os_family: 'linux',
            platform: 'Linux',
            cpu_count: 8,
            available_mem_gb: 16,
            gpu_available: false,
            gpu_codec: null,
            gpu_reason_zh: '无独显',
            gpu_reason_en: 'No GPU',
            multiprocess_eligible: true,
            multiprocess_reason_zh: '可用',
            multiprocess_reason_en: 'Eligible',
          },
          cache: { cache_root: '/tmp/cache', total_mb: 0, items: [] },
        },
      });
      return;
    }
    if (url.endsWith('/api/studio/robot-profiles')) {
      await route.fulfill({
        json: {
          profiles: [
            { id: 'auto', name_zh: '自动', name_en: 'Auto', description_zh: '', description_en: '', dof: null, units: 'auto' },
          ],
        },
      });
      return;
    }
    if (url.endsWith('/api/studio/recent')) {
      await route.fulfill({ json: { items: [] } });
      return;
    }
    if (url.endsWith('/api/studio/open-progress')) {
      await route.fulfill({ json: { active: false, stage: 'idle', completed: 0, total: 0, detail: '' } });
      return;
    }
    if (url.endsWith('/insights')) {
      await route.fulfill({
        json: {
          active_episodes: 2,
          total_episodes: 2,
          diversity_score: 100,
          status: 'good',
          elapsed_ms: 1.0,
          alerts: [],
          task_balance: { unique_tasks: 1, imbalance_ratio: 1.0, imbalance_flagged: false, tasks: [] },
          duration_stats: { min_s: 4.5, p50_s: 5.75, p95_s: 6.88, max_s: 7.0, cv: 0.21 },
          channel_coverage: { source_field: 'action', total_samples: 230, constant_channels: 0, squeezed_channels: 0, channels: [] },
          duplicate_clusters: { checked_episodes: 2, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
        },
      });
      return;
    }
    if (url.endsWith('/export-progress')) {
      await route.fulfill({
        json: { active: false, stage: 'idle', completed: 0, total: 0, completed_frames: 0, total_frames: 0, fps: 0, eta_seconds: 0, detail: '' },
      });
      return;
    }
    if (url.endsWith('/events')) {
      await route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
      return;
    }
    if (url.includes('/videos/')) {
      await route.fulfill({ status: 200, contentType: 'video/mp4', body: '' });
      return;
    }
    if (url.includes('/frames/')) {
      await route.fulfill({ status: 200, contentType: 'image/jpeg', body: Buffer.from([0xff, 0xd8, 0xff, 0xd9]) });
      return;
    }
    await route.fulfill({ json: { ok: true } });
  });
});

const mockSession = {
  status: 'ready',
  session_id: 'e2e-demo-1',
  label: 'SO-100 内置坏片演示集 (12 条)',
  source_kind: 'demo',
  root_path: '/tmp/demo',
  repo_or_path: '/tmp/demo',
  format_version: 'v3.0',
  media_kind: 'video',
  robot: 'SO-100 Studio Demo',
  fps: 20,
  cameras: ['observation.images.cam_high', 'observation.images.cam_wrist'],
  feature_names: ['shoulder_pan', 'shoulder_lift', 'elbow_flex', 'wrist_flex', 'wrist_roll', 'gripper'],
  stage1_ms: 88.2,
  deep_scan: { status: 'completed', completed: 2, total: 2, elapsed_ms: 420 },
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
          message: 'action[2] 在第 42 帧突变',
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
        jerk_reversal_rate: 0.04,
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
          message: '建议裁剪至 [45, 104]',
          frame_index: 45,
          timestamp: 2.25,
          evidence: {},
        },
      ],
      metrics: {
        idle_head_frames: 47,
        idle_tail_frames: 37,
        idle_ratio: 0.6,
        suggested_trim_in: 45,
        suggested_trim_out: 104,
        head_tail_idle_flagged: true,
        jerk_index: 0.12,
        jerk_reversal_rate: 0.02,
        jerk_peak_frames: [],
        high_action_jerk_flagged: false,
        gripper_reversals: 2,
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
    session_id: 'e2e-demo-1',
    source_root: '/tmp/demo',
    updated_at: null,
    decisions: {} as Record<string, string>,
    trims: {} as Record<string, [number, number]>,
  },
  summary: {
    episodes_before: 2,
    episodes_after: 2,
    dropped_count: 0,
    dropped_indices: [] as number[],
    trimmed_episodes: 0,
    trimmed_frames: 0,
    frames_before: 230,
    frames_after: 230,
    removed_frames: 0,
    frame_savings_pct: 0,
    avg_score_before: 71.5,
    avg_score_after: 71.5,
    score_delta: 0,
    hard_errors_before: 1,
    hard_errors_after: 1,
    lerobot_edit_command: '# 当前未标记整条剔除的轨迹',
  },
};

test('Studio opens built-in demo, runs keyboard drop & auto-trim, and shows Before/After export card', async ({ page }) => {
  const decisions: Record<string, string> = {};
  const trims: Record<string, [number, number]> = {};

  await page.route('**/api/studio/health', (route) =>
    route.fulfill({
      json: {
        ok: true,
        version: '1.0.0',
        rule_version: '1.0.0',
        studio: 'v1',
        initial_open: null,
        default_export_root: '/tmp/exports',
      },
    }),
  );
  await page.route('**/api/studio/open', (route) => route.fulfill({ json: mockSession }));
  await page.route('**/api/studio/sessions/e2e-demo-1/insights', (route) =>
    route.fulfill({
      json: {
        active_episodes: 2,
        total_episodes: 2,
        diversity_score: 100,
        status: 'good',
        elapsed_ms: 3.1,
        alerts: [],
        task_balance: {
          unique_tasks: 1,
          imbalance_ratio: 1.0,
          imbalance_flagged: false,
          tasks: [{ task: 'Pick cube', episodes: 2, frames: 230, pct: 100 }],
        },
        duration_stats: { min_s: 4.5, p50_s: 5.75, p95_s: 6.88, max_s: 7.0, cv: 0.21 },
        channel_coverage: {
          source_field: 'action',
          total_samples: 230,
          constant_channels: 0,
          squeezed_channels: 0,
          channels: [
            {
              index: 0,
              name: 'shoulder_pan',
              min: -1,
              q01: -0.95,
              q50: 0,
              q99: 0.95,
              max: 1,
              std: 0.5,
              tail_outlier_ratio: 0.05,
              is_constant: false,
              outlier_squeezed: false,
              bins: [30, 50, 70, 90, 100, 90, 80, 70, 60, 50, 40, 30],
            },
          ],
        },
        duplicate_clusters: {
          checked_episodes: 2,
          capped: false,
          exact_cluster_count: 0,
          near_cluster_count: 0,
          duplicate_episode_count: 0,
          redundant_episode_indices: [],
          clusters: [],
        },
      },
    }),
  );
  await page.route('**/api/studio/sessions/e2e-demo-1/episodes/*', async (route) => {
    const epIdx = Number(route.request().url().split('/').pop());
    const ep = mockSession.episodes.find((e) => e.episode_index === epIdx) ?? mockSession.episodes[0];
    await route.fulfill({
      json: {
        ...ep,
        decision: decisions[String(epIdx)] ?? 'unreviewed',
        trim: trims[String(epIdx)] ?? null,
        channel_names: mockSession.feature_names,
        timestamps: Array.from({ length: ep.row_count }, (_, i) => i / 20),
        frame_indices: Array.from({ length: ep.row_count }, (_, i) => i),
        state_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        action_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        cameras: [
          {
            name: 'observation.images.cam_high',
            short_name: 'cam_high',
            media_kind: 'video',
            url: `/api/studio/sessions/e2e-demo-1/videos/${epIdx}/observation.images.cam_high`,
            segment_start: 0,
            segment_end: ep.duration_s,
            width: 256,
            height: 160,
            fps: 20,
            codec: 'h264',
            missing: false,
          },
        ],
      },
    });
  });
  await page.route('**/api/studio/sessions/e2e-demo-1/videos/**', (route) =>
    route.fulfill({ status: 200, contentType: 'video/mp4', body: '' }),
  );
  await page.route('**/api/studio/sessions/e2e-demo-1/curation', async (route) => {
    const body = route.request().postDataJSON();
    if (body.decisions) Object.assign(decisions, body.decisions);
    if (body.trims) Object.assign(trims, body.trims);
    const dropped = Object.values(decisions).filter((v) => v === 'drop').length;
    await route.fulfill({
      json: {
        recipe: { ...mockSession.recipe, decisions: { ...decisions }, trims: { ...trims } },
        summary: {
          ...mockSession.summary,
          dropped_count: dropped,
          episodes_after: 2 - dropped,
          trimmed_episodes: Object.keys(trims).length,
          trimmed_frames: Object.keys(trims).length ? 80 : 0,
          avg_score_after: 93.0,
          score_delta: 21.5,
        },
      },
    });
  });

  await page.goto('/');
  await page.getByRole('button', { name: /专业模式/ }).click();
  await expect(page.getByRole('heading', { name: /RoboData Studio/ })).toBeVisible();
  await page.getByRole('button', { name: /一键体验内置坏片 Demo/ }).click();

  await expect(page.getByText('Episode #001')).toBeVisible();
  await page.keyboard.press('x');
  await expect(page.getByText('Episode #003')).toBeVisible();
  await page.keyboard.press('a');
  await expect(page.getByText('裁剪 [45–104] (60f)')).toBeVisible();

  await page.getByRole('button', { name: /导出干净数据集/ }).click();
  await expect(page.getByText(/清洗前后对比战报/)).toBeVisible();
  await expect(page.getByText(/极速逻辑导出/)).toBeVisible();
});

test('Studio opens 3-second ROS 2 MCAP Topic MappingModal and renders lazy JPEG stream', async ({ page }) => {
  let openCalls = 0;
  await page.route('**/api/studio/health', (route) =>
    route.fulfill({
      json: {
        ok: true,
        version: '1.0.0',
        rule_version: '1.0.0',
        studio: 'v1',
        initial_open: null,
        default_export_root: '/tmp/exports',
      },
    }),
  );
  await page.route('**/api/studio/open', async (route) => {
    openCalls += 1;
    if (openCalls === 1) {
      await route.fulfill({
        json: {
          status: 'needs_mapping',
          path: '/tmp/custom.mcap',
          probe: {
            format_kind: 'mcap',
            layout: 'mcap_single',
            preset: 'custom_mcap',
            episode_count: 1,
            confident: false,
            numeric_candidates: [
              { key: '/xarm/read', schema: 'sensor_msgs/msg/JointState', length: 65 },
              { key: '/xarm/write', schema: 'sensor_msgs/msg/JointState', length: 65 },
            ],
            image_candidates: [
              { key: '/eye/compressed', schema: 'sensor_msgs/msg/CompressedImage', length: 65, compressed: true },
            ],
            suggested_mapping: {
              state_key: '/xarm/read',
              action_key: '/xarm/write',
              camera_keys: ['/eye/compressed'],
              fps: 20,
            },
          },
        },
      });
      return;
    }
    await route.fulfill({
      json: {
        ...mockSession,
        session_id: 'e2e-mcap-1',
        label: 'custom.mcap',
        format_version: 'ROS 2 MCAP (native)',
        media_kind: 'frames',
      },
    });
  });
  await page.route('**/api/studio/sessions/e2e-mcap-1/episodes/*', (route) =>
    route.fulfill({
      json: {
        ...mockSession.episodes[1],
        episode_index: 0,
        decision: 'unreviewed',
        trim: null,
        channel_names: mockSession.feature_names,
        timestamps: Array.from({ length: 140 }, (_, i) => i / 20),
        frame_indices: Array.from({ length: 140 }, (_, i) => i),
        state_series: [Array.from({ length: 140 }, (_, i) => Math.sin(i / 10))],
        action_series: [Array.from({ length: 140 }, (_, i) => Math.sin(i / 10))],
        cameras: [
          {
            name: 'observation.images.eye',
            short_name: 'eye',
            media_kind: 'frames',
            url: '/api/studio/sessions/e2e-mcap-1/frames/0/observation.images.eye',
            segment_start: 0,
            segment_end: null,
            width: 96,
            height: 64,
            fps: 20,
            codec: 'jpeg',
            missing: false,
          },
        ],
      },
    }),
  );
  await page.route('**/api/studio/sessions/e2e-mcap-1/frames/**', (route) =>
    route.fulfill({ status: 200, contentType: 'image/jpeg', body: Buffer.from([0xff, 0xd8, 0xff, 0xd9]) }),
  );

  await page.goto('/');
  await page.getByPlaceholder(/选择文件夹/).fill('/tmp/custom.mcap');
  await page.getByRole('button', { name: /开始自动体检/ }).click();

  await expect(page.getByText(/ROS 2 MCAP Topic 映射确认/)).toBeVisible();
  await page.getByRole('button', { name: /确认映射并秒开/ }).click();
  await page.getByRole('button', { name: /看视频人工抽查/ }).click();
  await expect(page.getByText('JPEG 懒流')).toBeVisible();
});

test('Studio v1.1 supports C-key subtask split, inline task relabel, dual-mode export & MergeModal', async ({ page }) => {
  const segments: Record<string, Array<{ start: number; end: number; task: string }>> = {};
  const taskOverrides: Record<string, string> = {};

  await page.route('**/api/studio/health', (route) =>
    route.fulfill({
      json: {
        ok: true,
        version: '1.1.0',
        rule_version: '1.0.0',
        studio: 'v1',
        initial_open: null,
        default_export_root: '/tmp/exports',
      },
    }),
  );
  await page.route('**/api/studio/open', (route) => route.fulfill({ json: mockSession }));
  await page.route('**/api/studio/sessions/e2e-demo-1/insights', (route) =>
    route.fulfill({
      json: {
        active_episodes: 2,
        total_episodes: 2,
        diversity_score: 100,
        status: 'good',
        elapsed_ms: 3.1,
        alerts: [],
        task_balance: {
          unique_tasks: 1,
          imbalance_ratio: 1.0,
          imbalance_flagged: false,
          tasks: [{ task: 'Pick cube', episodes: 2, frames: 230, pct: 100 }],
        },
        duration_stats: { min_s: 4.5, p50_s: 5.75, p95_s: 6.88, max_s: 7.0, cv: 0.21 },
        channel_coverage: {
          source_field: 'action',
          total_samples: 230,
          constant_channels: 0,
          squeezed_channels: 0,
          channels: [
            {
              index: 0,
              name: 'shoulder_pan',
              min: -1,
              q01: -0.95,
              q50: 0,
              q99: 0.95,
              max: 1,
              std: 0.5,
              tail_outlier_ratio: 0.05,
              is_constant: false,
              outlier_squeezed: false,
              bins: [30, 50, 70, 90, 100, 90, 80, 70, 60, 50, 40, 30],
            },
          ],
        },
        duplicate_clusters: {
          checked_episodes: 2,
          capped: false,
          exact_cluster_count: 0,
          near_cluster_count: 0,
          duplicate_episode_count: 0,
          redundant_episode_indices: [],
          clusters: [],
        },
      },
    }),
  );
  await page.route('**/api/studio/sessions/e2e-demo-1/episodes/*', async (route) => {
    const epIdx = Number(route.request().url().split('/').pop());
    const ep = mockSession.episodes.find((e) => e.episode_index === epIdx) ?? mockSession.episodes[0];
    await route.fulfill({
      json: {
        ...ep,
        decision: 'unreviewed',
        trim: null,
        channel_names: mockSession.feature_names,
        timestamps: Array.from({ length: ep.row_count }, (_, i) => i / 20),
        frame_indices: Array.from({ length: ep.row_count }, (_, i) => i),
        state_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        action_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        cameras: [],
      },
    });
  });
  await page.route('**/api/studio/sessions/e2e-demo-1/curation', async (route) => {
    const body = route.request().postDataJSON();
    if (body.segments) Object.assign(segments, body.segments);
    if (body.task_overrides) Object.assign(taskOverrides, body.task_overrides);
    const segTotal = Object.values(segments).reduce((acc, s) => acc + (s?.length ?? 0), 0);
    await route.fulfill({
      json: {
        recipe: {
          ...mockSession.recipe,
          segments: { ...segments },
          task_overrides: { ...taskOverrides },
        },
        summary: {
          ...mockSession.summary,
          segmented_episodes: Object.keys(segments).length,
          subtask_segments_total: segTotal,
          exported_episodes_split: 2 + Math.max(0, segTotal - Object.keys(segments).length),
          relabeled_episodes: Object.keys(taskOverrides).length,
        },
      },
    });
  });
  await page.route('**/api/studio/merge/probe', (route) =>
    route.fulfill({
      json: {
        can_merge: true,
        blocking_errors: [],
        warnings: ['检测到跨源集视频 time_base/编码异构'],
        canonical_fps: 20,
        canonical_state_dim: 6,
        canonical_action_dim: 6,
        canonical_cameras: ['observation.images.cam_high'],
        suggested_camera_remaps: { '1': { 'observation.images.cam_top': 'observation.images.cam_high' } },
        time_base_heterogeneous: true,
        time_bases_seen: ['1/15360', '1/90000'],
        codecs_seen: ['h264'],
        total_episodes: 4,
        total_frames: 200,
        sources: [
          {
            path: '/tmp/day1',
            name: 'day1',
            codebase_version: 'v3.0',
            robot_type: 'so100',
            fps: 20,
            total_episodes: 2,
            total_frames: 100,
            state_dim: 6,
            action_dim: 6,
            cameras: ['observation.images.cam_high'],
            camera_details: {},
            tasks_sample: [],
          },
          {
            path: '/tmp/day2',
            name: 'day2',
            codebase_version: 'v3.0',
            robot_type: 'so100',
            fps: 20,
            total_episodes: 2,
            total_frames: 100,
            state_dim: 6,
            action_dim: 6,
            cameras: ['observation.images.cam_top'],
            camera_details: {},
            tasks_sample: [],
          },
        ],
      },
    }),
  );

  await page.goto('/');
  await page.getByRole('button', { name: /专业模式/ }).click();
  await page.getByRole('button', { name: /一键体验内置坏片 Demo/ }).click();
  await expect(page.getByText('Episode #001')).toBeVisible();

  // Ctrl+C must NOT trigger C-key subtask split (modifier guard!)
  await page.keyboard.press('Control+c');
  await expect(page.getByText(/子任务切段/)).toHaveCount(0);

  // Split episode #001 into 2 subtask segments using bare C key
  await page.keyboard.press('c');
  await expect(page.getByText(/子任务切段 \(2 段\)/)).toBeVisible();

  // Rapid typing with spaces inside SubtaskBar input must NOT garble text
  const subInput = page.getByLabel('子任务 1 指令');
  await subInput.click();
  await subInput.fill('');
  await page.keyboard.type('reach target fast', { delay: 15 });
  await page.keyboard.press('Enter');
  await expect(subInput).toHaveValue('reach target fast');

  // Open ExportModal and verify subtask dual-mode toggle + min_frames guardrail are visible
  await page.getByRole('button', { name: /导出干净数据集/ }).click();
  await expect(page.getByRole('button', { name: /拆成独立子轨迹/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /保留连续长轨迹按帧写 task_index/ })).toBeVisible();
  await page.getByRole('button', { name: '关闭', exact: true }).click();

  // Open Multi-Dataset MergeModal via Toolbox dropdown and run preflight probe
  await page.getByTestId('toolbox-trigger').click();
  await page.getByTestId('toolbox-item-merge').click();
  await expect(page.getByText(/多批次安全合并为标准 LeRobot v3.0/)).toBeVisible();
  await page.getByPlaceholder(/基准数据集目录路径/).fill('/tmp/day1');
  await page.getByPlaceholder(/第 2 个待合并数据集目录路径/).fill('/tmp/day2');
  await page.getByRole('button', { name: /预检 FPS/ }).click();
  await expect(page.getByText(/可安全合并/)).toBeVisible();
  await expect(page.getByText(/相机映射对齐/)).toBeVisible();
});

test('Studio v1.3 defaults to light 4-step guided pipeline with 17-rule board, smart scrubber & deliverable checklist', async ({ page }) => {
  await page.route('**/api/studio/health', (route) =>
    route.fulfill({
      json: {
        ok: true,
        version: '1.3.0',
        rule_version: '1.0.0',
        studio: 'v1',
        initial_open: null,
        default_export_root: '/tmp/exports',
      },
    }),
  );
  await page.route('**/api/studio/recent', (route) => route.fulfill({ json: { items: [] } }));
  await page.route('**/api/studio/open', (route) => route.fulfill({ json: mockSession }));
  await page.route('**/api/studio/sessions/e2e-demo-1/insights', (route) =>
    route.fulfill({
      json: {
        active_episodes: 2,
        total_episodes: 2,
        diversity_score: 100,
        status: 'good',
        elapsed_ms: 3.1,
        alerts: [],
        task_balance: {
          unique_tasks: 1,
          imbalance_ratio: 1.0,
          imbalance_flagged: false,
          tasks: [{ task: 'Pick cube', episodes: 2, frames: 230, pct: 100 }],
        },
        duration_stats: { min_s: 4.5, p50_s: 5.75, p95_s: 6.88, max_s: 7.0, cv: 0.21 },
        channel_coverage: {
          source_field: 'action',
          total_samples: 230,
          constant_channels: 0,
          squeezed_channels: 0,
          channels: [
            {
              index: 0,
              name: 'shoulder_pan',
              min: -1,
              q01: -0.95,
              q50: 0,
              q99: 0.95,
              max: 1,
              std: 0.5,
              tail_outlier_ratio: 0.05,
              is_constant: false,
              outlier_squeezed: false,
              bins: [30, 50, 70, 90, 100, 90, 80, 70, 60, 50, 40, 30],
            },
          ],
        },
        duplicate_clusters: {
          checked_episodes: 2,
          capped: false,
          exact_cluster_count: 0,
          near_cluster_count: 0,
          duplicate_episode_count: 0,
          redundant_episode_indices: [],
          clusters: [],
        },
      },
    }),
  );
  await page.route('**/api/studio/sessions/e2e-demo-1/episodes/*', async (route) => {
    const epIdx = Number(route.request().url().split('/').pop());
    const ep = mockSession.episodes.find((e) => e.episode_index === epIdx) ?? mockSession.episodes[0];
    await route.fulfill({
      json: {
        ...ep,
        decision: 'unreviewed',
        trim: null,
        channel_names: mockSession.feature_names,
        timestamps: Array.from({ length: ep.row_count }, (_, i) => i / 20),
        frame_indices: Array.from({ length: ep.row_count }, (_, i) => i),
        state_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        action_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
        cameras: [],
      },
    });
  });
  await page.route('**/api/studio/sessions/e2e-demo-1/curation', async (route) => {
    const body = route.request().postDataJSON();
    await route.fulfill({
      json: {
        recipe: { ...mockSession.recipe, decisions: body.decisions ?? {}, trims: body.trims ?? {} },
        summary: {
          ...mockSession.summary,
          dropped_count: 1,
          episodes_after: 1,
          trimmed_episodes: 1,
          avg_score_after: 96.0,
          score_delta: 24.5,
        },
      },
    });
  });

  await page.goto('/');
  await expect(page.locator('html')).not.toHaveClass(/dark/);
  await page.getByRole('button', { name: /一键体验演示数据/ }).click();

  // Step 2: Health Overview with 3 dimensions + 17-rule board + histogram + Layer-4 insights
  await expect(page.getByText('四维具身数据健康评分')).toBeVisible();
  await expect(page.getByText('23 项具身质检规则实时状态')).toBeVisible();
  await expect(page.getByText('质量分分布')).toBeVisible();
  await expect(page.getByText('数据集分布洞察')).toBeVisible();
  await expect(page.getByText('未发现重复或高度雷同轨迹')).toBeVisible();

  await page.getByRole('button', { name: /一键自动修好/ }).click();
  await expect(page.getByRole('button', { name: /已自动修好/ })).toBeVisible();

  // Video Review -> Smart Color Scrubber
  await page.getByRole('button', { name: /看视频人工抽查/ }).click();
  await expect(page.getByRole('slider', { name: '视频智能彩色进度条' })).toBeVisible();

  // Step 3 -> Skip -> Step 4 Deliverable Checklist
  await page.getByRole('button', { name: /下一步：标注与切段/ }).click();
  await page.getByRole('button', { name: /无需修改，直接去导出/ }).click();
  await expect(page.getByText('LeRobot v3.0 交付包结构')).toBeVisible();
});

test.describe('Overseas en-US browser auto-locale', () => {
  test.use({ locale: 'en-US' });

  test('boots directly in English on en-US browser without manual language toggle', async ({ page }) => {
    await page.route('**/api/studio/health', (route) =>
      route.fulfill({
        json: {
          ok: true,
          version: '1.5.0',
          rule_version: '1.0.0',
          studio: 'v1',
          initial_open: null,
          default_export_root: '/tmp/exports',
        },
      }),
    );
    await page.route('**/api/studio/recent', (route) => route.fulfill({ json: { items: [] } }));
    await page.route('**/api/studio/open-progress', (route) =>
      route.fulfill({ json: { active: false, stage: 'idle', completed: 0, total: 0, detail: '' } }),
    );
    await page.route('**/api/studio/open', (route) => route.fulfill({ json: mockSession }));
    await page.route('**/api/studio/sessions/e2e-demo-1/insights', (route) =>
      route.fulfill({
        json: {
          active_episodes: 2,
          total_episodes: 2,
          diversity_score: 100,
          status: 'good',
          elapsed_ms: 2.0,
          alerts: [],
          task_balance: { unique_tasks: 1, imbalance_ratio: 1, imbalance_flagged: false, tasks: [] },
          duration_stats: { min_s: 4.5, p50_s: 5.75, p95_s: 6.88, max_s: 7.0, cv: 0.21 },
          channel_coverage: { source_field: 'action', total_samples: 230, constant_channels: 0, squeezed_channels: 0, channels: [] },
          duplicate_clusters: { checked_episodes: 2, capped: false, exact_cluster_count: 0, near_cluster_count: 0, duplicate_episode_count: 0, redundant_episode_indices: [], clusters: [] },
        },
      }),
    );
    await page.route('**/api/studio/sessions/e2e-demo-1/episodes/*', async (route) => {
      const epIdx = Number(route.request().url().split('/').pop());
      const ep = mockSession.episodes.find((e) => e.episode_index === epIdx) ?? mockSession.episodes[0];
      await route.fulfill({
        json: {
          ...ep,
          decision: 'unreviewed',
          trim: null,
          channel_names: mockSession.feature_names,
          timestamps: Array.from({ length: ep.row_count }, (_, i) => i / 20),
          frame_indices: Array.from({ length: ep.row_count }, (_, i) => i),
          state_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
          action_series: [Array.from({ length: ep.row_count }, (_, i) => Math.sin(i / 10))],
          cameras: [],
        },
      });
    });

    await page.goto('/');
    await expect(page.getByText('Import Dataset')).toBeVisible();
    await page.getByRole('button', { name: /Try Built-in SO-101 Demo/i }).click();

    await expect(page.getByText('4D Embodied Quality Score')).toBeVisible();
    await expect(page.getByText('23 Embodied QC Checks Live Board')).toBeVisible();
    await expect(page.getByText('Dataset Distribution Insights')).toBeVisible();

    await page.getByRole('button', { name: /Inspect Video/i }).click();
    await expect(page.getByRole('slider', { name: 'Smart timeline scrubber' })).toBeVisible();

    await page.getByRole('button', { name: /Next: Annotate & Split/i }).click();
    await page.getByRole('button', { name: /Skip & Export/i }).click();
    await expect(page.getByText('Post-Processing Pipeline Summary')).toBeVisible();
  });
});
