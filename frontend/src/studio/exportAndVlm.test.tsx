import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResp, makeEpisodeDetail, makeMockSession } from '../__tests__/testFixtures';
import { CameraStage } from './components/CameraStage';
import { ExportModal } from './components/ExportModal';
import { ExportResultCard } from './components/ExportResultCard';
import { SettingsAdvancedTab } from './components/SettingsAdvancedTab';
import { StepExportAdvancedOptions } from './components/StepExportAdvancedOptions';
import { TimelinePlot } from './components/TimelinePlot';
import { validateTransformSpec } from './components/TransformToolboxPanel';
import { VlmAssistantModal } from './components/VlmAssistantModal';
import { I18nProvider } from './i18n';
import type { AccelModeOption, ExportFormatOption, ExportResponse, StudioSettings, TransformSpec } from './types';

function makeDefaultSettings(): StudioSettings {
  return {
    accel_mode: 'auto',
    video_preset: 'veryfast',
    video_crf: 22,
    default_export_dir: '/tmp/exports',
    inspect_profile: 'balanced',
    default_min_frames: 15,
    idle_trim_sensitivity: 'normal',
    hf_endpoint: '',
    hf_token_set: true,
    hf_token_masked: 'hf_***99',
    default_ui_mode: 'simple',
    auto_save_html_report: true,
    auto_open_export_folder: false,
    vlm_enabled: false,
    vlm_base_url: '',
    vlm_model: '',
    vlm_api_key_set: true,
    vlm_api_key_masked: 'sk-***88',
  };
}

describe('Studio Export Options, Result Card, Advanced Settings, VLM Assistant & Timeline Controls', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('SettingsAdvancedTab updates profiles, presets, VLM endpoints, token clear actions, and cache cleanup', async () => {
    const onApplyPartialPatch = vi.fn().mockResolvedValue(true);
    const onClearCache = vi.fn().mockResolvedValue(undefined);
    const onTestVlm = vi.fn().mockResolvedValue(undefined);

    function Harness() {
      const [draft, setDraft] = useState<StudioSettings>(makeDefaultSettings());
      const [hfToken, setHfToken] = useState('');
      const [vlmKey, setVlmKey] = useState('');
      return (
        <I18nProvider>
          <SettingsAdvancedTab
            draft={draft}
            setDraft={setDraft}
            cache={{ cache_root: '/tmp/robodata_cache', total_mb: 42.5, items: [] }}
            hfTokenInput={hfToken}
            setHfTokenInput={setHfToken}
            vlmKeyInput={vlmKey}
            setVlmKeyInput={setVlmKey}
            saving={false}
            clearing={false}
            testingVlm={false}
            onApplyPartialPatch={onApplyPartialPatch}
            onClearCache={onClearCache}
            onTestVlm={onTestVlm}
          />
        </I18nProvider>
      );
    }

    render(<Harness />);

    fireEvent.click(screen.getByRole('button', { name: '严格训练' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'sensitive' } });
    fireEvent.click(screen.getByRole('button', { name: 'ultrafast' }));
    fireEvent.change(document.querySelector('input[type="range"]')!, { target: { value: '20' } });
    expect(screen.getByText(/画质 CRF（20/)).toBeInTheDocument();

    // VLM quick presets & Test connection
    fireEvent.click(screen.getByRole('button', { name: 'Ollama 本地' }));
    fireEvent.click(screen.getByRole('button', { name: 'Qwen-VL' }));
    fireEvent.click(screen.getByRole('button', { name: 'Gemini' }));
    fireEvent.click(screen.getByRole('button', { name: '保存并测试 VLM 连通性' }));
    expect(onTestVlm).toHaveBeenCalledTimes(1);

    // Clear saved VLM key & HF token, toggle HF mirror, clear cache
    fireEvent.click(screen.getByRole('button', { name: '清除' }));
    expect(onApplyPartialPatch).toHaveBeenCalledWith({ clear_vlm_api_key: true }, expect.any(String));

    fireEvent.click(screen.getByRole('button', { name: 'hf-mirror.com' }));
    fireEvent.click(screen.getByRole('button', { name: '官方' }));
    fireEvent.click(screen.getByRole('button', { name: '清除已存令牌' }));
    expect(onApplyPartialPatch).toHaveBeenCalledWith({ clear_hf_token: true }, expect.any(String));

    fireEvent.click(screen.getByRole('button', { name: '一键清理' }));
    expect(onClearCache).toHaveBeenCalledTimes(1);
  });

  it('ExportResultCard renders acceleration, warnings, HF CLI copy, open-folder error alert, and action buttons', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes('/fs/open')) {
          return jsonResp({ detail: 'Headless environment cannot open Explorer' }, 400);
        }
        return jsonResp({});
      }),
    );

    const session = makeMockSession();
    const exportResult: ExportResponse = {
      output_dir: '/exports/clean_ds',
      mode: 'physical',
      elapsed_ms: 312.4,
      episodes_exported: 18,
      frames_exported: 1080,
      video_link_modes: ['reencode'],
      cross_device_copy: true,
      hf_upload_command: 'huggingface-cli upload org/clean_ds /exports/clean_ds --repo-type dataset',
      acceleration: {
        accel_mode: 'gpu',
        backend: 'nvenc',
        hw_accelerated: true,
        process_workers: 4,
        label_zh: 'NVIDIA NVENC 硬件加速 × 4 路并发',
        label_en: 'NVIDIA NVENC × 4 workers',
      },
      stats_warnings: [{ kind: 'near_constant', field: 'action', channels: ['gripper'], message: 'channel 5 near constant' }],
      summary: session.summary,
    };

    const onCopyPath = vi.fn();
    const onOpenExported = vi.fn();
    const onDownloadReport = vi.fn();

    render(
      <I18nProvider>
        <ExportResultCard
          exportResult={exportResult}
          copiedPath={false}
          onCopyPath={onCopyPath}
          onOpenExportedDataset={onOpenExported}
          onDownloadHtmlReport={onDownloadReport}
        />
      </I18nProvider>,
    );

    expect(screen.getByText(/NVIDIA NVENC 硬件加速/)).toBeInTheDocument();
    expect(screen.getByText(/跨盘导出已自动切换为安全文件拷贝/)).toBeInTheDocument();
    expect(screen.getByText(/channel 5 near constant/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '打开洗完的数据再看一眼' }));
    expect(onOpenExported).toHaveBeenCalledWith('/exports/clean_ds');

    fireEvent.click(screen.getByRole('button', { name: '复制保存路径' }));
    expect(onCopyPath).toHaveBeenCalledWith('/exports/clean_ds');

    fireEvent.click(screen.getByRole('button', { name: '下载体检报告' }));
    expect(onDownloadReport).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Headless environment/);
  });

  it('StepExportAdvancedOptions & TransformToolboxPanel validate transforms and toggle formats, acceleration, and subtasks', () => {
    expect(validateTransformSpec({ target_fps: 0 }, 'en')).toMatch(/between 1 and 240/);
    expect(validateTransformSpec({ resize_width: 224, resize_height: null }, 'zh')).toMatch(/同时填写/);
    expect(validateTransformSpec({ resize_width: 16, resize_height: 16 }, 'en')).toMatch(/between 32 and 3840/);
    expect(validateTransformSpec({ target_fps: 20, resize_width: 224, resize_height: 224 }, 'zh')).toBeNull();

    const onCopyCli = vi.fn();
    const onOpenSettings = vi.fn();

    function ExportAdvHarness() {
      const [open, setOpen] = useState(true);
      const [mode, setMode] = useState<'logical' | 'physical'>('physical');
      const [fmt, setFmt] = useState<ExportFormatOption>('lerobot_v3');
      const [transforms, setTransforms] = useState<TransformSpec>({});
      const [accel, setAccel] = useState<AccelModeOption>('auto');
      const [minFrames, setMinFrames] = useState('15');
      const [skipShort, setSkipShort] = useState(true);
      const [valRatio, setValRatio] = useState('0.1');
      const [subtaskMode, setSubtaskMode] = useState<'split_episodes' | 'dense_task_index'>('split_episodes');

      return (
        <I18nProvider>
          <StepExportAdvancedOptions
            advancedOpen={open}
            onToggleOpen={() => setOpen((v) => !v)}
            requiresPhysical={false}
            mode={mode}
            onModeChange={setMode}
            exportFormat={fmt}
            onExportFormatChange={setFmt}
            transforms={transforms}
            onTransformsChange={setTransforms}
            sourceFps={30}
            accelMode={accel}
            onAccelModeChange={setAccel}
            onOpenSettingsClick={onOpenSettings}
            minFrames={minFrames}
            onMinFramesChange={setMinFrames}
            skipShort={skipShort}
            onSkipShortChange={setSkipShort}
            valRatio={valRatio}
            onValRatioChange={setValRatio}
            hasSegments={true}
            subtaskMode={subtaskMode}
            onSubtaskModeChange={setSubtaskMode}
            lerobotEditCommand="lerobot-edit-dataset --repo-id demo"
            copiedCli={false}
            onCopyCli={onCopyCli}
          />
        </I18nProvider>
      );
    }

    render(<ExportAdvHarness />);

    fireEvent.click(screen.getByRole('button', { name: '极速硬链接' }));
    fireEvent.click(screen.getByRole('button', { name: '物理重切打包' }));
    fireEvent.click(screen.getByRole('button', { name: /ALOHA HDF5/ }));
    fireEvent.click(screen.getByRole('button', { name: /优先 GPU/ }));
    fireEvent.click(screen.getByRole('button', { name: '查看硬件自检 / 全局设置' }));
    expect(onOpenSettings).toHaveBeenCalledTimes(1);

    const advSpin = screen.getAllByRole('spinbutton');
    fireEvent.change(advSpin[0], { target: { value: '24' } });
    fireEvent.change(advSpin[1], { target: { value: '0.15' } });
    fireEvent.click(screen.getByLabelText('跳过过短'));
    fireEvent.click(screen.getByRole('button', { name: '稠密' }));
    fireEvent.click(screen.getByRole('button', { name: '拆分' }));

    // Open Transform Toolbox & apply presets
    fireEvent.click(screen.getByRole('button', { name: /后处理变换工具箱/ }));
    fireEvent.click(screen.getByRole('button', { name: '20' }));
    fireEvent.click(screen.getByRole('button', { name: '224×224' }));
    expect(screen.getByText('已启用')).toBeInTheDocument();

    const selects = screen.getAllByRole('combobox');
    fireEvent.change(selects[0], { target: { value: 'center' } });
    fireEvent.change(selects[1], { target: { value: 'deg2rad' } });
    fireEvent.change(selects[2], { target: { value: 'abs_to_delta' } });

    fireEvent.click(screen.getByRole('button', { name: '稠密' }));
    fireEvent.click(screen.getByRole('button', { name: '复制' }));
    expect(onCopyCli).toHaveBeenCalledTimes(1);
  });

  it('VlmAssistantModal executes semantic search, outcome triage, and auto-segmentation with undoable apply', async () => {
    const session = makeMockSession();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/vlm/search')) {
          return jsonResp({
            query: '单帧飞点',
            total_matches: 1,
            results: [
              {
                episode_index: 1,
                frame_index: 42,
                relevance: 0.95,
                score: 65,
                grade: 'error',
                decision: 'drop',
                task: 'Pick cube',
                reason_zh: '第 42 帧单帧飞点突变',
                reason_en: 'Step spike at frame 42',
              },
            ],
          });
        }
        if (url.includes('/vlm/triage')) {
          return jsonResp({
            episode_index: 1,
            sampled_frames: [0, 30, 60, 89],
            mode: 'offline_heuristic',
            verdict: 'failure',
            confidence: 0.86,
            reason_zh: '末端未闭合且存在跳变异常',
            reason_en: 'Gripper open at end with spike',
            model: 'offline',
          });
        }
        if (url.includes('/vlm/auto-segment')) {
          return jsonResp({
            episode_index: 1,
            sampled_frames: [0, 45, 89],
            mode: 'offline_heuristic',
            model: 'offline',
            segments: [
              { start: 0, end: 44, task: 'approach cube' },
              { start: 45, end: 89, task: 'grasp and lift' },
            ],
          });
        }
        return jsonResp({});
      }),
    );

    const onJump = vi.fn();
    const onApplySegments = vi.fn().mockResolvedValue(undefined);
    const onOpenChange = vi.fn();

    render(
      <I18nProvider>
        <VlmAssistantModal
          open={true}
          onOpenChange={onOpenChange}
          session={session}
          selectedEp={1}
          vlmEnabled={false}
          onJumpToEpisodeFrame={onJump}
          onApplySegments={onApplySegments}
          onOpenSettingsClick={vi.fn()}
        />
      </I18nProvider>,
    );

    // Quick chip semantic search -> click hit
    fireEvent.click(screen.getByRole('button', { name: '单帧飞点' }));
    const hitBtn = await screen.findByRole('button', { name: /ep#1 @ f#42/ });
    expect(hitBtn).toHaveTextContent('已剔除');

    // Visual outcome review
    fireEvent.click(screen.getByRole('button', { name: '开始复核' }));
    expect(await screen.findByText(/失败 \(86%\)/)).toBeInTheDocument();

    // Auto-segment & apply
    fireEvent.click(screen.getByRole('button', { name: '生成建议' }));
    expect(await screen.findByText('approach cube')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /非破坏应用到当前轨迹/ }));
    await waitFor(() => {
      expect(onApplySegments).toHaveBeenCalledWith(1, [
        { start: 0, end: 44, task: 'approach cube' },
        { start: 45, end: 89, task: 'grasp and lift' },
      ]);
    });
    expect(await screen.findByText(/已将 2 段子任务应用到轨迹 #1/)).toBeInTheDocument();

    fireEvent.click(hitBtn);
    expect(onJump).toHaveBeenCalledWith(1, 42);
  });

  it('TimelinePlot switches 14-DoF channel banks, toggles repair diff, jumps to anomaly markers, and edits trim range', () => {
    const session = makeMockSession();
    const baseDetail = makeEpisodeDetail(session, 1);
    const series14 = Array.from({ length: 14 }, () => Array.from({ length: baseDetail.row_count }, (_, i) => i * 0.01));
    const detail14 = {
      ...baseDetail,
      channel_names: Array.from({ length: 14 }, (_, i) => `joint_${i}`),
      action_series: series14,
      state_series: series14,
      repair_overlay: [{ column: 'action' as const, dim: 0, frame: 42, before: 2.5, after: 0.42 }],
    };

    const onSeek = vi.fn();
    const onTrimChange = vi.fn();

    render(
      <I18nProvider>
        <TimelinePlot
          episode={detail14}
          theme="dark"
          currentFrame={10}
          trim={[5, 80]}
          onSeekFrame={onSeek}
          onTrimChange={onTrimChange}
        />
      </I18nProvider>,
    );

    // 14-DoF produces 3 channel banks (1-6, 7-12, 13-14)
    fireEvent.click(screen.getByTestId('channel-bank-1'));
    fireEvent.click(screen.getByTestId('channel-bank-2'));
    fireEvent.click(screen.getByRole('button', { name: '状态' }));

    // Toggle repair diff & click @42f anomaly marker
    fireEvent.click(screen.getByRole('button', { name: /修复对比 \(1\)/ }));
    fireEvent.click(screen.getByRole('button', { name: '@42f' }));
    expect(onSeek).toHaveBeenCalledWith(42);

    // Scrubber seek & trim In/Out edits + Reset
    fireEvent.change(screen.getByRole('slider', { name: '播放时间轴' }), { target: { value: '25' } });
    expect(onSeek).toHaveBeenCalledWith(25);

    const numInputs = screen.getAllByRole('spinbutton');
    fireEvent.change(numInputs[0], { target: { value: '12' } });
    fireEvent.blur(numInputs[0]);
    expect(onTrimChange).toHaveBeenCalledWith([12, 80]);

    fireEvent.change(numInputs[1], { target: { value: '75' } });
    fireEvent.keyDown(numInputs[1], { key: 'Enter' });
    expect(onTrimChange).toHaveBeenCalledWith([5, 75]);

    fireEvent.click(screen.getByRole('button', { name: '恢复' }));
    expect(onTrimChange).toHaveBeenCalledWith(null);
  });

  it('ExportModal validates guardrails, switches subtask & physical modes, and renders full export verification card', async () => {
    const base = makeMockSession();
    const session = {
      ...base,
      summary: {
        ...base.summary,
        segmented_episodes: 1,
        subtask_segments_total: 2,
        short_episodes_count: 1,
        relabeled_episodes: 2,
        hard_errors_after: 0,
      },
    };
    const onExport = vi.fn().mockResolvedValue({
      output_dir: '/exports/v21_out',
      export_format: 'lerobot_v21',
      mode: 'physical',
      elapsed_ms: 210.5,
      episodes_exported: 3,
      frames_exported: 300,
      tasks_exported: 2,
      video_link_modes: ['reencode'],
      cross_device_copy: true,
      hf_upload_command: 'huggingface-cli upload user/ds /exports/v21_out',
      acceleration: {
        accel_mode: 'cpu_mp',
        backend: 'pyav_mp',
        hw_accelerated: false,
        process_workers: 4,
        label_zh: 'CPU 多进程 × 4',
        label_en: 'CPU Multi-Proc × 4',
      },
      timestamp_verification: { ok: true, checked_segments: 3, max_duration_drift_s: 0.002 },
      stats_warnings: [{ kind: 'warn', field: 'action', channels: [], message: 'minor warning' }],
      summary: session.summary,
    } satisfies ExportResponse);

    render(
      <I18nProvider>
        <ExportModal
          open={true}
          onOpenChange={vi.fn()}
          session={session}
          defaultExportRoot="/exports"
          onExport={onExport}
        />
      </I18nProvider>,
    );

    expect(screen.getByText(/短于 16 帧/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /保留连续长轨迹按帧写 task_index/ }));
    fireEvent.click(screen.getByRole('button', { name: /LeRobot v2\.1/ }));
    fireEvent.click(screen.getByRole('button', { name: 'CPU 多进程' }));

    // Trigger val_ratio guardrail error first
    const valInput = screen.getByRole('spinbutton', { name: '验证集切分比例' });
    fireEvent.change(valInput, { target: { value: '0.8' } });
    fireEvent.click(screen.getByRole('button', { name: /一键导出 3 条干净 LeRobot v2\.1/ }));
    expect(screen.getByText(/验证集切分比例 \(val_ratio\) 必须在 0 到 0\.49 之间/)).toBeInTheDocument();

    fireEvent.change(valInput, { target: { value: '0.1' } });
    fireEvent.click(screen.getByRole('button', { name: /一键导出 3 条干净 LeRobot v2\.1/ }));
    expect(await screen.findByText(/导出成功！（物理瘦身/)).toBeInTheDocument();
    expect(screen.getByText(/CPU 多进程 × 4/)).toBeInTheDocument();
    expect(screen.getByText(/检测到跨磁盘导出/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '复制命令' }));
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
  });

  it('CameraStage handles missing streams, PyAV fallback on video decode error, solo view, and transport controls', () => {
    const session = makeMockSession();
    const baseDetail = makeEpisodeDetail(session, 3);
    const detailMultiCam = {
      ...baseDetail,
      cameras: [
        {
          ...baseDetail.cameras[0],
          name: 'observation.images.cam_high',
          short_name: 'cam_high',
          fallback_frame_url: '/api/frames/cam_high',
        },
        {
          ...baseDetail.cameras[0],
          name: 'observation.images.cam_wrist',
          short_name: 'cam_wrist',
          codec: 'av1',
          fallback_frame_url: null,
        },
        {
          ...baseDetail.cameras[0],
          name: 'observation.images.cam_side',
          short_name: 'cam_side',
          missing: true,
        },
      ],
    };

    const onFrameChange = vi.fn();
    const onRateChange = vi.fn();
    const onTogglePlay = vi.fn();

    render(
      <I18nProvider>
        <CameraStage
          episode={detailMultiCam}
          fps={20}
          currentFrame={10}
          playing={true}
          playbackRate={1}
          trim={[5, 100]}
          decision="keep"
          taskText="Pick cube"
          onTaskChange={vi.fn()}
          onSplitSubtask={vi.fn()}
          onFrameChange={onFrameChange}
          onTogglePlay={onTogglePlay}
          onPlaybackRateChange={onRateChange}
          onSetDecision={vi.fn()}
          onSetTrimIn={vi.fn()}
          onSetTrimOut={vi.fn()}
          onAdoptSuggestedTrim={vi.fn()}
        />
      </I18nProvider>,
    );

    expect(screen.getByText(/相机文件缺失：cam_side/)).toBeInTheDocument();

    const videos = document.querySelectorAll('video');
    expect(videos.length).toBe(2);
    fireEvent.loadedMetadata(videos[0]);
    fireEvent.error(videos[0]);
    expect(screen.getByText('兼容解码 (PyAV)')).toBeInTheDocument();

    fireEvent.error(videos[1]);
    expect(screen.getByText(/浏览器无法解码该路视频（编码：av1）/)).toBeInTheDocument();

    // Solo camera toggle & transport controls
    const soloBtns = screen.getAllByTitle('独显该路相机');
    fireEvent.click(soloBtns[0]);
    fireEvent.click(screen.getByTitle('恢复多路视角'));

    fireEvent.click(screen.getByRole('button', { name: '上一帧' }));
    expect(onTogglePlay).toHaveBeenCalled();
    expect(onFrameChange).toHaveBeenCalledWith(9);

    fireEvent.click(screen.getByRole('button', { name: '下一帧' }));
    expect(onFrameChange).toHaveBeenCalledWith(11);

    fireEvent.click(screen.getByRole('button', { name: '4x' }));
    expect(onRateChange).toHaveBeenCalledWith(4);
  });
});
