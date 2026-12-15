import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { studioApi } from './api';
import {
  buildInverseUndoEntry,
  mergeOptimisticRecipePatch,
  stripUndoEntryId,
  type CurationPatchPayload,
} from './curationRecipeHelpers';
import type { WizardStep } from './quality';
import type {
  DatasetInsights,
  DecisionState,
  ExportResponse,
  FieldMapping,
  FormatProbe,
  SmoothConfig,
  StudioRecipe,
  StudioSessionSnapshot,
  SubtaskSegment,
} from './types';
import { useCurationBatchActions } from './useCurationBatchActions';
import { useRecipeHandoffAndSegments } from './useRecipeHandoff';
import { useSessionStream } from './useSessionStream';

export interface UndoEntry extends CurationPatchPayload {
  id?: number;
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
  const [lastExportResult, setLastExportResult] = useState<ExportResponse | null>(null);
  const [undoStack, setUndoStack] = useState<UndoEntry[]>([]);
  const filteredEpisodesRef = useRef<number[]>([]);
  const patchQueueRef = useRef<Promise<void>>(Promise.resolve());
  const opSeqRef = useRef<number>(0);
  const openSeqRef = useRef<number>(0);
  const latestRecipeRef = useRef<StudioRecipe | null>(null);

  useEffect(() => {
    latestRecipeRef.current = session?.recipe ?? null;
  }, [session?.session_id, session?.recipe]);

  const {
    data: datasetInsights = null,
    isFetching: insightsLoading,
    error: insightsQueryError,
  } = useQuery<DatasetInsights | null>({
    queryKey: [
      'studio-insights',
      session?.session_id ?? null,
      session?.recipe?.updated_at ?? null,
      session?.summary?.episodes_after ?? 0,
      session?.summary?.trimmed_frames ?? 0,
      session?.summary?.repaired_spike_count ?? 0,
      session?.summary?.lag_aligned_episodes ?? 0,
      session?.summary?.smoothed_episodes ?? 0,
      session?.summary?.relabeled_episodes ?? 0,
    ],
    queryFn: async () => {
      if (!session) return null;
      const res = await studioApi.insights(session.session_id);
      return res && res.task_balance && res.channel_coverage && res.duplicate_clusters ? res : null;
    },
    enabled: Boolean(session),
    retry: false,
    staleTime: 10_000,
    placeholderData: (prev) => prev,
  });
  const insightsError = insightsQueryError instanceof Error ? insightsQueryError.message : null;

  const handleOpenDataset = useCallback(
    async (payload: {
      kind: 'local' | 'hf_repo' | 'demo';
      path?: string;
      hf_repo?: string;
      max_episodes?: number;
      mapping?: FieldMapping;
      force_probe?: boolean;
    }) => {
      const openSeq = ++openSeqRef.current;
      setOpening(true);
      setOpenError('');
      try {
        const res = await studioApi.open(payload);
        if (openSeq !== openSeqRef.current) return;
        if ('status' in res && res.status === 'needs_mapping') {
          onNeedsMapping(res.path || payload.path || '', res.probe);
          return;
        }
        const snap = res as StudioSessionSnapshot;
        opSeqRef.current += 1;
        latestRecipeRef.current = snap.recipe;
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
        if (openSeq !== openSeqRef.current) return;
        const msg = err instanceof Error ? err.message : tr('打开数据集失败', 'Failed to open dataset');
        setOpenError(msg);
        showToast(msg);
      } finally {
        if (openSeq === openSeqRef.current) setOpening(false);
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
    (patch: UndoEntry, recordUndo = true): Promise<boolean> => {
      if (!session) return Promise.resolve(false);
      const targetSessionId = session.session_id;
      const opId = ++opSeqRef.current;
      const cleanPatch = stripUndoEntryId(patch);
      const prevRecipeSnapshot = latestRecipeRef.current ?? session.recipe;
      if (recordUndo) {
        const inverse = buildInverseUndoEntry(cleanPatch, prevRecipeSnapshot, opId);
        setUndoStack((prev) => [...prev.slice(-24), inverse]);
      }

      const optimisticRecipe = mergeOptimisticRecipePatch(prevRecipeSnapshot, cleanPatch);
      latestRecipeRef.current = optimisticRecipe;
      setSession((prev) => {
        if (!prev || prev.session_id !== targetSessionId) return prev;
        const nextRecipe = mergeOptimisticRecipePatch(prev.recipe, cleanPatch);
        latestRecipeRef.current = nextRecipe;
        return { ...prev, recipe: nextRecipe };
      });

      let succeeded = false;
      const nextOp = patchQueueRef.current
        .then(async () => {
          const res = await studioApi.patchCuration(targetSessionId, cleanPatch);
          if (!res?.recipe || !res?.summary) return;
          succeeded = true;
          setSession((prev) => {
            if (!prev || prev.session_id !== targetSessionId) return prev;
            if (opId === opSeqRef.current) {
              latestRecipeRef.current = res.recipe;
              return { ...prev, recipe: res.recipe, summary: res.summary };
            }
            return { ...prev, summary: res.summary };
          });
          if (cleanPatch.spike_repairs || cleanPatch.lag_shifts || cleanPatch.smooth_configs) {
            void qc.invalidateQueries({ queryKey: ['studio-ep', targetSessionId] });
          }
        })
        .catch((err) => {
          succeeded = false;
          if (recordUndo) {
            setUndoStack((stack) => stack.filter((entry) => entry.id !== opId));
          }
          if (opId === opSeqRef.current) {
            latestRecipeRef.current = prevRecipeSnapshot;
            setSession((prev) =>
              prev && prev.session_id === targetSessionId
                ? { ...prev, recipe: prevRecipeSnapshot }
                : prev,
            );
          } else {
            void Promise.resolve()
              .then(() => patchQueueRef.current)
              .then(() => studioApi.getSession(targetSessionId))
              .then((snap) => {
                if (!snap || snap.session_id !== targetSessionId || !Array.isArray(snap.episodes)) return;
                latestRecipeRef.current = snap.recipe;
                setSession((prev) => (prev && prev.session_id === targetSessionId ? snap : prev));
              })
              .catch(() => {});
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

  const handleUndo = useCallback(async () => {
    if (undoStack.length === 0) return;
    const last = undoStack[undoStack.length - 1];
    setUndoStack((prev) => prev.slice(0, -1));
    const ok = await applyCurationPatch(last, false);
    if (ok) {
      showToast(tr('已撤销上一步标记', 'Undid last action'));
    } else {
      setUndoStack((prev) => [...prev, last]);
    }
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
    async (nextTask: string): Promise<boolean> => {
      const cleaned = nextTask.trim();
      const ok = await applyCurationPatch({
        task_overrides: { [String(selectedEp)]: cleaned || null },
      });
      if (ok) {
        showToast(
          cleaned
            ? tr(`任务指令已更新：${cleaned}`, `Task updated: ${cleaned}`)
            : tr('已恢复原始任务指令', 'Restored original task instruction'),
        );
      }
      return ok;
    },
    [applyCurationPatch, selectedEp, showToast, tr],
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

  const handleToggleEpisodeLag = useCallback(
    (episodeIndex: number, suggestedShift: number) => {
      if (!session) return;
      const key = String(episodeIndex);
      const cur = session.recipe.lag_shifts?.[key] ?? 0;
      const nextShift = cur !== 0 ? null : (suggestedShift || 0);
      void applyCurationPatch({ lag_shifts: { [key]: nextShift } }, true);
      showToast(
        nextShift
          ? tr(`已启用控制滞后对齐 (${nextShift} 帧)`, `Applied lag alignment (${nextShift}f)`)
          : tr('已还原控制滞后对齐', 'Cleared lag alignment'),
      );
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleToggleEpisodeSmooth = useCallback(
    (episodeIndex: number) => {
      if (!session) return;
      const key = String(episodeIndex);
      const cur = session.recipe.smooth_configs?.[key];
      const ep = session.episodes.find((e) => e.episode_index === episodeIndex);
      const nextCfg: SmoothConfig | null = cur
        ? null
        : (ep?.metrics?.recommended_smooth_config ?? { method: 'savgol', window: 5, polyorder: 2, columns: ['action'] });
      void applyCurationPatch({ smooth_configs: { [key]: nextCfg } }, true);
      showToast(
        nextCfg
          ? nextCfg.method === 'binomial'
            ? tr(
                `已启用零奈奎斯特二项式平滑 (${nextCfg.window}f)`,
                `Applied zero-Nyquist binomial smoothing (${nextCfg.window}f)`,
              )
            : tr(`已启用几何保真平滑 (Savitzky-Golay ${nextCfg.window}f)`, `Applied geometry-safe smoothing (${nextCfg.window}f)`)
          : tr('已还原几何保真平滑', 'Cleared smoothing'),
      );
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleDeepVisualScan = useCallback(
    async (episodeIndex: number) => {
      if (!session) return;
      const sid = session.session_id;
      try {
        const res = await studioApi.deepVisualScan(sid, episodeIndex, 2.0);
        setSession((prev) => {
          if (!prev || prev.session_id !== sid) return prev;
          return {
            ...prev,
            summary: res.summary,
            episodes: prev.episodes.map((e) => (e.episode_index === episodeIndex ? res.episode : e)),
          };
        });
        void qc.invalidateQueries({ queryKey: ['studio-ep', sid, episodeIndex] });
        showToast(
          tr(
            `深度视觉精扫完成（${res.audit.elapsed_ms}ms，发现 ${res.audit.issues.length} 项视觉提示）`,
            `Deep visual scan done (${res.audit.elapsed_ms}ms, ${res.audit.issues.length} visual findings)`,
          ),
        );
      } catch (err) {
        showToast(
          err instanceof Error
            ? tr(`深度视觉精扫失败：${err.message}`, `Deep visual scan failed: ${err.message}`)
            : tr('深度视觉精扫失败', 'Deep visual scan failed'),
        );
      }
    },
    [session, qc, showToast, tr],
  );

  const {
    handleSplitSubtaskAtPlayhead,
    handleUpdateSegmentTask,
    handleDeleteSegment,
    handleClearSegments,
    handleApplySegments,
    refreshSessionSnapshot,
    handleDownloadRecipe,
    handleSaveRecipeSidecar,
    handleImportRecipe,
  } = useRecipeHandoffAndSegments({
    session,
    setSession,
    setUndoStack,
    patchQueueRef,
    opSeqRef,
    applyCurationPatch,
    episodeDetail,
    selectedEp,
    currentFrame,
    currentTrim,
    currentSegments,
    currentTaskText,
    maxFrame,
    qc,
    showToast,
    tr,
  });

  const {
    busyBatch,
    handleBatchRelabel,
    handleAlignTailMismatches,
    handleAutoClean,
    handleDropDuplicates,
    handleBatchAction,
  } = useCurationBatchActions({
    session,
    setSession,
    setUndoStack,
    patchQueueRef,
    opSeqRef,
    applyCurationPatch,
    qc,
    showToast,
    tr,
  });

  return {
    session,
    episodeDetail,
    datasetInsights,
    insightsLoading,
    insightsError,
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
    handleToggleEpisodeLag,
    handleToggleEpisodeSmooth,
    handleDeepVisualScan,
    refreshSessionSnapshot,
    handleDownloadRecipe,
    handleSaveRecipeSidecar,
    handleImportRecipe,
    handleAlignTailMismatches,
    handleAutoClean,
    handleDropDuplicates,
    handleBatchAction,
  };
}
