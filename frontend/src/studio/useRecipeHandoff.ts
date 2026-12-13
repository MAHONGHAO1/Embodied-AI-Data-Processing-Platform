import { useCallback, useEffect, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { studioApi } from './api';
import { triggerJsonDownload } from './components/RecipeHandoffPopover';
import { translateBackendText } from './i18n_messages';
import type { StudioUiMode } from './quality';
import type {
  StudioEpisodeDetail,
  StudioSessionSnapshot,
  StudioSettings,
  SubtaskSegment,
} from './types';
import type { UndoEntry } from './useCurationSession';

export function useStudioBootstrap(opts: {
  handleOpenDataset: (payload: Parameters<typeof studioApi.open>[0]) => Promise<void>;
  hadSavedUiModeRef: MutableRefObject<boolean>;
  setDefaultExportRoot: Dispatch<SetStateAction<string>>;
  setAppVersion: Dispatch<SetStateAction<string>>;
  setBrowseEnabled: Dispatch<SetStateAction<boolean>>;
  setDesktopApp?: Dispatch<SetStateAction<boolean>>;
  setOsFamily: Dispatch<SetStateAction<'windows' | 'macos' | 'linux'>>;
  setGlobalSettings: Dispatch<SetStateAction<StudioSettings | null>>;
  setUiMode: Dispatch<SetStateAction<StudioUiMode>>;
}) {
  const bootedRef = useRef(false);
  const settingsLoadedRef = useRef(false);
  const {
    handleOpenDataset,
    hadSavedUiModeRef,
    setDefaultExportRoot,
    setAppVersion,
    setBrowseEnabled,
    setDesktopApp,
    setOsFamily,
    setGlobalSettings,
    setUiMode,
  } = opts;

  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;

    let openToken: string | undefined;
    try {
      const params = new URLSearchParams(window.location.search);
      const rawToken = params.get('open_token')?.trim();
      if (rawToken) {
        openToken = rawToken;
        params.delete('open_token');
        const remaining = params.toString();
        const nextUrl = `${window.location.pathname}${remaining ? `?${remaining}` : ''}${window.location.hash}`;
        window.history.replaceState({}, '', nextUrl);
      }
    } catch {
      // ignore malformed URL params
    }

    studioApi
      .health(openToken)
      .then((h) => {
        if (h.default_export_root && !settingsLoadedRef.current) setDefaultExportRoot(h.default_export_root);
        if (h.version) setAppVersion(h.version);
        if (typeof h.browse_enabled === 'boolean') setBrowseEnabled(h.browse_enabled);
        if (typeof h.desktop_app === 'boolean') setDesktopApp?.(h.desktop_app);
        if (h.os_family) setOsFamily(h.os_family);
        if (h.initial_open) {
          if (h.initial_open.kind === 'demo') void handleOpenDataset({ kind: 'demo' });
          else if (h.initial_open.kind === 'hf_repo') void handleOpenDataset({ kind: 'hf_repo', hf_repo: h.initial_open.target });
          else void handleOpenDataset({ kind: 'local', path: h.initial_open.target });
        }
      })
      .catch((err) => console.warn('[Studio] Health check failed:', err));
    studioApi
      .getSettings()
      .then((res) => {
        if (res?.settings) {
          settingsLoadedRef.current = true;
          setGlobalSettings(res.settings);
          if (res.settings.effective_export_root) setDefaultExportRoot(res.settings.effective_export_root);
          if (!hadSavedUiModeRef.current && (res.settings.default_ui_mode === 'pro' || res.settings.default_ui_mode === 'simple')) {
            setUiMode(res.settings.default_ui_mode);
          }
        }
      })
      .catch((err) => console.warn('[Studio] Initial settings load failed:', err));
  }, [handleOpenDataset, hadSavedUiModeRef, setAppVersion, setBrowseEnabled, setDefaultExportRoot, setDesktopApp, setGlobalSettings, setOsFamily, setUiMode]);
}

interface UseRecipeHandoffAndSegmentsOptions {
  session: StudioSessionSnapshot | null;
  setSession: Dispatch<SetStateAction<StudioSessionSnapshot | null>>;
  setUndoStack: Dispatch<SetStateAction<UndoEntry[]>>;
  patchQueueRef: MutableRefObject<Promise<void>>;
  opSeqRef: MutableRefObject<number>;
  applyCurationPatch: (patch: UndoEntry, recordUndo?: boolean) => Promise<boolean>;
  episodeDetail: StudioEpisodeDetail | undefined;
  selectedEp: number;
  currentFrame: number;
  currentTrim: [number, number] | null;
  currentSegments: SubtaskSegment[];
  currentTaskText: string;
  maxFrame: number;
  qc: QueryClient;
  showToast: (msg: string) => void;
  tr: (zh: string, en: string) => string;
}

export function useRecipeHandoffAndSegments({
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
}: UseRecipeHandoffAndSegmentsOptions) {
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
      const opId = ++opSeqRef.current;
      const key = String(episodeIndex);
      const prevSegs = session.recipe.segments?.[key] ?? null;
      let errOut: unknown = null;
      const nextOp = patchQueueRef.current.then(async () => {
        try {
          const res = await studioApi.patchCuration(targetSessionId, {
            segments: { [key]: nextSegments },
          });
          if (res?.recipe && res?.summary) {
            setUndoStack((stack) => [...stack.slice(-24), { id: opId, segments: { [key]: prevSegs } }]);
            setSession((prev) =>
              prev && prev.session_id === targetSessionId
                ? opId === opSeqRef.current
                  ? { ...prev, recipe: res.recipe, summary: res.summary }
                  : { ...prev, summary: res.summary }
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
    [session, opSeqRef, patchQueueRef, setSession, setUndoStack],
  );

  const refreshSessionSnapshot = useCallback(async (): Promise<boolean> => {
    if (!session) return true;
    const sid = session.session_id;
    try {
      const snap = await studioApi.getSession(sid);
      if (!snap || snap.session_id !== sid || !Array.isArray(snap.episodes)) return false;
      opSeqRef.current += 1;
      setSession((prev) => (prev && prev.session_id === sid ? snap : prev));
      void qc.invalidateQueries({ queryKey: ['studio-insights', sid] });
      void qc.invalidateQueries({ queryKey: ['studio-ep', sid] });
      return true;
    } catch {
      return false;
    }
  }, [session, opSeqRef, qc, setSession]);

  const handleDownloadRecipe = useCallback(() => {
    if (!session) return;
    const safeName = (session.label || 'dataset').replace(/[^a-zA-Z0-9_\u4e00-\u9fa5.-]+/g, '_');
    triggerJsonDownload(`${safeName}.robodata_recipe.json`, session.recipe);
    showToast(tr('已下载进度小文件，可直接微信发给同事接着标', 'Downloaded progress file (.json) for teammate handoff'));
  }, [session, showToast, tr]);

  const handleSaveRecipeSidecar = useCallback(async () => {
    if (!session) return;
    const sid = session.session_id;
    try {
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
      const lang = tr('zh', 'en') as 'zh' | 'en';
      showToast(translateBackendText(res.message, lang));
    } catch (err) {
      const msg = err instanceof Error ? err.message : tr('保存进度失败', 'Failed to save progress');
      showToast(msg);
      throw err;
    }
  }, [session, setSession, showToast, tr]);

  const handleImportRecipe = useCallback(
    async (rawRecipe: unknown): Promise<boolean> => {
      if (!session) return false;
      const sid = session.session_id;
      const prevRec = session.recipe;
      const allKeys = new Set<string>(session.episodes.map((ep) => String(ep.episode_index)));
      for (const mapObj of [
        prevRec.decisions,
        prevRec.trims,
        prevRec.task_overrides,
        prevRec.segments,
        prevRec.spike_repairs,
        prevRec.lag_shifts,
        prevRec.smooth_configs,
      ]) {
        if (mapObj) {
          for (const k of Object.keys(mapObj)) allKeys.add(k);
        }
      }
      const opId = ++opSeqRef.current;
      const inverse: UndoEntry = {
        id: opId,
        decisions: {},
        trims: {},
        task_overrides: {},
        segments: {},
        spike_repairs: {},
        lag_shifts: {},
        smooth_configs: {},
      };
      for (const k of allKeys) {
        inverse.decisions![k] = prevRec.decisions?.[k] ?? 'unreviewed';
        inverse.trims![k] = prevRec.trims?.[k] ?? null;
        inverse.task_overrides![k] = prevRec.task_overrides?.[k] ?? null;
        inverse.segments![k] = prevRec.segments?.[k] ?? null;
        inverse.spike_repairs![k] = prevRec.spike_repairs?.[k] ?? null;
        inverse.lag_shifts![k] = prevRec.lag_shifts?.[k] ?? null;
        inverse.smooth_configs![k] = prevRec.smooth_configs?.[k] ?? null;
      }
      try {
        await patchQueueRef.current.catch(() => {});
        const snap = await studioApi.importRecipe(sid, rawRecipe);
        if (!snap || !Array.isArray(snap.episodes)) return false;
        setUndoStack((prev) => [...prev.slice(-24), inverse]);
        setSession((prev) => (prev && prev.session_id === sid ? snap : prev));
        void qc.invalidateQueries({ queryKey: ['studio-ep', sid] });
        void qc.invalidateQueries({ queryKey: ['studio-insights', sid] });
        showToast(tr('已载入同事进度（不满意可随时按 Ctrl+Z 撤销）', 'Imported teammate progress (Ctrl+Z to undo)'));
        return true;
      } catch (err) {
        const msg =
          err instanceof Error
            ? tr(`载入同事进度失败：${err.message}`, `Failed to import progress: ${err.message}`)
            : tr('载入同事进度失败', 'Failed to import teammate progress');
        showToast(msg);
        return false;
      }
    },
    [session, opSeqRef, patchQueueRef, qc, setSession, setUndoStack, showToast, tr],
  );

  return {
    handleSplitSubtaskAtPlayhead,
    handleUpdateSegmentTask,
    handleDeleteSegment,
    handleClearSegments,
    handleApplySegments,
    refreshSessionSnapshot,
    handleDownloadRecipe,
    handleSaveRecipeSidecar,
    handleImportRecipe,
  };
}
