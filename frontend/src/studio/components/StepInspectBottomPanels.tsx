import { BarChart3, Check, ShieldCheck } from 'lucide-react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { RuleBoardItem, ScoreHistogramBucket } from '../quality';
import type { ReviewPresetFilter } from './StepInspectOverview';

interface StepInspectBottomPanelsProps {
  histogram: ScoreHistogramBucket[];
  histMax: number;
  ruleBoard: RuleBoardItem[];
  passedRulesCount: number;
  onOpenVideoReview: (preset: ReviewPresetFilter, jumpEpisode?: number) => void;
}

export function StepInspectBottomPanels({
  histogram,
  histMax,
  ruleBoard,
  passedRulesCount,
  onOpenVideoReview,
}: StepInspectBottomPanelsProps) {
  const { t } = useI18n();

  return (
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
                title={t(
                  `${bucket.label} 分：清洗前 ${bucket.before} 条 → 当前 ${bucket.after} 条`,
                  `${bucket.label} pts: ${bucket.before} before → ${bucket.after} current`,
                )}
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
            <span>{t(`${ruleBoard.length} 项具身质检规则实时状态`, `${ruleBoard.length} Embodied QC Checks Live Board`)}</span>
          </div>
          <span className="font-mono text-xs font-semibold text-emerald-700 dark:text-emerald-400">
            {t(`${passedRulesCount}/${ruleBoard.length} 通过`, `${passedRulesCount}/${ruleBoard.length} pass`)}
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
  );
}
