import { describe, expect, it } from 'vitest';
import { makeMockSession } from '../__tests__/testFixtures';
import { translateBackendText, translateIssueMessage } from './i18n_messages';
import {
  computeDatasetOverviewStats,
  computeDimensionScores,
  computeRuleBoard,
  computeScoreHistogram,
  effectiveKeptCutAndTrim,
  formatDurationCN,
  formatSessionLabel,
  getEffectiveEpisodeStatus,
  getPlainRuleLabel,
} from './quality';
import type { StudioIssue } from './types';

const ALL_24_RULES = [
  'required_fields',
  'row_count',
  'episode_identity',
  'frame_index',
  'timestamp_monotonic',
  'timestamp_interval',
  'vector_shape',
  'numeric_finite',
  'signal_non_static',
  'signal_step_spike',
  'video_decode',
  'video_frame_count',
  'video_timestamp_mapping',
  'head_tail_idle',
  'high_action_jerk',
  'gripper_chatter',
  'camera_blackout_or_freeze',
  'state_action_lag',
  'action_tracking_stall',
  'joint_limit_saturation',
  'visual_blur',
  'visual_exposure',
  'visual_occlusion_or_flash',
  'custom_team_rule',
] as const;

describe('Bilingual Diagnostics, 23+1 Rule Scoring & Effective Remedies', () => {
  it('translates all 23+1 rule issue fallbacks into English with zero Chinese characters', () => {
    const cjk = /[\u4e00-\u9fff]/;
    for (const rule of ALL_24_RULES) {
      const iss: StudioIssue = {
        rule,
        label: '中文标签',
        severity: rule === 'state_action_lag' ? 'info' : 'warning',
        message: '后台未匹配变体中文消息',
        frame_index: 15,
        timestamp: 0.5,
        evidence: {
          camera: 'cam_top',
          missing: ['action'],
          actual_rows: 28,
          expected_rows: 30,
          max_dt: 0.12,
          column: 'action',
          dims: [1, 2],
          image_frames: 25,
          table_rows: 30,
          max_drift_s: 0.08,
          idle_ratio: 0.4,
          suggested_trim_in: 5,
          suggested_trim_out: 25,
          jerk_index: 2.1,
          reversals: 6,
          lag_frames: 3,
          channel: 'joint_0',
        },
      };
      const enMsg = translateIssueMessage(iss, 'en');
      const enLabel = getPlainRuleLabel(rule, '中文标签', 'en');
      expect(enMsg.length).toBeGreaterThan(5);
      expect(cjk.test(enMsg)).toBe(false);
      expect(cjk.test(enLabel)).toBe(false);
      // Passthrough in zh mode
      expect(translateIssueMessage(iss, 'zh')).toBe('后台未匹配变体中文消息');
    }
  });

  it('translates dynamic backend tags, duration limits, camera errors, and remote-mode warnings cleanly', () => {
    const samples = [
      'Pick cube [故障: 单帧毛刺]',
      'Place cup [提示: 首尾超长静止死区]',
      'action[2] 在第 42 帧发生突变',
      '首尾静止死区占比 58.6%，建议裁剪至 [45, 104]',
      'cam_wrist: 图像流 26 帧 < 表格 30 行',
      '检测到该机型固有 ~3 帧 (100 ms) 马达跟随延迟',
      '轨迹时长 1.2s 短于最短下限 3.0s',
      '轨迹时长 22.5s 超过最长上限 15.0s',
      '缺少必含相机: wrist_left',
      '(未命名任务)',
      '其他 5 个任务',
      '远程模式下目录浏览已禁用',
      '会话不存在或已过期',
      '导出目标目录不能与原始数据集相同',
    ];
    const cjk = /[\u4e00-\u9fff]/;
    for (const raw of samples) {
      const en = translateBackendText(raw, 'en');
      expect(cjk.test(en), `Untranslated CJK in "${raw}" -> "${en}"`).toBe(false);
    }
  });

  it('computes effectiveKeptCutAndTrim across overlapping subtask segments and trim bounds', () => {
    expect(effectiveKeptCutAndTrim(0, [0, 10], undefined)).toEqual({ cut: 0, effTrim: null });
    expect(effectiveKeptCutAndTrim(100, [10, 89], undefined)).toEqual({ cut: 20, effTrim: [10, 89] });

    const withSegs = effectiveKeptCutAndTrim(
      100,
      [10, 89],
      [
        { start: 5, end: 40, task: 'a' },
        { start: 35, end: 60, task: 'b' },
      ],
    );
    // Clamped to [10, 60] = 51 kept frames -> 49 cut frames
    expect(withSegs).toEqual({ cut: 49, effTrim: [10, 60] });
  });

  it('recovers episode score accurately after spike repair, tail alignment, lag shift, smoothing, and idle trim', () => {
    const base = makeMockSession();
    // Ep 1 has signal_step_spike at frame 42 (score 65 -> 100 when repaired)
    base.episodes[0].metrics.spike_targets = [{ column: 'action', frame: 42, dims: [2] }];
    const beforeSpike = getEffectiveEpisodeStatus(base.episodes[0], base.recipe);
    expect(beforeSpike.score).toBe(65);
    expect(beforeSpike.grade).toBe('error');

    const afterSpike = getEffectiveEpisodeStatus(base.episodes[0], {
      ...base.recipe,
      spike_repairs: { '1': [{ column: 'action', frame: 42, dims: [2] }] },
    });
    expect(afterSpike.score).toBe(100);
    expect(afterSpike.grade).toBe('good');

    // Ep 3 has head_tail_idle (score 78 -> recovers to 100 when suggested trim [45, 104] adopted)
    const afterTrim = getEffectiveEpisodeStatus(base.episodes[1], {
      ...base.recipe,
      trims: { '3': [45, 104] },
    });
    expect(afterTrim.score).toBe(100);
    expect(afterTrim.grade).toBe('good');
  });

  it('recovers lag and jerk penalties in getEffectiveEpisodeStatus and computeDimensionScores', () => {
    const base = makeMockSession();
    const lagJerkEp = {
      ...base.episodes[2],
      episode_index: 9,
      score: 68,
      grade: 'warn' as const,
      issues: [
        {
          rule: 'state_action_lag',
          label: '状态-动作控制滞后',
          severity: 'warning' as const,
          message: '滞后 4 帧',
          frame_index: 0,
          timestamp: 0,
          evidence: {},
        },
        {
          rule: 'high_action_jerk',
          label: '动作高频抖动',
          severity: 'warning' as const,
          message: 'Jerk 2.5',
          frame_index: 10,
          timestamp: 0.5,
          evidence: {},
        },
      ],
      metrics: {
        ...base.episodes[2].metrics,
        lag_flagged: true,
        lag_frames: 4,
        high_action_jerk_flagged: true,
        jerk_index: 2.5,
      },
    };
    const repairedRecipe = {
      ...base.recipe,
      lag_shifts: { '9': 4 },
      smooth_configs: { '9': { window: 7 as const, polyorder: 2 as const, columns: ['action' as const] } },
    };
    const eff = getEffectiveEpisodeStatus(lagJerkEp, repairedRecipe);
    expect(eff.score).toBe(99);
    expect(eff.grade).toBe('good');

    // v2.4.5: unresolved residual smoothing must NOT fake-refund jerk penalty or clear warning
    const unresolvedRecipe = {
      ...base.recipe,
      lag_shifts: { '9': 4 },
      smooth_configs: {
        '9': { method: 'savgol' as const, window: 5 as const, polyorder: 2 as const, columns: ['action' as const], resolved: false },
      },
    };
    const effUnresolved = getEffectiveEpisodeStatus(lagJerkEp, unresolvedRecipe);
    expect(effUnresolved.score).toBe(84);
    expect(effUnresolved.grade).toBe('warn');

    const dimsEn = computeDimensionScores([lagJerkEp], repairedRecipe, 'en');
    const physDim = dimsEn.find((d) => d.key === 'action_quality')!;
    expect(physDim.after).toBeGreaterThan(physDim.before);
    expect(physDim.affectedBefore).toBe(1);
    expect(physDim.affectedAfter).toBe(0);
  });

  it('computes rule board, score histogram, overview stats, and human duration formatting in zh/en', () => {
    const session = makeMockSession();
    const board = computeRuleBoard(session.episodes, session.recipe, 'en');
    expect(board.length).toBeGreaterThanOrEqual(23);

    const hist = computeScoreHistogram(session.episodes, session.recipe);
    expect(hist.reduce((s, b) => s + b.before, 0)).toBe(session.episodes.length);

    const stats = computeDatasetOverviewStats(session);
    expect(stats.totalEpisodes).toBe(3);
    expect(stats.badCandidateCount).toBeGreaterThanOrEqual(1);

    expect(formatDurationCN(45, 'zh')).toBe('45 秒');
    expect(formatDurationCN(125, 'en')).toBe('2m 5s');
    expect(formatDurationCN(3720, 'en')).toBe('1h 2m');
    expect(formatSessionLabel(session, 'en')).toContain('SO-101 Real Robot Demo');
  });
});
