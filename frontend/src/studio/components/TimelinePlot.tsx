import { useEffect, useMemo, useRef, useState } from 'react';
import uPlot from 'uplot';
import { AlertCircle, GitCompare, RotateCcw, Scissors } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import { getPlainRuleLabel } from '../quality';
import type { StudioEpisodeDetail } from '../types';

interface TimelinePlotProps {
  episode: StudioEpisodeDetail;
  theme: 'dark' | 'light';
  currentFrame: number;
  trim: [number, number] | null;
  onSeekFrame: (frame: number) => void;
  onTrimChange: (next: [number, number] | null) => void;
}

const CHANNEL_COLORS = ['#38bdf8', '#a78bfa', '#34d399', '#fbbf24', '#fb7185', '#f472b6', '#22d3ee', '#c084fc'];

export function TimelinePlot({
  episode,
  theme,
  currentFrame,
  trim,
  onSeekFrame,
  onTrimChange,
}: TimelinePlotProps) {
  const { lang, t } = useI18n();
  const [seriesMode, setSeriesMode] = useState<'action' | 'state'>('action');
  const [channelPage, setChannelPage] = useState(0);
  const [showRepairDiff, setShowRepairDiff] = useState(true);
  const containerRef = useRef<HTMLDivElement>(null);
  const plotRef = useRef<uPlot | null>(null);
  const currentFrameRef = useRef(currentFrame);
  const trimRef = useRef(trim);
  const showRepairDiffRef = useRef(showRepairDiff);
  const onSeekRef = useRef(onSeekFrame);

  currentFrameRef.current = currentFrame;
  trimRef.current = trim;
  showRepairDiffRef.current = showRepairDiff;
  onSeekRef.current = onSeekFrame;

  const maxFrame = Math.max(0, episode.row_count - 1);
  const trimIn = trim ? trim[0] : 0;
  const trimOut = trim ? trim[1] : maxFrame;
  const [trimInDraft, setTrimInDraft] = useState(String(trimIn));
  const [trimOutDraft, setTrimOutDraft] = useState(String(trimOut));

  useEffect(() => {
    setTrimInDraft(String(trimIn));
  }, [trimIn, episode.episode_index]);

  useEffect(() => {
    setTrimOutDraft(String(trimOut));
  }, [trimOut, episode.episode_index]);

  const commitTrimIn = (raw: string) => {
    const parsed = Number(raw);
    if (!raw.trim() || !Number.isFinite(parsed)) {
      setTrimInDraft(String(trimIn));
      return;
    }
    const v = Math.max(0, Math.min(trimOut, Math.round(parsed)));
    setTrimInDraft(String(v));
    onTrimChange(v === 0 && trimOut === maxFrame ? null : [v, trimOut]);
  };

  const commitTrimOut = (raw: string) => {
    const parsed = Number(raw);
    if (!raw.trim() || !Number.isFinite(parsed)) {
      setTrimOutDraft(String(trimOut));
      return;
    }
    const v = Math.max(trimIn, Math.min(maxFrame, Math.round(parsed)));
    setTrimOutDraft(String(v));
    onTrimChange(trimIn === 0 && v === maxFrame ? null : [trimIn, v]);
  };

  const rawChannels = seriesMode === 'action' && episode.action_series.length > 0
    ? episode.action_series
    : episode.state_series;

  useEffect(() => {
    if (channelPage > 0 && rawChannels.length <= channelPage * 6) {
      setChannelPage(0);
    }
  }, [rawChannels.length, channelPage]);

  const effectivePage = rawChannels.length <= channelPage * 6 ? 0 : channelPage;
  const startDim = effectivePage * 6;
  const visibleChannels = useMemo(
    () => rawChannels.slice(startDim, startDim + 6),
    [rawChannels, startDim],
  );
  const bankCount = Math.ceil(rawChannels.length / 6);

  const activeRepairs = useMemo(() => {
    const colKey = seriesMode === 'action' && episode.action_series.length > 0 ? 'action' : 'observation.state';
    return (episode.repair_overlay ?? []).filter(
      (r) => r.column === colKey && r.dim >= startDim && r.dim < startDim + visibleChannels.length,
    );
  }, [episode.repair_overlay, episode.action_series.length, seriesMode, startDim, visibleChannels.length]);

  const totalRepairCount = (episode.repair_overlay ?? []).length;

  const issueMarkers = useMemo(() => {
    const unique = new Map<number, { frame: number; severity: 'error' | 'warning'; label: string }>();
    for (const iss of episode.issues) {
      if (iss.frame_index === null || iss.frame_index === undefined) continue;
      if (iss.rule === 'head_tail_idle' || iss.severity === 'info') continue; // drawn as shaded bands instead
      const existing = unique.get(iss.frame_index);
      if (!existing || (existing.severity === 'warning' && iss.severity === 'error')) {
        unique.set(iss.frame_index, {
          frame: iss.frame_index,
          severity: iss.severity,
          label: getPlainRuleLabel(iss.rule, translateBackendText(iss.label, lang), lang),
        });
      }
    }
    return Array.from(unique.values()).sort((a, b) => a.frame - b.frame);
  }, [episode.issues, lang]);

  // Build uPlot Canvas instance cleanly on episode / seriesMode / channel bank / theme change
  useEffect(() => {
    const el = containerRef.current;
    if (!el || episode.row_count === 0 || visibleChannels.length === 0) return;
    // jsdom in tests lacks full Canvas 2D context
    if (typeof window !== 'undefined' && /jsdom/i.test(window.navigator.userAgent)) return;

    // Always use strictly ascending row position 0..row_count-1 on X-axis
    // so frame-gap / non-monotonic frame_index anomalies never clip or break uPlot!
    const xData = Array.from({ length: episode.row_count }, (_, i) => i);

    const data: uPlot.AlignedData = [
      xData,
      ...visibleChannels.map((ch) => ch.map((v) => (v === null ? null : v))),
    ];

    const isDark = theme === 'dark';
    const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(20,22,26,0.08)';
    const axisColor = isDark ? '#7b8799' : '#64748b';
    const sugIn = episode.metrics.suggested_trim_in;
    const sugOut = episode.metrics.suggested_trim_out;

    const opts: uPlot.Options = {
      width: Math.max(300, el.clientWidth),
      height: Math.max(120, el.clientHeight),
      cursor: {
        drag: { x: false, y: false },
        sync: { key: 'studio' },
      },
      legend: { show: false },
      scales: {
        x: { time: false, min: 0, max: Math.max(1, maxFrame) },
      },
      axes: [
        {
          stroke: axisColor,
          grid: { stroke: gridColor, width: 1 },
          ticks: { stroke: gridColor, width: 1 },
          font: '10px ui-monospace, monospace',
          values: (_u, vals) => vals.map((v) => `${Math.round(v)}f`),
        },
        {
          stroke: axisColor,
          grid: { stroke: gridColor, width: 1 },
          ticks: { stroke: gridColor, width: 1 },
          font: '10px ui-monospace, monospace',
          size: 42,
        },
      ],
      series: [
        {},
        ...visibleChannels.map((_ch, i) => {
          const dimIdx = startDim + i;
          return {
            label: episode.channel_names[dimIdx] ?? `ch_${dimIdx}`,
            stroke: CHANNEL_COLORS[dimIdx % CHANNEL_COLORS.length],
            width: 1.5,
            points: { show: false },
          };
        }),
      ],
      hooks: {
        draw: [
          (u) => {
            const { ctx } = u;
            const { left, top, width, height } = u.bbox;
            ctx.save();
            ctx.beginPath();
            ctx.rect(left, top, width, height);
            ctx.clip();

            // 1. Shade head/tail idle dead-zone suggestions in soft amber
            if (sugIn !== null && sugIn > 0) {
              const xSugIn = u.valToPos(sugIn, 'x', true);
              ctx.fillStyle = isDark ? 'rgba(251, 191, 36, 0.10)' : 'rgba(217, 119, 6, 0.12)';
              ctx.fillRect(left, top, Math.max(0, xSugIn - left), height);
            }
            if (sugOut !== null && sugOut < maxFrame) {
              const xSugOut = u.valToPos(sugOut, 'x', true);
              ctx.fillStyle = isDark ? 'rgba(251, 191, 36, 0.10)' : 'rgba(217, 119, 6, 0.12)';
              ctx.fillRect(xSugOut, top, Math.max(0, left + width - xSugOut), height);
            }

            // 2. Shade user-trimmed excluded regions in dark mask
            const activeTrim = trimRef.current;
            if (activeTrim) {
              const [tIn, tOut] = activeTrim;
              const xIn = u.valToPos(tIn, 'x', true);
              const xOut = u.valToPos(tOut, 'x', true);
              ctx.fillStyle = isDark ? 'rgba(5, 7, 11, 0.62)' : 'rgba(15, 23, 42, 0.16)';
              if (tIn > 0) ctx.fillRect(left, top, Math.max(0, xIn - left), height);
              if (tOut < maxFrame) ctx.fillRect(xOut, top, Math.max(0, left + width - xOut), height);

              ctx.strokeStyle = '#fbbf24';
              ctx.lineWidth = 2 * devicePixelRatio;
              ctx.beginPath();
              ctx.moveTo(xIn, top);
              ctx.lineTo(xIn, top + height);
              ctx.moveTo(xOut, top);
              ctx.lineTo(xOut, top + height);
              ctx.stroke();
            }

            // 3. Draw vertical anomaly / spike markers
            for (const mk of issueMarkers) {
              const xPos = u.valToPos(mk.frame, 'x', true);
              ctx.strokeStyle = mk.severity === 'error' ? 'rgba(248, 113, 113, 0.85)' : 'rgba(251, 191, 36, 0.75)';
              ctx.lineWidth = 1.5 * devicePixelRatio;
              ctx.setLineDash([4 * devicePixelRatio, 3 * devicePixelRatio]);
              ctx.beginPath();
              ctx.moveTo(xPos, top);
              ctx.lineTo(xPos, top + height);
              ctx.stroke();
            }
            ctx.setLineDash([]);

            // 3b. Draw Before/After spike repair ghost overlay (dashed original spike + emerald repaired dot)
            if (showRepairDiffRef.current && activeRepairs.length > 0) {
              for (const rep of activeRepairs) {
                const ch = visibleChannels[rep.dim - startDim];
                if (!ch || rep.frame <= 0 || rep.frame >= ch.length - 1) continue;
                const prevV = ch[rep.frame - 1];
                const nextV = ch[rep.frame + 1];
                if (prevV === null || nextV === null) continue;
                const xPrev = u.valToPos(rep.frame - 1, 'x', true);
                const xCur = u.valToPos(rep.frame, 'x', true);
                const xNext = u.valToPos(rep.frame + 1, 'x', true);
                const yPrev = u.valToPos(prevV, 'y', true);
                const yBeforeRaw = u.valToPos(rep.before, 'y', true);
                const yBefore = Math.max(top + 4 * devicePixelRatio, Math.min(top + height - 4 * devicePixelRatio, yBeforeRaw));
                const yAfter = u.valToPos(rep.after, 'y', true);
                const yNext = u.valToPos(nextV, 'y', true);

                ctx.strokeStyle = isDark ? 'rgba(251, 113, 133, 0.90)' : 'rgba(225, 29, 72, 0.85)';
                ctx.lineWidth = 1.6 * devicePixelRatio;
                ctx.setLineDash([4 * devicePixelRatio, 3 * devicePixelRatio]);
                ctx.beginPath();
                ctx.moveTo(xPrev, yPrev);
                ctx.lineTo(xCur, yBefore);
                ctx.lineTo(xNext, yNext);
                ctx.stroke();
                ctx.setLineDash([]);

                ctx.fillStyle = isDark ? '#fb7185' : '#e11d48';
                ctx.beginPath();
                ctx.arc(xCur, yBefore, 2.8 * devicePixelRatio, 0, Math.PI * 2);
                ctx.fill();

                ctx.fillStyle = isDark ? '#34d399' : '#059669';
                ctx.beginPath();
                ctx.arc(xCur, yAfter, 3.2 * devicePixelRatio, 0, Math.PI * 2);
                ctx.fill();
              }
            }

            // 4. Draw live playhead cursor
            const playX = u.valToPos(currentFrameRef.current, 'x', true);
            ctx.strokeStyle = isDark ? '#38bdf8' : '#0284c7';
            ctx.lineWidth = 2 * devicePixelRatio;
            ctx.beginPath();
            ctx.moveTo(playX, top);
            ctx.lineTo(playX, top + height);
            ctx.stroke();

            ctx.restore();
          },
        ],
      },
    };

    const u = new uPlot(opts, data, el);
    plotRef.current = u;

    // Click / drag directly on plot canvas to scrub video frames at 60fps
    let dragging = false;
    const seekFromPointer = (clientX: number) => {
      const rect = u.over.getBoundingClientRect();
      const relX = Math.max(0, Math.min(rect.width, clientX - rect.left));
      const frameVal = Math.round(u.posToVal(relX, 'x'));
      if (Number.isFinite(frameVal)) {
        onSeekRef.current(Math.max(0, Math.min(maxFrame, frameVal)));
      }
    };

    const onMouseDown = (e: MouseEvent) => {
      dragging = true;
      seekFromPointer(e.clientX);
    };
    const onMouseMove = (e: MouseEvent) => {
      if (dragging) seekFromPointer(e.clientX);
    };
    const onMouseUp = () => {
      dragging = false;
    };

    u.over.addEventListener('mousedown', onMouseDown);
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);

    const ro = new ResizeObserver(() => {
      if (!el) return;
      const nextW = Math.max(300, el.clientWidth);
      const nextH = Math.max(120, el.clientHeight);
      u.setSize({ width: nextW, height: nextH });
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      u.over.removeEventListener('mousedown', onMouseDown);
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
      u.destroy();
      plotRef.current = null;
    };
  }, [
    episode.episode_index,
    episode.row_count,
    episode.metrics.suggested_trim_in,
    episode.metrics.suggested_trim_out,
    episode.channel_names,
    visibleChannels,
    startDim,
    seriesMode,
    theme,
    issueMarkers,
    activeRepairs,
    maxFrame,
  ]);

  // Redraw playhead, trim & repair overlay at 60fps without recreating uPlot
  useEffect(() => {
    plotRef.current?.redraw(false, true);
  }, [currentFrame, trim, showRepairDiff]);

  return (
    <section className="flex h-[245px] shrink-0 flex-col border-t border-[var(--border-subtle)] bg-[var(--bg-panel)]">
      {/* Telemetry Header + Channel Legend + Issue Red-Dot Jumpers */}
      <div className="flex h-8 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-3">
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex items-center rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setSeriesMode('action')}
              className={cn(
                'rounded px-2 py-0.5 cursor-pointer transition-colors',
                seriesMode === 'action' ? 'bg-sky-500/20 text-sky-400 font-medium' : 'text-[var(--fg-muted)]',
              )}
            >
              {t('动作', 'Action')}
            </button>
            <button
              type="button"
              onClick={() => setSeriesMode('state')}
              className={cn(
                'rounded px-2 py-0.5 cursor-pointer transition-colors',
                seriesMode === 'state' ? 'bg-sky-500/20 text-sky-400 font-medium' : 'text-[var(--fg-muted)]',
              )}
            >
              {t('状态', 'State')}
            </button>
          </div>

          {bankCount > 1 && (
            <div
              role="group"
              aria-label={t('通道分组切换', 'Channel bank switcher')}
              className="flex items-center rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5 text-[10px] shrink-0"
            >
              {Array.from({ length: bankCount }, (_, pageIdx) => {
                const bStart = pageIdx * 6 + 1;
                const bEnd = Math.min(rawChannels.length, (pageIdx + 1) * 6);
                const rangeText = bStart === bEnd ? `${bStart}` : `${bStart}–${bEnd}`;
                return (
                  <button
                    key={pageIdx}
                    type="button"
                    data-testid={`channel-bank-${pageIdx}`}
                    onClick={() => setChannelPage(pageIdx)}
                    className={cn(
                      'rounded px-1.5 py-0.5 font-mono cursor-pointer transition-colors whitespace-nowrap',
                      effectivePage === pageIdx
                        ? 'bg-sky-500/20 text-sky-500 dark:text-sky-300 font-semibold'
                        : 'text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
                    )}
                  >
                    {t(`通道 ${rangeText}`, `Ch ${rangeText}`)}
                  </button>
                );
              })}
            </div>
          )}

          {/* Compact channel color dots */}
          <div className="hidden lg:flex items-center gap-2 overflow-hidden">
            {visibleChannels.map((_ch, i) => {
              const dimIdx = startDim + i;
              return (
                <span key={dimIdx} className="inline-flex items-center gap-1 text-[10px] font-mono text-[var(--fg-muted)]">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: CHANNEL_COLORS[dimIdx % CHANNEL_COLORS.length] }}
                  />
                  {episode.channel_names[dimIdx] ?? `ch_${dimIdx}`}
                </span>
              );
            })}
          </div>
        </div>

        {/* Clickable Red Anomaly Jumpers + Repair Before/After Toggle */}
        <div className="flex items-center gap-1.5 overflow-x-auto">
          {totalRepairCount > 0 && (
            <button
              type="button"
              onClick={() => setShowRepairDiff((v) => !v)}
              className={cn(
                'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium cursor-pointer transition-colors whitespace-nowrap',
                showRepairDiff
                  ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)]',
              )}
              title={t('切换毛刺修复前（红虚线）与修复后（绿点）叠图对比', 'Toggle original spike (red dashed) vs repaired curve (green dot) overlay')}
            >
              <GitCompare className="h-2.5 w-2.5" />
              <span>{t(`修复对比 (${totalRepairCount})`, `Repair Diff (${totalRepairCount})`)}</span>
            </button>
          )}
          {issueMarkers.slice(0, 4).map((mk) => (
            <button
              key={`${mk.frame}-${mk.label}`}
              type="button"
              onClick={() => onSeekFrame(mk.frame)}
              className={cn(
                'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-mono cursor-pointer transition-colors whitespace-nowrap',
                mk.severity === 'error'
                  ? 'bg-[var(--danger-soft)] text-[var(--danger)] hover:brightness-125'
                  : 'bg-[var(--warn-soft)] text-[var(--warn)] hover:brightness-125',
              )}
              title={t(`点击秒跳至第 ${mk.frame} 帧：${mk.label}`, `Click to jump to frame ${mk.frame}: ${mk.label}`)}
            >
              <AlertCircle className="h-2.5 w-2.5" />
              <span>@{mk.frame}f</span>
            </button>
          ))}
        </div>
      </div>

      {/* uPlot 60fps Canvas Area */}
      <div ref={containerRef} className="relative min-h-0 flex-1 w-full cursor-crosshair px-1 pt-1" />

      {/* Precision Frame Scrubber & Trim Range Controls */}
      <div className="flex h-9 shrink-0 items-center gap-3 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-3 text-[11px]">
        <div className="flex items-center gap-1.5 text-[var(--fg-muted)] shrink-0">
          <Scissors className="h-3.5 w-3.5 text-amber-400" />
          <span>{t('裁剪范围', 'Trim Range')}</span>
        </div>

        <label className="flex items-center gap-1 font-mono text-[var(--fg-secondary)]">
          <span>{t('入点', 'In')}</span>
          <input
            type="number"
            min={0}
            max={trimOut}
            value={trimInDraft}
            onChange={(e) => setTrimInDraft(e.target.value)}
            onBlur={() => commitTrimIn(trimInDraft)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitTrimIn(trimInDraft);
            }}
            className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--bg-panel)] px-1.5 text-center text-xs text-[var(--fg-primary)]"
          />
        </label>

        {/* Visual Frame Scrubber Bar */}
        <div className="relative flex flex-1 items-center">
          <input
            type="range"
            aria-label={t('播放时间轴', 'Playback timeline')}
            min={0}
            max={maxFrame}
            value={currentFrame}
            onChange={(e) => onSeekFrame(Number(e.target.value))}
            onPointerUp={(e) => (e.currentTarget as HTMLInputElement).blur()}
            className="h-1.5 w-full accent-sky-400 cursor-pointer"
          />
        </div>

        <label className="flex items-center gap-1 font-mono text-[var(--fg-secondary)]">
          <span>{t('出点', 'Out')}</span>
          <input
            type="number"
            min={trimIn}
            max={maxFrame}
            value={trimOutDraft}
            onChange={(e) => setTrimOutDraft(e.target.value)}
            onBlur={() => commitTrimOut(trimOutDraft)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitTrimOut(trimOutDraft);
            }}
            className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--bg-panel)] px-1.5 text-center text-xs text-[var(--fg-primary)]"
          />
        </label>

        {trim && (
          <Button
            variant="ghost"
            size="xs"
            onClick={() => onTrimChange(null)}
            title={t('恢复整条未裁剪', 'Reset trim to full episode')}
          >
            <RotateCcw className="h-3 w-3" />
            <span>{t('恢复', 'Reset')}</span>
          </Button>
        )}
      </div>
    </section>
  );
}
