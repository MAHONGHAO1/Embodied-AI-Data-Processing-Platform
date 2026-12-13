import { vi } from 'vitest';
import type { StudioEpisodeDetail, StudioEpisodeSummary, StudioSessionSnapshot } from '../studio/types';

export function jsonResp(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export function makeSyntheticEpisodes(count: number): StudioEpisodeSummary[] {
  return Array.from({ length: count }, (_, idx) => {
    const isErr = idx % 20 === 0;
    const isTrim = !isErr && idx % 5 === 0;
    return {
      episode_index: idx,
      task: idx % 2 === 0 ? 'Pick cube' : 'Place cube',
      row_count: 60,
      duration_s: 2.0,
      score: isErr ? 55 : isTrim ? 82 : 100,
      grade: isErr ? 'error' : isTrim ? 'warn' : 'good',
      deep_scanned: true,
      issues: isErr
        ? [
            {
              rule: 'signal_step_spike',
              label: '单帧信号毛刺与突变',
              severity: 'error',
              message: `action[0] 在第 12 帧发生突变`,
              frame_index: 12,
              timestamp: 0.4,
              evidence: {},
            },
          ]
        : isTrim
          ? [
              {
                rule: 'head_tail_idle',
                label: '首尾静止死区',
                severity: 'warning',
                message: '首尾静止死区占比 35.0%，建议裁剪至 [10, 50]',
                frame_index: 10,
                timestamp: 0.33,
                evidence: {},
              },
            ]
          : [],
      metrics: {
        idle_head_frames: isTrim ? 10 : 0,
        idle_tail_frames: isTrim ? 9 : 0,
        idle_ratio: isTrim ? 0.35 : 0,
        suggested_trim_in: isTrim ? 10 : null,
        suggested_trim_out: isTrim ? 50 : null,
        head_tail_idle_flagged: isTrim,
        jerk_index: 0.12,
        jerk_reversal_rate: 0.03,
        jerk_peak_frames: [],
        high_action_jerk_flagged: false,
        gripper_reversals: 1,
        gripper_window_reversals: 1,
        gripper_chatter_flagged: false,
        spike_frames: isErr ? [12] : [],
        camera_blackout_frames: [],
        camera_freeze_runs: [],
      },
    };
  });
}

export function makeMockSession(): StudioSessionSnapshot {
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

export function makeEpisodeDetail(session: StudioSessionSnapshot, epIdx: number): StudioEpisodeDetail {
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
        url: `/api/studio/sessions/${session.session_id}/videos/${epIdx}/observation.images.cam_high`,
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

export function stubDefaultStudioFetch(mockSession: StudioSessionSnapshot) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/studio/health')) {
        return jsonResp({
          ok: true,
          version: '2.4.3',
          rule_version: '2.4.3',
          studio: 'v1',
          initial_open: null,
          default_export_root: '/tmp/exports',
        });
      }
      if (url.endsWith('/api/studio/open')) {
        return jsonResp(mockSession);
      }
      const epMatch = url.match(/\/episodes\/(\d+)$/);
      if (epMatch) {
        return jsonResp(makeEpisodeDetail(mockSession, Number(epMatch[1])));
      }
      if (url.endsWith('/insights')) {
        return jsonResp({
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
        return jsonResp({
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
        return jsonResp({
          output_dir: '/tmp/exports/clean_v3',
          mode: 'logical',
          elapsed_ms: 145.2,
          episodes_exported: 2,
          frames_exported: 150,
          video_link_modes: ['hardlink'],
          summary: mockSession.summary,
        });
      }
      return jsonResp({});
    }),
  );
}
