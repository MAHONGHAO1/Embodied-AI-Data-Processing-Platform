import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { studioApi } from './api';
import {
  getEpisodeMinStreamFrames,
  isEpisodeBadCandidate,
  isEpisodeSpikeRepairable,
  isEpisodeTrimCandidate,
  type WizardStep,
} from './quality';
import type {
  DatasetInsights,
  DecisionState,
  ExportResponse,
  FieldMapping,
  FormatProbe,
  SpikeRepairEntry,
  StudioRecipe,
  StudioSessionSnapshot,
  SubtaskSegment,
} from './types';
import { useSessionStream } from './useSessionStream';

export interface UndoEntry {
  decisions?: Record<string, DecisionState>;
  trims?: Record<string, [number, number] | null>;
  task_overrides?: Record<string, string | null>;
  segments?: Record<string, SubtaskSegment[] | null>;
  spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
}

interface UseCurationSessionOptions {
  tr: (zh: string, en: string) => string;
  showToast: (msg: string) => void;
  setWizardStep: (step: WizardStep) => void;
  setReviewSubView: (sub: 'overview' | 'video') => void;
  onNeedsMapping: (path: string, probe: FormatProbe) => void;
  onDatasetOpened: () => void;
}

export function useCurationSession({
  tr,
  showToast,
  setWizardStep,
  setReviewSubView,
  onNeedsMapping,
  onDatasetOpened,
}: UseCurationSessionOptions) {
  const qc = useQueryClient();
  const [session, setSession] = useState<StudioSessionSnapshot | null>(null);
  const [selectedEp, setSelectedEp] = useState<number>(0);
  const [currentFrame, setCurrentFrame] = useState<number>(0);
  const [playing, setPlaying] = useState<boolean>(false);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [opening, setOpening] = useState<boolean>(false);
  const [openError, setOpenError] = useState<string>('');
  const [busyBatch, setBusyBatch] = useState<boolean>(false);
  const [lastExportResult, setLastExportResult] = useState<ExportResponse | null>(null);
  const [undoStack, setUndoStack] = useState<UndoEntry[]>([]);
  const filteredEpisodesRef = useRef<number[]>([]);
  const patchQueueRef = useRef<Promise<void>>(Promise.resolve());

  const { data: datasetInsights = null, isFetching: insightsLoading } = useQuery<DatasetInsights | null>({
    queryKey: [
      'studio-insights',
      session?.session_id ?? null,
      session?.recipe?.updated_at ?? null,
      session?.summary?.episodes_after ?? 0,
      session?.summary?.trimmed_frames ?? 0,
      session?.summary?.repaired_spike_count ?? 0,
      session?.summary?.relabeled_episodes ?? 0,
    ],
    queryFn: async () => {
      if (!session) return null;
      try {
        const res = await studioApi.insights(session.session_id);
        return res && res.task_balance && res.channel_coverage && res.duplicate_clusters ? res : null;
      } catch {
        return null;
      }
    },
    enabled: Boolean(session),
    retry: false,
    staleTime: 10_000,
    placeholderData: (prev) => prev,
  });

  const handleOpenDataset = useCallback(
    async (payload: {
      kind: 'local' | 'hf_repo' | 'demo';
      path?: string;
      hf_repo?: string;
      max_episodes?: number;
      mapping?: FieldMapping;
      force_probe?: boolean;
    }) => {
      setOpening(true);
      setOpenError('');
      try {
        const res = await studioApi.open(payload);
        if ('status' in res && res.status === 'needs_mapping') {
          onNeedsMapping(res.path || payload.path || '', res.probe);
          return;
        }
        const snap = res as StudioSessionSnapshot;
        filteredEpisodesRef.current = [];
        setSession(snap);
        setUndoStack([]);
        setLastExportResult(null);
        const firstEp = snap.episodes[0]?.episode_index ?? 0;
        setSelectedEp(firstEp);
        setCurrentFrame(0);
        setPlaying(false);
        setWizardStep(2);
        setReviewSubView('overview');
        onDatasetOpened();
        showToast(
          tr(
            `体检完成（共 ${snap.episodes.length} 条 · 首屏 ${snap.stage1_ms.toFixed(0)}ms）`,
            `Scan complete (${snap.episodes.length} eps · ${snap.stage1_ms.toFixed(0)}ms)`,
          ),
        );
      } catch (err) {
        setOpenError(err instanceof Error ? err.message : tr('打开数据集失败', 'Failed to open dataset'));
      } finally {
        setOpening(false);
      }
    },
    [onNeedsMapping, onDatasetOpened, setReviewSubView, setWizardStep, showToast, tr],
  );

  useSessionStream(session, setSession, qc);

  const { data: episodeDetail } = useQuery({
    queryKey: ['studio-ep', session?.session_id, selectedEp],
    queryFn: () => studioApi.episode(session!.session_id, selectedEp),
    enabled: Boolean(session && session.episodes.length > 0),
    placeholderData: (prev, prevQuery) =>
      prevQuery?.queryKey?.[1] === session?.session_id ? prev : undefined,
  });

  const prefetchEpisode = useCallback(
    (epIdx: number) => {
      if (!session) return;
      void qc.prefetchQuery({
        queryKey: ['studio-ep', session.session_id, epIdx],
        queryFn: () => studioApi.episode(session.session_id, epIdx),
      });
    },
    [session, qc],
  );

  useEffect(() => {
    if (!session) return;
    const order = filteredEpisodesRef.current.length
      ? filteredEpisodesRef.current
      : session.episodes.map((e) => e.episode_index);
    const pos = order.indexOf(selectedEp);
    if (pos >= 0) {
      if (pos + 1 < order.length) prefetchEpisode(order[pos + 1]);
      if (pos - 1 >= 0) prefetchEpisode(order[pos - 1]);
    }
  }, [session, selectedEp, prefetchEpisode]);

  const selectEpisode = useCallback((epIdx: number) => {
    setSelectedEp(epIdx);
    setCurrentFrame(0);
    setPlaying(false);
  }, []);

  const stepEpisode = useCallback(
    (delta: 1 | -1) => {
      if (!session) return;
      const order = filteredEpisodesRef.current.length
        ? filteredEpisodesRef.current
        : session.episodes.map((e) => e.episode_index);
      const pos = order.indexOf(selectedEp);
      if (pos === -1) return;
      const nextPos = Math.max(0, Math.min(order.length - 1, pos + delta));
      if (nextPos !== pos) {
        selectEpisode(order[nextPos]);
      }
    },
    [session, selectedEp, selectEpisode],
  );

  const applyCurationPatch = useCallback(
    (
      patch: {
        decisions?: Record<string, DecisionState>;
        trims?: Record<string, [number, number] | null>;
        task_overrides?: Record<string, string | null>;
        segments?: Record<string, SubtaskSegment[] | null>;
        spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
      },
      recordUndo = true,
    ): Promise<boolean> => {
      if (!session) return Promise.resolve(false);
      const targetSessionId = session.session_id;
      const prevRecipeSnapshot = session.recipe;
      if (recordUndo) {
        const inverse: UndoEntry = {};
        if (patch.decisions) {
          inverse.decisions = {};
          for (const k of Object.keys(patch.decisions)) {
            inverse.decisions[k] = session.recipe.decisions?.[k] ?? 'unreviewed';
          }
        }
        if (patch.trims) {
          inverse.trims = {};
          for (const k of Object.keys(patch.trims)) {
            inverse.trims[k] = session.recipe.trims?.[k] ?? null;
          }
        }
        if (patch.task_overrides) {
          inverse.task_overrides = {};
          for (const k of Object.keys(patch.task_overrides)) {
            inverse.task_overrides[k] = session.recipe.task_overrides?.[k] ?? null;
          }
        }
        if (patch.segments) {
          inverse.segments = {};
          for (const k of Object.keys(patch.segments)) {
            inverse.segments[k] = session.recipe.segments?.[k] ?? null;
          }
        }
        if (patch.spike_repairs) {
          inverse.spike_repairs = {};
          for (const k of Object.keys(patch.spike_repairs)) {
            inverse.spike_repairs[k] = session.recipe.spike_repairs?.[k] ?? null;
          }
        }
        setUndoStack((prev) => [...prev.slice(-24), inverse]);
      }

      setSession((prev) => {
        if (!prev || prev.session_id !== targetSessionId) return prev;
        const nextDecisions = { ...(prev.recipe.decisions || {}) };
        const nextTrims = { ...(prev.recipe.trims || {}) };
        const nextTasks = { ...(prev.recipe.task_overrides || {}) };
        const nextSegs = { ...(prev.recipe.segments || {}) };
        const nextRepairs = { ...(prev.recipe.spike_repairs || {}) };
        if (patch.decisions) {
          for (const [k, v] of Object.entries(patch.decisions)) {
            if (v === 'unreviewed') delete nextDecisions[k];
            else nextDecisions[k] = v;
          }
        }
        if (patch.trims) {
          for (const [k, v] of Object.entries(patch.trims)) {
            if (v === null) delete nextTrims[k];
            else nextTrims[k] = v;
          }
        }
        if (patch.task_overrides) {
          for (const [k, v] of Object.entries(patch.task_overrides)) {
            if (!v) delete nextTasks[k];
            else nextTasks[k] = v;
          }
        }
        if (patch.segments) {
          for (const [k, v] of Object.entries(patch.segments)) {
            if (!v || v.length === 0) delete nextSegs[k];
            else nextSegs[k] = v;
          }
        }
        if (patch.spike_repairs) {
          for (const [k, v] of Object.entries(patch.spike_repairs)) {
            if (!v || v.length === 0) delete nextRepairs[k];
            else nextRepairs[k] = v;
          }
        }
        const nextRecipe: StudioRecipe = {
          ...prev.recipe,
          decisions: nextDecisions,
          trims: nextTrims,
          task_overrides: nextTasks,
          segments: nextSegs,
          spike_repairs: nextRepairs,
        };
        return { ...prev, recipe: nextRecipe };
      });

      let succeeded = false;
      const nextOp = patchQueueRef.current
        .then(async () => {
          const res = await studioApi.patchCuration(targetSessionId, patch);
          if (!res?.recipe || !res?.summary) return;
          succeeded = true;
          setSession((prev) =>
            prev && prev.session_id === targetSessionId
              ? { ...prev, recipe: res.recipe, summary: res.summary }
              : prev,
          );
          if (patch.spike_repairs) {
            void qc.invalidateQueries({ queryKey: ['studio-ep', targetSessionId] });
          }
        })
        .catch((err) => {
          succeeded = false;
          setSession((prev) =>
            prev && prev.session_id === targetSessionId
              ? { ...prev, recipe: prevRecipeSnapshot }
              : prev,
          );
          if (recordUndo) {
            setUndoStack((stack) => stack.slice(0, -1));
          }
          showToast(
            err instanceof Error
              ? tr(`保存标记失败：${err.message}`, `Failed to save: ${err.message}`)
              : tr('保存标记失败', 'Failed to save curation'),
          );
        });
      patchQueueRef.current = nextOp;
      return nextOp.then(() => succeeded);
    },
    [session, showToast, qc, tr],
  );

  const handleUndo = useCallback(() => {
    if (undoStack.length === 0) return;
    const last = undoStack[undoStack.length - 1];
    setUndoStack((prev) => prev.slice(0, -1));
    void applyCurationPatch(last, false);
    showToast(tr('已撤销上一步标记', 'Undid last action'));
  }, [undoStack, applyCurationPatch, showToast, tr]);

  const handleSetDecision = useCallback(
    (decision: DecisionState, autoAdvance = false) => {
      void applyCurationPatch({ decisions: { [String(selectedEp)]: decision } });
      if (autoAdvance) stepEpisode(1);
    },
    [applyCurationPatch, selectedEp, stepEpisode],
  );

  const currentTrim = session?.recipe.trims?.[String(selectedEp)] ?? null;
  const currentDecision: DecisionState = session?.recipe.decisions?.[String(selectedEp)] ?? 'unreviewed';
  const currentTaskOverride = session?.recipe.task_overrides?.[String(selectedEp)] ?? null;
  const currentTaskText = currentTaskOverride || episodeDetail?.task || 'robot demonstration';
  const currentSegments: SubtaskSegment[] = session?.recipe.segments?.[String(selectedEp)] ?? [];
  const maxFrame = Math.max(0, (episodeDetail?.row_count ?? 1) - 1);

  const handleTaskOverrideChange = useCallback(
    (nextTask: string) => {
      const cleaned = nextTask.trim();
      void applyCurationPatch({
        task_overrides: { [String(selectedEp)]: cleaned || null },
      });
      if (cleaned) showToast(tr(`任务指令已更新：${cleaned}`, `Task updated: ${cleaned}`));
    },
    [applyCurationPatch, selectedEp, showToast, tr],
  );

  const handleSplitSubtaskAtPlayhead = useCallback(() => {
    if (!episodeDetail || maxFrame < 2) return;
    const baseStart = currentTrim ? currentTrim[0] : 0;
    const baseEnd = currentTrim ? currentTrim[1] : maxFrame;
    const activeSegs: SubtaskSegment[] =
      currentSegments.length > 0
        ? currentSegments.map((s) => ({ ...s }))
        : [{ start: baseStart, end: baseEnd, task: currentTaskText }];

    let splitF = currentFrame;
    let targetIdx = activeSegs.findIndex((s) => splitF > s.start && splitF <= s.end);
    if (targetIdx === -1) {
      targetIdx = activeSegs.findIndex((s) => s.end - s.start >= 2);
      if (targetIdx === -1) {
        showToast(tr('当前片段过短，无法继续切分', 'Segment too short to split further'));
        return;
      }
      splitF = Math.floor((activeSegs[targetIdx].start + activeSegs[targetIdx].end) / 2);
    }
    const target = activeSegs[targetIdx];
    const left: SubtaskSegment = { start: target.start, end: splitF - 1, task: target.task };
    const right: SubtaskSegment = { start: splitF, end: target.end, task: target.task };
    const nextSegs = [...activeSegs.slice(0, targetIdx), left, right, ...activeSegs.slice(targetIdx + 1)];
    void applyCurationPatch({ segments: { [String(selectedEp)]: nextSegs } });
    showToast(tr(`已在第 ${splitF} 帧切出第 ${nextSegs.length} 段子任务`, `Split subtask #${nextSegs.length} at frame ${splitF}`));
  }, [episodeDetail, maxFrame, currentTrim, currentSegments, currentTaskText, currentFrame, applyCurationPatch, selectedEp, showToast, tr]);

  const handleUpdateSegmentTask = useCallback(
    (idx: number, task: string) => {
      const cleaned = task.trim();
      if (!cleaned) return;
      const cur = currentSegments[idx];
      if (!cur || cur.task === cleaned) return;
      const next = currentSegments.map((s, i) => (i === idx ? { ...s, task: cleaned } : s));
      void applyCurationPatch({ segments: { [String(selectedEp)]: next } }, true);
    },
    [currentSegments, applyCurationPatch, selectedEp],
  );

  const handleDeleteSegment = useCallback(
    (idx: number) => {
      const next = currentSegments.filter((_, i) => i !== idx);
      void applyCurationPatch({ segments: { [String(selectedEp)]: next.length > 0 ? next : null } });
    },
    [currentSegments, applyCurationPatch, selectedEp],
  );

  const handleClearSegments = useCallback(() => {
    void applyCurationPatch({ segments: { [String(selectedEp)]: null } });
    showToast(tr('已清空当前轨迹子任务切段', 'Cleared subtask segments'));
  }, [applyCurationPatch, selectedEp, showToast, tr]);

  const handleBatchRelabel = useCallback(
    async (payload: { task_text?: string; find_text?: string; replace_text?: string }) => {
      if (!session) return;
      const targetSessionId = session.session_id;
      await patchQueueRef.current.catch(() => {});
      const res = await studioApi.batchAction(targetSessionId, {
        action: 'relabel_tasks',
        ...payload,
      });
      setSession((prev) =>
        prev && prev.session_id === targetSessionId
          ? { ...prev, recipe: res.recipe, summary: res.summary }
          : prev,
      );
      setUndoStack([]);
      showToast(tr(`已批量修改 ${res.affected} 条轨迹的任务指令`, `Updated task labels across ${res.affected} episodes`));
    },
    [session, showToast, tr],
  );

  const handleApplySegments = useCallback(
    async (episodeIndex: number, nextSegments: SubtaskSegment[]) => {
      if (!session) return;
      const targetSessionId = session.session_id;
      const key = String(episodeIndex);
      const prevSegs = session.recipe.segments?.[key] ?? null;
      let errOut: unknown = null;
      const nextOp = patchQueueRef.current.then(async () => {
        try {
          const res = await studioApi.patchCuration(targetSessionId, {
            segments: { [key]: nextSegments },
          });
          if (res?.recipe && res?.summary) {
            setUndoStack((stack) => [...stack.slice(-24), { segments: { [key]: prevSegs } }]);
            setSession((prev) =>
              prev && prev.session_id === targetSessionId
                ? { ...prev, recipe: res.recipe, summary: res.summary }
                : prev,
            );
          }
        } catch (err) {
          errOut = err;
        }
      });
      patchQueueRef.current = nextOp;
      await nextOp;
      if (errOut) throw errOut;
    },
    [session],
  );

  const handleTrimChange = useCallback(
    (next: [number, number] | null) => {
      void applyCurationPatch({ trims: { [String(selectedEp)]: next } });
    },
    [applyCurationPatch, selectedEp],
  );

  const handleSetTrimIn = useCallback(() => {
    const out = currentTrim ? currentTrim[1] : maxFrame;
    const nextIn = Math.min(currentFrame, out);
    handleTrimChange(nextIn === 0 && out === maxFrame ? null : [nextIn, out]);
    showToast(tr(`入点已设为第 ${nextIn} 帧`, `Trim In set to frame ${nextIn}`));
  }, [currentTrim, currentFrame, maxFrame, handleTrimChange, showToast, tr]);

  const handleSetTrimOut = useCallback(() => {
    const inn = currentTrim ? currentTrim[0] : 0;
    const nextOut = Math.max(currentFrame, inn);
    handleTrimChange(inn === 0 && nextOut === maxFrame ? null : [inn, nextOut]);
    showToast(tr(`出点已设为第 ${nextOut} 帧`, `Trim Out set to frame ${nextOut}`));
  }, [currentTrim, currentFrame, maxFrame, handleTrimChange, showToast, tr]);

  const handleAdoptSuggestedTrim = useCallback(() => {
    if (!episodeDetail) return;
    const { suggested_trim_in: sIn, suggested_trim_out: sOut } = episodeDetail.metrics;
    if (sIn === null || sOut === null) return;
    handleTrimChange([sIn, sOut]);
    setCurrentFrame(sIn);
    showToast(tr(`已采纳建议裁剪 [${sIn}–${sOut}]`, `Applied suggested trim [${sIn}–${sOut}]`));
  }, [episodeDetail, handleTrimChange, showToast, tr]);

  const handleAlignTailMismatches = useCallback(async (): Promise<number> => {
    if (!session) return 0;
    const existingDecisions = session.recipe.decisions || {};
    const existingTrims = session.recipe.trims || {};
    const trimsPatch: Record<string, [number, number] | null> = {};
    for (const ep of session.episodes) {
      const key = String(ep.episode_index);
      if (existingDecisions[key] === 'drop') continue;
      const minSf = getEpisodeMinStreamFrames(ep);
      if (minSf === null || ep.row_count <= 1) continue;
      const curBounds = existingTrims[key];
      const curIn = curBounds ? Math.max(0, Math.min(ep.row_count - 1, curBounds[0])) : 0;
      const curOut = curBounds ? Math.max(curIn, Math.min(ep.row_count - 1, curBounds[1])) : ep.row_count - 1;
      const targetOut = minSf - 1;
      if (curOut > targetOut && curIn <= targetOut) {
        trimsPatch[key] = [curIn, targetOut];
      }
    }
    const count = Object.keys(trimsPatch).length;
    if (count === 0) {
      showToast(tr('所有保留轨迹尾部帧数已对齐', 'All kept episodes are already tail-aligned'));
      return 0;
    }
    setBusyBatch(true);
    try {
      const ok = await applyCurationPatch({ trims: trimsPatch }, true);
      if (!ok) return 0;
      showToast(
        tr(
          `已按最短相机流安全截齐 ${count} 条轨迹的尾部帧（支持撤销）`,
          `Aligned trailing frames across ${count} episode(s) (undoable)`,
        ),
      );
      return count;
    } finally {
      setBusyBatch(false);
    }
  }, [session, applyCurationPatch, showToast, tr]);

  const handleAutoClean = useCallback(
    async ({ dropBad, trimIdle, repairSpikes = false }: { dropBad: boolean; trimIdle: boolean; repairSpikes?: boolean }) => {
      if (!session) return;
      const decisionsPatch: Record<string, DecisionState> = {};
      const trimsPatch: Record<string, [number, number] | null> = {};
      const repairsPatch: Record<string, SpikeRepairEntry[] | null> = {};
      const existingDecisions = session.recipe.decisions || {};
      const existingTrims = session.recipe.trims || {};
      const existingRepairs = session.recipe.spike_repairs || {};

      let droppedAdded = 0;
      let trimmedAdded = 0;
      let repairedAdded = 0;

      for (const ep of session.episodes) {
        const key = String(ep.episode_index);
        if (existingDecisions[key] === 'drop') continue;

        let nextEpRepairs = existingRepairs[key];
        let appliedRepairHere = false;
        if (
          repairSpikes &&
          !(nextEpRepairs?.length) &&
          isEpisodeSpikeRepairable(ep) &&
          ep.metrics.repairable_spikes?.length
        ) {
          nextEpRepairs = ep.metrics.repairable_spikes.map((r) => ({
            column: r.column,
            frame: r.frame,
            dims: [...r.dims],
          }));
          appliedRepairHere = true;
        }

        const projectedRecipe: StudioRecipe = nextEpRepairs?.length
          ? {
              ...session.recipe,
              spike_repairs: { ...existingRepairs, [key]: nextEpRepairs },
            }
          : session.recipe;

        const willDrop = dropBad && isEpisodeBadCandidate(ep, projectedRecipe);
        if (willDrop) {
          decisionsPatch[key] = 'drop';
          droppedAdded += 1;
          continue;
        }

        if (appliedRepairHere && nextEpRepairs) {
          repairsPatch[key] = nextEpRepairs;
          repairedAdded += 1;
        }
        if (
          trimIdle &&
          !existingTrims[key] &&
          isEpisodeTrimCandidate(ep) &&
          ep.metrics.suggested_trim_in !== null &&
          ep.metrics.suggested_trim_out !== null
        ) {
          const minSf = getEpisodeMinStreamFrames(ep);
          const safeOut =
            minSf !== null ? Math.min(ep.metrics.suggested_trim_out, minSf - 1) : ep.metrics.suggested_trim_out;
          const safeIn = Math.min(ep.metrics.suggested_trim_in, safeOut);
          trimsPatch[key] = [Math.max(0, safeIn), Math.max(0, safeOut)];
          trimmedAdded += 1;
        }
      }

      if (droppedAdded === 0 && trimmedAdded === 0 && repairedAdded === 0) {
        showToast(tr('已经全部修好，无需重复清理', 'Already clean — nothing left to fix'));
        return;
      }

      setBusyBatch(true);
      try {
        const patch: {
          decisions?: Record<string, DecisionState>;
          trims?: Record<string, [number, number] | null>;
          spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
        } = {};
        if (droppedAdded > 0) patch.decisions = decisionsPatch;
        if (trimmedAdded > 0) patch.trims = trimsPatch;
        if (repairedAdded > 0) patch.spike_repairs = repairsPatch;
        const ok = await applyCurationPatch(patch, true);
        if (!ok) return;
        const partsZh: string[] = [];
        const partsEn: string[] = [];
        if (repairedAdded > 0) {
          partsZh.push(`插值修复 ${repairedAdded} 条轨迹的单帧飞点`);
          partsEn.push(`repaired spikes in ${repairedAdded} eps`);
        }
        if (trimmedAdded > 0) {
          partsZh.push(`剪掉 ${trimmedAdded} 条头尾发呆`);
          partsEn.push(`trimmed idle ends in ${trimmedAdded} eps`);
        }
        if (droppedAdded > 0) {
          partsZh.push(`剔除 ${droppedAdded} 条坏数据`);
          partsEn.push(`dropped ${droppedAdded} bad eps`);
        }
        showToast(tr(`一键修好完成：${partsZh.join('，')}`, `Auto-clean done: ${partsEn.join(', ')}`));
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleDropDuplicates = useCallback(
    async (episodeIndices: number[]) => {
      if (!session || episodeIndices.length === 0) return;
      const existingDecisions = session.recipe.decisions || {};
      const decisionsPatch: Record<string, DecisionState> = {};
      for (const idx of episodeIndices) {
        const key = String(idx);
        if (existingDecisions[key] !== 'drop') {
          decisionsPatch[key] = 'drop';
        }
      }
      const added = Object.keys(decisionsPatch).length;
      if (added === 0) {
        showToast(tr('重复轨迹已全部剔除', 'Duplicate trajectories already dropped'));
        return;
      }
      setBusyBatch(true);
      try {
        const ok = await applyCurationPatch({ decisions: decisionsPatch }, true);
        if (!ok) return;
        showToast(tr(`已保留每组首条并剔除 ${added} 条重复轨迹（支持撤销）`, `Kept first per group and dropped ${added} duplicate episodes (undoable)`));
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleBatchAction = useCallback(
    async (
      action: 'drop_below_score' | 'drop_hard_errors' | 'adopt_all_trims' | 'reset_all',
      score_threshold = 70,
    ) => {
      if (!session) return;
      const targetSessionId = session.session_id;
      if (action === 'drop_below_score' || action === 'drop_hard_errors') {
        const existingDec = session.recipe.decisions || {};
        const candidates = session.episodes.filter((ep) => {
          if (existingDec[String(ep.episode_index)] === 'drop') return false;
          return action === 'drop_hard_errors'
            ? isEpisodeBadCandidate(ep, session.recipe) && ep.grade === 'error'
            : isEpisodeBadCandidate(ep, session.recipe) && ep.score < score_threshold;
        });
        const ratio = session.episodes.length > 0 ? candidates.length / session.episodes.length : 0;
        if (
          candidates.length > 0 &&
          ratio >= 0.2 &&
          typeof window !== 'undefined' &&
          typeof window.confirm === 'function' &&
          !window.confirm(
            tr(
              `确认整条剔除 ${candidates.length}/${session.episodes.length} 条轨迹（占比 ${Math.round(ratio * 100)}%）？若异常比例过高建议先检查字段映射。`,
              `Drop ${candidates.length}/${session.episodes.length} episodes (${Math.round(ratio * 100)}%)? If the ratio is high, check field mapping first.`,
            ),
          )
        ) {
          return;
        }
      }
      setBusyBatch(true);
      try {
        await patchQueueRef.current.catch(() => {});
        const res = await studioApi.batchAction(targetSessionId, { action, score_threshold });
        setSession((prev) =>
          prev && prev.session_id === targetSessionId
            ? { ...prev, recipe: res.recipe, summary: res.summary }
            : prev,
        );
        if (action === 'reset_all') {
          void qc.invalidateQueries({ queryKey: ['studio-ep', targetSessionId] });
        }
        setUndoStack([]);
        const msgMap = {
          drop_below_score: tr(`已批量剔除 ${res.affected} 条低于 ${score_threshold} 分的轨迹`, `Dropped ${res.affected} episodes scoring below ${score_threshold}`),
          drop_hard_errors: tr(`已批量剔除 ${res.affected} 条硬故障轨迹`, `Dropped ${res.affected} hard-error episodes`),
          adopt_all_trims: tr(`已对 ${res.affected} 条轨迹一键应用首尾死区裁剪`, `Applied idle trims across ${res.affected} episodes`),
          reset_all: tr('已重置全部筛选与裁剪标记', 'Reset all curation decisions and trims'),
        };
        showToast(msgMap[action]);
      } catch (err) {
        showToast(
          err instanceof Error
            ? tr(`批量操作失败：${err.message}`, `Batch action failed: ${err.message}`)
            : tr('批量操作失败', 'Batch action failed'),
        );
      } finally {
        setBusyBatch(false);
      }
    },
    [session, showToast, qc, tr],
  );

  return {
    session,
    episodeDetail,
    datasetInsights,
    insightsLoading,
    selectedEp,
    currentFrame,
    setCurrentFrame,
    playing,
    setPlaying,
    playbackRate,
    setPlaybackRate,
    opening,
    openError,
    setOpenError,
    busyBatch,
    lastExportResult,
    setLastExportResult,
    canUndo: undoStack.length > 0,
    filteredEpisodesRef,
    currentTrim,
    currentDecision,
    currentTaskOverride,
    currentTaskText,
    currentSegments,
    maxFrame,
    handleOpenDataset,
    selectEpisode,
    stepEpisode,
    prefetchEpisode,
    handleUndo,
    handleSetDecision,
    handleTaskOverrideChange,
    handleSplitSubtaskAtPlayhead,
    handleUpdateSegmentTask,
    handleDeleteSegment,
    handleClearSegments,
    handleApplySegments,
    handleBatchRelabel,
    handleTrimChange,
    handleSetTrimIn,
    handleSetTrimOut,
    handleAdoptSuggestedTrim,
    handleAlignTailMismatches,
    handleAutoClean,
    handleDropDuplicates,
    handleBatchAction,
  };
}
