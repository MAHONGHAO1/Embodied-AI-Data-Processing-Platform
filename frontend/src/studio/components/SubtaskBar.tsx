import { Layers, Scissors, Trash2, X } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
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
  if (segments.length === 0) return null;

  return (
    <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/80 px-3 py-1.5">
      <div className="mb-1 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--fg-secondary)]">
          <Layers className="h-3.5 w-3.5 text-sky-400" />
          <span>子任务切段 ({segments.length} 段)</span>
          <span className="text-[10px] text-[var(--fg-muted)]">
            · 播放头停在任意帧按 C 继续切分，导出时可选拆成独立子轨迹或长程按帧 task_index
          </span>
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="xs" onClick={onSplitAtPlayhead} title="在当前帧切一刀 (C)">
            <Scissors className="h-3 w-3 text-sky-400" />
            <span>@{currentFrame}f 切一刀</span>
          </Button>
          <Button variant="ghost" size="xs" onClick={onClearSegments} title="清空全部子任务切段">
            <X className="h-3 w-3 text-[var(--fg-muted)]" />
            <span>清空切段</span>
          </Button>
        </div>
      </div>

      <div className="flex gap-1.5 overflow-x-auto pb-0.5">
        {segments.map((seg, idx) => {
          const isActive = currentFrame >= seg.start && currentFrame <= seg.end;
          const len = seg.end - seg.start + 1;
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
                title="点击跳至该段起始帧"
              >
                #{idx + 1} [{seg.start}–{seg.end}] ({len}f)
              </button>
              <input
                type="text"
                value={seg.task}
                onChange={(e) => onUpdateSegmentTask(idx, e.target.value)}
                aria-label={`子任务 ${idx + 1} 指令`}
                className="min-w-[90px] flex-1 rounded bg-black/20 px-1.5 py-0.5 text-[11px] text-[var(--fg-primary)] outline-none focus:ring-1 focus:ring-sky-400"
                placeholder="输入该段子任务指令…"
              />
              {segments.length > 1 && (
                <button
                  type="button"
                  onClick={() => onDeleteSegment(idx)}
                  className="shrink-0 rounded p-0.5 text-[var(--fg-muted)] hover:bg-black/20 hover:text-[var(--danger)] cursor-pointer"
                  title="删除该子任务片段"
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
