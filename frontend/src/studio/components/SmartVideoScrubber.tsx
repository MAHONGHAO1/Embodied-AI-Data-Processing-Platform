import { useMemo, useRef } from 'react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { getPlainRuleLabel } from '../quality';
import type { StudioEpisodeDetail, SubtaskSegment } from '../types';

interface SmartVideoScrubberProps {
  episode: StudioEpisodeDetail;
  currentFrame: number;
  trim: [number, number] | null;
  segments?: SubtaskSegment[];
  onSeekFrame: (frame: number) => void;
}

const SEG_BAR_COLORS = [
  'bg-indigo-600/75 dark:bg-indigo-400/75',
  'bg-teal-600/75 dark:bg-teal-400/75',
  'bg-slate-600/70 dark:bg-slate-400/70',
  'bg-amber-600/75 dark:bg-amber-400/75',
  'bg-violet-600/75 dark:bg-violet-400/75',
];

/**
 * Refined, zero-clutter Smart Timeline Scrubber:
 * - Indigo-teal active motion span
 * - Subtle hatched head/tail idle dead-zone
 * - Clickable crimson/amber fault pins with hover tooltips
 */
export function SmartVideoScrubber({
  episode,
  currentFrame,
  trim,
  segments = [],
  onSeekFrame,
}: SmartVideoScrubberProps) {
  const { lang, t } = useI18n();
  const trackRef = useRef<HTMLDivElement>(null);
  const maxFrame = Math.max(1, episode.row_count - 1);

  const sugIn = episode.metrics?.suggested_trim_in;
  const sugOut = episode.metrics?.suggested_trim_out;
  const activeIn = trim ? trim[0] : 0;
  const activeOut = trim ? trim[1] : maxFrame;

  const pct = (frame: number) => `${Math.max(0, Math.min(100, (frame / maxFrame) * 100))}%`;

  const issuePins = useMemo(() => {
    const map = new Map<number, { frame: number; severity: 'error' | 'warning'; label: string }>();
    for (const iss of episode.issues) {
      if (iss.frame_index === null || iss.frame_index === undefined) continue;
      if (iss.rule === 'head_tail_idle' || iss.severity === 'info') continue;
      const existing = map.get(iss.frame_index);
      if (!existing || (existing.severity === 'warning' && iss.severity === 'error')) {
        map.set(iss.frame_index, {
          frame: iss.frame_index,
          severity: iss.severity,
          label: getPlainRuleLabel(iss.rule, iss.label, lang),
        });
      }
    }
    return Array.from(map.values()).sort((a, b) => a.frame - b.frame);
  }, [episode.issues, lang]);

  const seekFromClientX = (clientX: number) => {
    const el = trackRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    onSeekFrame(Math.round(ratio * maxFrame));
  };

  return (
    <div
      ref={trackRef}
      role="slider"
      tabIndex={0}
      aria-label={t('视频智能彩色进度条', 'Smart timeline scrubber')}
      aria-valuemin={0}
      aria-valuemax={maxFrame}
      aria-valuenow={currentFrame}
      onPointerDown={(e) => {
        (e.currentTarget as HTMLDivElement).setPointerCapture(e.pointerId);
        seekFromClientX(e.clientX);
      }}
      onPointerMove={(e) => {
        if (e.buttons !== 1) return;
        seekFromClientX(e.clientX);
      }}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft') onSeekFrame(Math.max(0, currentFrame - 1));
        if (e.key === 'ArrowRight') onSeekFrame(Math.min(maxFrame, currentFrame + 1));
      }}
      className="relative h-7 w-full cursor-pointer select-none rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] py-1.5"
    >
      {/* Track Base */}
      <div className="relative h-full w-full overflow-hidden rounded-sm bg-slate-200/70 dark:bg-slate-800/80">
        {segments.length > 0 ? (
          segments.map((seg, idx) => {
            const left = (seg.start / maxFrame) * 100;
            const width = Math.max(1, ((seg.end - seg.start) / maxFrame) * 100);
            return (
              <div
                key={`${seg.start}-${seg.end}-${idx}`}
                title={t(`第 ${idx + 1} 段：${seg.task}`, `Segment #${idx + 1}: ${seg.task}`)}
                style={{ left: `${left}%`, width: `${width}%` }}
                className={cn(
                  'absolute inset-y-0 border-r border-white/70 dark:border-slate-900',
                  SEG_BAR_COLORS[idx % SEG_BAR_COLORS.length],
                )}
              />
            );
          })
        ) : (
          <div
            style={{
              left: pct(activeIn),
              width: `${Math.max(1, ((activeOut - activeIn) / maxFrame) * 100)}%`,
            }}
            className="absolute inset-y-0 bg-indigo-600/70 dark:bg-indigo-400/70 transition-all"
          />
        )}

        {/* Suggested Idle Zones */}
        {!trim && sugIn !== null && sugIn > 0 && (
          <div
            title={t(`开头静止发呆（0–${sugIn} 帧）`, `Head idle dead-zone (0–${sugIn}f)`)}
            style={{
              left: '0%',
              width: pct(sugIn),
              backgroundImage:
                'repeating-linear-gradient(135deg, rgba(100,116,139,0.28) 0 4px, rgba(226,232,240,0.65) 4px 8px)',
            }}
            className="absolute inset-y-0 border-r-2 border-amber-600/80"
          />
        )}
        {!trim && sugOut !== null && sugOut < maxFrame && (
          <div
            title={t(`结尾静止发呆（${sugOut}–${maxFrame} 帧）`, `Tail idle dead-zone (${sugOut}–${maxFrame}f)`)}
            style={{
              left: pct(sugOut),
              width: `${Math.max(0, 100 - (sugOut / maxFrame) * 100)}%`,
              backgroundImage:
                'repeating-linear-gradient(135deg, rgba(100,116,139,0.28) 0 4px, rgba(226,232,240,0.65) 4px 8px)',
            }}
            className="absolute inset-y-0 border-l-2 border-amber-600/80"
          />
        )}

        {/* Active Trimmed Excluded Regions */}
        {trim && trim[0] > 0 && (
          <div
            title={t(`已剪开头 0–${trim[0]} 帧`, `Trimmed head 0–${trim[0]}f`)}
            style={{
              left: '0%',
              width: pct(trim[0]),
              backgroundImage:
                'repeating-linear-gradient(135deg, rgba(71,85,105,0.45) 0 4px, rgba(148,163,184,0.25) 4px 8px)',
            }}
            className="absolute inset-y-0 border-r-2 border-amber-600"
          />
        )}
        {trim && trim[1] < maxFrame && (
          <div
            title={t(`已剪结尾 ${trim[1]}–${maxFrame} 帧`, `Trimmed tail ${trim[1]}–${maxFrame}f`)}
            style={{
              left: pct(trim[1]),
              width: `${Math.max(0, 100 - (trim[1] / maxFrame) * 100)}%`,
              backgroundImage:
                'repeating-linear-gradient(135deg, rgba(71,85,105,0.45) 0 4px, rgba(148,163,184,0.25) 4px 8px)',
            }}
            className="absolute inset-y-0 border-l-2 border-amber-600"
          />
        )}
      </div>

      {/* Clickable Issue Pins */}
      {issuePins.map((pin) => (
        <button
          key={`${pin.frame}-${pin.label}`}
          type="button"
          onPointerDown={(e) => {
            e.stopPropagation();
            onSeekFrame(pin.frame);
          }}
          style={{ left: pct(pin.frame) }}
          title={t(`第 ${pin.frame} 帧：${pin.label}（点击跳转）`, `Frame ${pin.frame}: ${pin.label} (click to jump)`)}
          aria-label={t(`跳至第 ${pin.frame} 帧：${pin.label}`, `Jump to frame ${pin.frame}: ${pin.label}`)}
          className={cn(
            'absolute top-1/2 z-10 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow-xs transition-transform hover:scale-125 cursor-pointer',
            pin.severity === 'error' ? 'bg-rose-700' : 'bg-amber-600',
          )}
        />
      ))}

      {/* Playhead */}
      <div
        style={{ left: pct(currentFrame) }}
        className="pointer-events-none absolute top-0 bottom-0 z-20 -translate-x-1/2 flex flex-col items-center"
      >
        <div className="h-2.5 w-2.5 -mt-0.5 rounded-full bg-indigo-700 ring-2 ring-white shadow-xs dark:bg-indigo-400 dark:ring-slate-900" />
        <div className="w-0.5 flex-1 bg-indigo-700 dark:bg-indigo-400" />
      </div>
    </div>
  );
}
