import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { resetStudioQueryCache } from './App';
import { jsonResp, makeEpisodeDetail, makeMockSession, stubDefaultStudioFetch } from './__tests__/testFixtures';
import { generateHtmlQualityReport } from './studio/quality';
import type { StudioSessionSnapshot } from './studio/types';

describe('RoboData Studio Core Pipeline & Bilingual UX', () => {
  let mockSession: StudioSessionSnapshot;

  beforeEach(() => {
    resetStudioQueryCache();
    mockSession = makeMockSession();
    window.localStorage.clear();
    stubDefaultStudioFetch(mockSession);
  });

  it('defaults to light Simple 4-step pipeline: opens demo, auto-cleans, reviews video, skips annotate, and exports with report/reopen', async () => {
    render(<App />);
    expect(document.documentElement.classList.contains('dark')).toBe(false);

    fireEvent.click(await screen.findByRole('button', { name: /一键体验演示数据/ }));

    expect(await screen.findByText('四维具身数据健康评分')).toBeInTheDocument();
    expect(screen.getByText('视觉感知可用性')).toBeInTheDocument();
    expect(screen.getByText('物理控制与平滑度')).toBeInTheDocument();
    expect(screen.getByText('格式与时序完整度')).toBeInTheDocument();
    expect(screen.getByText(/全集健康色块图/)).toBeInTheDocument();
    expect(await screen.findByText('数据集分布洞察')).toBeInTheDocument();
    expect(await screen.findByText(/分布健康度 76/)).toBeInTheDocument();
    expect(screen.getByText('零方差')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /按多样性保留高分代表，剔除 1 条重复/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /一键自动修好/ }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /已自动修好/ })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /看视频人工抽查/ }));
    expect(await screen.findByRole('slider', { name: '视频智能彩色进度条' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /下一步：标注与切段/ }));
    expect(await screen.findByText(/人工介入 · 选做步骤/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /无需修改，直接去导出/ }));

    expect(await screen.findByText(/后处理流水线执行总览/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /一键导出 .* 条干净数据集/ }));
    expect(await screen.findByText(/导出成功！已生成 .* 条干净训练集/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /打开洗完的数据再看一眼/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /复制保存路径/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /下载体检报告/ })).toBeInTheDocument();
  }, 15000);

  it('switches to Pro Mode and preserves full keyboard drop/trim/undo and Export Modal', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /专业模式/ }));
    fireEvent.click(await screen.findByRole('button', { name: /一键体验内置坏片 Demo/ }));

    await waitFor(() => {
      expect(screen.getByText('Episode #001')).toBeInTheDocument();
    });
    expect(screen.getByText('单帧数据突然乱飞')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'x' });
    await waitFor(() => {
      expect(screen.getByText('Episode #003')).toBeInTheDocument();
    });

    fireEvent.keyDown(window, { key: 'a' });
    await waitFor(() => {
      expect(screen.getByText(/裁剪 \[45–104\] \(60f\)/)).toBeInTheDocument();
    });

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
        if (url.endsWith('/api/studio/health')) {
          return jsonResp({
            ok: true,
            version: '2.4.1',
            rule_version: '2.4.0',
            studio: 'v1',
            initial_open: null,
            default_export_root: '/tmp/exports',
          });
        }
        if (url.endsWith('/api/studio/open')) {
          openCalls += 1;
          if (openCalls === 1) {
            return jsonResp({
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
          return jsonResp({ status: 'ready', ...customSession });
        }
        if (url.includes('/episodes/')) {
          return jsonResp({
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
        return jsonResp({});
      }),
    );

    render(<App />);
    const pathInput = await screen.findByPlaceholderText(/选择文件夹/);
    fireEvent.change(pathInput, { target: { value: '/tmp/custom_ros2.mcap' } });
    fireEvent.click(screen.getByRole('button', { name: /开始自动体检/ }));

    expect(await screen.findByText(/ROS 2 MCAP Topic 映射确认/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /确认映射并秒开/ }));

    fireEvent.click(await screen.findByRole('button', { name: /看视频人工抽查/ }));
    await waitFor(() => {
      expect(screen.getByText('JPEG 懒流')).toBeInTheDocument();
    });
    expect(screen.getByRole('img', { name: 'cam_eye' })).toHaveAttribute(
      'src',
      '/api/studio/sessions/mcap-session-1/frames/1/observation.images.cam_eye/0',
    );
  });

  it('toggles Studio UI cleanly between Chinese and English and persists choice in localStorage', async () => {
    render(<App />);
    expect(await screen.findByText('导入数据')).toBeInTheDocument();
    const langBtn = screen.getByRole('button', { name: '切换语言' });
    expect(langBtn).toHaveTextContent('EN');

    fireEvent.click(langBtn);
    expect(await screen.findByText('Import Dataset')).toBeInTheDocument();
    expect(window.localStorage.getItem('robodata-studio-lang')).toBe('en');
    expect(screen.getByRole('button', { name: 'Switch language' })).toHaveTextContent('中文');

    fireEvent.click(screen.getByRole('button', { name: /Try Built-in SO-101 Demo/i }));
    expect(await screen.findByText('Dataset Distribution Insights')).toBeInTheDocument();
    expect(await screen.findByText('23 Embodied QC Checks Live Board')).toBeInTheDocument();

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
});
