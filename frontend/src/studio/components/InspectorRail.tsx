import { Suspense, lazy, useState } from 'react';
import { AlertTriangle, Box, CheckCircle2, Crosshair, Keyboard, Scissors, ShieldAlert } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { getEffectiveEpisodeStatus } from '../quality';
import type { StudioEpisodeDetail, StudioRecipe } from '../types';

const SpatialTrajectory3D = lazy(() =>
  import('./SpatialTrajectory3D').then((m) => ({ default: m.SpatialTrajectory3D })),
);

interface InspectorRailProps {
  sessionId?: string;
  currentFrame?: number;
  cameras?: string[];
  episode: StudioEpisodeDetail;
  recipe?: StudioRecipe;
  onJumpToFrame: (frame: number) => void;
  onAdoptSuggestedTrim: () => void;
}

const IS_MAC =
  typeof navigator !== 'undefined' && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent || '');

const SHORTCUTS: Array<[string, string]> = [
  ['↑ / ↓ 或 W / S', '切换上下条轨迹'],
  ['Space', '播放 / 暂停'],
  ['← / →', '逐帧微调'],
  ['1 / 2 / 4', '切换 1x / 2x / 4x 倍速'],
  ['[  /  ]', '设裁剪入点 / 出点'],
  ['A', '采纳首尾死区裁剪建议'],
  ['C', '在当前帧切分子任务'],
  ['K / X', '保留 / 剔除并跳下一条'],
  [IS_MAC ? '⌘ + Z' : 'Ctrl + Z', '撤销上一步操作'],
];

export function InspectorRail({ sessionId, currentFrame = 0, cameras = [], episode, recipe, onJumpToFrame, onAdoptSuggestedTrim }: InspectorRailProps) {
  const [show3D, setShow3D] = useState(false);
  const m = episode.metrics;
  const eff = getEffectiveEpisodeStatus(episode, recipe);
  const idleRatio = m?.idle_ratio ?? 0;
  const idleHead = m?.idle_head_frames ?? 0;
  const idleTail = m?.idle_tail_frames ?? 0;
  const jerkIndex = m?.jerk_index ?? 0;
  const jerkRev = m?.jerk_reversal_rate ?? 0;
  const gripperRev = m?.gripper_reversals ?? 0;
  const blackoutFrames = m?.camera_blackout_frames ?? [];
  const freezeRuns = m?.camera_freeze_runs ?? [];
  const hasSuggestedTrim = m?.suggested_trim_in != null && m?.suggested_trim_out != null;
  const scoreColor =
    eff.grade === 'error'
      ? 'text-[var(--danger)]'
      : eff.grade === 'warn'
        ? 'text-[var(--warn)]'
        : 'text-[var(--ok)]';

  return (
    <aside className="flex h-full w-[300px] shrink-0 flex-col overflow-y-auto border-l border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3 space-y-4">
      {/* Optional 3D Trajectory & Depth Colormap Drawer */}
      {sessionId && (
        <div className="space-y-2">
          <Button
            type="button"
            variant={show3D ? 'default' : 'outline'}
            size="sm"
            onClick={() => setShow3D((v) => !v)}
            className="w-full justify-center gap-1.5 text-xs"
          >
            <Box className="h-3.5 w-3.5" />
            <span>{show3D ? '收起 3D 空间轨迹 / 深度伪彩' : '展开 3D 空间轨迹 / 深度伪彩'}</span>
          </Button>
          {show3D && (
            <Suspense fallback={null}>
              <SpatialTrajectory3D
                sessionId={sessionId}
                episodeIndex={episode.episode_index}
                currentFrame={currentFrame}
                cameras={cameras}
                onJumpToFrame={onJumpToFrame}
              />
            </Suspense>
          )}
        </div>
      )}

      {/* Quality Score Hero Card */}
      <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-[11px] font-medium text-[var(--fg-muted)]">综合演示质量分</div>
            <div className="mt-0.5 flex items-baseline gap-1.5">
              <span className={cn('font-mono text-3xl font-bold leading-none', scoreColor)}>
                {eff.score}
              </span>
              <span className="text-xs text-[var(--fg-muted)]">/ 100</span>
            </div>
          </div>
          <Badge variant={eff.grade === 'error' ? 'error' : eff.grade === 'warn' ? 'warn' : 'good'}>
            {eff.grade === 'error' ? '存在硬故障' : eff.grade === 'warn' ? '建议洗片/裁剪' : '高质量轨迹'}
          </Badge>
        </div>

        {/* 4 Teleoperation Soft Metric Tiles */}
        <div className="mt-3 grid grid-cols-2 gap-1.5 text-[11px]">
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">首尾静止死区</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.head_tail_idle_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {(idleRatio * 100).toFixed(1)}% ({idleHead}/{idleTail}f)
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">动作抖动 Jerk</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.high_action_jerk_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {jerkIndex.toFixed(2)} ({(jerkRev * 100).toFixed(0)}%)
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">夹爪抽搐次数</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.gripper_chatter_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {gripperRev} 次
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">相机黑屏/冻帧</div>
            <div className={cn(
              'mt-0.5 font-mono font-semibold',
              (blackoutFrames.length > 0 || freezeRuns.length > 0)
                ? 'text-[var(--danger)]'
                : 'text-[var(--ok)]',
            )}>
              {!episode.deep_scanned
                ? '深检中…'
                : blackoutFrames.length > 0
                  ? `黑屏 ${blackoutFrames.length} 抽检帧`
                  : freezeRuns.length > 0
                    ? `冻帧 ${freezeRuns.length} 段`
                    : '正常'}
            </div>
          </div>
        </div>

        {hasSuggestedTrim && (
          <Button variant="warning" size="sm" className="mt-2.5 w-full" onClick={onAdoptSuggestedTrim}>
            <Scissors className="h-3.5 w-3.5" />
            <span>一键采纳裁剪 [{m.suggested_trim_in}–{m.suggested_trim_out}]</span>
          </Button>
        )}
      </div>

      {/* Diagnostic Issues List with Click-to-Jump */}
      <div className="space-y-2">
        <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
          <span>体检诊断明细 ({episode.issues.length})</span>
        </div>

        {episode.issues.length === 0 ? (
          <div className="flex items-center gap-2 rounded-lg border border-[var(--ok)]/25 bg-[var(--ok-soft)] p-2.5 text-xs text-[var(--ok)]">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>全部 17 项体检规则通过，未发现异常。</span>
          </div>
        ) : (
          <div className="space-y-1.5">
            {episode.issues.map((iss, idx) => (
              <div
                key={`${iss.rule}-${iss.frame_index ?? idx}-${idx}`}
                className={cn(
                  'rounded-lg border p-2.5 text-xs',
                  iss.severity === 'error'
                    ? 'border-[var(--danger)]/30 bg-[var(--danger-soft)]'
                    : 'border-[var(--warn)]/30 bg-[var(--warn-soft)]',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className={cn(
                    'inline-flex items-center gap-1 font-semibold',
                    iss.severity === 'error' ? 'text-[var(--danger)]' : 'text-[var(--warn)]',
                  )}>
                    {iss.severity === 'error' ? <ShieldAlert className="h-3.5 w-3.5" /> : <AlertTriangle className="h-3.5 w-3.5" />}
                    <span>{iss.label}</span>
                  </span>
                  {iss.frame_index !== null && (
                    <button
                      type="button"
                      onClick={() => onJumpToFrame(iss.frame_index!)}
                      className="inline-flex items-center gap-1 rounded bg-black/25 px-1.5 py-0.5 font-mono text-[10px] text-[var(--fg-primary)] hover:bg-black/45 cursor-pointer"
                    >
                      <Crosshair className="h-2.5 w-2.5" />
                      <span>跳至 {iss.frame_index}f</span>
                    </button>
                  )}
                </div>
                <p className="mt-1 leading-relaxed text-[11px] text-[var(--fg-secondary)]">{iss.message}</p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Keyboard Shortcuts Reference */}
      <div className="space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
          <Keyboard className="h-3.5 w-3.5" />
          <span>键盘流快捷键</span>
        </div>
        <div className="space-y-1">
          {SHORTCUTS.map(([keys, desc]) => (
            <div key={keys} className="flex items-center justify-between text-[11px]">
              <span className="text-[var(--fg-secondary)]">{desc}</span>
              <kbd className="rounded border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--fg-primary)]">
                {keys}
              </kbd>
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
}
