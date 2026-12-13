import { useEffect, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Scissors } from 'lucide-react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import {
  getPlainRuleLabel,
  isEpisodeBadCandidate,
  isEpisodeTrimCandidate,
  type DatasetOverviewStats,
} from '../quality';
import type { StudioEpisodeSummary, StudioSessionSnapshot } from '../types';
import type { ReviewPresetFilter } from './StepInspectOverview';

const MATRIX_VIRTUAL_THRESHOLD = 180;
const MATRIX_COLS_DESKTOP = 12;
const MATRIX_COLS_MOBILE = 6;
const MATRIX_ROW_HEIGHT = 38;

interface StepInspectEpisodeMatrixProps {
  session: StudioSessionSnapshot;
  stats: DatasetOverviewStats;
  onOpenVideoReview: (preset: ReviewPresetFilter, jumpEpisode?: number) => void;
}

export function StepInspectEpisodeMatrix({
  session,
  stats,
  onOpenVideoReview,
}: StepInspectEpisodeMatrixProps) {
  const { lang, t } = useI18n();
  const s = session.summary;
  const decisions = session.recipe.decisions || {};
  const trims = session.recipe.trims || {};
  const scrollParentRef = useRef<HTMLDivElement>(null);
  const [matrixCols, setMatrixCols] = useState<number>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 639px)').matches
      ? MATRIX_COLS_MOBILE
      : MATRIX_COLS_DESKTOP,
  );
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(max-width: 639px)');
    const sync = () => setMatrixCols(mq.matches ? MATRIX_COLS_MOBILE : MATRIX_COLS_DESKTOP);
    sync();
    mq.addEventListener?.('change', sync);
    return () => mq.removeEventListener?.('change', sync);
  }, []);
  const useRowVirtual = session.episodes.length > MATRIX_VIRTUAL_THRESHOLD;
  const rowCount = useRowVirtual ? Math.ceil(session.episodes.length / matrixCols) : 0;

  const rowVirtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => scrollParentRef.current,
    estimateSize: () => MATRIX_ROW_HEIGHT,
    overscan: 3,
    initialRect: { width: 720, height: 152 },
  });

  const renderCell = (ep: StudioEpisodeSummary) => {
    const key = String(ep.episode_index);
    const isDropped = decisions[key] === 'drop';
    const isTrimmed = Boolean(trims[key]);
    const isBad = isEpisodeBadCandidate(ep, session.recipe);
    const isTrim = isEpisodeTrimCandidate(ep);
    const firstNonInfo = ep.issues.find((i) => i.severity !== 'info');
    const primaryLabel = firstNonInfo
      ? getPlainRuleLabel(firstNonInfo.rule, firstNonInfo.label, lang)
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
  };

  return (
    <>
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

        {useRowVirtual ? (
          <div
            ref={scrollParentRef}
            data-testid="matrix-virtual-scroll"
            className="h-40 overflow-y-auto pr-1"
          >
            <div
              style={{
                height: `${rowVirtualizer.getTotalSize()}px`,
                width: '100%',
                position: 'relative',
              }}
            >
              {(rowVirtualizer.getVirtualItems().length > 0
                ? rowVirtualizer.getVirtualItems()
                : Array.from({ length: Math.min(rowCount, 6) }, (_, idx) => ({
                    index: idx,
                    size: MATRIX_ROW_HEIGHT,
                    start: idx * MATRIX_ROW_HEIGHT,
                  }))
              ).map((vRow) => {
                const startIdx = vRow.index * matrixCols;
                const rowSlice = session.episodes.slice(startIdx, startIdx + matrixCols);
                return (
                  <div
                    key={vRow.index}
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      height: `${vRow.size}px`,
                      transform: `translateY(${vRow.start}px)`,
                    }}
                    className="grid grid-cols-6 sm:grid-cols-12 gap-1.5 pb-1.5"
                  >
                    {rowSlice.map(renderCell)}
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div
            className={cn(
              'grid gap-1.5',
              session.episodes.length > 60
                ? 'grid-cols-8 sm:grid-cols-12 max-h-36 overflow-y-auto pr-1'
                : 'grid-cols-4 sm:grid-cols-6',
            )}
          >
            {session.episodes.map(renderCell)}
          </div>
        )}
      </section>
    </>
  );
}
