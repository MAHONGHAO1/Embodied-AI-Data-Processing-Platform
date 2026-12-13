import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { resetStudioQueryCache } from './App';
import { jsonResp, makeEpisodeDetail, makeMockSession } from './__tests__/testFixtures';
import type { StudioSessionSnapshot } from './studio/types';

describe('RoboData Studio v2.3–v2.4 Team Rules, High-DoF Banks & Inline Safety', () => {
  beforeEach(() => {
    resetStudioQueryCache();
    window.localStorage.clear();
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

    const baseHw = {
      os_family: 'windows' as const,
      platform: 'win32',
      cpu_count: 8,
      available_mem_gb: 16,
      gpu_available: false,
      gpu_codec: null,
      gpu_reason_zh: '无',
      gpu_reason_en: 'None',
      multiprocess_eligible: true,
      multiprocess_reason_zh: '可用',
      multiprocess_reason_en: 'OK',
    };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ status: 'ok', version: '2.4.1', default_export_root: '/tmp/exports', browse_enabled: true });
        }
        if (url.endsWith('/api/studio/settings') && init?.method === 'PATCH') {
          patches.push(JSON.parse(String(init.body || '{}')) as Record<string, unknown>);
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
            hardware: baseHw,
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
            hardware: baseHw,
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
    expect(await screen.findByTestId('active-custom-rules-banner')).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));
    expect(await screen.findByTestId('hardware-lag-info-banner')).toBeInTheDocument();
    expect(screen.getByTestId('recipe-conflict-banner')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('conflict-use-sidecar'));
    await waitFor(() => {
      expect(importedRecipe).toBeTruthy();
    });

    fireEvent.click(screen.getByTestId('disable-custom-rules-btn'));
    await waitFor(() => {
      expect(patches.length).toBe(1);
    });
    expect((patches[0].custom_rules as { enabled: boolean }).enabled).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    fireEvent.click(await screen.findByTestId('settings-tab-custom-rules'));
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
      'left_waist', 'left_shoulder', 'left_elbow', 'left_forearm_roll', 'left_wrist_angle', 'left_gripper',
      'right_waist', 'right_shoulder', 'right_elbow', 'right_forearm_roll', 'right_wrist_angle', 'right_gripper',
      'base_linear_vel', 'base_angular_vel',
    ];
    const alohaSession: StudioSessionSnapshot = {
      ...makeMockSession(),
      session_id: 'aloha-14d-session',
      feature_names: alohaChannels,
    };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', initial_open: null, default_export_root: '/tmp/exports' });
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

    expect(screen.getByTestId('channel-bank-0')).toHaveTextContent('通道 1–6');
    expect(screen.getByTestId('channel-bank-1')).toHaveTextContent('通道 7–12');
    expect(screen.getByTestId('channel-bank-2')).toHaveTextContent('通道 13–14');
    expect(screen.getByText('left_waist')).toBeInTheDocument();
    expect(screen.queryByText('right_waist')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('channel-bank-1'));
    expect(await screen.findByText('right_waist')).toBeInTheDocument();
    expect(screen.queryByText('left_waist')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('channel-bank-2'));
    expect(await screen.findByText('base_linear_vel')).toBeInTheDocument();
    expect(screen.getByText('base_angular_vel')).toBeInTheDocument();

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

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({ ok: true, version: '2.4.1', rule_version: '2.4.0', studio: 'v1', browse_enabled: true, initial_open: null, default_export_root: '/tmp/exports' });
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

    fireEvent.click(screen.getByTitle(/点击修改当前轨迹的任务语言指令/));
    const taskInput = await screen.findByRole('textbox', { name: /编辑当前轨迹任务指令/ });
    fireEvent.change(taskInput, { target: { value: 'discarded draft task' } });
    fireEvent.keyDown(taskInput, { key: 'Escape' });
    expect(curationPatches.length).toBe(0);
    expect(screen.queryByText('discarded draft task')).not.toBeInTheDocument();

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

    fireEvent.keyDown(window, { key: 'Z', ctrlKey: true, shiftKey: true });
    expect(curationPatches.length).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: '全局设置' }));
    fireEvent.click(await screen.findByTestId('settings-tab-advanced'));
    fireEvent.change(screen.getByPlaceholderText(/11434/), { target: { value: 'http://192.168.10.42:8000/v1' } });

    fireEvent.click(screen.getByTestId('settings-tab-custom-rules'));
    fireEvent.click(screen.getByTestId('custom-rule-add-bound'));
    fireEvent.click(screen.getByTestId('custom-rule-add-bound'));
    const minInputs = screen.getAllByPlaceholderText('下限');
    const maxInputs = screen.getAllByPlaceholderText('上限');
    const chanInputs = screen.getAllByPlaceholderText(/关节名或序号/);

    fireEvent.focus(minInputs[0]);
    fireEvent.change(minInputs[0], { target: { value: '-' } });
    expect((minInputs[0] as HTMLInputElement).value).toBe('-');
    fireEvent.change(minInputs[0], { target: { value: '-3.14' } });
    fireEvent.blur(minInputs[0]);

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
