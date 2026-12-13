import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  Film,
  Loader2,
  RotateCcw,
  Sparkles,
  Undo2,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { useI18n } from '../i18n';
import {
  computeDatasetOverviewStats,
  computeDimensionScores,
  computeRuleBoard,
  computeScoreHistogram,
  isEpisodeBadCandidate,
} from '../quality';
import type { DatasetInsights, StudioSessionSnapshot } from '../types';
import { DatasetInsightsPanel } from './DatasetInsightsPanel';
import { StepInspectBottomPanels } from './StepInspectBottomPanels';
import { StepInspectEpisodeMatrix } from './StepInspectEpisodeMatrix';
import { StepInspectScoreCard, StepInspectStatusBanners } from './StepInspectScoreCard';

export type ReviewPresetFilter = 'issues' | 'all' | 'bad' | 'trim' | 'good';

interface StepInspectOverviewProps {
  session: StudioSessionSnapshot;
  insights: DatasetInsights | null;
  insightsLoading: boolean;
  insightsError?: string | null;
  busy: boolean;
  canUndo: boolean;
  onAutoClean: (options: {
    dropBad: boolean;
    trimIdle: boolean;
    repairSpikes?: boolean;
    alignLag?: boolean;
    smoothJerk?: boolean;
  }) => Promise<void>;
  onDropDuplicates: (episodeIndices: number[]) => Promise<void>;
  onAlignTailMismatches?: () => Promise<void>;
  onRetryDeepScan?: () => Promise<boolean | void>;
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
  insightsError = null,
  busy,
  canUndo,
  onAutoClean,
  onDropDuplicates,
  onAlignTailMismatches,
  onRetryDeepScan,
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
  const [alignLag, setAlignLag] = useState(true);
  const [smoothJerk, setSmoothJerk] = useState(false);
  const [confirmMassDrop, setConfirmMassDrop] = useState(false);
  const [pendingCleanOpts, setPendingCleanOpts] = useState<{
    dropBad: boolean;
    trimIdle: boolean;
    repairSpikes?: boolean;
    alignLag?: boolean;
    smoothJerk?: boolean;
    dropCount: number;
    ratio: number;
  } | null>(null);
  const [confirmResetAll, setConfirmResetAll] = useState(false);
  const [didAutoDrop, setDidAutoDrop] = useState(false);
  const prevBadUndroppedRef = useRef<number>(0);
  const prevDeepCompletedRef = useRef<number>(session.deep_scan.completed);
  const [newlyFoundAlert, setNewlyFoundAlert] = useState<number>(0);

  const stats = useMemo(() => computeDatasetOverviewStats(session, lang), [session, lang]);
  const dimensions = useMemo(
    () => computeDimensionScores(session.episodes, session.recipe, lang, insights),
    [session.episodes, session.recipe, lang, insights],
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

  const effectiveAlignLag = alignLag && stats.lagUnappliedCount > 0;

  const nothingLeftToAutoFix =
    (!dropBad || projectedDropCount === 0) &&
    (!trimIdle || stats.trimUnappliedCount === 0) &&
    (!repairSpikes || stats.spikeRepairUnappliedCount === 0) &&
    (!effectiveAlignLag || stats.lagUnappliedCount === 0) &&
    (!smoothJerk || stats.smoothUnappliedCount === 0);

  const pendingDropRatio =
    dropBad && stats.totalEpisodes > 0 ? projectedDropCount / stats.totalEpisodes : 0;

  useEffect(() => {
    if (!stats.hasAnyEdits) setConfirmResetAll(false);
  }, [stats.hasAnyEdits]);

  const executeAutoClean = async (optsOverride?: {
    dropBad: boolean;
    trimIdle: boolean;
    repairSpikes: boolean;
    alignLag: boolean;
    smoothJerk: boolean;
  }) => {
    const opts = optsOverride ?? pendingCleanOpts ?? {
      dropBad,
      trimIdle,
      repairSpikes,
      alignLag: effectiveAlignLag,
      smoothJerk,
    };
    setConfirmMassDrop(false);
    setPendingCleanOpts(null);
    if (opts.dropBad) setDidAutoDrop(true);
    setNewlyFoundAlert(0);
    await onAutoClean({
      dropBad: opts.dropBad,
      trimIdle: opts.trimIdle,
      repairSpikes: opts.repairSpikes,
      alignLag: opts.alignLag,
      smoothJerk: opts.smoothJerk,
    });
  };

  const handleRunAutoClean = async () => {
    if (dropBad && projectedDropCount > 0 && pendingDropRatio >= 0.2) {
      setPendingCleanOpts({
        dropBad,
        trimIdle,
        repairSpikes,
        alignLag: effectiveAlignLag,
        smoothJerk,
        dropCount: projectedDropCount,
        ratio: pendingDropRatio,
      });
      setConfirmMassDrop(true);
      return;
    }
    setPendingCleanOpts(null);
    await executeAutoClean({
      dropBad,
      trimIdle,
      repairSpikes,
      alignLag: effectiveAlignLag,
      smoothJerk,
    });
  };

  const handleDropNewlyFound = async () => {
    const ratio = stats.totalEpisodes > 0 ? stats.badUndroppedCount / stats.totalEpisodes : 0;
    if (stats.badUndroppedCount > 0 && ratio >= 0.2) {
      setPendingCleanOpts({
        dropBad: true,
        trimIdle: false,
        repairSpikes: false,
        alignLag: false,
        smoothJerk: false,
        dropCount: stats.badUndroppedCount,
        ratio,
      });
      setConfirmMassDrop(true);
      return;
    }
    setNewlyFoundAlert(0);
    await onAutoClean({ dropBad: true, trimIdle: false, repairSpikes: false });
  };

  const deepScan = session.deep_scan;

  return (
    <main className="flex-1 overflow-y-auto px-3 py-4 sm:px-6 sm:py-6">
      <div className="mx-auto max-w-6xl space-y-4">
        <StepInspectStatusBanners
          deepScan={deepScan}
          stats={stats}
          newlyFoundAlert={newlyFoundAlert}
          busy={busy}
          onRetryDeepScan={onRetryDeepScan}
          onEditMappingClick={onEditMappingClick}
          onAlignTailMismatches={onAlignTailMismatches}
          onDropNewlyFound={handleDropNewlyFound}
          onAlignHardwareLag={() =>
            onAutoClean({ dropBad: false, trimIdle: false, repairSpikes: false, alignLag: true, smoothJerk: false })
          }
        />

        {/* 16:9 Widescreen 2-Column Architecture (Stacks cleanly to 1 column on 9:16 mobile) */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-stretch">
          {/* LEFT COLUMN (5 cols): Health Score Ring + 3 Minimal Quality Dimension Bars */}
          <StepInspectScoreCard
            formatVersion={session.format_version}
            summary={session.summary}
            dimensions={dimensions}
            stats={stats}
          />

          {/* RIGHT COLUMN (7 cols): 3 Hairline KPIs + Refined Episode Matrix + Auto-Clean Action */}
          <div className="lg:col-span-7 flex flex-col gap-4">
            <StepInspectEpisodeMatrix
              session={session}
              stats={stats}
              onOpenVideoReview={onOpenVideoReview}
            />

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
                    title={t('按通道物理语义修复孤立单帧毛刺（四元数 SLERP / 欧拉角防卷绕 / 离散夹爪保护）', 'Geometry-safe 1-frame spike repair (SLERP / Euler unwrap / discrete gripper protection)')}
                  >
                    <input
                      type="checkbox"
                      checked={repairSpikes}
                      onChange={(e) => setRepairSpikes(e.target.checked)}
                      className="h-4 w-4 rounded accent-indigo-700 cursor-pointer"
                    />
                    <span>{t(`修复飞点 (${stats.spikeRepairUnappliedCount})`, `Repair Spikes (${stats.spikeRepairUnappliedCount})`)}</span>
                  </label>

                  {stats.lagUnappliedCount > 0 && (
                    <label
                      className="inline-flex items-center gap-2 cursor-pointer select-none"
                      title={t('按互相关实测延迟一键对齐动作与状态时间戳，非破坏性可撤销', 'Align action-state control lag non-destructively (undoable)')}
                    >
                      <input
                        type="checkbox"
                        checked={alignLag}
                        onChange={(e) => setAlignLag(e.target.checked)}
                        className="h-4 w-4 rounded accent-indigo-700 cursor-pointer"
                      />
                      <span>{t(`对齐滞后 (${stats.lagUnappliedCount})`, `Align Lag (${stats.lagUnappliedCount})`)}</span>
                    </label>
                  )}

                  {stats.smoothUnappliedCount > 0 && (
                    <label
                      className="inline-flex items-center gap-2 cursor-pointer select-none"
                      title={t('对高频手抖轨迹做几何保真 Savitzky-Golay 平滑，自动跳过夹爪与四元数走单位归一化', 'Geometry-safe Savitzky-Golay smoothing (skips discrete grippers, preserves SO(3))')}
                    >
                      <input
                        type="checkbox"
                        checked={smoothJerk}
                        onChange={(e) => setSmoothJerk(e.target.checked)}
                        className="h-4 w-4 rounded accent-indigo-700 cursor-pointer"
                      />
                      <span>{t(`几何平滑 (${stats.smoothUnappliedCount})`, `Smooth Jerk (${stats.smoothUnappliedCount})`)}</span>
                    </label>
                  )}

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
                    <Button variant="ghost" size="md" disabled={busy} onClick={() => setConfirmResetAll((v) => !v)}>
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>{t('一键还原', 'Reset All')}</span>
                    </Button>
                  )}
                </div>
              </div>

              {confirmResetAll && stats.hasAnyEdits && (
                <div
                  role="alertdialog"
                  data-testid="confirm-reset-all-bar"
                  aria-label={t('确认还原全部标记', 'Confirm reset all edits')}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-400/70 bg-[var(--warn-soft)] px-3.5 py-2.5 text-xs text-[var(--fg-primary)]"
                >
                  <div className="font-medium">
                    {t(
                      '确定清空当前数据集的全部筛片、裁剪、修复与改指令记录？此操作不可通过 Ctrl+Z 撤销。',
                      'Clear all keep/drop decisions, trims, repairs, and task edits? This cannot be undone with Ctrl+Z.',
                    )}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Button type="button" variant="outline" size="xs" onClick={() => setConfirmResetAll(false)}>
                      {t('取消', 'Cancel')}
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      size="xs"
                      data-testid="confirm-reset-all-btn"
                      disabled={busy}
                      onClick={() => {
                        setConfirmResetAll(false);
                        onResetAll();
                      }}
                    >
                      {t('确认全部还原', 'Confirm Reset All')}
                    </Button>
                  </div>
                </div>
              )}

              {/* High-ratio mass-drop safety confirmation bar (>=20% episodes) */}
              {confirmMassDrop && (
                <div
                  role="alertdialog"
                  aria-label={t('高比例剔除二次确认', 'Confirm mass episode drop')}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-300 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900 dark:border-rose-500/40 dark:bg-rose-500/15 dark:text-rose-100"
                >
                  <div className="space-y-0.5">
                    <div className="font-semibold">
                      {t(
                        `确认整条剔除 ${pendingCleanOpts?.dropCount ?? projectedDropCount}/${stats.totalEpisodes} 条轨迹（占比 ${Math.round((pendingCleanOpts?.ratio ?? pendingDropRatio) * 100)}%）？`,
                        `Drop ${pendingCleanOpts?.dropCount ?? projectedDropCount}/${stats.totalEpisodes} episodes (${Math.round((pendingCleanOpts?.ratio ?? pendingDropRatio) * 100)}%)?`,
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
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={() => {
                        setConfirmMassDrop(false);
                        setPendingCleanOpts(null);
                      }}
                    >
                      {t('取消', 'Cancel')}
                    </Button>
                    <Button variant="danger" size="xs" disabled={busy} onClick={() => void executeAutoClean()}>
                      {t(`确认剔除 ${pendingCleanOpts?.dropCount ?? projectedDropCount} 条`, `Confirm Drop ${pendingCleanOpts?.dropCount ?? projectedDropCount}`)}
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

        {/* BOTTOM FULL-WIDTH ROW (Fills 16:9 Widescreen Cleanly): Score Histogram + 23-Rule Live Board */}
        <StepInspectBottomPanels
          histogram={histogram}
          histMax={histMax}
          ruleBoard={ruleBoard}
          passedRulesCount={passedRulesCount}
          onOpenVideoReview={onOpenVideoReview}
        />

        {/* Layer-4 Dataset Distribution Insights (Task Balance, Channel Coverage, Near-Duplicates) */}
        <DatasetInsightsPanel
          insights={insights}
          loading={insightsLoading}
          error={insightsError}
          busy={busy}
          onJumpEpisode={(epIdx) => onOpenVideoReview('all', epIdx)}
          onDropDuplicates={onDropDuplicates}
        />
      </div>
    </main>
  );
}
