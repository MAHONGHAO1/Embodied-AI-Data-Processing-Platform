import { useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query';
import { FolderOpen, Loader2, Sparkles, Zap } from 'lucide-react';
import { Button } from './components/ui/button';
import { studioApi, subscribeSessionEvents } from './studio/api';
import { CameraStage } from './studio/components/CameraStage';
import { EpisodeListRail } from './studio/components/EpisodeListRail';
import { ExportModal } from './studio/components/ExportModal';
import { InspectorRail } from './studio/components/InspectorRail';
import { MappingModal } from './studio/components/MappingModal';
import { MergeModal } from './studio/components/MergeModal';
import { OpenDatasetModal } from './studio/components/OpenDatasetModal';
import { RelabelModal } from './studio/components/RelabelModal';
import { SimpleTopBar } from './studio/components/SimpleTopBar';
import { StepAnnotatePage } from './studio/components/StepAnnotatePage';
import { StepExportPage } from './studio/components/StepExportPage';
import { StepImportPage } from './studio/components/StepImportPage';
import { type ReviewPresetFilter, StepInspectOverview } from './studio/components/StepInspectOverview';
import { StepVideoReview } from './studio/components/StepVideoReview';
import { SubtaskBar } from './studio/components/SubtaskBar';
import { TimelinePlot } from './studio/components/TimelinePlot';
import { TopBar } from './studio/components/TopBar';
import {
  isEpisodeBadCandidate,
  isEpisodeSpikeRepairable,
  isEpisodeTrimCandidate,
  type StudioUiMode,
  type WizardStep,
} from './studio/quality';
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
} from './studio/types';

interface UndoEntry {
  decisions?: Record<string, DecisionState>;
  trims?: Record<string, [number, number] | null>;
  task_overrides?: Record<string, string | null>;
  segments?: Record<string, SubtaskSegment[] | null>;
  spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      gcTime: 10 * 60_000,
      retry: false,
      refetchOnWindowFocus: false,
    },
  },
});

function StudioWorkbench() {
  const qc = useQueryClient();
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    const saved = window.localStorage.getItem('robodata-studio-theme');
    return saved === 'dark' ? 'dark' : 'light';
  });
  const [uiMode, setUiMode] = useState<StudioUiMode>(() => {
    const saved = window.localStorage.getItem('robodata-studio-ui-mode');
    return saved === 'pro' ? 'pro' : 'simple';
  });
  const [wizardStep, setWizardStep] = useState<WizardStep>(1);
  const [reviewSubView, setReviewSubView] = useState<'overview' | 'video'>('overview');
  const [reviewPreset, setReviewPreset] = useState<ReviewPresetFilter>('issues');
  const [lastExportResult, setLastExportResult] = useState<ExportResponse | null>(null);
  const [session, setSession] = useState<StudioSessionSnapshot | null>(null);
  const [selectedEp, setSelectedEp] = useState<number>(0);
  const [currentFrame, setCurrentFrame] = useState<number>(0);
  const [playing, setPlaying] = useState<boolean>(false);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [inspectorOpen, setInspectorOpen] = useState<boolean>(true);
  const [openModal, setOpenModal] = useState<boolean>(false);
  const [mappingModal, setMappingModal] = useState<boolean>(false);
  const [pendingMappingPath, setPendingMappingPath] = useState<string>('');
  const [pendingProbe, setPendingProbe] = useState<FormatProbe | null>(null);
  const [exportModal, setExportModal] = useState<boolean>(false);
  const [mergeModal, setMergeModal] = useState<boolean>(false);
  const [relabelModal, setRelabelModal] = useState<boolean>(false);
  const [opening, setOpening] = useState<boolean>(false);
  const [openError, setOpenError] = useState<string>('');
  const [busyBatch, setBusyBatch] = useState<boolean>(false);
  const [defaultExportRoot, setDefaultExportRoot] = useState<string>('~/.cache/robodata/exports');
  const [appVersion, setAppVersion] = useState<string>('1.4.0');
  const [browseEnabled, setBrowseEnabled] = useState<boolean>(true);
  const [osFamily, setOsFamily] = useState<'windows' | 'macos' | 'linux'>('linux');
  const [toast, setToast] = useState<string>('');
  const [undoStack, setUndoStack] = useState<UndoEntry[]>([]);
  const filteredEpisodesRef = useRef<number[]>([]);
  const patchQueueRef = useRef<Promise<void>>(Promise.resolve());
  const bootedRef = useRef(false);

  // Sync dark/light class & UI mode preference
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('dark', theme === 'dark');
    window.localStorage.setItem('robodata-studio-theme', theme);
  }, [theme]);

  useEffect(() => {
    window.localStorage.setItem('robodata-studio-ui-mode', uiMode);
  }, [uiMode]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(''), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  const { data: datasetInsights = null, isFetching: insightsLoading } = useQuery<DatasetInsights | null>({
    queryKey: [
      'studio-insights',
      session?.session_id ?? null,
      session?.recipe.updated_at ?? null,
      session?.summary.episodes_after ?? 0,
      session?.summary.trimmed_frames ?? 0,
      session?.summary.repaired_spike_count ?? 0,
      session?.summary.relabeled_episodes ?? 0,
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
          setPendingMappingPath(res.path || payload.path || '');
          setPendingProbe(res.probe);
          setOpenModal(false);
          setMappingModal(true);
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
        setOpenModal(false);
        setMappingModal(false);
        showToast(`体检完成（共 ${snap.episodes.length} 条 · 首屏 ${snap.stage1_ms.toFixed(0)}ms）`);
      } catch (err) {
        setOpenError(err instanceof Error ? err.message : '打开数据集失败');
      } finally {
        setOpening(false);
      }
    },
    [showToast],
  );

  // Check backend health & auto-open CLI target (robodata open <path|demo>)
  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    studioApi
      .health()
      .then((h) => {
        if (h.default_export_root) setDefaultExportRoot(h.default_export_root);
        if (h.version) setAppVersion(h.version);
        if (typeof h.browse_enabled === 'boolean') setBrowseEnabled(h.browse_enabled);
        if (h.os_family) setOsFamily(h.os_family);
        if (h.initial_open) {
          if (h.initial_open.kind === 'demo') {
            void handleOpenDataset({ kind: 'demo' });
          } else if (h.initial_open.kind === 'hf_repo') {
            void handleOpenDataset({ kind: 'hf_repo', hf_repo: h.initial_open.target });
          } else {
            void handleOpenDataset({ kind: 'local', path: h.initial_open.target });
          }
        }
      })
      .catch(() => {
        // user can click open button once backend comes up
      });
  }, [handleOpenDataset]);

  // Subscribe to Stage-2 SSE deep scan updates for the active session
  useEffect(() => {
    if (!session || session.deep_scan.status === 'completed') return;
    const sessionId = session.session_id;
    const syncCachedEpisodes = (eps: typeof session.episodes) => {
      for (const updatedEp of eps) {
        qc.setQueryData(['studio-ep', sessionId, updatedEp.episode_index], (old: unknown) => {
          if (!old || typeof old !== 'object') return old;
          return { ...(old as Record<string, unknown>), ...updatedEp };
        });
      }
    };
    return subscribeSessionEvents(sessionId, {
      onSync: ({ completed, total, episodes: syncedEps, summary }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          return {
            ...prev,
            episodes: syncedEps.length ? syncedEps : prev.episodes,
            summary,
            deep_scan: { ...prev.deep_scan, completed, total },
          };
        });
        syncCachedEpisodes(syncedEps);
      },
      onEpisodeUpdate: ({ episode: updatedEp, completed, total }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          const nextEps = prev.episodes.map((item) =>
            item.episode_index === updatedEp.episode_index ? updatedEp : item,
          );
          return {
            ...prev,
            episodes: nextEps,
            deep_scan: { ...prev.deep_scan, completed, total },
          };
        });
        syncCachedEpisodes([updatedEp]);
      },
      onScanComplete: ({ elapsed_ms, completed, total, episodes: finalEps, summary }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          return {
            ...prev,
            episodes: finalEps && finalEps.length ? finalEps : prev.episodes,
            summary: summary && Object.keys(summary).length ? summary : prev.summary,
            deep_scan: { status: 'completed', completed, total, elapsed_ms },
          };
        });
        if (finalEps && finalEps.length) syncCachedEpisodes(finalEps);
      },
    });
  }, [session?.session_id, session?.deep_scan.status, qc]);

  // RAM-cached episode detail query: keepPreviousData ONLY within the SAME session (0 blank flash, 0 cross-session leak!)
  const { data: episodeDetail } = useQuery({
    queryKey: ['studio-ep', session?.session_id, selectedEp],
    queryFn: () => studioApi.episode(session!.session_id, selectedEp),
    enabled: Boolean(session && session.episodes.length > 0),
    placeholderData: (prev, prevQuery) =>
      prevQuery?.queryKey?.[1] === session?.session_id ? prev : undefined,
  });

  // Prefetch adjacent episodes automatically for <50ms instant switching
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
    ) => {
      if (!session) return;
      const targetSessionId = session.session_id;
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

      // Optimistic local update for 0ms UI feel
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

      // Serialize rapid K/X keystrokes so out-of-order HTTP responses never overwrite newer state
      patchQueueRef.current = patchQueueRef.current
        .then(async () => {
          const res = await studioApi.patchCuration(targetSessionId, patch);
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
          showToast(err instanceof Error ? `保存标记失败：${err.message}` : '保存标记失败');
        });
    },
    [session, showToast],
  );

  const handleUndo = useCallback(() => {
    if (undoStack.length === 0) return;
    const last = undoStack[undoStack.length - 1];
    setUndoStack((prev) => prev.slice(0, -1));
    void applyCurationPatch(last, false);
    showToast('已撤销上一步标记');
  }, [undoStack, applyCurationPatch, showToast]);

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
      if (cleaned) showToast(`任务指令已更新：${cleaned}`);
    },
    [applyCurationPatch, selectedEp, showToast],
  );

  const handleSplitSubtaskAtPlayhead = useCallback(() => {
    if (!episodeDetail || maxFrame < 2) return;
    const baseStart = currentTrim ? currentTrim[0] : 0;
    const baseEnd = currentTrim ? currentTrim[1] : maxFrame;
    const activeSegs: SubtaskSegment[] =
      currentSegments.length > 0
        ? currentSegments.map((s) => ({ ...s }))
        : [{ start: baseStart, end: baseEnd, task: currentTaskText }];

    // Pick split frame (if playhead sits at exact boundary, nudge to midpoint of first splittable segment)
    let splitF = currentFrame;
    let targetIdx = activeSegs.findIndex((s) => splitF > s.start && splitF <= s.end);
    if (targetIdx === -1) {
      targetIdx = activeSegs.findIndex((s) => s.end - s.start >= 2);
      if (targetIdx === -1) {
        showToast('当前片段过短，无法继续切分');
        return;
      }
      splitF = Math.floor((activeSegs[targetIdx].start + activeSegs[targetIdx].end) / 2);
    }
    const target = activeSegs[targetIdx];
    const left: SubtaskSegment = { start: target.start, end: splitF - 1, task: target.task };
    const right: SubtaskSegment = { start: splitF, end: target.end, task: target.task };
    const nextSegs = [...activeSegs.slice(0, targetIdx), left, right, ...activeSegs.slice(targetIdx + 1)];
    void applyCurationPatch({ segments: { [String(selectedEp)]: nextSegs } });
    showToast(`已在第 ${splitF} 帧切出第 ${nextSegs.length} 段子任务`);
  }, [episodeDetail, maxFrame, currentTrim, currentSegments, currentTaskText, currentFrame, applyCurationPatch, selectedEp, showToast]);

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
    showToast('已清空当前轨迹子任务切段');
  }, [applyCurationPatch, selectedEp, showToast]);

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
      showToast(`已批量修改 ${res.affected} 条轨迹的任务指令`);
    },
    [session, showToast],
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
    showToast(`入点已设为第 ${nextIn} 帧`);
  }, [currentTrim, currentFrame, maxFrame, handleTrimChange, showToast]);

  const handleSetTrimOut = useCallback(() => {
    const inn = currentTrim ? currentTrim[0] : 0;
    const nextOut = Math.max(currentFrame, inn);
    handleTrimChange(inn === 0 && nextOut === maxFrame ? null : [inn, nextOut]);
    showToast(`出点已设为第 ${nextOut} 帧`);
  }, [currentTrim, currentFrame, maxFrame, handleTrimChange, showToast]);

  const handleAdoptSuggestedTrim = useCallback(() => {
    if (!episodeDetail) return;
    const { suggested_trim_in: sIn, suggested_trim_out: sOut } = episodeDetail.metrics;
    if (sIn === null || sOut === null) return;
    handleTrimChange([sIn, sOut]);
    setCurrentFrame(sIn);
    showToast(`已采纳建议裁剪 [${sIn}–${sOut}]`);
  }, [episodeDetail, handleTrimChange, showToast]);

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
        const alreadyDropped = existingDecisions[key] === 'drop';
        if (alreadyDropped) continue;

        // 1. Evaluate lossless spike repair FIRST so repairable episodes are saved instead of dropped!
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
          trimsPatch[key] = [ep.metrics.suggested_trim_in, ep.metrics.suggested_trim_out];
          trimmedAdded += 1;
        }
      }

      if (droppedAdded === 0 && trimmedAdded === 0 && repairedAdded === 0) {
        showToast('已经全部修好，无需重复清理');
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
        applyCurationPatch(patch, true);
        await patchQueueRef.current.catch(() => {});
        const parts: string[] = [];
        if (repairedAdded > 0) parts.push(`插值修复 ${repairedAdded} 条轨迹的单帧飞点`);
        if (trimmedAdded > 0) parts.push(`剪掉 ${trimmedAdded} 条头尾发呆`);
        if (droppedAdded > 0) parts.push(`剔除 ${droppedAdded} 条坏数据`);
        showToast(`一键修好完成：${parts.join('，')}`);
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast],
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
        showToast('重复轨迹已全部剔除');
        return;
      }
      setBusyBatch(true);
      try {
        applyCurationPatch({ decisions: decisionsPatch }, true);
        await patchQueueRef.current.catch(() => {});
        showToast(`已保留每组首条并剔除 ${added} 条重复轨迹（支持撤销）`);
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast],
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
            `确认整条剔除 ${candidates.length}/${session.episodes.length} 条轨迹（占比 ${Math.round(ratio * 100)}%）？若异常比例过高建议先检查字段映射。`,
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
          drop_below_score: `已批量剔除 ${res.affected} 条低于 ${score_threshold} 分的轨迹`,
          drop_hard_errors: `已批量剔除 ${res.affected} 条硬故障轨迹`,
          adopt_all_trims: `已对 ${res.affected} 条轨迹一键应用首尾死区裁剪`,
          reset_all: '已重置全部筛选与裁剪标记',
        };
        showToast(msgMap[action]);
      } catch (err) {
        showToast(err instanceof Error ? `批量操作失败：${err.message}` : '批量操作失败');
      } finally {
        setBusyBatch(false);
      }
    },
    [session, showToast],
  );

  // Global keyboard-first curation workflow (full shortcuts in Pro Mode; safe Ctrl+Z & Space in Simple video views)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!session || openModal || exportModal || mappingModal || mergeModal || relabelModal) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        handleUndo();
        return;
      }
      // Never hijack browser/OS modifier shortcuts like Ctrl+C, Ctrl+X, Ctrl+A, Ctrl+S, Alt+...
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      // In Simple Mode, only allow Space play/pause on video views so users never hit surprise shortcuts
      if (uiMode === 'simple') {
        if (e.key === ' ' && ((wizardStep === 2 && reviewSubView === 'video') || wizardStep === 3)) {
          e.preventDefault();
          setPlaying((p) => !p);
        }
        return;
      }

      switch (e.key) {
        case 'ArrowUp':
        case 'w':
        case 'W':
          e.preventDefault();
          stepEpisode(-1);
          break;
        case 'ArrowDown':
        case 's':
        case 'S':
          e.preventDefault();
          stepEpisode(1);
          break;
        case ' ':
          e.preventDefault();
          setPlaying((p) => !p);
          break;
        case 'ArrowLeft':
          e.preventDefault();
          setPlaying(false);
          setCurrentFrame((f) => Math.max(0, f - 1));
          break;
        case 'ArrowRight':
          e.preventDefault();
          setPlaying(false);
          setCurrentFrame((f) => Math.min(maxFrame, f + 1));
          break;
        case '1':
          setPlaybackRate(1);
          break;
        case '2':
          setPlaybackRate(2);
          break;
        case '4':
          setPlaybackRate(4);
          break;
        case '5':
          setPlaybackRate(5);
          break;
        case '[':
          e.preventDefault();
          handleSetTrimIn();
          break;
        case ']':
          e.preventDefault();
          handleSetTrimOut();
          break;
        case 'a':
        case 'A':
          e.preventDefault();
          handleAdoptSuggestedTrim();
          break;
        case 'c':
        case 'C':
          e.preventDefault();
          handleSplitSubtaskAtPlayhead();
          break;
        case 'k':
        case 'K':
          e.preventDefault();
          handleSetDecision('keep', true);
          break;
        case 'x':
        case 'X':
          e.preventDefault();
          handleSetDecision('drop', true);
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    session,
    uiMode,
    wizardStep,
    reviewSubView,
    openModal,
    exportModal,
    mappingModal,
    mergeModal,
    relabelModal,
    maxFrame,
    stepEpisode,
    handleUndo,
    handleSetTrimIn,
    handleSetTrimOut,
    handleAdoptSuggestedTrim,
    handleSplitSubtaskAtPlayhead,
    handleSetDecision,
  ]);

  const handleOpenVideoReview = useCallback(
    (preset: ReviewPresetFilter, jumpEpisode?: number) => {
      setReviewPreset(preset);
      setPlaying(false);
      if (jumpEpisode !== undefined) {
        selectEpisode(jumpEpisode);
      } else if (session) {
        const match =
          preset === 'bad'
            ? session.episodes.find((e) => isEpisodeBadCandidate(e, session.recipe))
            : preset === 'trim'
              ? session.episodes.find((e) => isEpisodeTrimCandidate(e))
              : preset === 'good'
                ? session.episodes.find((e) => e.grade === 'good')
                : session.episodes.find((e) => e.issues.length > 0) ?? session.episodes[0];
        if (match) selectEpisode(match.episode_index);
      }
      setWizardStep(2);
      setReviewSubView('video');
    },
    [session, selectEpisode],
  );

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--fg-primary)]">
      {uiMode === 'simple' ? (
        <>
          <SimpleTopBar
            session={session}
            appVersion={appVersion}
            step={wizardStep}
            hasExported={Boolean(lastExportResult)}
            theme={theme}
            onStepChange={(next) => {
              setPlaying(false);
              setWizardStep(next);
              if (next === 2) setReviewSubView('overview');
            }}
            onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
            onSwitchToPro={() => {
              setPlaying(false);
              setUiMode('pro');
            }}
          />

          {wizardStep === 1 || !session ? (
            <StepImportPage
              session={session}
              loading={opening}
              error={openError}
              browseEnabled={browseEnabled}
              osFamily={osFamily}
              onClearError={() => setOpenError('')}
              onOpenDataset={(payload) => void handleOpenDataset(payload)}
              onOpenMergeClick={() => setMergeModal(true)}
              onContinueCurrent={() => {
                setWizardStep(2);
                setReviewSubView('overview');
              }}
            />
          ) : wizardStep === 2 ? (
            reviewSubView === 'overview' ? (
              <StepInspectOverview
                key={session.session_id}
                session={session}
                insights={datasetInsights}
                insightsLoading={insightsLoading}
                busy={busyBatch}
                canUndo={undoStack.length > 0}
                onAutoClean={handleAutoClean}
                onDropDuplicates={handleDropDuplicates}
                onResetAll={() => void handleBatchAction('reset_all')}
                onUndo={handleUndo}
                onOpenVideoReview={handleOpenVideoReview}
                onEditMappingClick={
                  session.media_kind === 'frames'
                    ? () => void handleOpenDataset({ kind: 'local', path: session.root_path, force_probe: true })
                    : undefined
                }
                onNextStep={() => {
                  setPlaying(false);
                  setWizardStep(3);
                }}
              />
            ) : (
              <StepVideoReview
                key={session.session_id}
                session={session}
                episodeDetail={episodeDetail}
                selectedEp={selectedEp}
                initialFilter={reviewPreset}
                currentFrame={currentFrame}
                playing={playing}
                playbackRate={playbackRate}
                canUndo={undoStack.length > 0}
                onSelectEpisode={selectEpisode}
                onPrefetchEpisode={prefetchEpisode}
                onFrameChange={setCurrentFrame}
                onSeekFrame={(f) => {
                  setPlaying(false);
                  setCurrentFrame(f);
                }}
                onTogglePlay={() => setPlaying((p) => !p)}
                onPlaybackRateChange={setPlaybackRate}
                onSetDecision={(d, autoAdv) => handleSetDecision(d, autoAdv)}
                onAdoptSuggestedTrim={handleAdoptSuggestedTrim}
                onClearTrim={() => handleTrimChange(null)}
                onSetTrimIn={handleSetTrimIn}
                onSetTrimOut={handleSetTrimOut}
                onUndo={handleUndo}
                onBackToOverview={() => {
                  setPlaying(false);
                  setReviewSubView('overview');
                }}
                onNextStep={() => {
                  setPlaying(false);
                  setWizardStep(3);
                }}
                filteredEpisodesRef={filteredEpisodesRef}
              />
            )
          ) : wizardStep === 3 ? (
            <StepAnnotatePage
              key={session.session_id}
              session={session}
              episodeDetail={episodeDetail}
              selectedEp={selectedEp}
              currentFrame={currentFrame}
              playing={playing}
              playbackRate={playbackRate}
              canUndo={undoStack.length > 0}
              onSelectEpisode={selectEpisode}
              onPrefetchEpisode={prefetchEpisode}
              onFrameChange={setCurrentFrame}
              onSeekFrame={(f) => {
                setPlaying(false);
                setCurrentFrame(f);
              }}
              onTogglePlay={() => setPlaying((p) => !p)}
              onPlaybackRateChange={setPlaybackRate}
              onTaskChange={handleTaskOverrideChange}
              onBatchRelabel={handleBatchRelabel}
              onSplitSubtask={handleSplitSubtaskAtPlayhead}
              onUpdateSegmentTask={handleUpdateSegmentTask}
              onDeleteSegment={handleDeleteSegment}
              onClearSegments={handleClearSegments}
              onUndo={handleUndo}
              onBack={() => {
                setPlaying(false);
                setWizardStep(2);
                setReviewSubView('overview');
              }}
              onNextStep={() => {
                setPlaying(false);
                setWizardStep(4);
              }}
            />
          ) : (
            <StepExportPage
              key={session.session_id}
              session={session}
              insights={datasetInsights}
              defaultExportRoot={defaultExportRoot}
              exportResult={lastExportResult}
              onExport={async (payload) => {
                const res = await studioApi.exportDataset(session.session_id, payload);
                setLastExportResult(res);
                showToast(`导出成功！已生成 ${res.episodes_exported} 条干净数据`);
                return res;
              }}
              onResetAll={() => void handleBatchAction('reset_all')}
              onOpenExportedDataset={(outDir) => void handleOpenDataset({ kind: 'local', path: outDir })}
              onBack={() => setWizardStep(3)}
            />
          )}
        </>
      ) : (
        <>
          <TopBar
            session={session}
            appVersion={appVersion}
            theme={theme}
            onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
            onSwitchToSimple={() => {
              setPlaying(false);
              setUiMode('simple');
              if (session && wizardStep === 1) {
                setWizardStep(2);
                setReviewSubView('overview');
              }
            }}
            onOpenDatasetClick={() => setOpenModal(true)}
            onOpenMergeClick={() => setMergeModal(true)}
            onEditMappingClick={
              session?.media_kind === 'frames'
                ? () => void handleOpenDataset({ kind: 'local', path: session.root_path, force_probe: true })
                : undefined
            }
            onOpenExportClick={() => setExportModal(true)}
            inspectorOpen={inspectorOpen}
            onToggleInspector={() => setInspectorOpen((v) => !v)}
            canUndo={undoStack.length > 0}
            onUndo={handleUndo}
          />

          {!session ? (
        /* Zero-friction Studio Welcome Canvas */
        <main className="flex flex-1 flex-col items-center justify-center p-6">
          <div className="w-full max-w-xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-8 text-center shadow-xl">
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl border border-sky-500/35 bg-sky-500/15 text-sky-400">
              <Zap className="h-6 w-6" />
            </div>
            <h1 className="text-xl font-bold tracking-tight text-[var(--fg-primary)]">
              RoboData Studio · 具身数据极速洗片工作台
            </h1>
            <p className="mt-2 text-xs leading-relaxed text-[var(--fg-secondary)]">
              零拷贝原地秒开 LeRobot v2/v3、HuggingFace、ALOHA/Robomimic HDF5 与 ROS 2 .mcap ·
              自动计算 17 项具身遥操作体检评分并把烂片置顶 · 键盘流掐头去尾裁剪并统一导出标准 LeRobot v3.0 训练集。
            </p>

            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <Button
                variant="default"
                size="md"
                disabled={opening}
                onClick={() => void handleOpenDataset({ kind: 'demo' })}
                className="px-5"
              >
                {opening ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                <span>一键体验内置坏片 Demo</span>
              </Button>
              <Button variant="outline" size="md" onClick={() => setOpenModal(true)}>
                <FolderOpen className="h-4 w-4" />
                <span>打开本地目录 / HuggingFace</span>
              </Button>
            </div>

            {openError && (
              <div className="mt-4 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
                {openError}
              </div>
            )}

            <div className="mt-6 grid grid-cols-3 gap-2 border-t border-[var(--border-subtle)] pt-5 text-left text-[11px]">
              <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                <div className="font-mono font-semibold text-sky-400">&lt; 800 ms</div>
                <div className="mt-0.5 text-[var(--fg-muted)]">原地只读秒开，零文件复制</div>
              </div>
              <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                <div className="font-mono font-semibold text-amber-400">17 项体检</div>
                <div className="mt-0.5 text-[var(--fg-muted)]">首尾死区、Jerk、黑屏、夹爪抽搐</div>
              </div>
              <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                <div className="font-mono font-semibold text-emerald-400">0.2s 导出</div>
                <div className="mt-0.5 text-[var(--fg-muted)]">硬链接逻辑导出或物理重切 v3.0</div>
              </div>
            </div>
          </div>
        </main>
      ) : (
        /* Single-Screen NLE Workbench */
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <EpisodeListRail
            key={session.session_id}
            episodes={session.episodes}
            recipe={session.recipe}
            selectedIndex={selectedEp}
            onSelect={selectEpisode}
            onPrefetch={prefetchEpisode}
            onBatchAction={handleBatchAction}
            onOpenRelabelClick={() => setRelabelModal(true)}
            busyBatch={busyBatch}
            filteredEpisodesRef={filteredEpisodesRef}
          />

          <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
            {episodeDetail ? (
              <>
                <CameraStage
                  episode={episodeDetail}
                  fps={session.fps}
                  currentFrame={currentFrame}
                  playing={playing}
                  playbackRate={playbackRate}
                  trim={currentTrim}
                  decision={currentDecision}
                  taskText={currentTaskText}
                  taskOverridden={Boolean(currentTaskOverride)}
                  segmentCount={currentSegments.length}
                  onTaskChange={handleTaskOverrideChange}
                  onSplitSubtask={handleSplitSubtaskAtPlayhead}
                  onFrameChange={setCurrentFrame}
                  onTogglePlay={() => setPlaying((p) => !p)}
                  onPlaybackRateChange={setPlaybackRate}
                  onSetDecision={(d) => handleSetDecision(d, false)}
                  onSetTrimIn={handleSetTrimIn}
                  onSetTrimOut={handleSetTrimOut}
                  onAdoptSuggestedTrim={handleAdoptSuggestedTrim}
                />
                <TimelinePlot
                  episode={episodeDetail}
                  theme={theme}
                  currentFrame={currentFrame}
                  trim={currentTrim}
                  onSeekFrame={(f) => {
                    setPlaying(false);
                    setCurrentFrame(f);
                  }}
                  onTrimChange={handleTrimChange}
                />
                <SubtaskBar
                  segments={currentSegments}
                  currentFrame={currentFrame}
                  onSeekFrame={(f) => {
                    setPlaying(false);
                    setCurrentFrame(f);
                  }}
                  onSplitAtPlayhead={handleSplitSubtaskAtPlayhead}
                  onUpdateSegmentTask={handleUpdateSegmentTask}
                  onDeleteSegment={handleDeleteSegment}
                  onClearSegments={handleClearSegments}
                />
              </>
            ) : (
              <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>正在加载轨迹波形…</span>
              </div>
            )}
          </main>

          {inspectorOpen && episodeDetail && (
            <InspectorRail
              episode={episodeDetail}
              onJumpToFrame={(frame) => {
                setPlaying(false);
                setCurrentFrame(frame);
              }}
              onAdoptSuggestedTrim={handleAdoptSuggestedTrim}
            />
          )}
        </div>
      )}
        </>
      )}

      {/* Subtle Floating Toast (bottom-center in Simple Mode so sub-header buttons stay 100% unobstructed) */}
      {toast && (
        <div
          className={
            uiMode === 'simple'
              ? 'pointer-events-none fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-full border border-sky-600/35 bg-[var(--bg-elevated)]/95 px-4 py-2 text-xs font-medium text-[var(--fg-primary)] shadow-lg backdrop-blur-xs'
              : 'pointer-events-none fixed top-14 right-4 z-50 rounded-lg border border-sky-500/40 bg-[var(--bg-elevated)]/95 px-3.5 py-1.5 text-xs font-medium text-[var(--fg-primary)] shadow-lg backdrop-blur-xs'
          }
        >
          {toast}
        </div>
      )}

      <OpenDatasetModal
        open={openModal}
        onOpenChange={setOpenModal}
        loading={opening}
        error={openError}
        onClearError={() => setOpenError('')}
        browseEnabled={browseEnabled}
        osFamily={osFamily}
        onOpenDataset={(payload) => void handleOpenDataset(payload)}
      />

      <MappingModal
        open={mappingModal}
        onOpenChange={setMappingModal}
        path={pendingMappingPath}
        probe={pendingProbe}
        loading={opening}
        error={openError}
        onConfirm={(mapping) =>
          void handleOpenDataset({ kind: 'local', path: pendingMappingPath, mapping })
        }
      />

      {session && (
        <ExportModal
          key={`export-${session.session_id}`}
          open={exportModal}
          onOpenChange={setExportModal}
          session={session}
          defaultExportRoot={defaultExportRoot}
          onExport={(payload) => studioApi.exportDataset(session.session_id, payload)}
        />
      )}

      {session && (
        <RelabelModal
          key={`relabel-${session.session_id}`}
          open={relabelModal}
          onOpenChange={setRelabelModal}
          keptCount={session.summary.episodes_after}
          onApply={handleBatchRelabel}
        />
      )}

      <MergeModal
        open={mergeModal}
        onOpenChange={setMergeModal}
        initialSourcePath={
          session && (session.source_kind === 'local' || session.source_kind === 'demo')
            ? session.root_path
            : undefined
        }
        defaultExportRoot={defaultExportRoot}
        onOpenMergedDataset={(path) => void handleOpenDataset({ kind: 'local', path })}
      />
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <StudioWorkbench />
    </QueryClientProvider>
  );
}
