import { Clock, Layers, Video } from 'lucide-react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { formatDurationCN, type DatasetOverviewStats, type DimensionScoreItem } from '../quality';
import type { StudioSessionSnapshot } from '../types';

interface StepInspectScoreCardProps {
  formatVersion: string;
  summary: StudioSessionSnapshot['summary'];
  dimensions: DimensionScoreItem[];
  stats: DatasetOverviewStats;
}

export function StepInspectScoreCard({
  formatVersion,
  summary: s,
  dimensions,
  stats,
}: StepInspectScoreCardProps) {
  const { lang, t } = useI18n();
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

  return (
    <section className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-2xs">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-bold text-[var(--fg-primary)]">{t('四维具身数据健康评分', '4D Embodied Quality Score')}</h2>
        <span className="rounded-md bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[11px] text-[var(--fg-secondary)]">
          {formatVersion}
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
  );
}
