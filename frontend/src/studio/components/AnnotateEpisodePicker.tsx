import { useEffect, useMemo, useRef } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { StudioEpisodeSummary, SubtaskSegment } from '../types';

interface AnnotateEpisodePickerProps {
  keptEpisodes: StudioEpisodeSummary[];
  selectedEp: number;
  taskOverrides: Record<string, string>;
  allSegments: Record<string, SubtaskSegment[]>;
  onSelectEpisode: (epIdx: number) => void;
  onPrefetchEpisode: (epIdx: number) => void;
}

export function AnnotateMobileStrip({
  keptEpisodes,
  selectedEp,
  allSegments,
  onSelectEpisode,
}: Omit<AnnotateEpisodePickerProps, 'taskOverrides' | 'onPrefetchEpisode'>) {
  const { t } = useI18n();
  const visible = useMemo(() => {
    if (keptEpisodes.length <= 60) return keptEpisodes;
    const pos = Math.max(
      0,
      keptEpisodes.findIndex((e) => e.episode_index === selectedEp),
    );
    const start = Math.max(0, Math.min(keptEpisodes.length - 60, pos - 25));
    return keptEpisodes.slice(start, start + 60);
  }, [keptEpisodes, selectedEp]);

  return (
    <div className="flex items-center gap-1.5 overflow-x-auto pb-1 lg:hidden">
      {visible.map((ep) => {
        const key = String(ep.episode_index);
        const isSel = ep.episode_index === selectedEp;
        const segs = allSegments[key];
        return (
          <button
            key={ep.episode_index}
            type="button"
            onClick={() => onSelectEpisode(ep.episode_index)}
            className={cn(
              'inline-flex shrink-0 items-center gap-1 rounded-md border px-2.5 py-1 font-mono text-xs cursor-pointer',
              isSel
                ? 'border-indigo-600 bg-indigo-50 text-indigo-800 font-semibold dark:bg-indigo-500/20 dark:text-indigo-200'
                : 'border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--fg-secondary)]',
            )}
          >
            <span>#{ep.episode_index}</span>
            {segs && segs.length > 0 && (
              <span className="text-[10px] text-indigo-600 dark:text-indigo-400">
                {t(`·${segs.length}段`, `·${segs.length} segs`)}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function AnnotateDesktopPicker({
  keptEpisodes,
  selectedEp,
  taskOverrides,
  allSegments,
  onSelectEpisode,
  onPrefetchEpisode,
}: AnnotateEpisodePickerProps) {
  const { lang, t } = useI18n();
  const scrollRef = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: keptEpisodes.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 56,
    overscan: 6,
    initialRect: { width: 220, height: 500 },
  });

  useEffect(() => {
    if (!scrollRef.current || scrollRef.current.clientHeight <= 0) return;
    const idx = keptEpisodes.findIndex((e) => e.episode_index === selectedEp);
    if (idx >= 0) virtualizer.scrollToIndex(idx, { align: 'auto' });
  }, [selectedEp, keptEpisodes, virtualizer]);

  return (
    <div className="hidden lg:flex lg:col-span-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 flex-col max-h-[540px]">
      <div ref={scrollRef} className="flex-1 overflow-y-auto pr-0.5">
        <div
          style={{
            height: `${virtualizer.getTotalSize()}px`,
            width: '100%',
            position: 'relative',
          }}
        >
          {virtualizer.getVirtualItems().map((vRow) => {
            const ep = keptEpisodes[vRow.index];
            const key = String(ep.episode_index);
            const isSelected = ep.episode_index === selectedEp;
            const label = taskOverrides[key] ?? ep.task;
            const segs = allSegments[key];
            const isOverridden = Boolean(taskOverrides[key]);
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
                    'flex h-full w-full flex-col justify-center rounded-lg border px-2.5 py-1.5 text-left transition-colors cursor-pointer',
                    isSelected
                      ? 'border-indigo-500/50 bg-indigo-50/70 dark:bg-indigo-500/15'
                      : 'border-transparent hover:bg-[var(--bg-muted)]/70',
                  )}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono text-xs font-bold text-[var(--fg-primary)]">
                      #{ep.episode_index}
                    </span>
                    <div className="flex items-center gap-1">
                      {isOverridden && (
                        <span
                          className="h-1.5 w-1.5 rounded-full bg-amber-600"
                          title={t('已改指令', 'Task overridden')}
                        />
                      )}
                      {segs && segs.length > 0 && (
                        <span className="font-mono text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                          {t(`${segs.length}段`, `${segs.length}s`)}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="mt-0.5 truncate text-[11px] text-[var(--fg-secondary)]">
                    {translateBackendText(label, lang)}
                  </div>
                </button>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
