import { useEffect, useRef, useState } from 'react';
import { Layers, Scissors, Trash2, X } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { SubtaskSegment } from '../types';

interface SubtaskBarProps {
  segments: SubtaskSegment[];
  currentFrame: number;
  onSeekFrame: (frame: number) => void;
  onSplitAtPlayhead: () => void;
  onUpdateSegmentTask: (index: number, task: string) => void;
  onDeleteSegment: (index: number) => void;
  onClearSegments: () => void;
}

const SEG_COLORS = [
  'border-sky-500/45 bg-sky-500/10',
  'border-emerald-500/45 bg-emerald-500/10',
  'border-amber-500/45 bg-amber-500/10',
  'border-violet-500/45 bg-violet-500/10',
  'border-rose-500/45 bg-rose-500/10',
];

export function SubtaskBar({
  segments,
  currentFrame,
  onSeekFrame,
  onSplitAtPlayhead,
  onUpdateSegmentTask,
  onDeleteSegment,
  onClearSegments,
}: SubtaskBarProps) {
  const { t } = useI18n();
  const [drafts, setDrafts] = useState<string[]>(() => segments.map((s) => s.task));
  const [focusedIdx, setFocusedIdx] = useState<number | null>(null);
  const cancelBlurRef = useRef(false);

  const segSignature = segments.map((s) => `${s.start}:${s.end}:${s.task}`).join('|');

  useEffect(() => {
    setDrafts((prev) =>
      segments.map((seg, idx) =>
        focusedIdx === idx && prev[idx] !== undefined ? prev[idx] : seg.task,
      ),
    );
  }, [segSignature, focusedIdx]); // eslint-disable-line react-hooks/exhaustive-deps

  if (segments.length === 0) return null;

  const commitDraft = (idx: number) => {
    if (cancelBlurRef.current) {
      cancelBlurRef.current = false;
      return;
    }
    const seg = segments[idx];
    if (!seg) return;
    const raw = drafts[idx] ?? seg.task;
    const cleaned = raw.trim();
    if (!cleaned) {
      // Revert blank input back to previous valid task label
      setDrafts((prev) => prev.map((v, i) => (i === idx ? seg.task : v)));
      return;
    }
    if (cleaned !== seg.task) {
      onUpdateSegmentTask(idx, cleaned);
    } else if (raw !== cleaned) {
      setDrafts((prev) => prev.map((v, i) => (i === idx ? cleaned : v)));
    }
  };

  return (
    <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/80 px-3 py-1.5">
      <div className="mb-1 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--fg-secondary)]">
          <Layers className="h-3.5 w-3.5 text-sky-400" />
          <span>{t(`子任务切段 (${segments.length} 段)`, `Subtask Segments (${segments.length})`)}</span>
          <span className="text-[10px] text-[var(--fg-muted)]">
            {t('· 播放头停在任意帧按 C 继续切分，输入后按回车或失焦保存', '· Press C at any playhead frame to split further; press Enter or blur to save')}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="xs" onClick={onSplitAtPlayhead} title={t('在当前帧切一刀 (C)', 'Split at current frame (C)')}>
            <Scissors className="h-3 w-3 text-sky-400" />
            <span>{t(`@${currentFrame}f 切一刀`, `Split @${currentFrame}f`)}</span>
          </Button>
          <Button variant="ghost" size="xs" onClick={onClearSegments} title={t('清空全部子任务切段', 'Clear all subtask segments')}>
            <X className="h-3 w-3 text-[var(--fg-muted)]" />
            <span>{t('清空切段', 'Clear Segments')}</span>
          </Button>
        </div>
      </div>

      <div className="flex gap-1.5 overflow-x-auto pb-0.5">
        {segments.map((seg, idx) => {
          const isActive = currentFrame >= seg.start && currentFrame <= seg.end;
          const len = seg.end - seg.start + 1;
          const value = drafts[idx] ?? seg.task;
          return (
            <div
              key={`${seg.start}-${seg.end}-${idx}`}
              className={cn(
                'flex min-w-[205px] shrink-0 items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] transition-all',
                SEG_COLORS[idx % SEG_COLORS.length],
                isActive && 'ring-1 ring-sky-400',
              )}
            >
              <button
                type="button"
                onClick={() => onSeekFrame(seg.start)}
                className="shrink-0 font-mono text-[10px] font-semibold text-[var(--fg-primary)] hover:text-sky-400 cursor-pointer"
                title={t('点击跳至该段起始帧', 'Click to jump to segment start frame')}
              >
                #{idx + 1} [{seg.start}–{seg.end}] ({len}f)
              </button>
              <input
                type="text"
                value={value}
                onFocus={() => {
                  cancelBlurRef.current = false;
                  setFocusedIdx(idx);
                }}
                onChange={(e) => {
                  const nextVal = e.target.value;
                  setDrafts((prev) => {
                    const copy = [...prev];
                    copy[idx] = nextVal;
                    return copy;
                  });
                }}
                onBlur={() => {
                  setFocusedIdx((cur) => (cur === idx ? null : cur));
                  if (cancelBlurRef.current) {
                    cancelBlurRef.current = false;
                    return;
                  }
                  commitDraft(idx);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    cancelBlurRef.current = false;
                    commitDraft(idx);
                    (e.currentTarget as HTMLInputElement).blur();
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    cancelBlurRef.current = true;
                    setDrafts((prev) => prev.map((v, i) => (i === idx ? seg.task : v)));
                    (e.currentTarget as HTMLInputElement).blur();
                  }
                }}
                aria-label={t(`子任务 ${idx + 1} 指令`, `Subtask ${idx + 1} instruction`)}
                className="min-w-[90px] flex-1 rounded bg-black/20 px-1.5 py-0.5 text-[11px] text-[var(--fg-primary)] outline-none focus:ring-1 focus:ring-sky-400"
                placeholder={t('输入该段子任务指令…', 'Enter subtask instruction…')}
              />
              {segments.length > 1 && (
                <button
                  type="button"
                  onClick={() => onDeleteSegment(idx)}
                  className="shrink-0 rounded p-0.5 text-[var(--fg-muted)] hover:bg-black/20 hover:text-[var(--danger)] cursor-pointer"
                  title={t('删除该子任务片段', 'Delete this subtask segment')}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
