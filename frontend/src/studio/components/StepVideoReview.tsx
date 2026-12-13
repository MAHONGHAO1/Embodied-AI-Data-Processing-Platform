import { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  Check,
  Eye,
  Loader2,
  Pause,
  Play,
  RotateCcw,
  Scissors,
  Trash2,
  Undo2,
  Waves,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import {
  getEffectiveEpisodeStatus,
  getPlainRuleLabel,
  isEpisodeBadCandidate,
  isEpisodeSpikesResolved,
  isEpisodeTailMismatchResolved,
  isEpisodeTrimCandidate,
} from '../quality';
import type { DecisionState, StudioEpisodeDetail, StudioSessionSnapshot } from '../types';
import { SimpleVideoPlayer } from './SimpleVideoPlayer';
import { SmartVideoScrubber } from './SmartVideoScrubber';
import type { ReviewPresetFilter } from './StepInspectOverview';

interface StepVideoReviewProps {
  session: StudioSessionSnapshot;
  episodeDetail: StudioEpisodeDetail | undefined;
  selectedEp: number;
  initialFilter: ReviewPresetFilter;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  canUndo: boolean;
  onSelectEpisode: (epIdx: number) => void;
  onPrefetchEpisode: (epIdx: number) => void;
  onFrameChange: (frame: number) => void;
  onSeekFrame: (frame: number) => void;
  onTogglePlay: () => void;
  onPlaybackRateChange: (rate: number) => void;
  onSetDecision: (decision: DecisionState, autoAdvance: boolean) => void;
  onAdoptSuggestedTrim: () => void;
  onToggleLagAlign?: (episodeIndex: number, suggestedShift: number) => void;
  onToggleSmooth?: (episodeIndex: number) => void;
  onDeepVisualScan?: (episodeIndex: number) => Promise<void>;
  onClearTrim: () => void;
  onSetTrimIn: () => void;
  onSetTrimOut: () => void;
  onUndo: () => void;
  onBackToOverview: () => void;
  onNextStep: () => void;
  filteredEpisodesRef?: React.MutableRefObject<number[]>;
}

export function StepVideoReview({
  session,
  episodeDetail,
  selectedEp,
  initialFilter,
  currentFrame,
  playing,
  playbackRate,
  canUndo,
  onSelectEpisode,
  onPrefetchEpisode,
  onFrameChange,
  onSeekFrame,
  onTogglePlay,
  onPlaybackRateChange,
  onSetDecision,
  onAdoptSuggestedTrim,
  onToggleLagAlign,
  onToggleSmooth,
  onDeepVisualScan,
  onClearTrim,
  onSetTrimIn,
  onSetTrimOut,
  onUndo,
  onBackToOverview,
  onNextStep,
  filteredEpisodesRef,
}: StepVideoReviewProps) {
  const { lang, t } = useI18n();
  const [scanningEp, setScanningEp] = useState<number | null>(null);
  const [filterMode, setFilterMode] = useState<'issues' | 'all'>(
    initialFilter === 'all' || initialFilter === 'good' ? 'all' : 'issues',
  );
  const scrollParentRef = useRef<HTMLDivElement>(null);
  const scanningVisual = episodeDetail ? scanningEp === episodeDetail.episode_index : false;

  const issueEpisodes = useMemo(
    () =>
      session.episodes.filter(
        (ep) =>
          ep.issues.some((i) => i.severity !== 'info') ||
          isEpisodeBadCandidate(ep, session.recipe) ||
          isEpisodeTrimCandidate(ep),
      ),
    [session.episodes, session.recipe],
  );

  const { visibleEpisodes, effByEp } = useMemo(() => {
    const base = filterMode === 'issues' && issueEpisodes.length > 0 ? issueEpisodes : session.episodes;
    const effMap = new Map<number, ReturnType<typeof getEffectiveEpisodeStatus>>();
    const decorated = base.map((ep) => {
      const eff = getEffectiveEpisodeStatus(ep, session.recipe);
      effMap.set(ep.episode_index, eff);
      return { ep, eff };
    });
    const rank = { error: 0, warn: 1, good: 2 };
    decorated.sort(
      (a, b) =>
        rank[a.eff.grade] - rank[b.eff.grade] ||
        a.eff.score - b.eff.score ||
        a.ep.episode_index - b.ep.episode_index,
    );
    return { visibleEpisodes: decorated.map((d) => d.ep), effByEp: effMap };
  }, [filterMode, issueEpisodes, session.episodes, session.recipe]);

  const mobileStripEpisodes = useMemo(() => {
    if (visibleEpisodes.length <= 60) return visibleEpisodes;
    const selPos = Math.max(
      0,
      visibleEpisodes.findIndex((e) => e.episode_index === selectedEp),
    );
    const start = Math.max(0, Math.min(visibleEpisodes.length - 60, selPos - 25));
    return visibleEpisodes.slice(start, start + 60);
  }, [visibleEpisodes, selectedEp]);

  if (filteredEpisodesRef) {
    filteredEpisodesRef.current = visibleEpisodes.map((e) => e.episode_index);
  }

  const virtualizer = useVirtualizer({
    count: visibleEpisodes.length,
    getScrollElement: () => scrollParentRef.current,
    estimateSize: () => 58,
    overscan: 6,
    initialRect: { width: 228, height: 520 },
  });

  useEffect(() => {
    if (!scrollParentRef.current || scrollParentRef.current.clientHeight <= 0) return;
    const idx = visibleEpisodes.findIndex((e) => e.episode_index === selectedEp);
    if (idx >= 0) virtualizer.scrollToIndex(idx, { align: 'auto' });
  }, [selectedEp, visibleEpisodes, virtualizer]);

  const decisions = session.recipe.decisions || {};
  const trims = session.recipe.trims || {};
  const curDecision: DecisionState = decisions[String(selectedEp)] ?? 'unreviewed';
  const curTrim = trims[String(selectedEp)] ?? null;
  const hasSuggestedTrim =
    episodeDetail?.metrics?.suggested_trim_in != null && episodeDetail?.metrics?.suggested_trim_out != null;

  const curTimeS = useMemo(() => {
    if (!episodeDetail) return 0;
    const t0 = episodeDetail.timestamps[0] ?? 0;
    const raw = episodeDetail.timestamps[Math.min(currentFrame, Math.max(0, episodeDetail.row_count - 1))];
    return Number.isFinite(raw) ? Math.max(0, raw - t0) : currentFrame / Math.max(1, session.fps);
  }, [episodeDetail, currentFrame, session.fps]);

  const primaryTag = useMemo(() => {
    if (!episodeDetail) return '';
    if (curDecision === 'drop') return t('已标记剔除', 'Marked Drop');
    const spikesFixed = isEpisodeSpikesResolved(episodeDetail, session.recipe);
    const tailFixed = isEpisodeTailMismatchResolved(episodeDetail, session.recipe);
    const epKey = String(episodeDetail.episode_index);
    const lagFixed = (session.recipe.lag_shifts?.[epKey] ?? 0) !== 0;
    const smoothFixed = Boolean(session.recipe.smooth_configs?.[epKey]);
    const remaining = episodeDetail.issues.filter(
      (i) =>
        i.severity !== 'info' &&
        !(curTrim && i.rule === 'head_tail_idle') &&
        !(spikesFixed && i.rule === 'signal_step_spike') &&
        !(tailFixed && i.rule === 'video_frame_count') &&
        !(lagFixed && i.rule === 'state_action_lag') &&
        !(smoothFixed && i.rule === 'high_action_jerk'),
    );
    if (remaining.length === 0) {
      if (spikesFixed && curTrim) return t('已修飞点+剪头尾 · 正常', 'Spikes Fixed & Trimmed · Clean');
      if (spikesFixed) return t('已修飞点 · 正常', 'Spikes Fixed · Clean');
      if (tailFixed) return t('已截齐尾帧 · 正常', 'Tail Aligned · Clean');
      return curTrim ? t('已剪头尾 · 正常', 'Trimmed · Clean') : t('检测正常', 'Clean');
    }
    return getPlainRuleLabel(remaining[0].rule, remaining[0].label, lang);
  }, [episodeDetail, curDecision, curTrim, session.recipe, lang, t]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Slim Sub-header */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 sm:px-5">
        <div className="flex items-center gap-2 min-w-0">
          <Button variant="ghost" size="sm" onClick={onBackToOverview} className="gap-1 px-2">
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>{t('总览', 'Overview')}</span>
          </Button>
          <span className="font-mono text-xs text-[var(--fg-muted)] truncate">
            {t('保留', 'Kept')} {session.summary.episodes_after}/{session.summary.episodes_before}
          </span>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {canUndo && (
            <Button variant="outline" size="sm" onClick={onUndo} className="h-8 gap-1">
              <Undo2 className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{t('撤销', 'Undo')}</span>
            </Button>
          )}
          <Button variant="default" size="sm" onClick={onNextStep} className="h-8 gap-1">
            <span>{t('下一步：标注与切段', 'Next: Annotate & Split')}</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {/* Mobile Portrait (<lg): Compact Horizontal Episode Pill Strip (Gives 100% Width to Video!) */}
      <div className="flex items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2 lg:hidden">
        <button
          type="button"
          disabled={issueEpisodes.length === 0}
          onClick={() => setFilterMode((m) => (m === 'issues' ? 'all' : 'issues'))}
          className="shrink-0 rounded-md border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2 py-1 text-[11px] font-medium text-[var(--fg-primary)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
        >
          {filterMode === 'issues' && issueEpisodes.length > 0
            ? t(`异常(${issueEpisodes.length})`, `Issues(${issueEpisodes.length})`)
            : t(`全部(${session.episodes.length})`, `All(${session.episodes.length})`)}
        </button>
        <div className="flex flex-1 items-center gap-1.5 overflow-x-auto">
          {mobileStripEpisodes.map((ep) => {
            const key = String(ep.episode_index);
            const isSel = ep.episode_index === selectedEp;
            const dec = decisions[key] ?? 'unreviewed';
            const eff = effByEp.get(ep.episode_index) ?? getEffectiveEpisodeStatus(ep, session.recipe);
            const dot =
              dec === 'drop'
                ? 'bg-slate-400'
                : eff.grade === 'error'
                  ? 'bg-rose-700'
                  : eff.grade === 'warn'
                    ? 'bg-amber-600'
                    : 'bg-emerald-600';
            return (
              <button
                key={ep.episode_index}
                type="button"
                onClick={() => onSelectEpisode(ep.episode_index)}
                className={cn(
                  'inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2.5 py-1 font-mono text-xs cursor-pointer',
                  isSel
                    ? 'border-indigo-600 bg-indigo-50 text-indigo-800 font-semibold dark:bg-indigo-500/20 dark:text-indigo-200'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--fg-secondary)]',
                  dec === 'drop' && 'opacity-50 line-through',
                )}
              >
                <span className={cn('h-1.5 w-1.5 rounded-full', dot)} />
                <span>#{ep.episode_index}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Main Content: Desktop Left Rail + Full Video Stage */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Desktop Only Left Rail (lg+) */}
        <aside className="hidden lg:flex h-full w-[228px] shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-panel)]">
          <div className="border-b border-[var(--border-subtle)] p-2.5">
            <div className="grid grid-cols-2 gap-1 rounded-lg bg-[var(--bg-muted)] p-0.5 text-xs">
              <button
                type="button"
                disabled={issueEpisodes.length === 0}
                onClick={() => setFilterMode('issues')}
                className={cn(
                  'rounded-md py-1 font-medium transition-colors',
                  issueEpisodes.length === 0 ? 'opacity-45 cursor-not-allowed' : 'cursor-pointer',
                  filterMode === 'issues' && issueEpisodes.length > 0
                    ? 'bg-[var(--bg-panel)] text-[var(--fg-primary)] shadow-2xs'
                    : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                )}
              >
                {t(`异常 (${issueEpisodes.length})`, `Issues (${issueEpisodes.length})`)}
              </button>
              <button
                type="button"
                onClick={() => setFilterMode('all')}
                className={cn(
                  'rounded-md py-1 font-medium transition-colors cursor-pointer',
                  filterMode === 'all' || issueEpisodes.length === 0
                    ? 'bg-[var(--bg-panel)] text-[var(--fg-primary)] shadow-2xs'
                    : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                )}
              >
                {t(`全部 (${session.episodes.length})`, `All (${session.episodes.length})`)}
              </button>
            </div>
          </div>

          <div ref={scrollParentRef} className="flex-1 overflow-y-auto p-2">
            <div style={{ height: `${virtualizer.getTotalSize()}px`, width: '100%', position: 'relative' }}>
              {virtualizer.getVirtualItems().map((vRow) => {
                const ep = visibleEpisodes[vRow.index];
                const key = String(ep.episode_index);
                const isSelected = ep.episode_index === selectedEp;
                const dec = decisions[key] ?? 'unreviewed';
                const isTrimmed = Boolean(trims[key]);
                const eff = effByEp.get(ep.episode_index) ?? getEffectiveEpisodeStatus(ep, session.recipe);
                const firstIssue = ep.issues.find((i) => i.severity !== 'info');
                const dotColor =
                  dec === 'drop'
                    ? 'bg-slate-400'
                    : eff.grade === 'error'
                      ? 'bg-rose-700'
                      : eff.grade === 'warn'
                        ? 'bg-amber-600'
                        : 'bg-emerald-600';

                return (
                  <div
                    key={ep.episode_index}
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      height: `${vRow.size}px`,
                      transform: `translateY(${vRow.start}px)`,
                    }}
                    className="pb-1"
                  >
                    <button
                      type="button"
                      onClick={() => onSelectEpisode(ep.episode_index)}
                      onMouseEnter={() => onPrefetchEpisode(ep.episode_index)}
                      className={cn(
                        'flex h-full w-full flex-col justify-center gap-0.5 rounded-lg border px-2.5 text-left transition-colors cursor-pointer',
                        isSelected
                          ? 'border-indigo-500/50 bg-indigo-50/70 dark:bg-indigo-500/15'
                          : 'border-transparent hover:bg-[var(--bg-muted)]/70',
                        dec === 'drop' && 'opacity-50',
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className={cn('h-2 w-2 shrink-0 rounded-full', dotColor)} />
                          <span className="font-mono text-xs font-bold text-[var(--fg-primary)]">
                            #{ep.episode_index}
                          </span>
                        </div>
                        <span className="font-mono text-[11px] text-[var(--fg-muted)]">
                          {dec === 'drop'
                            ? t('已删', 'Drop')
                            : dec === 'keep'
                              ? t('已留', 'Keep')
                              : isTrimmed
                                ? t('已剪', 'Trim')
                                : `${eff.score}`}
                        </span>
                      </div>
                      <div className="truncate text-[11px] text-[var(--fg-secondary)]">
                        {firstIssue ? getPlainRuleLabel(firstIssue.rule, firstIssue.label, lang) : t('正常', 'Clean')}
                      </div>
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </aside>

        {/* Video Stage */}
        <main className="flex min-w-0 flex-1 flex-col overflow-y-auto p-3 sm:p-5 gap-3">
          {episodeDetail ? (
            <>
              {/* Ultra-Concise Single Status Strip + v2.2 Remedies */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3.5 py-2 text-xs">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-mono font-bold text-[var(--fg-primary)] shrink-0">
                    #{episodeDetail.episode_index}
                  </span>
                  <span className="h-3 w-px bg-[var(--border-subtle)] shrink-0" />
                  <span className="truncate font-medium text-[var(--fg-secondary)]">{primaryTag}</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {onToggleLagAlign && (episodeDetail.metrics?.lag_flagged || episodeDetail.metrics?.lag_is_hardware_characteristic || (session.recipe.lag_shifts?.[String(episodeDetail.episode_index)] ?? 0) !== 0) && (
                    <Button
                      variant={(session.recipe.lag_shifts?.[String(episodeDetail.episode_index)] ?? 0) !== 0 ? 'default' : 'outline'}
                      size="xs"
                      onClick={() =>
                        onToggleLagAlign(
                          episodeDetail.episode_index,
                          episodeDetail.metrics?.suggested_lag_shift || session.recipe.lag_shifts?.[String(episodeDetail.episode_index)] || 2,
                        )
                      }
                    >
                      <Activity className="h-3 w-3" />
                      <span>
                        {(session.recipe.lag_shifts?.[String(episodeDetail.episode_index)] ?? 0) !== 0
                          ? t('已对齐滞后', 'Lag Aligned')
                          : t(`对齐滞后 ${episodeDetail.metrics?.lag_frames ?? 0}f`, `Align ${episodeDetail.metrics?.lag_frames ?? 0}f`)}
                      </span>
                    </Button>
                  )}
                  {onToggleSmooth && (
                    <Button
                      variant={session.recipe.smooth_configs?.[String(episodeDetail.episode_index)] ? 'default' : 'outline'}
                      size="xs"
                      onClick={() => onToggleSmooth(episodeDetail.episode_index)}
                    >
                      <Waves className="h-3 w-3" />
                      <span>{session.recipe.smooth_configs?.[String(episodeDetail.episode_index)] ? t('已平滑 ✓', 'Smoothed ✓') : t('几何平滑', 'Geo Smooth')}</span>
                    </Button>
                  )}
                  {onDeepVisualScan && (
                    <Button
                      variant="outline"
                      size="xs"
                      disabled={scanningVisual}
                      onClick={() => {
                        const epIdx = episodeDetail.episode_index;
                        setScanningEp(epIdx);
                        void onDeepVisualScan(epIdx).finally(() =>
                          setScanningEp((cur) => (cur === epIdx ? null : cur)),
                        );
                      }}
                    >
                      {scanningVisual ? <Loader2 className="h-3 w-3 animate-spin" /> : <Eye className="h-3 w-3" />}
                      <span>{scanningVisual ? t('精扫中…', 'Scanning…') : t('视觉精扫', 'Visual Scan')}</span>
                    </Button>
                  )}
                  <span className="shrink-0 font-mono font-bold text-[var(--fg-primary)] pl-1">
                    {(() => {
                      const effScore = getEffectiveEpisodeStatus(episodeDetail, session.recipe).score;
                      return effScore > episodeDetail.score
                        ? `${episodeDetail.score} → ${effScore} ${t('分', 'pts')}`
                        : `${effScore} ${t('分', 'pts')}`;
                    })()}
                  </span>
                </div>
              </div>

              {/* Video Viewport */}
              <SimpleVideoPlayer
                episode={episodeDetail}
                fps={session.fps}
                currentFrame={currentFrame}
                playing={playing}
                playbackRate={playbackRate}
                trim={curTrim}
                onFrameChange={onFrameChange}
              />

              {/* Smart Scrubber + Compact Controls */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3 space-y-2.5">
                <SmartVideoScrubber
                  episode={episodeDetail}
                  currentFrame={currentFrame}
                  trim={curTrim}
                  onSeekFrame={onSeekFrame}
                />

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Button variant="default" size="sm" onClick={onTogglePlay} className="h-8 min-w-[76px]">
                      {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                      <span>{playing ? t('暂停', 'Pause') : t('播放', 'Play')}</span>
                    </Button>
                    <div className="flex items-center gap-0.5 rounded-lg bg-[var(--bg-muted)] p-0.5 text-xs">
                      {[0.5, 1, 2, 4, 5].map((spd) => (
                        <button
                          key={spd}
                          type="button"
                          onClick={() => onPlaybackRateChange(spd)}
                          className={cn(
                            'rounded-md px-2 py-0.5 font-mono text-[11px] transition-colors cursor-pointer',
                            playbackRate === spd
                              ? 'bg-[var(--bg-panel)] text-[var(--fg-primary)] font-semibold shadow-2xs'
                              : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                          )}
                        >
                          {spd}x
                        </button>
                      ))}
                    </div>
                    <span className="font-mono text-xs text-[var(--fg-muted)]">
                      {curTimeS.toFixed(1)}s / {episodeDetail.duration_s.toFixed(1)}s
                    </span>
                  </div>

                  <div className="flex items-center gap-1">
                    <Button variant="ghost" size="xs" onClick={onSetTrimIn} title={t('设为起点', 'Set Trim In')}>
                      {t('设起点', 'Set In')}
                    </Button>
                    <Button variant="ghost" size="xs" onClick={onSetTrimOut} title={t('设为终点', 'Set Trim Out')}>
                      {t('设终点', 'Set Out')}
                    </Button>
                    {curTrim && (
                      <Button variant="ghost" size="xs" onClick={onClearTrim} title={t('取消裁剪', 'Reset Trim')}>
                        <RotateCcw className="h-3 w-3" />
                        <span>{t('还原', 'Reset')}</span>
                      </Button>
                    )}
                  </div>
                </div>
              </div>

              {/* 3 Razor-Sharp Action Buttons */}
              <div className="grid grid-cols-3 gap-2.5">
                <Button
                  variant={curDecision === 'keep' ? 'success' : 'outline'}
                  size="lg"
                  onClick={() => {
                    const next = curDecision === 'keep' ? 'unreviewed' : 'keep';
                    onSetDecision(next, next === 'keep');
                  }}
                  className="h-11 font-semibold"
                >
                  <Check className="h-4 w-4" />
                  <span>{curDecision === 'keep' ? t('已保留', 'Kept') : t('保留', 'Keep')}</span>
                </Button>

                <Button
                  variant={curTrim ? 'warning' : 'outline'}
                  size="lg"
                  disabled={!hasSuggestedTrim && !curTrim}
                  onClick={curTrim ? onClearTrim : onAdoptSuggestedTrim}
                  className="h-11 font-semibold"
                >
                  <Scissors className="h-4 w-4" />
                  <span>
                    {curTrim
                      ? t('已剪头尾', 'Trimmed')
                      : hasSuggestedTrim
                        ? t('剪头尾', 'Trim Idle')
                        : t('无需裁剪', 'No Trim')}
                  </span>
                </Button>

                <Button
                  variant={curDecision === 'drop' ? 'danger' : 'outline'}
                  size="lg"
                  onClick={() => {
                    const next = curDecision === 'drop' ? 'unreviewed' : 'drop';
                    onSetDecision(next, next === 'drop');
                  }}
                  className="h-11 font-semibold"
                >
                  <Trash2 className="h-4 w-4" />
                  <span>{curDecision === 'drop' ? t('已剔除', 'Dropped') : t('剔除', 'Drop')}</span>
                </Button>
              </div>
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>{t('加载中…', 'Loading…')}</span>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
