import { useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { studioApi } from './studio/api';
import { I18nProvider, useI18n } from './studio/i18n';
import { ProWorkbenchShell } from './studio/components/ProWorkbenchShell';
import { StudioGlobalNoticeBar } from './studio/components/RecipeHandoffPopover';
import { EMPTY_CUSTOM_RULES } from './studio/components/SettingsCustomRulesTab';
import type { SettingsTab } from './studio/components/SettingsModal';
import { SimpleTopBar } from './studio/components/SimpleTopBar';
import { StepAnnotatePage } from './studio/components/StepAnnotatePage';
import { StepExportPage } from './studio/components/StepExportPage';
import { StepImportPage } from './studio/components/StepImportPage';
import { type ReviewPresetFilter, StepInspectOverview } from './studio/components/StepInspectOverview';
import { StepVideoReview } from './studio/components/StepVideoReview';
import { StudioModalsHost } from './studio/components/StudioModalsHost';
import { TopBar } from './studio/components/TopBar';
import {
  isEpisodeBadCandidate,
  isEpisodeTrimCandidate,
  type StudioUiMode,
  type WizardStep,
} from './studio/quality';
import type { FormatProbe, StudioSettings } from './studio/types';
import { useCurationSession } from './studio/useCurationSession';
import { useStudioShortcuts } from './studio/useStudioShortcuts';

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
  const { lang } = useI18n();
  const langRef = useRef(lang);
  langRef.current = lang;
  const tr = useCallback((zh: string, en: string) => (langRef.current === 'en' ? en : zh), []);

  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    const saved = window.localStorage.getItem('robodata-studio-theme');
    return saved === 'dark' ? 'dark' : 'light';
  });
  const [uiMode, setUiMode] = useState<StudioUiMode>(() => {
    const saved = window.localStorage.getItem('robodata-studio-ui-mode');
    return saved === 'pro' ? 'pro' : 'simple';
  });
  const hadSavedUiModeRef = useRef(Boolean(window.localStorage.getItem('robodata-studio-ui-mode')));
  const [wizardStep, setWizardStep] = useState<WizardStep>(1);
  const [reviewSubView, setReviewSubView] = useState<'overview' | 'video'>('overview');
  const [reviewPreset, setReviewPreset] = useState<ReviewPresetFilter>('issues');
  const [inspectorOpen, setInspectorOpen] = useState<boolean>(true);
  const [openModal, setOpenModal] = useState<boolean>(false);
  const [mappingModal, setMappingModal] = useState<boolean>(false);
  const [pendingMappingPath, setPendingMappingPath] = useState<string>('');
  const [pendingProbe, setPendingProbe] = useState<FormatProbe | null>(null);
  const [exportModal, setExportModal] = useState<boolean>(false);
  const [mergeModal, setMergeModal] = useState<boolean>(false);
  const [mergeMounted, setMergeMounted] = useState<boolean>(false);
  const [batchModal, setBatchModal] = useState<boolean>(false);
  const [batchMounted, setBatchMounted] = useState<boolean>(false);
  const [catalogModal, setCatalogModal] = useState<boolean>(false);
  const [vlmModal, setVlmModal] = useState<boolean>(false);
  const [relabelModal, setRelabelModal] = useState<boolean>(false);
  const [settingsModal, setSettingsModal] = useState<boolean>(false);
  const [settingsInitialTab, setSettingsInitialTab] = useState<SettingsTab>('general');
  const [conflictDismissedFor, setConflictDismissedFor] = useState<string | null>(null);
  const [globalSettings, setGlobalSettings] = useState<StudioSettings | null>(null);
  const [defaultExportRoot, setDefaultExportRoot] = useState<string>('~/.cache/robodata/exports');
  const [appVersion, setAppVersion] = useState<string>('2.0.1');
  const [browseEnabled, setBrowseEnabled] = useState<boolean>(true);
  const [osFamily, setOsFamily] = useState<'windows' | 'macos' | 'linux'>('linux');
  const [toast, setToast] = useState<string>('');
  const bootedRef = useRef(false);
  const settingsLoadedRef = useRef(false);

  const openMergeModal = useCallback(() => {
    setMergeMounted(true);
    setMergeModal(true);
  }, []);

  const openBatchModal = useCallback(() => {
    setBatchMounted(true);
    setBatchModal(true);
  }, []);

  const switchUiMode = useCallback((next: StudioUiMode) => {
    setUiMode(next);
    window.localStorage.setItem('robodata-studio-ui-mode', next);
    hadSavedUiModeRef.current = true;
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    window.localStorage.setItem('robodata-studio-theme', theme);
  }, [theme]);

  const showToast = useCallback((msg: string) => setToast(msg), []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(''), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const onNeedsMapping = useCallback((path: string, probe: FormatProbe) => {
    setPendingMappingPath(path);
    setPendingProbe(probe);
    setOpenModal(false);
    setMappingModal(true);
  }, []);

  const onDatasetOpened = useCallback(() => {
    setOpenModal(false);
    setMappingModal(false);
  }, []);

  const cur = useCurationSession({
    tr,
    showToast,
    setWizardStep,
    setReviewSubView,
    onNeedsMapping,
    onDatasetOpened,
  });

  const { session, episodeDetail } = cur;

  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    studioApi
      .health()
      .then((h) => {
        if (h.default_export_root && !settingsLoadedRef.current) setDefaultExportRoot(h.default_export_root);
        if (h.version) setAppVersion(h.version);
        if (typeof h.browse_enabled === 'boolean') setBrowseEnabled(h.browse_enabled);
        if (h.os_family) setOsFamily(h.os_family);
        if (h.initial_open) {
          if (h.initial_open.kind === 'demo') {
            void cur.handleOpenDataset({ kind: 'demo' });
          } else if (h.initial_open.kind === 'hf_repo') {
            void cur.handleOpenDataset({ kind: 'hf_repo', hf_repo: h.initial_open.target });
          } else {
            void cur.handleOpenDataset({ kind: 'local', path: h.initial_open.target });
          }
        }
      })
      .catch((err) => {
        console.warn('[Studio] Health check failed:', err);
      });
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
      .catch((err) => {
        console.warn('[Studio] Initial settings load failed:', err);
      });
  }, [cur.handleOpenDataset]);

  useStudioShortcuts({
    enabled: Boolean(session && !openModal && !exportModal && !mappingModal && !mergeModal && !batchModal && !catalogModal && !vlmModal && !relabelModal && !settingsModal),
    uiMode,
    wizardStep,
    reviewSubView,
    onStepEpisode: cur.stepEpisode,
    onTogglePlay: () => cur.setPlaying((p) => !p),
    onStepFrame: (delta) => {
      cur.setPlaying(false);
      cur.setCurrentFrame((f) => Math.max(0, Math.min(cur.maxFrame, f + delta)));
    },
    onPlaybackRate: cur.setPlaybackRate,
    onUndo: cur.handleUndo,
    onSetTrimIn: cur.handleSetTrimIn,
    onSetTrimOut: cur.handleSetTrimOut,
    onAdoptSuggestedTrim: cur.handleAdoptSuggestedTrim,
    onSplitSubtask: cur.handleSplitSubtaskAtPlayhead,
    onSetDecision: cur.handleSetDecision,
  });

  const openSettingsModal = useCallback((tab: SettingsTab = 'general') => {
    setSettingsInitialTab(tab);
    setSettingsModal(true);
  }, []);

  const activeCustomRulesCount =
    globalSettings?.active_custom_rules_count ??
    (globalSettings?.custom_rules?.enabled
      ? (globalSettings.custom_rules.min_duration_s != null || globalSettings.custom_rules.max_duration_s != null ? 1 : 0) +
        (globalSettings.custom_rules.min_frames != null || globalSettings.custom_rules.max_frames != null ? 1 : 0) +
        ((globalSettings.custom_rules.required_cameras?.length ?? 0) > 0 ? 1 : 0) +
        (globalSettings.custom_rules.channel_bounds?.length ?? 0)
      : 0);

  const handleDisableCustomRules = useCallback(async () => {
    try {
      const res = await studioApi.patchSettings({
        custom_rules: { ...(globalSettings?.custom_rules ?? EMPTY_CUSTOM_RULES), enabled: false },
      });
      setGlobalSettings(res.settings);
      await cur.refreshSessionSnapshot();
      showToast(tr('已关闭自定义检查规矩并重新打分', 'Disabled custom rules and re-scored'));
    } catch (err) {
      showToast(err instanceof Error ? err.message : tr('关闭自定义规矩失败', 'Failed to disable custom rules'));
    }
  }, [globalSettings, cur.refreshSessionSnapshot, showToast, tr]);

  const handleOpenVideoReview = useCallback(
    (preset: ReviewPresetFilter, jumpEpisode?: number) => {
      setReviewPreset(preset);
      cur.setPlaying(false);
      if (jumpEpisode !== undefined) {
        cur.selectEpisode(jumpEpisode);
      } else if (session) {
        const match =
          preset === 'bad'
            ? session.episodes.find((e) => isEpisodeBadCandidate(e, session.recipe))
            : preset === 'trim'
              ? session.episodes.find((e) => isEpisodeTrimCandidate(e))
              : preset === 'good'
                ? session.episodes.find((e) => e.grade === 'good')
                : session.episodes.find((e) => e.issues.some((i) => i.severity !== 'info')) ?? session.episodes[0];
        if (match) cur.selectEpisode(match.episode_index);
      }
      setWizardStep(2);
      setReviewSubView('video');
    },
    [session, cur.selectEpisode, cur.setPlaying],
  );

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--fg-primary)]">
      {uiMode === 'simple' ? (
        <>
          <SimpleTopBar
            session={session}
            appVersion={appVersion}
            step={wizardStep}
            hasExported={Boolean(cur.lastExportResult)}
            theme={theme}
            onStepChange={(next) => {
              cur.setPlaying(false);
              setWizardStep(next);
              if (next === 2) setReviewSubView('overview');
            }}
            onToggleTheme={() => setTheme((th) => (th === 'dark' ? 'light' : 'dark'))}
            onSwitchToPro={() => {
              cur.setPlaying(false);
              switchUiMode('pro');
            }}
            onOpenMergeClick={openMergeModal}
            onOpenBatchClick={openBatchModal}
            onOpenCatalogClick={() => setCatalogModal(true)}
            onOpenVlmClick={() => setVlmModal(true)}
            onOpenSettingsClick={() => openSettingsModal('general')}
            onSaveSidecar={cur.handleSaveRecipeSidecar}
            onImportRecipe={cur.handleImportRecipe}
            onDownloadRecipe={cur.handleDownloadRecipe}
          />

          <StudioGlobalNoticeBar
            session={session}
            conflictDismissedFor={conflictDismissedFor}
            activeCustomRulesCount={activeCustomRulesCount}
            onAcceptSidecarConflict={async (recipe) => {
              await cur.handleImportRecipe(recipe);
              if (session) setConflictDismissedFor(session.session_id);
            }}
            onKeepLocalConflict={() => {
              if (session) setConflictDismissedFor(session.session_id);
              showToast(tr('已保留本机之前的筛选进度', 'Kept your local curation progress'));
            }}
            onOpenCustomRulesSettings={() => openSettingsModal('custom_rules')}
            onDisableCustomRules={handleDisableCustomRules}
          />

          {wizardStep === 1 || !session ? (
            <StepImportPage
              session={session}
              loading={cur.opening}
              error={cur.openError}
              browseEnabled={browseEnabled}
              osFamily={osFamily}
              onClearError={() => cur.setOpenError('')}
              onOpenDataset={(payload) => void cur.handleOpenDataset(payload)}
              onOpenMergeClick={openMergeModal}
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
                insights={cur.datasetInsights}
                insightsLoading={cur.insightsLoading}
                busy={cur.busyBatch}
                canUndo={cur.canUndo}
                onAutoClean={cur.handleAutoClean}
                onDropDuplicates={cur.handleDropDuplicates}
                onAlignTailMismatches={async () => {
                  await cur.handleAlignTailMismatches();
                }}
                onResetAll={() => void cur.handleBatchAction('reset_all')}
                onUndo={cur.handleUndo}
                onOpenVideoReview={handleOpenVideoReview}
                onEditMappingClick={
                  session.media_kind === 'frames'
                    ? () => void cur.handleOpenDataset({ kind: 'local', path: session.root_path, force_probe: true })
                    : undefined
                }
                onNextStep={() => {
                  cur.setPlaying(false);
                  setWizardStep(3);
                }}
              />
            ) : (
              <StepVideoReview
                key={session.session_id}
                session={session}
                episodeDetail={episodeDetail}
                selectedEp={cur.selectedEp}
                initialFilter={reviewPreset}
                currentFrame={cur.currentFrame}
                playing={cur.playing}
                playbackRate={cur.playbackRate}
                canUndo={cur.canUndo}
                onSelectEpisode={cur.selectEpisode}
                onPrefetchEpisode={cur.prefetchEpisode}
                onFrameChange={cur.setCurrentFrame}
                onSeekFrame={(f) => {
                  cur.setPlaying(false);
                  cur.setCurrentFrame(f);
                }}
                onTogglePlay={() => cur.setPlaying((p) => !p)}
                onPlaybackRateChange={cur.setPlaybackRate}
                onSetDecision={(d, autoAdv) => cur.handleSetDecision(d, autoAdv)}
                onAdoptSuggestedTrim={cur.handleAdoptSuggestedTrim}
            onToggleLagAlign={cur.handleToggleEpisodeLag}
            onToggleSmooth={cur.handleToggleEpisodeSmooth}
            onDeepVisualScan={cur.handleDeepVisualScan}
                onClearTrim={() => cur.handleTrimChange(null)}
                onSetTrimIn={cur.handleSetTrimIn}
                onSetTrimOut={cur.handleSetTrimOut}
                onUndo={cur.handleUndo}
                onBackToOverview={() => {
                  cur.setPlaying(false);
                  setReviewSubView('overview');
                }}
                onNextStep={() => {
                  cur.setPlaying(false);
                  setWizardStep(3);
                }}
                filteredEpisodesRef={cur.filteredEpisodesRef}
              />
            )
          ) : wizardStep === 3 ? (
            <StepAnnotatePage
              key={session.session_id}
              session={session}
              episodeDetail={episodeDetail}
              selectedEp={cur.selectedEp}
              currentFrame={cur.currentFrame}
              playing={cur.playing}
              playbackRate={cur.playbackRate}
              canUndo={cur.canUndo}
              onSelectEpisode={cur.selectEpisode}
              onPrefetchEpisode={cur.prefetchEpisode}
              onFrameChange={cur.setCurrentFrame}
              onSeekFrame={(f) => {
                cur.setPlaying(false);
                cur.setCurrentFrame(f);
              }}
              onTogglePlay={() => cur.setPlaying((p) => !p)}
              onPlaybackRateChange={cur.setPlaybackRate}
              onTaskChange={cur.handleTaskOverrideChange}
              onBatchRelabel={cur.handleBatchRelabel}
              onSplitSubtask={cur.handleSplitSubtaskAtPlayhead}
              onUpdateSegmentTask={cur.handleUpdateSegmentTask}
              onDeleteSegment={cur.handleDeleteSegment}
              onClearSegments={cur.handleClearSegments}
              onUndo={cur.handleUndo}
              onBack={() => {
                cur.setPlaying(false);
                setWizardStep(2);
                setReviewSubView('overview');
              }}
              onNextStep={() => {
                cur.setPlaying(false);
                setWizardStep(4);
              }}
            />
          ) : (
            <StepExportPage
              key={session.session_id}
              session={session}
              insights={cur.datasetInsights}
              defaultExportRoot={defaultExportRoot}
              browseEnabled={browseEnabled}
              globalSettings={globalSettings}
              exportResult={cur.lastExportResult}
              onExport={async (payload) => {
                const res = await studioApi.exportDataset(session.session_id, payload);
                cur.setLastExportResult(res);
                showToast(tr(`导出成功！已生成 ${res.episodes_exported} 条干净数据`, `Export complete: ${res.episodes_exported} clean episodes`));
                if (globalSettings?.auto_open_export_folder) {
                  void studioApi.openFolder(res.output_dir).catch(() => {});
                }
                return res;
              }}
              onAlignTailMismatches={cur.handleAlignTailMismatches}
              onResetAll={() => void cur.handleBatchAction('reset_all')}
              onOpenExportedDataset={(outDir) => void cur.handleOpenDataset({ kind: 'local', path: outDir })}
              onOpenSettingsClick={() => openSettingsModal('general')}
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
            onToggleTheme={() => setTheme((th) => (th === 'dark' ? 'light' : 'dark'))}
            onSwitchToSimple={() => {
              cur.setPlaying(false);
              switchUiMode('simple');
              if (session && wizardStep === 1) {
                setWizardStep(2);
                setReviewSubView('overview');
              }
            }}
            onOpenDatasetClick={() => setOpenModal(true)}
            onOpenMergeClick={openMergeModal}
            onOpenBatchClick={openBatchModal}
            onOpenCatalogClick={() => setCatalogModal(true)}
            onOpenVlmClick={() => setVlmModal(true)}
            onEditMappingClick={
              session?.media_kind === 'frames'
                ? () => void cur.handleOpenDataset({ kind: 'local', path: session.root_path, force_probe: true })
                : undefined
            }
            onOpenExportClick={() => setExportModal(true)}
            onOpenSettingsClick={() => openSettingsModal('general')}
            inspectorOpen={inspectorOpen}
            onToggleInspector={() => setInspectorOpen((v) => !v)}
            canUndo={cur.canUndo}
            onUndo={cur.handleUndo}
            onSaveSidecar={cur.handleSaveRecipeSidecar}
            onImportRecipe={cur.handleImportRecipe}
            onDownloadRecipe={cur.handleDownloadRecipe}
          />

          <StudioGlobalNoticeBar
            session={session}
            conflictDismissedFor={conflictDismissedFor}
            activeCustomRulesCount={activeCustomRulesCount}
            onAcceptSidecarConflict={async (recipe) => {
              await cur.handleImportRecipe(recipe);
              if (session) setConflictDismissedFor(session.session_id);
            }}
            onKeepLocalConflict={() => {
              if (session) setConflictDismissedFor(session.session_id);
              showToast(tr('已保留本机之前的筛选进度', 'Kept your local curation progress'));
            }}
            onOpenCustomRulesSettings={() => openSettingsModal('custom_rules')}
            onDisableCustomRules={handleDisableCustomRules}
          />

          <ProWorkbenchShell
            session={session}
            episodeDetail={episodeDetail}
            theme={theme}
            inspectorOpen={inspectorOpen}
            opening={cur.opening}
            openError={cur.openError}
            selectedEp={cur.selectedEp}
            currentFrame={cur.currentFrame}
            playing={cur.playing}
            playbackRate={cur.playbackRate}
            currentTrim={cur.currentTrim}
            currentDecision={cur.currentDecision}
            currentTaskText={cur.currentTaskText}
            taskOverridden={Boolean(cur.currentTaskOverride)}
            currentSegments={cur.currentSegments}
            busyBatch={cur.busyBatch}
            filteredEpisodesRef={cur.filteredEpisodesRef}
            onOpenDemo={() => void cur.handleOpenDataset({ kind: 'demo' })}
            onOpenDatasetClick={() => setOpenModal(true)}
            onSelectEpisode={cur.selectEpisode}
            onPrefetchEpisode={cur.prefetchEpisode}
            onBatchAction={cur.handleBatchAction}
            onOpenRelabelClick={() => setRelabelModal(true)}
            onTaskChange={cur.handleTaskOverrideChange}
            onSplitSubtask={cur.handleSplitSubtaskAtPlayhead}
            onFrameChange={cur.setCurrentFrame}
            onSeekFrame={(f) => {
              cur.setPlaying(false);
              cur.setCurrentFrame(f);
            }}
            onTogglePlay={() => cur.setPlaying((p) => !p)}
            onPlaybackRateChange={cur.setPlaybackRate}
            onSetDecision={(d) => cur.handleSetDecision(d, false)}
            onSetTrimIn={cur.handleSetTrimIn}
            onSetTrimOut={cur.handleSetTrimOut}
            onTrimChange={cur.handleTrimChange}
            onAdoptSuggestedTrim={cur.handleAdoptSuggestedTrim}
            onToggleLagAlign={cur.handleToggleEpisodeLag}
            onToggleSmooth={cur.handleToggleEpisodeSmooth}
            onDeepVisualScan={cur.handleDeepVisualScan}
            onUpdateSegmentTask={cur.handleUpdateSegmentTask}
            onDeleteSegment={cur.handleDeleteSegment}
            onClearSegments={cur.handleClearSegments}
          />
        </>
      )}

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

      <StudioModalsHost
        session={session}
        selectedEp={cur.selectedEp}
        theme={theme}
        browseEnabled={browseEnabled}
        osFamily={osFamily}
        defaultExportRoot={defaultExportRoot}
        globalSettings={globalSettings}
        opening={cur.opening}
        openError={cur.openError}
        onClearOpenError={() => cur.setOpenError('')}
        openModal={openModal}
        setOpenModal={setOpenModal}
        mappingModal={mappingModal}
        setMappingModal={setMappingModal}
        pendingMappingPath={pendingMappingPath}
        pendingProbe={pendingProbe}
        exportModal={exportModal}
        setExportModal={setExportModal}
        settingsModal={settingsModal}
        settingsInitialTab={settingsInitialTab}
        setSettingsModal={setSettingsModal}
        relabelModal={relabelModal}
        setRelabelModal={setRelabelModal}
        vlmModal={vlmModal}
        setVlmModal={setVlmModal}
        catalogModal={catalogModal}
        setCatalogModal={setCatalogModal}
        batchModal={batchModal}
        batchMounted={batchMounted}
        setBatchModal={setBatchModal}
        mergeModal={mergeModal}
        mergeMounted={mergeMounted}
        setMergeModal={setMergeModal}
        onToggleTheme={() => setTheme((th) => (th === 'dark' ? 'light' : 'dark'))}
        onOpenDataset={cur.handleOpenDataset}
        onBatchRelabel={cur.handleBatchRelabel}
        onExportComplete={(res) => {
          cur.setLastExportResult(res);
          showToast(tr(`导出成功！已生成 ${res.episodes_exported} 条干净数据`, `Export complete: ${res.episodes_exported} clean episodes`));
          if (globalSettings?.auto_open_export_folder && res?.output_dir) {
            void studioApi.openFolder(res.output_dir).catch((err) => {
              console.warn('[Studio] Auto-open export folder failed:', err);
            });
          }
        }}
        onSettingsSaved={(res) => {
          const prevDefaultMode = globalSettings?.default_ui_mode;
          setGlobalSettings(res.settings);
          if (res.settings.effective_export_root) {
            setDefaultExportRoot(res.settings.effective_export_root);
          }
          if (res.settings.default_ui_mode && res.settings.default_ui_mode !== prevDefaultMode) {
            window.localStorage.removeItem('robodata-studio-ui-mode');
            hadSavedUiModeRef.current = false;
            setUiMode(res.settings.default_ui_mode);
          }
          void cur.refreshSessionSnapshot();
          showToast(tr('全局设置已保存', 'Global settings saved'));
        }}
        onJumpToEpisodeFrame={(epIdx, frameIdx) => {
          cur.selectEpisode(epIdx);
          cur.setPlaying(false);
          cur.setCurrentFrame(frameIdx);
          if (uiMode === 'simple') {
            setWizardStep(2);
            setReviewSubView('video');
          }
        }}
        onApplySegments={async (epIdx, segs) => {
          await cur.handleApplySegments(epIdx, segs);
          showToast(tr(`已将 ${segs.length} 段子任务应用到轨迹 #${epIdx}（可 Ctrl+Z 撤销）`, `Applied ${segs.length} segments to ep #${epIdx} (Ctrl+Z to undo)`));
        }}
      />
    </div>
  );
}

export default function App() {
  return (
    <I18nProvider>
      <QueryClientProvider client={queryClient}>
        <StudioWorkbench />
      </QueryClientProvider>
    </I18nProvider>
  );
}
