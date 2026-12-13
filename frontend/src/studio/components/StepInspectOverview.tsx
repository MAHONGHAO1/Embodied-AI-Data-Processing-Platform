import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Film,
  Info,
  Loader2,
  RotateCcw,
  Scissors,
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
  getPlainRuleLabel,
  isEpisodeBadCandidate,
} from '../quality';
import type { DatasetInsights, StudioSessionSnapshot } from '../types';
import { DatasetInsightsPanel } from './DatasetInsightsPanel';
import { StepInspectBottomPanels } from './StepInspectBottomPanels';
import { StepInspectEpisodeMatrix } from './StepInspectEpisodeMatrix';
import { StepInspectScoreCard } from './StepInspectScoreCard';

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

  const executeAutoClean = async () => {
    setConfirmMassDrop(false);
    if (dropBad) setDidAutoDrop(true);
    setNewlyFoundAlert(0);
    await onAutoClean({ dropBad, trimIdle, repairSpikes, alignLag: effectiveAlignLag, smoothJerk });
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

        {/* Gentle Blue Hardware Characteristic Notice (Uniform 2-4f Servo Delay — No Score Penalty) */}
        {stats.hardwareLagCount > 0 && (
          <div
            data-testid="hardware-lag-info-banner"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-300/80 bg-sky-50/80 px-3.5 py-2.5 text-xs text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200"
          >
            <div className="flex items-center gap-2 font-medium">
              <Info className="h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" />
              <span>
                {t(
                  `机型特性提示：检测到全批稳定存在约 ${stats.hardwareLagFrames} 帧（约 ${stats.hardwareLagSeconds} 秒）马达轻微跟随延迟，属于该硬件正常体质，未扣健康分。`,
                  `Hardware Characteristic: Uniform ~${stats.hardwareLagFrames}-frame (~${stats.hardwareLagSeconds}s) follower servo delay detected across batch (normal hardware behavior, no score penalty).`,
                )}
              </span>
            </div>
            <Button
              variant="outline"
              size="xs"
              data-testid="align-hardware-lag-btn"
              disabled={busy}
              onClick={() =>
                void onAutoClean({
                  dropBad: false,
                  trimIdle: false,
                  repairSpikes: false,
                  alignLag: true,
                  smoothJerk: false,
                })
              }
              className="gap-1 border-sky-400/50"
            >
              <Activity className="h-3 w-3 text-sky-600 dark:text-sky-400" />
              <span>{t(`可选：一键对齐延迟 (${stats.hardwareLagCount})`, `Optional: Align Lag (${stats.hardwareLagCount})`)}</span>
            </Button>
          </div>
        )}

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
                  aria-label={t('高比例剔除二次确认', 'Confirm mass episode drop')}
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
