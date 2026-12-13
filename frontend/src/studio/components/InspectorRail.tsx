import { Suspense, lazy, useState } from 'react';
import { Activity, AlertTriangle, Box, CheckCircle2, Crosshair, Eye, Info, Keyboard, Loader2, Scissors, ShieldAlert, Waves } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText, translateIssueMessage } from '../i18n_messages';
import { getEffectiveEpisodeStatus, getPlainRuleLabel } from '../quality';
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
  onToggleLagAlign?: (episodeIndex: number, suggestedShift: number) => void;
  onToggleSmooth?: (episodeIndex: number) => void;
  onDeepVisualScan?: (episodeIndex: number) => Promise<void>;
}

const IS_MAC =
  typeof navigator !== 'undefined' && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent || '');

const SHORTCUTS: Array<[string, string, string, string]> = [
  ['↑ / ↓ 或 W / S', '↑ / ↓ or W / S', '切换上下条轨迹', 'Previous / Next episode'],
  ['Space', 'Space', '播放 / 暂停', 'Play / Pause'],
  ['← / →', '← / →', '逐帧微调', 'Step frame by frame'],
  ['1 / 2 / 4 / 5', '1 / 2 / 4 / 5', '切换 1x / 2x / 4x / 5x 倍速', 'Switch 1x / 2x / 4x / 5x speed'],
  ['[  /  ]', '[  /  ]', '设裁剪入点 / 出点', 'Set trim in / out point'],
  ['A', 'A', '采纳首尾死区裁剪建议', 'Adopt suggested dead-zone trim'],
  ['C', 'C', '在当前帧切分子任务', 'Split subtask at current frame'],
  ['K / X', 'K / X', '保留 / 剔除并跳下一条', 'Keep / Drop & jump next'],
  [IS_MAC ? '⌘ + Z' : 'Ctrl + Z', IS_MAC ? '⌘ + Z' : 'Ctrl + Z', '撤销上一步操作', 'Undo last action'],
];

export function InspectorRail({
  sessionId,
  currentFrame = 0,
  cameras = [],
  episode,
  recipe,
  onJumpToFrame,
  onAdoptSuggestedTrim,
  onToggleLagAlign,
  onToggleSmooth,
  onDeepVisualScan,
}: InspectorRailProps) {
  const { lang, t } = useI18n();
  const [show3D, setShow3D] = useState(false);
  const [scanningEp, setScanningEp] = useState<number | null>(null);
  const scanningVisual = scanningEp === episode.episode_index;
  const m = episode.metrics;
  const epKey = String(episode.episode_index);
  const activeLagShift = recipe?.lag_shifts?.[epKey] ?? episode.lag_shift ?? 0;
  const activeSmooth = Boolean(recipe?.smooth_configs?.[epKey] ?? episode.smooth_config);
  const sparcScore = m?.sparc_score;
  const lagFrames = m?.lag_frames ?? 0;
  const sharpMed = m?.visual_sharpness_median;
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
            <span>{show3D ? t('收起 3D 空间轨迹 / 深度伪彩', 'Hide 3D Trajectory / Depth Map') : t('展开 3D 空间轨迹 / 深度伪彩', 'Show 3D Trajectory / Depth Map')}</span>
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
            <div className="text-[11px] font-medium text-[var(--fg-muted)]">{t('综合演示质量分', 'Overall Quality Score')}</div>
            <div className="mt-0.5 flex items-baseline gap-1.5">
              <span className={cn('font-mono text-3xl font-bold leading-none', scoreColor)}>
                {eff.score}
              </span>
              <span className="text-xs text-[var(--fg-muted)]">/ 100</span>
            </div>
          </div>
          <Badge variant={eff.grade === 'error' ? 'error' : eff.grade === 'warn' ? 'warn' : 'good'}>
            {eff.grade === 'error' ? t('存在硬故障', 'Hard Error') : eff.grade === 'warn' ? t('建议洗片/裁剪', 'Review / Trim') : t('高质量轨迹', 'High Quality')}
          </Badge>
        </div>

        {/* 4 Teleoperation Soft Metric Tiles */}
        <div className="mt-3 grid grid-cols-2 gap-1.5 text-[11px]">
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('首尾静止死区', 'Head/Tail Idle')}</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.head_tail_idle_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {(idleRatio * 100).toFixed(1)}% ({idleHead}/{idleTail}f)
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('动作抖动 Jerk', 'Action Jerk')}</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.high_action_jerk_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {jerkIndex.toFixed(2)} ({(jerkRev * 100).toFixed(0)}%)
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('夹爪抽搐次数', 'Gripper Chatter')}</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.gripper_chatter_flagged ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]')}>
              {t(`${gripperRev} 次`, `${gripperRev}x`)}
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('相机黑屏/冻帧', 'Blackout / Freeze')}</div>
            <div className={cn(
              'mt-0.5 font-mono font-semibold',
              (blackoutFrames.length > 0 || freezeRuns.length > 0)
                ? 'text-[var(--danger)]'
                : 'text-[var(--ok)]',
            )}>
              {!episode.deep_scanned
                ? t('深检中…', 'Scanning…')
                : blackoutFrames.length > 0
                  ? t(`黑屏 ${blackoutFrames.length} 抽检帧`, `Blackout (${blackoutFrames.length} frames)`)
                  : freezeRuns.length > 0
                    ? t(`冻帧 ${freezeRuns.length} 段`, `Freeze (${freezeRuns.length} runs)`)
                    : t('正常', 'Normal')}
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('控制滞后 / SPARC', 'Lag / SPARC')}</div>
            <div className={cn('mt-0.5 font-mono font-semibold', m?.lag_flagged ? 'text-[var(--warn)]' : m?.lag_is_hardware_characteristic ? 'text-sky-600 dark:text-sky-400' : 'text-[var(--fg-primary)]')}>
              {lagFrames > 0 ? `${lagFrames}f` : '0f'} · {sparcScore != null ? sparcScore.toFixed(2) : '—'}
            </div>
          </div>
          <div className="rounded bg-[var(--bg-panel)] p-2 border border-[var(--border-subtle)]">
            <div className="text-[10px] text-[var(--fg-muted)]">{t('视觉锐度中位数', 'Sharpness Med')}</div>
            <div className={cn(
              'mt-0.5 font-mono font-semibold',
              (m?.visual_blur_frames?.length ?? 0) > 0 ? 'text-[var(--warn)]' : 'text-[var(--fg-primary)]',
            )}>
              {sharpMed != null ? sharpMed.toFixed(1) : '—'}
            </div>
          </div>
        </div>

        {/* v2.2 Single-Episode Non-Destructive Remedies & Deep Visual Scan */}
        <div className="mt-2.5 space-y-1.5">
          {hasSuggestedTrim && (
            <Button variant="warning" size="sm" className="w-full" onClick={onAdoptSuggestedTrim}>
              <Scissors className="h-3.5 w-3.5" />
              <span>{t(`一键采纳裁剪 [${m.suggested_trim_in}–${m.suggested_trim_out}]`, `Adopt Trim [${m.suggested_trim_in}–${m.suggested_trim_out}]`)}</span>
            </Button>
          )}
          <div className="grid grid-cols-2 gap-1.5">
            {onToggleLagAlign && (m?.lag_flagged || m?.lag_is_hardware_characteristic || activeLagShift !== 0) && (
              <Button
                variant={activeLagShift !== 0 ? 'default' : 'outline'}
                size="xs"
                onClick={() => onToggleLagAlign(episode.episode_index, m?.suggested_lag_shift || activeLagShift || 2)}
                className="justify-center"
              >
                <Activity className="h-3 w-3" />
                <span>{activeLagShift !== 0 ? t(`已对齐 ${activeLagShift}f`, `Aligned ${activeLagShift}f`) : t(`对齐滞后 ${lagFrames}f`, `Align ${lagFrames}f`)}</span>
              </Button>
            )}
            {onToggleSmooth && (
              <Button
                variant={activeSmooth ? 'default' : 'outline'}
                size="xs"
                onClick={() => onToggleSmooth(episode.episode_index)}
                className="justify-center"
              >
                <Waves className="h-3 w-3" />
                <span>{activeSmooth ? t('已几何平滑 ✓', 'Smoothed ✓') : t('几何平滑', 'Geo Smooth')}</span>
              </Button>
            )}
            {onDeepVisualScan && (
              <Button
                variant="outline"
                size="xs"
                disabled={scanningVisual}
                onClick={() => {
                  const epIdx = episode.episode_index;
                  setScanningEp(epIdx);
                  void onDeepVisualScan(epIdx).finally(() =>
                    setScanningEp((cur) => (cur === epIdx ? null : cur)),
                  );
                }}
                className="col-span-2 justify-center"
              >
                {scanningVisual ? <Loader2 className="h-3 w-3 animate-spin" /> : <Eye className="h-3 w-3" />}
                <span>
                  {scanningVisual
                    ? t('深度视觉精扫中…', 'Deep Visual Scanning…')
                    : m?.deep_visual_scanned
                      ? t('重跑深度视觉精扫 (2 fps)', 'Re-run Deep Visual Scan (2 fps)')
                      : t('深度视觉精扫 (2 fps · 抓瞬间遮挡)', 'Deep Visual Scan (2 fps)')}
                </span>
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Diagnostic Issues List with Click-to-Jump */}
      <div className="space-y-2">
        <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
          <span>{t(`体检诊断明细 (${episode.issues.length})`, `Diagnostics (${episode.issues.length})`)}</span>
        </div>

        {episode.issues.length === 0 ? (
          <div className="flex items-center gap-2 rounded-lg border border-[var(--ok)]/25 bg-[var(--ok-soft)] p-2.5 text-xs text-[var(--ok)]">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{t('全部 23 项体检规则通过，未发现异常。', 'All 23 quality checks passed with no issues.')}</span>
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
                    : iss.severity === 'info'
                      ? 'border-sky-500/30 bg-sky-500/10'
                      : 'border-[var(--warn)]/30 bg-[var(--warn-soft)]',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className={cn(
                    'inline-flex items-center gap-1 font-semibold',
                    iss.severity === 'error'
                      ? 'text-[var(--danger)]'
                      : iss.severity === 'info'
                        ? 'text-sky-600 dark:text-sky-400'
                        : 'text-[var(--warn)]',
                  )}>
                    {iss.severity === 'error' ? (
                      <ShieldAlert className="h-3.5 w-3.5" />
                    ) : iss.severity === 'info' ? (
                      <Info className="h-3.5 w-3.5" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5" />
                    )}
                    <span>{getPlainRuleLabel(iss.rule, translateBackendText(iss.label, lang), lang)}</span>
                  </span>
                  {iss.frame_index !== null && (
                    <button
                      type="button"
                      onClick={() => onJumpToFrame(iss.frame_index!)}
                      className="inline-flex items-center gap-1 rounded bg-black/25 px-1.5 py-0.5 font-mono text-[10px] text-[var(--fg-primary)] hover:bg-black/45 cursor-pointer"
                    >
                      <Crosshair className="h-2.5 w-2.5" />
                      <span>{t(`跳至 ${iss.frame_index}f`, `Jump ${iss.frame_index}f`)}</span>
                    </button>
                  )}
                </div>
                <p className="mt-1 leading-relaxed text-[11px] text-[var(--fg-secondary)]">
                  {translateIssueMessage(iss, lang)}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Keyboard Shortcuts Reference */}
      <div className="space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
          <Keyboard className="h-3.5 w-3.5" />
          <span>{t('键盘流快捷键', 'Keyboard Shortcuts')}</span>
        </div>
        <div className="space-y-1">
          {SHORTCUTS.map(([keysZh, keysEn, descZh, descEn]) => (
            <div key={keysEn} className="flex items-center justify-between text-[11px]">
              <span className="text-[var(--fg-secondary)]">{t(descZh, descEn)}</span>
              <kbd className="rounded border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--fg-primary)]">
                {t(keysZh, keysEn)}
              </kbd>
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
}
