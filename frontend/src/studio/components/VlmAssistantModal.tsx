import { useEffect, useRef, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  Loader2,
  Scissors,
  Search,
  Settings,
  Sparkles,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type {
  StudioSessionSnapshot,
  SubtaskSegment,
  VlmAutoSegmentResponse,
  VlmSearchResponse,
  VlmTriageResponse,
} from '../types';

interface VlmAssistantModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  session: StudioSessionSnapshot | null;
  selectedEp: number;
  vlmEnabled?: boolean;
  onJumpToEpisodeFrame: (episodeIndex: number, frameIndex: number) => void;
  onApplySegments: (episodeIndex: number, segments: SubtaskSegment[]) => Promise<void>;
  onOpenSettingsClick: () => void;
}

export function VlmAssistantModal({
  open,
  onOpenChange,
  session,
  selectedEp,
  vlmEnabled,
  onJumpToEpisodeFrame,
  onApplySegments,
  onOpenSettingsClick,
}: VlmAssistantModalProps) {
  const { lang, t } = useI18n();
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchRes, setSearchRes] = useState<VlmSearchResponse | null>(null);
  const [triaging, setTriaging] = useState(false);
  const [triageRes, setTriageRes] = useState<VlmTriageResponse | null>(null);
  const [segmenting, setSegmenting] = useState(false);
  const [segRes, setSegRes] = useState<VlmAutoSegmentResponse | null>(null);
  const [applying, setApplying] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const searchSeqRef = useRef(0);
  const triageSeqRef = useRef(0);
  const segmentSeqRef = useRef(0);

  useEffect(() => {
    searchSeqRef.current += 1;
    triageSeqRef.current += 1;
    segmentSeqRef.current += 1;
    setSearching(false);
    setTriaging(false);
    setSegmenting(false);
    setSearchRes(null);
    setTriageRes(null);
    setSegRes(null);
    setNotice('');
    setError('');
  }, [session?.session_id]);

  useEffect(() => {
    triageSeqRef.current += 1;
    segmentSeqRef.current += 1;
    setTriaging(false);
    setSegmenting(false);
    setTriageRes(null);
    setSegRes(null);
    setNotice('');
    setError('');
  }, [selectedEp]);

  const handleSearch = async (qOverride?: string) => {
    if (!session || searching) return;
    const text = (qOverride ?? query).trim();
    if (!text) return;
    const seq = ++searchSeqRef.current;
    setQuery(text);
    setSearching(true);
    setError('');
    try {
      const res = await studioApi.vlmSearch(session.session_id, text);
      if (seq === searchSeqRef.current) setSearchRes(res);
    } catch (err) {
      if (seq === searchSeqRef.current) setError(err instanceof Error ? err.message : t('检索失败', 'Search failed'));
    } finally {
      if (seq === searchSeqRef.current) setSearching(false);
    }
  };

  const handleTriage = async () => {
    if (!session || triaging) return;
    const seq = ++triageSeqRef.current;
    setTriaging(true);
    setError('');
    try {
      const res = await studioApi.vlmTriage(session.session_id, selectedEp);
      if (seq === triageSeqRef.current) setTriageRes(res);
    } catch (err) {
      if (seq === triageSeqRef.current) setError(err instanceof Error ? err.message : t('视觉复核失败', 'Visual triage failed'));
    } finally {
      if (seq === triageSeqRef.current) setTriaging(false);
    }
  };

  const handleAutoSegment = async () => {
    if (!session || segmenting) return;
    const seq = ++segmentSeqRef.current;
    setSegmenting(true);
    setError('');
    setNotice('');
    try {
      const res = await studioApi.vlmAutoSegment(session.session_id, selectedEp);
      if (seq === segmentSeqRef.current) setSegRes(res);
    } catch (err) {
      if (seq === segmentSeqRef.current) setError(err instanceof Error ? err.message : t('自动切段失败', 'Auto-segment failed'));
    } finally {
      if (seq === segmentSeqRef.current) setSegmenting(false);
    }
  };

  const handleApply = async () => {
    if (!segRes) return;
    setApplying(true);
    setError('');
    try {
      await onApplySegments(segRes.episode_index, segRes.segments);
      setNotice(t(`已将 ${segRes.segments.length} 段子任务应用到轨迹 #${segRes.episode_index}`, `Applied ${segRes.segments.length} segments to ep #${segRes.episode_index}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('应用切段失败', 'Failed to apply segments'));
    } finally {
      setApplying(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[88vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-base">
            <Bot className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
            <span>{t('VLM 多模态 AI 数据助手', 'Pluggable VLM AI Assistant')}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">
            {t('自然语言语义检索、视觉成败复核与自动子任务切段', 'Semantic search, outcome triage, and automatic subtask segmentation')}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 text-xs">
          {/* Mode Banner */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2">
            <span className="text-[var(--fg-secondary)]">
              {vlmEnabled
                ? t('已启用可插拔 VLM 引擎（2×2 关键帧拼图低成本视觉推理）', 'Pluggable VLM active (2×2 keyframe montage inference)')
                : t('当前为离线运动学与语义检索模式（无需 API Key）；配置 Ollama / Qwen-VL / Gemini 可开启真视觉复核。', 'Running in offline heuristic + semantic search mode (no API key required). Configure Ollama/Qwen-VL/Gemini in Settings for visual VLM.')}
            </span>
            <Button
              type="button"
              variant="outline"
              size="xs"
              onClick={() => {
                onOpenChange(false);
                onOpenSettingsClick();
              }}
            >
              <Settings className="h-3 w-3" />
              <span>{t('配置 VLM', 'VLM Settings')}</span>
            </Button>
          </div>

          {!session ? (
            <div className="rounded-lg border border-dashed border-[var(--border-subtle)] py-10 text-center text-[var(--fg-muted)]">
              {t('请先打开任意数据集后再使用语义检索与 AI 复核功能。', 'Open a dataset first to use semantic search and VLM assistant.')}
            </div>
          ) : (
            <>
              {/* 1. Natural Language Semantic Search */}
              <div className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                <div className="font-semibold text-[var(--fg-primary)]">
                  {t('1. 自然语言语义检索轨迹与关键帧', '1. Natural Language Semantic Search')}
                </div>
                <div className="flex gap-1.5">
                  <Input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !searching) void handleSearch();
                    }}
                    placeholder={t('例如：高频抖动、头尾发呆、夹爪抽搐、疑似失败、高分优质…', 'e.g., high jerk, idle dead-zone, gripper chatter, failure, high score…')}
                    className="h-8 text-xs"
                  />
                  <Button type="button" variant="default" size="sm" disabled={searching || !query.trim()} onClick={() => void handleSearch()}>
                    {searching ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
                    <span>{t('搜索', 'Search')}</span>
                  </Button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {[
                    { zh: '头尾发呆', en: 'idle' },
                    { zh: '高频抖动', en: 'jerk' },
                    { zh: '单帧飞点', en: 'spike' },
                    { zh: '疑似失败', en: 'failure' },
                    { zh: '高分优质', en: 'high score' },
                  ].map((chip) => (
                    <button
                      key={chip.en}
                      type="button"
                      disabled={searching}
                      onClick={() => void handleSearch(lang === 'en' ? chip.en : chip.zh)}
                      className="rounded-full border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-0.5 text-[11px] hover:border-indigo-400 cursor-pointer disabled:opacity-50"
                    >
                      {lang === 'en' ? chip.en : chip.zh}
                    </button>
                  ))}
                </div>

                {searchRes && (
                  <div className="space-y-1 pt-1">
                    <div className="text-[10px] text-[var(--fg-muted)]">
                      {t(
                        `共命中 ${searchRes.total_matches} 条（当前显示 ${searchRes.results.length} 条）`,
                        `${searchRes.total_matches} total match(es) (showing ${searchRes.results.length})`,
                      )}
                    </div>
                    <div className="max-h-40 overflow-y-auto space-y-1">
                      {searchRes.results.length === 0 ? (
                        <div className="text-[var(--fg-muted)] py-2">{t('未命中匹配轨迹', 'No matching episodes')}</div>
                      ) : (
                        searchRes.results.map((hit) => (
                          <button
                            key={`${hit.episode_index}-${hit.frame_index}`}
                            type="button"
                            onClick={() => {
                              onOpenChange(false);
                              onJumpToEpisodeFrame(hit.episode_index, hit.frame_index);
                            }}
                            className="flex w-full items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-1.5 text-left hover:border-indigo-400 cursor-pointer"
                          >
                            <div className="min-w-0">
                              <span className="font-mono font-semibold text-indigo-600 dark:text-indigo-400 mr-2">
                                ep#{hit.episode_index} @ f#{hit.frame_index}
                              </span>
                              {hit.decision === 'drop' && (
                                <span className="mr-1.5 rounded bg-red-500/15 px-1 py-0.5 text-[9px] text-[var(--danger)]">
                                  {t('已剔除', 'Dropped')}
                                </span>
                              )}
                              <span className="text-[var(--fg-primary)] truncate">{lang === 'en' ? hit.reason_en : hit.reason_zh}</span>
                            </div>
                            <span className="font-mono text-[10px] text-[var(--fg-muted)] shrink-0">{t(`${hit.score}分`, `${hit.score}/100`)}</span>
                          </button>
                        ))
                      )}
                    </div>
                  </div>
                )}
              </div>

              {/* 2. Current Episode Visual Triage & Auto-Segment */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[var(--fg-primary)]">
                      {t(`2. 轨迹 #${selectedEp} 成败视觉复核`, `2. Episode #${selectedEp} Outcome Review`)}
                    </span>
                    <Button type="button" variant="outline" size="xs" disabled={triaging} onClick={() => void handleTriage()}>
                      {triaging ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                      <span>{t('开始复核', 'Review')}</span>
                    </Button>
                  </div>
                  {triageRes && (
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 font-mono text-[10px] font-bold',
                            triageRes.verdict === 'success'
                              ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                              : triageRes.verdict === 'failure'
                                ? 'bg-red-500/15 text-[var(--danger)]'
                                : 'bg-amber-500/15 text-[var(--warn)]',
                          )}
                        >
                          {triageRes.verdict === 'success'
                            ? t('成功', 'SUCCESS')
                            : triageRes.verdict === 'failure'
                              ? t('失败', 'FAILURE')
                              : t('待复核', 'UNCERTAIN')}{' '}
                          ({Math.round(triageRes.confidence * 100)}%)
                        </span>
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 font-mono text-[10px]',
                            triageRes.mode === 'vlm'
                              ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300'
                              : 'bg-slate-500/15 text-[var(--fg-muted)]',
                          )}
                        >
                          {triageRes.mode === 'vlm'
                            ? t(`VLM 视觉 · ${triageRes.model}`, `VLM · ${triageRes.model}`)
                            : t('离线运动学降级', 'Offline Heuristic')}
                        </span>
                      </div>
                      <p className="text-[11px] text-[var(--fg-primary)]">
                        {lang === 'en' ? triageRes.reason_en : triageRes.reason_zh}
                      </p>
                      {triageRes.sampled_frames?.length > 0 && (
                        <div className="font-mono text-[10px] text-[var(--fg-muted)]">
                          {t(`抽帧：${triageRes.sampled_frames.map((f) => `#${f}`).join(', ')}`, `Keyframes: ${triageRes.sampled_frames.map((f) => `#${f}`).join(', ')}`)}
                        </div>
                      )}
                      {triageRes.fallback_reason && (
                        <div className="text-[10px] text-[var(--warn)]">{translateBackendText(triageRes.fallback_reason, lang)}</div>
                      )}
                    </div>
                  )}
                </div>

                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[var(--fg-primary)]">
                      {t(`3. 轨迹 #${selectedEp} 自动切分子任务`, `3. Episode #${selectedEp} Auto-Segment`)}
                    </span>
                    <Button type="button" variant="outline" size="xs" disabled={segmenting} onClick={() => void handleAutoSegment()}>
                      {segmenting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Scissors className="h-3 w-3" />}
                      <span>{t('生成建议', 'Suggest')}</span>
                    </Button>
                  </div>
                  {segRes && (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-[10px]">
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 font-mono',
                            segRes.mode === 'vlm'
                              ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300'
                              : 'bg-slate-500/15 text-[var(--fg-muted)]',
                          )}
                        >
                          {segRes.mode === 'vlm'
                            ? t(`VLM 视觉 · ${segRes.model}`, `VLM · ${segRes.model}`)
                            : t('离线运动学降级', 'Offline Heuristic')}
                        </span>
                        {segRes.sampled_frames?.length > 0 && (
                          <span className="font-mono text-[var(--fg-muted)]">
                            {t(`抽帧 ${segRes.sampled_frames.length} 张`, `${segRes.sampled_frames.length} keyframes`)}
                          </span>
                        )}
                      </div>
                      {segRes.fallback_reason && (
                        <div className="text-[10px] text-[var(--warn)]">{translateBackendText(segRes.fallback_reason, lang)}</div>
                      )}
                      {(segRes.segments ?? []).map((seg, i) => (
                        <div key={i} className="rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 py-1 text-[11px] flex justify-between gap-2">
                          <span className="font-mono text-indigo-600 dark:text-indigo-400 shrink-0">[{seg.start}..{seg.end}]</span>
                          <span className="truncate text-[var(--fg-primary)]">{seg.task}</span>
                        </div>
                      ))}
                      <Button type="button" variant="default" size="xs" disabled={applying || (segRes.segments ?? []).length === 0} onClick={() => void handleApply()} className="w-full">
                        {applying ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}
                        <span>{t('非破坏应用到当前轨迹（可撤销）', 'Apply Segments (Undoable)')}</span>
                      </Button>
                    </div>
                  )}
                </div>
              </div>
            </>
          )}

          {error && (
            <div role="alert" className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-[var(--danger)]">
              {error}
            </div>
          )}
          {notice && (
            <div className="rounded-md border border-emerald-500/35 bg-[var(--ok-soft)] px-3 py-2 text-[var(--ok)]">
              {notice}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
