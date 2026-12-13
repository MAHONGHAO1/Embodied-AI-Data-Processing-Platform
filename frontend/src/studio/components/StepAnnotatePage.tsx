import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Layers,
  Loader2,
  Pause,
  Play,
  Scissors,
  Tags,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { StudioEpisodeDetail, StudioSessionSnapshot, SubtaskSegment } from '../types';
import { SimpleVideoPlayer } from './SimpleVideoPlayer';
import { SmartVideoScrubber } from './SmartVideoScrubber';

interface StepAnnotatePageProps {
  session: StudioSessionSnapshot;
  episodeDetail: StudioEpisodeDetail | undefined;
  selectedEp: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  canUndo: boolean;
  onSelectEpisode: (epIdx: number) => void;
  onPrefetchEpisode: (epIdx: number) => void;
  onFrameChange: (frame: number) => void;
  onSeekFrame: (frame: number) => void;
  onTogglePlay: () => void;
  onPlaybackRateChange: (rate: number) => void;
  onTaskChange: (nextTask: string) => void;
  onBatchRelabel: (payload: {
    task_text?: string;
    find_text?: string;
    replace_text?: string;
  }) => Promise<void>;
  onSplitSubtask: () => void;
  onUpdateSegmentTask: (index: number, task: string) => void;
  onDeleteSegment: (index: number) => void;
  onClearSegments: () => void;
  onUndo: () => void;
  onBack: () => void;
  onNextStep: () => void;
}

const SEG_DOT_COLORS = [
  'bg-indigo-600',
  'bg-teal-600',
  'bg-slate-600',
  'bg-amber-600',
  'bg-violet-600',
];

export function StepAnnotatePage({
  session,
  episodeDetail,
  selectedEp,
  currentFrame,
  playing,
  playbackRate,
  canUndo,
  onSelectEpisode,
  onPrefetchEpisode,
  onFrameChange,
  onSeekFrame,
  onTogglePlay,
  onPlaybackRateChange,
  onTaskChange,
  onBatchRelabel,
  onSplitSubtask,
  onUpdateSegmentTask,
  onDeleteSegment,
  onClearSegments,
  onUndo,
  onBack,
  onNextStep,
}: StepAnnotatePageProps) {
  const { lang, t } = useI18n();
  const decisions = session.recipe.decisions || {};
  const taskOverrides = session.recipe.task_overrides || {};
  const allSegments = session.recipe.segments || {};
  const trims = session.recipe.trims || {};

  const keptEpisodes = useMemo(
    () =>
      session.episodes
        .filter((ep) => decisions[String(ep.episode_index)] !== 'drop')
        .sort((a, b) => a.episode_index - b.episode_index),
    [session.episodes, decisions],
  );

  useEffect(() => {
    if (keptEpisodes.length > 0 && !keptEpisodes.some((e) => e.episode_index === selectedEp)) {
      onSelectEpisode(keptEpisodes[0].episode_index);
    }
  }, [keptEpisodes, selectedEp, onSelectEpisode]);

  const currentTaskText = taskOverrides[String(selectedEp)] ?? episodeDetail?.task ?? '';
  const currentSegments: SubtaskSegment[] = allSegments[String(selectedEp)] ?? [];
  const currentTrim = trims[String(selectedEp)] ?? null;

  const [taskDraft, setTaskDraft] = useState(currentTaskText);
  const [taskSavedFlash, setTaskSavedFlash] = useState(false);

  const [batchOpen, setBatchOpen] = useState(false);
  const [batchMode, setBatchMode] = useState<'set' | 'replace'>('set');
  const [batchTask, setBatchTask] = useState('');
  const [batchFind, setBatchFind] = useState('');
  const [batchReplace, setBatchReplace] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchErr, setBatchErr] = useState('');

  const [segDrafts, setSegDrafts] = useState<string[]>([]);
  const cancelSegBlurRef = useRef(false);
  const segSig = currentSegments.map((s) => `${s.start}:${s.end}:${s.task}`).join('|');

  useEffect(() => {
    setTaskDraft(currentTaskText);
  }, [selectedEp, currentTaskText]);

  useEffect(() => {
    setTaskSavedFlash(false);
  }, [selectedEp]);

  useEffect(() => {
    setSegDrafts(currentSegments.map((s) => s.task));
  }, [selectedEp, segSig]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSaveTask = () => {
    const cleaned = taskDraft.trim();
    if (!cleaned || cleaned === currentTaskText) return;
    onTaskChange(cleaned);
    setTaskSavedFlash(true);
    window.setTimeout(() => setTaskSavedFlash(false), 1800);
  };

  const handleRunBatchRelabel = async () => {
    setBatchErr('');
    if (batchMode === 'set' && !batchTask.trim()) {
      setBatchErr(t('请输入新指令', 'Enter a new task instruction'));
      return;
    }
    if (batchMode === 'replace' && !batchFind) {
      setBatchErr(t('请输入要查找的词', 'Enter text to find'));
      return;
    }
    setBatchBusy(true);
    try {
      await onBatchRelabel(
        batchMode === 'set'
          ? { task_text: batchTask.trim() }
          : { find_text: batchFind, replace_text: batchReplace },
      );
      setBatchTask('');
      setBatchFind('');
      setBatchReplace('');
      setBatchOpen(false);
    } catch (err) {
      setBatchErr(err instanceof Error ? err.message : t('批量改指令失败', 'Batch relabel failed'));
    } finally {
      setBatchBusy(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Slim Header Bar */}
      <div className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2 sm:px-5">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Button variant="ghost" size="sm" onClick={onBack} className="gap-1 px-2">
              <ArrowLeft className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{t('返回', 'Back')}</span>
            </Button>
            <span className="inline-flex items-center gap-1.5 rounded-md bg-[var(--human-orange-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--human-orange)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--human-orange)]" />
              <span>{t('人工介入 · 选做步骤（任务指令 / 子任务切段）', 'Human-in-the-Loop · Optional (Task Labels & Subtask Splits)')}</span>
            </span>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {canUndo && (
              <Button variant="outline" size="sm" onClick={onUndo} className="h-8 gap-1">
                <Undo2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{t('撤销', 'Undo')}</span>
              </Button>
            )}
            <Button variant="default" size="sm" onClick={onNextStep} className="h-8 gap-1">
              <span>{t('无需修改，直接去导出', 'Skip & Export')}</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </div>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto px-3 py-4 sm:px-5">
        <div className="mx-auto max-w-6xl space-y-3.5">
          {/* Compact Collapsible Batch Relabel Strip */}
          <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)]">
            <button
              type="button"
              onClick={() => setBatchOpen((v) => !v)}
              className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left cursor-pointer"
            >
              <div className="flex items-center gap-2 text-xs sm:text-sm font-semibold text-[var(--fg-primary)]">
                <Tags className="h-4 w-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
                <span>{t(`批量修改指令 (${keptEpisodes.length} 条)`, `Batch Relabel Tasks (${keptEpisodes.length} eps)`)}</span>
              </div>
              <span className="inline-flex items-center gap-1 text-xs font-medium text-indigo-700 dark:text-indigo-300">
                <span>{batchOpen ? t('收起', 'Collapse') : t('展开', 'Expand')}</span>
                {batchOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              </span>
            </button>

            {batchOpen && (
              <div className="border-t border-[var(--border-subtle)] px-4 py-3 space-y-2.5">
                <div className="flex items-center gap-1.5">
                  <Button
                    variant={batchMode === 'set' ? 'default' : 'secondary'}
                    size="xs"
                    onClick={() => setBatchMode('set')}
                  >
                    {t('统一指令', 'Set Uniform Task')}
                  </Button>
                  <Button
                    variant={batchMode === 'replace' ? 'default' : 'secondary'}
                    size="xs"
                    onClick={() => setBatchMode('replace')}
                  >
                    {t('查找替换', 'Find & Replace')}
                  </Button>
                </div>

                {batchMode === 'set' ? (
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <Input
                      value={batchTask}
                      onChange={(e) => setBatchTask(e.target.value)}
                      placeholder={t('输入统一的新任务指令…', 'Enter new task prompt for all kept episodes…')}
                      className="h-9 flex-1 text-xs sm:text-sm"
                    />
                    <Button
                      variant="default"
                      size="md"
                      disabled={batchBusy || keptEpisodes.length === 0}
                      onClick={() => void handleRunBatchRelabel()}
                    >
                      {batchBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      <span>{t('应用全部', 'Apply to All')}</span>
                    </Button>
                  </div>
                ) : (
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <Input
                      value={batchFind}
                      onChange={(e) => setBatchFind(e.target.value)}
                      placeholder={t('旧词', 'Find')}
                      className="h-9 flex-1 text-xs sm:text-sm"
                    />
                    <Input
                      value={batchReplace}
                      onChange={(e) => setBatchReplace(e.target.value)}
                      placeholder={t('新词', 'Replace')}
                      className="h-9 flex-1 text-xs sm:text-sm"
                    />
                    <Button
                      variant="default"
                      size="md"
                      disabled={batchBusy || keptEpisodes.length === 0}
                      onClick={() => void handleRunBatchRelabel()}
                    >
                      {batchBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      <span>{t('替换', 'Replace')}</span>
                    </Button>
                  </div>
                )}

                {batchErr && (
                  <div className="rounded-lg border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-3 py-1.5 text-xs text-[var(--danger)]">
                    {batchErr}
                  </div>
                )}
              </div>
            )}
          </section>

          {keptEpisodes.length === 0 ? (
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-8 text-center space-y-3">
              <div className="text-sm font-bold text-[var(--fg-primary)]">{t('暂无保留数据', 'No kept episodes')}</div>
              <Button variant="outline" size="md" onClick={onBack}>
                <ArrowLeft className="h-4 w-4" />
                <span>{t('返回洗片', 'Back to Review')}</span>
              </Button>
            </div>
          ) : (
            <>
              {/* Mobile Portrait (<lg): Horizontal Kept Episode Pill Strip */}
              <div className="flex items-center gap-1.5 overflow-x-auto pb-1 lg:hidden">
                {keptEpisodes.map((ep) => {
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

              <section className="grid grid-cols-1 gap-4 lg:grid-cols-12">
                {/* Desktop Left Picker (lg+) */}
                <div className="hidden lg:flex lg:col-span-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 flex-col max-h-[540px]">
                  <div className="flex-1 space-y-1 overflow-y-auto pr-0.5">
                    {keptEpisodes.map((ep) => {
                      const key = String(ep.episode_index);
                      const isSelected = ep.episode_index === selectedEp;
                      const label = taskOverrides[key] ?? ep.task;
                      const segs = allSegments[key];
                      const isOverridden = Boolean(taskOverrides[key]);
                      return (
                        <button
                          key={ep.episode_index}
                          type="button"
                          onClick={() => onSelectEpisode(ep.episode_index)}
                          onMouseEnter={() => onPrefetchEpisode(ep.episode_index)}
                          className={cn(
                            'w-full rounded-lg border px-2.5 py-2 text-left transition-colors cursor-pointer',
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
                                <span className="h-1.5 w-1.5 rounded-full bg-amber-600" title={t('已改指令', 'Task overridden')} />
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
                      );
                    })}
                  </div>
                </div>

                {/* Right Editor */}
                <div className="lg:col-span-9 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3.5">
                  {episodeDetail ? (
                    <>
                      {/* Task Input Row */}
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-bold text-[var(--fg-muted)] shrink-0">
                          #{episodeDetail.episode_index}
                        </span>
                        <Input
                          value={taskDraft}
                          onChange={(e) => setTaskDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              e.preventDefault();
                              handleSaveTask();
                            }
                          }}
                          placeholder={t('输入任务指令…', 'Enter task instruction…')}
                          className="h-9 flex-1 text-sm"
                        />
                        <Button
                          variant={taskSavedFlash ? 'success' : 'outline'}
                          size="md"
                          disabled={!taskDraft.trim() || taskDraft.trim() === currentTaskText}
                          onClick={handleSaveTask}
                          className="h-9 shrink-0"
                        >
                          {taskSavedFlash ? <Check className="h-3.5 w-3.5" /> : null}
                          <span>{taskSavedFlash ? t('已存', 'Saved') : t('保存', 'Save')}</span>
                        </Button>
                        {Boolean(taskOverrides[String(selectedEp)]) && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => onTaskChange('')}
                            title={t('清除覆写并恢复原始任务指令', 'Restore original task label')}
                            className="h-9 shrink-0 text-xs"
                          >
                            {t('恢复原指令', 'Reset')}
                          </Button>
                        )}
                      </div>

                      {/* Full Native Aspect-Ratio Video Preview */}
                      <SimpleVideoPlayer
                        episode={episodeDetail}
                        fps={session.fps}
                        currentFrame={currentFrame}
                        playing={playing}
                        playbackRate={playbackRate}
                        trim={currentTrim}
                        onFrameChange={onFrameChange}
                      />

                      {/* Smart Color Scrubber */}
                      <SmartVideoScrubber
                        episode={episodeDetail}
                        currentFrame={currentFrame}
                        trim={currentTrim}
                        segments={currentSegments}
                        onSeekFrame={onSeekFrame}
                      />

                      {/* Play + Speed (0.5x ~ 5x) + Split Controls */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <Button variant="default" size="sm" onClick={onTogglePlay} className="h-8 min-w-[76px]">
                            {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                            <span>{playing ? t('暂停', 'Pause') : t('播放', 'Play')}</span>
                          </Button>
                          <div className="flex items-center gap-0.5 rounded-lg bg-[var(--bg-muted)] p-0.5 text-xs">
                            {[0.5, 1, 2, 4, 5].map((spd) => (
                              <button
                                key={spd}
                                type="button"
                                onClick={() => onPlaybackRateChange(spd)}
                                className={cn(
                                  'rounded-md px-2 py-0.5 font-mono text-[11px] transition-colors cursor-pointer',
                                  playbackRate === spd
                                    ? 'bg-[var(--bg-panel)] text-[var(--fg-primary)] font-semibold shadow-2xs'
                                    : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                                )}
                              >
                                {spd}x
                              </button>
                            ))}
                          </div>
                          <span className="font-mono text-xs text-[var(--fg-muted)]">
                            {currentFrame} / {Math.max(0, episodeDetail.row_count - 1)}f
                          </span>
                        </div>

                        <div className="flex items-center gap-1.5">
                          <Button variant="default" size="sm" onClick={onSplitSubtask} className="h-8">
                            <Scissors className="h-3.5 w-3.5" />
                            <span>{t('在当前画面切一刀', 'Split at Current Frame')}</span>
                          </Button>
                          {currentSegments.length > 0 && (
                            <Button variant="ghost" size="sm" onClick={onClearSegments} className="h-8">
                              <X className="h-3.5 w-3.5" />
                              <span>{t('清空', 'Clear')}</span>
                            </Button>
                          )}
                        </div>
                      </div>

                      {/* Subtask Segments */}
                      {currentSegments.length > 0 && (
                        <div className="space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
                          <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-secondary)]">
                            <Layers className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                            <span>{t(`已拆出 ${currentSegments.length} 段子任务`, `${currentSegments.length} Subtask Segments`)}</span>
                          </div>
                          <div className="space-y-1.5">
                            {currentSegments.map((seg, idx) => (
                              <div
                                key={`${seg.start}-${seg.end}-${idx}`}
                                className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1.5"
                              >
                                <button
                                  type="button"
                                  onClick={() => onSeekFrame(seg.start)}
                                  className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-[var(--bg-panel)] border border-[var(--border-subtle)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--fg-primary)] hover:border-indigo-400 cursor-pointer"
                                  title={t('跳至该段开头', 'Jump to segment start')}
                                >
                                  <span className={cn('h-2 w-2 rounded-full', SEG_DOT_COLORS[idx % SEG_DOT_COLORS.length])} />
                                  <span>
                                    #{idx + 1} [{seg.start}–{seg.end}]
                                  </span>
                                </button>
                                <Input
                                  value={segDrafts[idx] ?? seg.task}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setSegDrafts((prev) => prev.map((x, i) => (i === idx ? v : x)));
                                  }}
                                  onFocus={() => {
                                    cancelSegBlurRef.current = false;
                                  }}
                                  onBlur={() => {
                                    if (cancelSegBlurRef.current) {
                                      cancelSegBlurRef.current = false;
                                      return;
                                    }
                                    const cleaned = (segDrafts[idx] ?? seg.task).trim();
                                    if (cleaned && cleaned !== seg.task) {
                                      onUpdateSegmentTask(idx, cleaned);
                                    } else {
                                      setSegDrafts((prev) => prev.map((x, i) => (i === idx ? seg.task : x)));
                                    }
                                  }}
                                  onKeyDown={(e) => {
                                    if (e.key === 'Enter') {
                                      (e.currentTarget as HTMLInputElement).blur();
                                    } else if (e.key === 'Escape') {
                                      e.preventDefault();
                                      e.stopPropagation();
                                      cancelSegBlurRef.current = true;
                                      setSegDrafts((prev) => prev.map((x, i) => (i === idx ? seg.task : x)));
                                      (e.currentTarget as HTMLInputElement).blur();
                                    }
                                  }}
                                  aria-label={t(`子任务 ${idx + 1} 指令`, `Subtask ${idx + 1} prompt`)}
                                  className="h-8 flex-1 min-w-[140px] text-xs"
                                />
                                {currentSegments.length > 1 && (
                                  <button
                                    type="button"
                                    onClick={() => onDeleteSegment(idx)}
                                    className="rounded-md p-1 text-[var(--fg-muted)] hover:text-[var(--danger)] cursor-pointer"
                                    title={t('删除该段', 'Delete segment')}
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </>
                  ) : (
                    <div className="flex h-56 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>{t('加载中…', 'Loading…')}</span>
                    </div>
                  )}
                </div>
              </section>
            </>
          )}
        </div>
      </main>
    </div>
  );
}
