import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Check,
  Clock,
  Film,
  Layers,
  Loader2,
  RotateCcw,
  Scissors,
  ShieldCheck,
  Sparkles,
  Undo2,
  Video,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import {
  computeDatasetOverviewStats,
  computeDimensionScores,
  computeRuleBoard,
  computeScoreHistogram,
  formatDurationCN,
  getPlainRuleLabel,
  isEpisodeBadCandidate,
  isEpisodeTrimCandidate,
} from '../quality';
import type { DatasetInsights, StudioSessionSnapshot } from '../types';
import { DatasetInsightsPanel } from './DatasetInsightsPanel';

export type ReviewPresetFilter = 'issues' | 'all' | 'bad' | 'trim' | 'good';

interface StepInspectOverviewProps {
  session: StudioSessionSnapshot;
  insights: DatasetInsights | null;
  insightsLoading: boolean;
  busy: boolean;
  canUndo: boolean;
  onAutoClean: (options: { dropBad: boolean; trimIdle: boolean; repairSpikes?: boolean }) => Promise<void>;
  onDropDuplicates: (episodeIndices: number[]) => Promise<void>;
  onAlignTailMismatches?: () => Promise<void>;
  onResetAll: () => void;
  onUndo: () => void;
  onOpenVideoReview: (preset: ReviewPresetFilter, jumpEpisode?: number) => void;
  onEditMappingClick?: () => void;
  onNextStep: () => void;
}

export function StepInspectOverview({
  session,
  insights,
  insightsLoading,
  busy,
  canUndo,
  onAutoClean,
  onDropDuplicates,
  onAlignTailMismatches,
  onResetAll,
  onUndo,
  onOpenVideoReview,
  onEditMappingClick,
  onNextStep,
}: StepInspectOverviewProps) {
  // Safety gate: lossless repairs default ON; whole-episode deletion defaults OFF to prevent accidental mass drops
  const { lang, t } = useI18n();
  const [dropBad, setDropBad] = useState(false);
  const [trimIdle, setTrimIdle] = useState(true);
  const [repairSpikes, setRepairSpikes] = useState(true);
  const [confirmMassDrop, setConfirmMassDrop] = useState(false);
  const [didAutoDrop, setDidAutoDrop] = useState(false);
  const prevBadUndroppedRef = useRef<number>(0);
  const prevDeepCompletedRef = useRef<number>(session.deep_scan.completed);
  const [newlyFoundAlert, setNewlyFoundAlert] = useState<number>(0);

  const stats = useMemo(() => computeDatasetOverviewStats(session), [session]);
  const dimensions = useMemo(
    () => computeDimensionScores(session.episodes, session.recipe, lang),
    [session.episodes, session.recipe, lang],
  );
  const histogram = useMemo(
    () => computeScoreHistogram(session.episodes, session.recipe),
    [session.episodes, session.recipe],
  );
  const ruleBoard = useMemo(
    () => computeRuleBoard(session.episodes, session.recipe, lang),
    [session.episodes, session.recipe, lang],
  );
  const histMax = useMemo(
    () => Math.max(1, ...histogram.map((b) => Math.max(b.before, b.after))),
    [histogram],
  );
  const passedRulesCount = useMemo(
    () => ruleBoard.filter((r) => r.hitAfter === 0).length,
    [ruleBoard],
  );

  useEffect(() => {
    const deepProgressed = session.deep_scan.completed > prevDeepCompletedRef.current;
    prevDeepCompletedRef.current = session.deep_scan.completed;
    if (didAutoDrop && deepProgressed && stats.badUndroppedCount > prevBadUndroppedRef.current) {
      setNewlyFoundAlert(stats.badUndroppedCount);
    } else if (stats.badUndroppedCount === 0) {
      setNewlyFoundAlert(0);
    }
    prevBadUndroppedRef.current = stats.badUndroppedCount;
  }, [didAutoDrop, stats.badUndroppedCount, session.deep_scan.completed]);

  const s = session.summary;
  const scoreDisplay = s.avg_score_after;
  const scoreImproved = s.score_delta > 0.4;
  const ringStroke =
    scoreDisplay >= 85
      ? 'stroke-indigo-700 dark:stroke-indigo-400'
      : scoreDisplay >= 70
        ? 'stroke-amber-600 dark:stroke-amber-400'
        : 'stroke-rose-700 dark:stroke-rose-400';

  const ringRadius = 52;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringDashOffset = ringCircumference * (1 - Math.max(0, Math.min(100, scoreDisplay)) / 100);

  const projectedDropCount = useMemo(() => {
    if (!dropBad) return 0;
    const dec = session.recipe.decisions || {};
    const rep = session.recipe.spike_repairs || {};
    let count = 0;
    for (const ep of session.episodes) {
      const k = String(ep.episode_index);
      if (dec[k] === 'drop') continue;
      let nextRep = rep[k];
      if (repairSpikes && !nextRep?.length && ep.metrics?.repairable_spikes?.length) {
        nextRep = ep.metrics.repairable_spikes.map((r) => ({ column: r.column, frame: r.frame, dims: [...r.dims] }));
      }
      const projRecipe = nextRep?.length
        ? { ...session.recipe, spike_repairs: { ...rep, [k]: nextRep } }
        : session.recipe;
      if (isEpisodeBadCandidate(ep, projRecipe)) count += 1;
    }
    return count;
  }, [dropBad, repairSpikes, session.episodes, session.recipe]);

  const nothingLeftToAutoFix =
    (!dropBad || projectedDropCount === 0) &&
    (!trimIdle || stats.trimUnappliedCount === 0) &&
    (!repairSpikes || stats.spikeRepairUnappliedCount === 0);

  const pendingDropRatio =
    dropBad && stats.totalEpisodes > 0 ? projectedDropCount / stats.totalEpisodes : 0;

  const executeAutoClean = async () => {
    setConfirmMassDrop(false);
    if (dropBad) setDidAutoDrop(true);
    setNewlyFoundAlert(0);
    await onAutoClean({ dropBad, trimIdle, repairSpikes });
  };

  const handleRunAutoClean = async () => {
    if (dropBad && projectedDropCount > 0 && pendingDropRatio >= 0.2) {
      setConfirmMassDrop(true);
      return;
    }
    await executeAutoClean();
  };

  const handleDropNewlyFound = async () => {
    const ratio = stats.totalEpisodes > 0 ? stats.badUndroppedCount / stats.totalEpisodes : 0;
    if (stats.badUndroppedCount > 0 && ratio >= 0.2) {
      setDropBad(true);
      setTrimIdle(false);
      setRepairSpikes(false);
      setConfirmMassDrop(true);
      return;
    }
    setNewlyFoundAlert(0);
    await onAutoClean({ dropBad: true, trimIdle: false, repairSpikes: false });
  };

  const decisions = session.recipe.decisions || {};
  const trims = session.recipe.trims || {};
  const deepScan = session.deep_scan;

  return (
    <main className="flex-1 overflow-y-auto px-3 py-4 sm:px-6 sm:py-6">
      <div className="mx-auto max-w-6xl space-y-4">
        {/* Stage-2 Background Video Scan Bar */}
        {deepScan.status === 'running' && (
          <div className="flex items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3.5 py-2 text-xs text-indigo-800 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-200">
            <div className="flex items-center gap-2 font-medium">
              <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
              <span>{t(`视频深度扫描 ${deepScan.completed}/${deepScan.total}`, `Deep Video Scan ${deepScan.completed}/${deepScan.total}`)}</span>
            </div>
            <div className="h-1.5 w-28 sm:w-40 overflow-hidden rounded-full bg-indigo-200/70 dark:bg-indigo-950">
              <div
                className="h-full rounded-full bg-indigo-700 dark:bg-indigo-400 transition-all"
                style={{ width: `${Math.round((deepScan.completed / Math.max(1, deepScan.total)) * 100)}%` }}
              />
            </div>
          </div>
        )}

        {/* Systemic Hard-Error Mapping/Format Warning (>50% episodes hit same hard error) */}
        {stats.systemicHardError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-300/80 bg-rose-50/80 px-3.5 py-2.5 text-xs text-rose-800 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-200"
          >
            <div className="flex items-center gap-2 font-medium">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>
                {t(
                  `全集 ${stats.systemicHardError.count}/${stats.systemicHardError.total} 条（${Math.round(stats.systemicHardError.ratio * 100)}%）均命中同一硬错误「${stats.systemicHardError.label}」——疑似字段映射或目录结构不匹配，建议先检查映射而非直接删除。`,
                  `${stats.systemicHardError.count}/${stats.systemicHardError.total} episodes (${Math.round(stats.systemicHardError.ratio * 100)}%) hit the same hard error "${getPlainRuleLabel(stats.systemicHardError.rule, stats.systemicHardError.label, lang)}" — likely a schema mapping or folder layout mismatch. Check mapping before dropping.`,
                )}
              </span>
            </div>
            {onEditMappingClick && (
              <Button variant="outline" size="xs" onClick={onEditMappingClick}>
                {t('检查字段映射', 'Inspect Field Mapping')}
              </Button>
            )}
          </div>
        )}

        {/* 1-Click Self-Rescue Banner for Camera/Table Tail Frame Mismatch */}
        {stats.tailMismatchUnalignedCount > 0 && onAlignTailMismatches && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/80 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
            <div className="flex items-center gap-2 font-medium">
              <Scissors className="h-3.5 w-3.5 shrink-0 text-amber-700 dark:text-amber-300" />
              <span>
                {t(
                  `检测到 ${stats.tailMismatchUnalignedCount} 条轨迹相机画面帧数少于关节表（常见于停录截断），原样导出会触发帧数越界报错。`,
                  `${stats.tailMismatchUnalignedCount} episode(s) have fewer camera frames than tabular rows (typical Ctrl+C stop cutoff). Unaligned export will fail.`,
                )}
              </span>
            </div>
            <Button
              variant="warning"
              size="xs"
              disabled={busy}
              onClick={() => void onAlignTailMismatches()}
            >
              {t('一键按最短流安全截齐', '1-Click Align Tail Frames')}
            </Button>
          </div>
        )}

        {/* Post-scan newly discovered alert */}
        {newlyFoundAlert > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/70 bg-[var(--warn-soft)] px-3.5 py-2 text-xs text-[var(--warn)]">
            <div className="flex items-center gap-2 font-medium">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>{t(`视频深检新发现 ${newlyFoundAlert} 条故障轨迹`, `Deep scan found ${newlyFoundAlert} more faulty episodes`)}</span>
            </div>
            <Button
              variant="warning"
              size="xs"
              disabled={busy}
              onClick={() => void handleDropNewlyFound()}
            >
              {t('一并剔除', 'Drop All')}
            </Button>
          </div>
        )}

        {/* 16:9 Widescreen 2-Column Architecture (Stacks cleanly to 1 column on 9:16 mobile) */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-stretch">
          {/* LEFT COLUMN (5 cols): Health Score Ring + 3 Minimal Quality Dimension Bars */}
          <section className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-[var(--fg-primary)]">{t('三项核心质检评分', 'Core Quality Dimensions')}</h2>
              <span className="rounded-md bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[11px] text-[var(--fg-secondary)]">
                {session.format_version}
              </span>
            </div>

            {/* Score Ring */}
            <div className="my-5 flex flex-col items-center justify-center">
              <div className="relative flex h-32 w-32 items-center justify-center">
                <svg className="h-32 w-32 -rotate-90" viewBox="0 0 124 124" aria-hidden="true">
                  <circle
                    cx="62"
                    cy="62"
                    r={ringRadius}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="8"
                    className="text-slate-100 dark:text-slate-800"
                  />
                  <circle
                    cx="62"
                    cy="62"
                    r={ringRadius}
                    fill="none"
                    strokeWidth="8"
                    strokeLinecap="round"
                    strokeDasharray={ringCircumference}
                    strokeDashoffset={ringDashOffset}
                    className={cn('transition-all duration-500 ease-out', ringStroke)}
                  />
                </svg>
                <div className="absolute inset-0 flex flex-col items-center justify-center">
                  <span className="font-mono text-4xl font-extrabold tracking-tight leading-none text-[var(--fg-primary)]">
                    {Math.round(scoreDisplay)}
                  </span>
                  <span className="mt-1 text-[11px] font-medium text-[var(--fg-muted)]">{t('综合评分', 'Overall')}</span>
                </div>
              </div>

              {scoreImproved && (
                <div className="mt-2 inline-flex items-center gap-1 rounded-md bg-[var(--ok-soft)] px-2 py-0.5 font-mono text-xs font-semibold text-[var(--ok)]">
                  <span>{Math.round(s.avg_score_before)} → {Math.round(scoreDisplay)}</span>
                  <span>(+{Math.round(s.score_delta)})</span>
                </div>
              )}
            </div>

            {/* 3 Minimalist Dimension Bars (Zero Filler Subtitles; Details on Hover) */}
            <div className="space-y-3">
              {dimensions.map((dim) => {
                const barColor =
                  dim.after >= 85
                    ? 'bg-indigo-700 dark:bg-indigo-400'
                    : dim.after >= 70
                      ? 'bg-amber-600 dark:bg-amber-400'
                      : 'bg-rose-700 dark:bg-rose-400';
                return (
                  <div key={dim.key} title={dim.subtitle} className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-[var(--fg-primary)]">{dim.title}</span>
                      <span className="font-mono font-semibold text-[var(--fg-primary)]">
                        {dim.after > dim.before && (
                          <span className="mr-1.5 font-normal text-[var(--fg-muted)] line-through">{dim.before}</span>
                        )}
                        {dim.after}
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
                      <div
                        className={cn('h-full rounded-full transition-all duration-500', barColor)}
                        style={{ width: `${dim.after}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Compact Icon Facts Footer */}
            <div className="mt-5 grid grid-cols-3 gap-2 border-t border-[var(--border-subtle)] pt-3.5 text-xs text-[var(--fg-secondary)]">
              <div className="flex items-center gap-1.5" title={t('保留轨迹 / 总轨迹数', 'Kept / total episodes')}>
                <Layers className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
                <span className="font-mono font-semibold text-[var(--fg-primary)]">
                  {stats.keptEpisodes}/{stats.totalEpisodes}
                </span>
              </div>
              <div className="flex items-center gap-1.5" title={t('总时长', 'Total duration')}>
                <Clock className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
                <span className="font-mono">{formatDurationCN(stats.totalDurationS, lang)}</span>
              </div>
              <div className="flex items-center gap-1.5 justify-end" title={t('相机数与任务数', 'Cameras & tasks')}>
                <Video className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
                <span className="font-mono">{t(`${stats.cameraCount}机·${stats.uniqueTasksCount}任务`, `${stats.cameraCount} cam · ${stats.uniqueTasksCount} task`)}</span>
              </div>
            </div>
          </section>

          {/* RIGHT COLUMN (7 cols): 3 Hairline KPIs + Refined Episode Matrix + Auto-Clean Action */}
          <div className="lg:col-span-7 flex flex-col gap-4">
            {/* 3 Restrained Hairline KPI Cards (Zero Candy Pastel Borders) */}
            <section className="grid grid-cols-3 gap-3">
              <button
                type="button"
                onClick={() => onOpenVideoReview('good')}
                title={t('点击抽查健康数据', 'Inspect healthy episodes')}
                className="flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 sm:p-4 text-left transition-colors hover:border-indigo-300 dark:hover:border-indigo-500/40 cursor-pointer"
              >
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--fg-secondary)]">
                  <span className="h-2 w-2 rounded-full bg-emerald-600 dark:bg-emerald-400" />
                  <span>{t('健康', 'Healthy')}</span>
                </div>
                <div className="mt-2 font-mono text-2xl sm:text-3xl font-bold text-[var(--fg-primary)]">
                  {stats.healthyCount}
                </div>
              </button>

              <button
                type="button"
                onClick={() => onOpenVideoReview('trim')}
                title={
                  stats.trimSavingsSeconds > 0
                    ? t(`首尾发呆可省约 ${stats.trimSavingsSeconds.toFixed(1)} 秒，点击抽查`, `Trimming idle ends saves ~${stats.trimSavingsSeconds.toFixed(1)}s`)
                    : t('点击查看可裁剪轨迹', 'Inspect trimmable episodes')
                }
                className="flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 sm:p-4 text-left transition-colors hover:border-indigo-300 dark:hover:border-indigo-500/40 cursor-pointer"
              >
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--fg-secondary)]">
                  <span className="h-2 w-2 rounded-full bg-amber-600 dark:bg-amber-400" />
                  <span>{t('可裁剪', 'Trimmable')}</span>
                </div>
                <div className="mt-2 flex items-baseline gap-1.5">
                  <span className="font-mono text-2xl sm:text-3xl font-bold text-[var(--fg-primary)]">
                    {stats.trimCandidateCount}
                  </span>
                  {s.trimmed_episodes > 0 && (
                    <span className="text-[11px] font-medium text-[var(--ok)]">{t(`已剪 ${s.trimmed_episodes}`, `${s.trimmed_episodes} trimmed`)}</span>
                  )}
                </div>
              </button>

              <button
                type="button"
                onClick={() => onOpenVideoReview('bad')}
                title={t('含黑屏、飞点、不动或低分，点击抽查', 'Blackout, spikes, frozen, or low score')}
                className="flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 sm:p-4 text-left transition-colors hover:border-indigo-300 dark:hover:border-indigo-500/40 cursor-pointer"
              >
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--fg-secondary)]">
                  <span className="h-2 w-2 rounded-full bg-rose-700 dark:bg-rose-400" />
                  <span>{t('异常', 'Errors')}</span>
                </div>
                <div className="mt-2 flex items-baseline gap-1.5">
                  <span className="font-mono text-2xl sm:text-3xl font-bold text-[var(--fg-primary)]">
                    {stats.badCandidateCount}
                  </span>
                  {s.dropped_count > 0 && (
                    <span className="text-[11px] font-medium text-[var(--fg-muted)]">{t(`已删 ${s.dropped_count}`, `${s.dropped_count} dropped`)}</span>
                  )}
                </div>
              </button>
            </section>

            {/* Refined Engineering Matrix Grid (Crisp Hairline Cells + Restrained Dot, ZERO Toy Blocks!) */}
            <section className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs flex flex-col justify-between gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-[var(--fg-primary)]">{t('全集健康色块图', 'Episode Health Matrix')}</h3>
                {stats.issueBreakdown.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {stats.issueBreakdown.slice(0, 3).map((item) => (
                      <span
                        key={item.rule}
                        className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-0.5 text-[11px] text-[var(--fg-secondary)]"
                      >
                        <span
                          className={cn(
                            'h-1.5 w-1.5 rounded-full',
                            item.severity === 'error' ? 'bg-rose-700' : 'bg-amber-600',
                          )}
                        />
                        <span>{getPlainRuleLabel(item.rule, item.label, lang)} {item.count}</span>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div
                className={cn(
                  'grid gap-1.5',
                  session.episodes.length > 60
                    ? 'grid-cols-8 sm:grid-cols-12 max-h-36 overflow-y-auto pr-1'
                    : 'grid-cols-4 sm:grid-cols-6',
                )}
              >
                {session.episodes.map((ep) => {
                  const key = String(ep.episode_index);
                  const isDropped = decisions[key] === 'drop';
                  const isTrimmed = Boolean(trims[key]);
                  const isBad = isEpisodeBadCandidate(ep, session.recipe);
                  const isTrim = isEpisodeTrimCandidate(ep);
                  const primaryLabel = ep.issues[0]
                    ? getPlainRuleLabel(ep.issues[0].rule, ep.issues[0].label, lang)
                    : t('健康', 'Healthy');

                  let dotClass = 'bg-emerald-600 dark:bg-emerald-400';
                  let cellClass =
                    'border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--fg-primary)] hover:border-indigo-400';
                  if (isDropped) {
                    dotClass = 'bg-slate-300 dark:bg-slate-600';
                    cellClass =
                      'border-transparent bg-[var(--bg-muted)]/60 text-[var(--fg-muted)] line-through opacity-50 hover:opacity-80';
                  } else if (isBad) {
                    dotClass = 'bg-rose-700 dark:bg-rose-400';
                    cellClass =
                      'border-rose-200 bg-rose-50/50 text-[var(--fg-primary)] hover:border-rose-400 dark:border-rose-500/30 dark:bg-rose-500/10';
                  } else if (isTrim && !isTrimmed) {
                    dotClass = 'bg-amber-600 dark:bg-amber-400';
                    cellClass =
                      'border-amber-200 bg-amber-50/50 text-[var(--fg-primary)] hover:border-amber-400 dark:border-amber-500/30 dark:bg-amber-500/10';
                  } else if (isTrimmed) {
                    dotClass = 'bg-indigo-600 dark:bg-indigo-400';
                    cellClass =
                      'border-indigo-200 bg-indigo-50/40 text-[var(--fg-primary)] hover:border-indigo-400 dark:border-indigo-500/30 dark:bg-indigo-500/10';
                  } else if (ep.grade === 'warn') {
                    dotClass = 'bg-amber-600 dark:bg-amber-400';
                  }

                  return (
                    <button
                      key={ep.episode_index}
                      type="button"
                      onClick={() => onOpenVideoReview('all', ep.episode_index)}
                      title={t(
                        `#${ep.episode_index} · ${ep.score} 分 · ${isDropped ? '已剔除' : isTrimmed ? '已裁剪' : primaryLabel}（点击看视频）`,
                        `#${ep.episode_index} · ${ep.score}/100 · ${isDropped ? 'Dropped' : isTrimmed ? 'Trimmed' : primaryLabel} (click to inspect)`,
                      )}
                      className={cn(
                        'flex h-8 items-center justify-center gap-1.5 rounded-lg border font-mono text-xs font-medium transition-all cursor-pointer',
                        cellClass,
                      )}
                    >
                      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', dotClass)} />
                      <span>#{ep.episode_index}</span>
                      {isTrimmed && !isDropped && <Scissors className="h-2.5 w-2.5 text-indigo-600 dark:text-indigo-400" />}
                    </button>
                  );
                })}
              </div>
            </section>

            {/* Compact Auto-Clean + Navigation Footer */}
            <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-4 text-xs sm:text-sm text-[var(--fg-primary)]">
                  <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={trimIdle}
                      onChange={(e) => setTrimIdle(e.target.checked)}
                      className="h-4 w-4 rounded accent-indigo-700 cursor-pointer"
                    />
                    <span>{t(`裁剪发呆 (${stats.trimUnappliedCount})`, `Trim Idle (${stats.trimUnappliedCount})`)}</span>
                  </label>

                  <label
                    className="inline-flex items-center gap-2 cursor-pointer select-none"
                    title={t('仅对前后帧连续的孤立单帧毛刺做线性插值，不改帧数与时间戳', 'Linearly interpolate isolated 1-frame spikes only (preserves frame count & timestamps)')}
                  >
                    <input
                      type="checkbox"
                      checked={repairSpikes}
                      onChange={(e) => setRepairSpikes(e.target.checked)}
                      className="h-4 w-4 rounded accent-indigo-700 cursor-pointer"
                    />
                    <span>{t(`修复飞点 (${stats.spikeRepairUnappliedCount})`, `Repair Spikes (${stats.spikeRepairUnappliedCount})`)}</span>
                  </label>

                  <label
                    className="inline-flex items-center gap-2 cursor-pointer select-none"
                    title={t('勾选后将整条剔除异常轨迹（非删帧），默认关闭防误删', 'Drops entire flagged episodes (off by default for safety)')}
                  >
                    <input
                      type="checkbox"
                      checked={dropBad}
                      onChange={(e) => {
                        setDropBad(e.target.checked);
                        if (!e.target.checked) setConfirmMassDrop(false);
                      }}
                      className="h-4 w-4 rounded accent-rose-600 cursor-pointer"
                    />
                    <span className={dropBad && stats.badUndroppedCount > 0 ? 'text-rose-700 dark:text-rose-300 font-medium' : ''}>
                      {t(`剔除异常 (${stats.badUndroppedCount})`, `Drop Errors (${stats.badUndroppedCount})`)}
                    </span>
                  </label>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="default"
                    size="md"
                    disabled={busy || nothingLeftToAutoFix}
                    onClick={() => void handleRunAutoClean()}
                    className="min-w-[136px]"
                  >
                    {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                    <span>{nothingLeftToAutoFix ? t('已自动修好 ✓', 'Auto-Cleaned ✓') : t('一键自动修好', '1-Click Auto-Clean')}</span>
                  </Button>

                  {canUndo && (
                    <Button variant="outline" size="md" disabled={busy} onClick={onUndo} title={t('撤销上一步', 'Undo')}>
                      <Undo2 className="h-3.5 w-3.5" />
                      <span>{t('撤销', 'Undo')}</span>
                    </Button>
                  )}

                  {stats.hasAnyEdits && (
                    <Button variant="ghost" size="md" disabled={busy} onClick={onResetAll}>
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>{t('一键还原', 'Reset All')}</span>
                    </Button>
                  )}
                </div>
              </div>

              {/* High-ratio mass-drop safety confirmation bar (>=20% episodes) */}
              {confirmMassDrop && (
                <div
                  role="alertdialog"
                  aria-label="高比例剔除二次确认"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-300 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900 dark:border-rose-500/40 dark:bg-rose-500/15 dark:text-rose-100"
                >
                  <div className="space-y-0.5">
                    <div className="font-semibold">
                      {t(
                        `确认整条剔除 ${projectedDropCount}/${stats.totalEpisodes} 条轨迹（占比 ${Math.round(pendingDropRatio * 100)}%）？`,
                        `Drop ${projectedDropCount}/${stats.totalEpisodes} episodes (${Math.round(pendingDropRatio * 100)}%)?`,
                      )}
                    </div>
                    <div className="text-[11px] opacity-85">
                      {t(
                        '该操作会整条剔除命中异常的轨迹（可撤销），并非删除单帧；若误判比例过高，建议先抽查视频或检查字段映射。',
                        'This drops whole flagged episodes (undoable). If the error rate is unexpectedly high, inspect video or field mappings first.',
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Button variant="outline" size="xs" onClick={() => setConfirmMassDrop(false)}>
                      {t('取消', 'Cancel')}
                    </Button>
                    <Button variant="danger" size="xs" disabled={busy} onClick={() => void executeAutoClean()}>
                      {t(`确认剔除 ${projectedDropCount} 条`, `Confirm Drop ${projectedDropCount}`)}
                    </Button>
                  </div>
                </div>
              )}

              <div className="flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3">
                <Button variant="outline" size="md" onClick={() => onOpenVideoReview('issues')}>
                  <Film className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                  <span>{t('看视频人工抽查', 'Inspect Video')}</span>
                </Button>

                <Button variant="default" size="md" onClick={onNextStep}>
                  <span>{t('下一步：标注与切段', 'Next: Relabel & Split')}</span>
                  <ArrowRight className="h-4 w-4" />
                </Button>
              </div>
            </section>
          </div>
        </div>

        {/* BOTTOM FULL-WIDTH ROW (Fills 16:9 Widescreen Cleanly): Score Histogram + 17-Rule Live Board */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Score Distribution Histogram (5 cols) */}
          <section className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-sm font-bold text-[var(--fg-primary)]">
                <BarChart3 className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                <span>{t('质量分分布', 'Score Distribution')}</span>
              </div>
              <div className="flex items-center gap-3 text-[11px] text-[var(--fg-muted)]">
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-xs bg-slate-200 dark:bg-slate-700" />
                  <span>{t('清洗前', 'Before')}</span>
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-xs bg-indigo-700 dark:bg-indigo-400" />
                  <span>{t('当前', 'Current')}</span>
                </span>
              </div>
            </div>

            <div className="mt-4 grid h-32 grid-cols-5 items-end gap-2.5 pt-2">
              {histogram.map((bucket) => {
                const hBefore = Math.max(bucket.before > 0 ? 10 : 0, Math.round((bucket.before / histMax) * 100));
                const hAfter = Math.max(bucket.after > 0 ? 10 : 0, Math.round((bucket.after / histMax) * 100));
                const afterBarColor =
                  bucket.tone === 'bad'
                    ? 'bg-rose-700/85 dark:bg-rose-400/85'
                    : bucket.tone === 'warn'
                      ? 'bg-amber-600/85 dark:bg-amber-400/85'
                      : 'bg-indigo-700 dark:bg-indigo-400';

                return (
                  <div
                    key={bucket.label}
                    className="flex h-full flex-col items-center justify-end gap-1.5"
                    title={`${bucket.label} 分：清洗前 ${bucket.before} 条 → 当前 ${bucket.after} 条`}
                  >
                    <div className="font-mono text-[11px] font-semibold text-[var(--fg-primary)]">
                      {bucket.after}
                    </div>
                    <div className="flex h-20 w-full items-end justify-center gap-1">
                      <div
                        style={{ height: `${hBefore}%` }}
                        className="w-3 rounded-t-sm bg-slate-200 dark:bg-slate-700 transition-all duration-300"
                      />
                      <div
                        style={{ height: `${hAfter}%` }}
                        className={cn('w-3.5 rounded-t-sm transition-all duration-300', afterBarColor)}
                      />
                    </div>
                    <div className="font-mono text-[10px] text-[var(--fg-muted)]">{bucket.label}</div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* 17-Rule Live Inspection Dashboard (7 cols) */}
          <section className="lg:col-span-7 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 shadow-2xs space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-sm font-bold text-[var(--fg-primary)]">
                <ShieldCheck className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                <span>{t('17 项质检规则实时状态', '17 Quality Checks Live Board')}</span>
              </div>
              <span className="font-mono text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                {t(`${passedRulesCount}/17 通过`, `${passedRulesCount}/17 pass`)}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3 xl:grid-cols-4">
              {ruleBoard.map((item) => {
                const activeHit = item.hitAfter > 0;
                const resolvedHit = item.hitBefore > 0 && item.hitAfter === 0;
                const clickable = item.firstEpisodeIndex !== null;

                return (
                  <button
                    key={item.rule}
                    type="button"
                    disabled={!clickable}
                    onClick={() =>
                      clickable && onOpenVideoReview('all', item.firstEpisodeIndex!)
                    }
                    title={
                      activeHit
                        ? t(
                            `${item.shortLabel}：当前命中 ${item.hitAfter} 条（原 ${item.hitBefore} 条），点击跳至对应轨迹`,
                            `${item.shortLabel}: ${item.hitAfter} active hits (${item.hitBefore} before) — click to inspect`,
                          )
                        : resolvedHit
                          ? t(
                              `${item.shortLabel}：原命中 ${item.hitBefore} 条，已通过清洗解决`,
                              `${item.shortLabel}: ${item.hitBefore} resolved by curation`,
                            )
                          : t(`${item.shortLabel}：全部通过`, `${item.shortLabel}: all pass`)
                    }
                    className={cn(
                      'flex items-center justify-between gap-1.5 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors',
                      clickable ? 'cursor-pointer hover:border-indigo-400' : 'cursor-default',
                      activeHit
                        ? item.severity === 'error'
                          ? 'border-rose-200 bg-rose-50/50 text-[var(--fg-primary)] dark:border-rose-500/30 dark:bg-rose-500/10'
                          : 'border-amber-200 bg-amber-50/50 text-[var(--fg-primary)] dark:border-amber-500/30 dark:bg-amber-500/10'
                        : resolvedHit
                          ? 'border-indigo-200/70 bg-indigo-50/40 text-[var(--fg-secondary)] dark:border-indigo-500/30 dark:bg-indigo-500/10'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 text-[var(--fg-secondary)]',
                    )}
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      {activeHit ? (
                        <span
                          className={cn(
                            'h-1.5 w-1.5 shrink-0 rounded-full',
                            item.severity === 'error' ? 'bg-rose-700' : 'bg-amber-600',
                          )}
                        />
                      ) : (
                        <Check className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400" />
                      )}
                      <span className="truncate font-medium">{item.shortLabel}</span>
                    </div>
                    <span
                      className={cn(
                        'shrink-0 font-mono text-[11px]',
                        activeHit
                          ? item.severity === 'error'
                            ? 'font-bold text-[var(--danger)]'
                            : 'font-bold text-[var(--warn)]'
                          : resolvedHit
                            ? 'text-indigo-700 dark:text-indigo-300'
                            : 'text-[var(--fg-muted)]',
                      )}
                    >
                      {activeHit ? item.hitAfter : resolvedHit ? t('已清', 'Fixed') : '0'}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
        </div>

        {/* Layer-4 Dataset Distribution Insights (Task Balance, Channel Coverage, Near-Duplicates) */}
        <DatasetInsightsPanel
          insights={insights}
          loading={insightsLoading}
          busy={busy}
          onJumpEpisode={(epIdx) => onOpenVideoReview('all', epIdx)}
          onDropDuplicates={onDropDuplicates}
        />
      </div>
    </main>
  );
}
