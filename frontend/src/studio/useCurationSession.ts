import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { studioApi } from './api';
import { triggerJsonDownload } from './components/RecipeHandoffPopover';
import type { WizardStep } from './quality';
import type {
  DatasetInsights,
  DecisionState,
  ExportResponse,
  FieldMapping,
  FormatProbe,
  SmoothConfig,
  SpikeRepairEntry,
  StudioRecipe,
  StudioSessionSnapshot,
  SubtaskSegment,
} from './types';
import { useCurationBatchActions } from './useCurationBatchActions';
import { useSessionStream } from './useSessionStream';

export interface UndoEntry {
  decisions?: Record<string, DecisionState>;
  trims?: Record<string, [number, number] | null>;
  task_overrides?: Record<string, string | null>;
  segments?: Record<string, SubtaskSegment[] | null>;
  spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
  lag_shifts?: Record<string, number | null>;
  smooth_configs?: Record<string, SmoothConfig | null>;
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

  const { data: datasetInsights = null, isFetching: insightsLoading } = useQuery<DatasetInsights | null>({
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
        lag_shifts?: Record<string, number | null>;
        smooth_configs?: Record<string, SmoothConfig | null>;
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
        if (patch.lag_shifts) {
          inverse.lag_shifts = {};
          for (const k of Object.keys(patch.lag_shifts)) {
            inverse.lag_shifts[k] = session.recipe.lag_shifts?.[k] ?? null;
          }
        }
        if (patch.smooth_configs) {
          inverse.smooth_configs = {};
          for (const k of Object.keys(patch.smooth_configs)) {
            inverse.smooth_configs[k] = session.recipe.smooth_configs?.[k] ?? null;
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
        const nextLags = { ...(prev.recipe.lag_shifts || {}) };
        const nextSmooth = { ...(prev.recipe.smooth_configs || {}) };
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
        if (patch.lag_shifts) {
          for (const [k, v] of Object.entries(patch.lag_shifts)) {
            if (!v) delete nextLags[k];
            else nextLags[k] = v;
          }
        }
        if (patch.smooth_configs) {
          for (const [k, v] of Object.entries(patch.smooth_configs)) {
            if (!v) delete nextSmooth[k];
            else nextSmooth[k] = v;
          }
        }
        const nextRecipe: StudioRecipe = {
          ...prev.recipe,
          decisions: nextDecisions,
          trims: nextTrims,
          task_overrides: nextTasks,
          segments: nextSegs,
          spike_repairs: nextRepairs,
          lag_shifts: nextLags,
          smooth_configs: nextSmooth,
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
          if (patch.spike_repairs || patch.lag_shifts || patch.smooth_configs) {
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
      const nextCfg: SmoothConfig | null = cur ? null : { window: 5, polyorder: 2, columns: ['action'] };
      void applyCurationPatch({ smooth_configs: { [key]: nextCfg } }, true);
      showToast(
        nextCfg
          ? tr('已启用几何保真平滑 (Savitzky-Golay 5f)', 'Applied geometry-safe smoothing (5f)')
          : tr('已还原几何保真平滑', 'Cleared smoothing'),
      );
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleDeepVisualScan = useCallback(
    async (episodeIndex: number) => {
      if (!session) return;
      const sid = session.session_id;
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
    },
    [session, qc, showToast, tr],
  );

  const refreshSessionSnapshot = useCallback(async () => {
    if (!session) return;
    const sid = session.session_id;
    try {
      const snap = await studioApi.getSession(sid);
      if (!snap || snap.session_id !== sid || !Array.isArray(snap.episodes)) return;
      setSession((prev) => (prev && prev.session_id === sid ? snap : prev));
      void qc.invalidateQueries({ queryKey: ['studio-insights', sid] });
      void qc.invalidateQueries({ queryKey: ['studio-ep', sid] });
    } catch {
      // Ignore transient refresh failures when session is closing
    }
  }, [session, qc]);

  const handleDownloadRecipe = useCallback(() => {
    if (!session) return;
    const safeName = (session.label || 'dataset').replace(/[^a-zA-Z0-9_\u4e00-\u9fa5.-]+/g, '_');
    triggerJsonDownload(`${safeName}.robodata_recipe.json`, session.recipe);
    showToast(tr('已下载进度小文件，可直接微信发给同事接着标', 'Downloaded progress file (.json) for teammate handoff'));
  }, [session, showToast, tr]);

  const handleSaveRecipeSidecar = useCallback(async () => {
    if (!session) return;
    const sid = session.session_id;
    const res = await studioApi.saveRecipeSidecar(sid);
    if (res.readonly_fallback) {
      const safeName = (session.label || 'dataset').replace(/[^a-zA-Z0-9_\u4e00-\u9fa5.-]+/g, '_');
      triggerJsonDownload(`${safeName}.robodata_recipe.json`, res.recipe);
    } else {
      setSession((prev) =>
        prev && prev.session_id === sid && res.recipe_handoff
          ? { ...prev, recipe: res.recipe, recipe_handoff: res.recipe_handoff }
          : prev,
      );
    }
    showToast(res.message);
  }, [session, showToast]);

  const handleImportRecipe = useCallback(
    async (rawRecipe: unknown) => {
      if (!session) return;
      const sid = session.session_id;
      const prevRec = session.recipe;
      const inverse: UndoEntry = {
        decisions: {},
        trims: {},
        task_overrides: {},
        segments: {},
        spike_repairs: {},
        lag_shifts: {},
        smooth_configs: {},
      };
      for (const ep of session.episodes) {
        const k = String(ep.episode_index);
        inverse.decisions![k] = prevRec.decisions?.[k] ?? 'unreviewed';
        inverse.trims![k] = prevRec.trims?.[k] ?? null;
        inverse.task_overrides![k] = prevRec.task_overrides?.[k] ?? null;
        inverse.segments![k] = prevRec.segments?.[k] ?? null;
        inverse.spike_repairs![k] = prevRec.spike_repairs?.[k] ?? null;
        inverse.lag_shifts![k] = prevRec.lag_shifts?.[k] ?? null;
        inverse.smooth_configs![k] = prevRec.smooth_configs?.[k] ?? null;
      }
      await patchQueueRef.current.catch(() => {});
      const snap = await studioApi.importRecipe(sid, rawRecipe);
      if (!snap || !Array.isArray(snap.episodes)) return;
      setUndoStack((prev) => [...prev.slice(-24), inverse]);
      setSession((prev) => (prev && prev.session_id === sid ? snap : prev));
      void qc.invalidateQueries({ queryKey: ['studio-ep', sid] });
      void qc.invalidateQueries({ queryKey: ['studio-insights', sid] });
      showToast(tr('已载入同事进度（不满意可随时按 Ctrl+Z 撤销）', 'Imported teammate progress (Ctrl+Z to undo)'));
    },
    [session, qc, showToast, tr],
  );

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
