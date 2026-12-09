import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { FolderOpen, Loader2, Sparkles, Zap } from 'lucide-react';
import { Button } from './components/ui/button';
import { studioApi } from './studio/api';
import { I18nProvider, useI18n } from './studio/i18n';
import { MappingModal } from './studio/components/MappingModal';
import { SimpleTopBar } from './studio/components/SimpleTopBar';
import { StepAnnotatePage } from './studio/components/StepAnnotatePage';
import { StepExportPage } from './studio/components/StepExportPage';
import { StepImportPage } from './studio/components/StepImportPage';
import { type ReviewPresetFilter, StepInspectOverview } from './studio/components/StepInspectOverview';
import { StepVideoReview } from './studio/components/StepVideoReview';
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

// Lazy-load Pro Mode (uPlot waveform canvas) and secondary modals so Guided Mode loads <300 kB JS
const AssetLibraryModal = lazy(() => import('./studio/components/AssetLibraryModal').then((m) => ({ default: m.AssetLibraryModal })));
const BatchPipelineModal = lazy(() => import('./studio/components/BatchPipelineModal').then((m) => ({ default: m.BatchPipelineModal })));
const CameraStage = lazy(() => import('./studio/components/CameraStage').then((m) => ({ default: m.CameraStage })));
const EpisodeListRail = lazy(() => import('./studio/components/EpisodeListRail').then((m) => ({ default: m.EpisodeListRail })));
const ExportModal = lazy(() => import('./studio/components/ExportModal').then((m) => ({ default: m.ExportModal })));
const InspectorRail = lazy(() => import('./studio/components/InspectorRail').then((m) => ({ default: m.InspectorRail })));
const MergeModal = lazy(() => import('./studio/components/MergeModal').then((m) => ({ default: m.MergeModal })));
const OpenDatasetModal = lazy(() => import('./studio/components/OpenDatasetModal').then((m) => ({ default: m.OpenDatasetModal })));
const RelabelModal = lazy(() => import('./studio/components/RelabelModal').then((m) => ({ default: m.RelabelModal })));
const SettingsModal = lazy(() => import('./studio/components/SettingsModal').then((m) => ({ default: m.SettingsModal })));
const SubtaskBar = lazy(() => import('./studio/components/SubtaskBar').then((m) => ({ default: m.SubtaskBar })));
const TimelinePlot = lazy(() => import('./studio/components/TimelinePlot').then((m) => ({ default: m.TimelinePlot })));
const VlmAssistantModal = lazy(() => import('./studio/components/VlmAssistantModal').then((m) => ({ default: m.VlmAssistantModal })));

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
  const { lang, t } = useI18n();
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
      .catch(() => {});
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
      .catch(() => {});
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
                : session.episodes.find((e) => e.issues.length > 0) ?? session.episodes[0];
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
            onOpenBatchClick={openBatchModal}
            onOpenCatalogClick={() => setCatalogModal(true)}
            onOpenVlmClick={() => setVlmModal(true)}
            onOpenSettingsClick={() => setSettingsModal(true)}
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
              onOpenSettingsClick={() => setSettingsModal(true)}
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
            onOpenSettingsClick={() => setSettingsModal(true)}
            inspectorOpen={inspectorOpen}
            onToggleInspector={() => setInspectorOpen((v) => !v)}
            canUndo={cur.canUndo}
            onUndo={cur.handleUndo}
          />

          {!session ? (
            <main className="flex flex-1 flex-col items-center justify-center p-6">
              <div className="w-full max-w-xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-8 text-center shadow-xl">
                <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl border border-sky-500/35 bg-sky-500/15 text-sky-400">
                  <Zap className="h-6 w-6" />
                </div>
                <h1 className="text-xl font-bold tracking-tight text-[var(--fg-primary)]">
                  {t('RoboData Studio · 具身数据极速洗片工作台', 'RoboData Studio · Embodied Dataset Curation Workbench')}
                </h1>
                <p className="mt-2 text-xs leading-relaxed text-[var(--fg-secondary)]">
                  {t(
                    '零拷贝原地秒开 LeRobot v2/v3、HuggingFace、ALOHA/Robomimic HDF5 与 ROS 2 .mcap · 自动计算 17 项具身遥操作体检评分并把烂片置顶 · 键盘流掐头去尾裁剪并统一导出标准 LeRobot v3.0 训练集。',
                    'Open LeRobot v2/v3, HuggingFace, ALOHA/Robomimic HDF5, and ROS 2 .mcap in-place with zero copies · Run 17 teleoperation quality checks · Trim, repair spikes, and export training-ready LeRobot v3.0.',
                  )}
                </p>

                <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
                  <Button
                    variant="default"
                    size="md"
                    disabled={cur.opening}
                    onClick={() => void cur.handleOpenDataset({ kind: 'demo' })}
                    className="px-5"
                  >
                    {cur.opening ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                    <span>{t('一键体验内置坏片 Demo', 'Try Built-in SO-101 Demo')}</span>
                  </Button>
                  <Button variant="outline" size="md" onClick={() => setOpenModal(true)}>
                    <FolderOpen className="h-4 w-4" />
                    <span>{t('打开本地目录 / HuggingFace', 'Open Local / HuggingFace')}</span>
                  </Button>
                </div>

                {cur.openError && (
                  <div className="mt-4 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
                    {cur.openError}
                  </div>
                )}

                <div className="mt-6 grid grid-cols-3 gap-2 border-t border-[var(--border-subtle)] pt-5 text-left text-[11px]">
                  <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                    <div className="font-mono font-semibold text-sky-400">&lt; 800 ms</div>
                    <div className="mt-0.5 text-[var(--fg-muted)]">{t('原地只读秒开，零文件复制', 'Zero-copy in-place read-only open')}</div>
                  </div>
                  <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                    <div className="font-mono font-semibold text-amber-400">{t('17 项体检', '17 Checks')}</div>
                    <div className="mt-0.5 text-[var(--fg-muted)]">{t('首尾死区、Jerk、黑屏、夹爪抽搐', 'Idle ends, jerk, blackout, chatter')}</div>
                  </div>
                  <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
                    <div className="font-mono font-semibold text-emerald-400">{t('0.2s 导出', '0.2s Export')}</div>
                    <div className="mt-0.5 text-[var(--fg-muted)]">{t('硬链接逻辑导出或物理重切 v3.0', 'Hardlink or H.264 re-cut LeRobot v3.0')}</div>
                  </div>
                </div>
              </div>
            </main>
          ) : (
            <Suspense
              fallback={
                <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>{t('正在加载专业工作台…', 'Loading Pro Workbench…')}</span>
                </div>
              }
            >
              <div className="flex min-h-0 flex-1 overflow-hidden">
                <EpisodeListRail
                  key={session.session_id}
                  episodes={session.episodes}
                  recipe={session.recipe}
                  selectedIndex={cur.selectedEp}
                  onSelect={cur.selectEpisode}
                  onPrefetch={cur.prefetchEpisode}
                  onBatchAction={cur.handleBatchAction}
                  onOpenRelabelClick={() => setRelabelModal(true)}
                  busyBatch={cur.busyBatch}
                  filteredEpisodesRef={cur.filteredEpisodesRef}
                />

                <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
                  {episodeDetail ? (
                    <>
                      <CameraStage
                        episode={episodeDetail}
                        fps={session.fps}
                        currentFrame={cur.currentFrame}
                        playing={cur.playing}
                        playbackRate={cur.playbackRate}
                        trim={cur.currentTrim}
                        decision={cur.currentDecision}
                        taskText={cur.currentTaskText}
                        taskOverridden={Boolean(cur.currentTaskOverride)}
                        segmentCount={cur.currentSegments.length}
                        onTaskChange={cur.handleTaskOverrideChange}
                        onSplitSubtask={cur.handleSplitSubtaskAtPlayhead}
                        onFrameChange={cur.setCurrentFrame}
                        onTogglePlay={() => cur.setPlaying((p) => !p)}
                        onPlaybackRateChange={cur.setPlaybackRate}
                        onSetDecision={(d) => cur.handleSetDecision(d, false)}
                        onSetTrimIn={cur.handleSetTrimIn}
                        onSetTrimOut={cur.handleSetTrimOut}
                        onAdoptSuggestedTrim={cur.handleAdoptSuggestedTrim}
                      />
                      <TimelinePlot
                        episode={episodeDetail}
                        theme={theme}
                        currentFrame={cur.currentFrame}
                        trim={cur.currentTrim}
                        onSeekFrame={(f) => {
                          cur.setPlaying(false);
                          cur.setCurrentFrame(f);
                        }}
                        onTrimChange={cur.handleTrimChange}
                      />
                      <SubtaskBar
                        segments={cur.currentSegments}
                        currentFrame={cur.currentFrame}
                        onSeekFrame={(f) => {
                          cur.setPlaying(false);
                          cur.setCurrentFrame(f);
                        }}
                        onSplitAtPlayhead={cur.handleSplitSubtaskAtPlayhead}
                        onUpdateSegmentTask={cur.handleUpdateSegmentTask}
                        onDeleteSegment={cur.handleDeleteSegment}
                        onClearSegments={cur.handleClearSegments}
                      />
                    </>
                  ) : (
                    <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>{t('正在加载轨迹波形…', 'Loading trajectory waveforms…')}</span>
                    </div>
                  )}
                </main>

                {inspectorOpen && episodeDetail && (
                  <InspectorRail
                    sessionId={session.session_id}
                    currentFrame={cur.currentFrame}
                    cameras={session.cameras}
                    episode={episodeDetail}
                    recipe={session.recipe}
                    onJumpToFrame={(frame) => {
                      cur.setPlaying(false);
                      cur.setCurrentFrame(frame);
                    }}
                    onAdoptSuggestedTrim={cur.handleAdoptSuggestedTrim}
                  />
                )}
              </div>
            </Suspense>
          )}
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

      <MappingModal
        open={mappingModal}
        onOpenChange={setMappingModal}
        path={pendingMappingPath}
        probe={pendingProbe}
        loading={cur.opening}
        error={cur.openError}
        onConfirm={(mapping) =>
          void cur.handleOpenDataset({ kind: 'local', path: pendingMappingPath, mapping })
        }
      />

      <Suspense fallback={null}>
        {openModal && (
          <OpenDatasetModal
            open={openModal}
            onOpenChange={setOpenModal}
            loading={cur.opening}
            error={cur.openError}
            onClearError={() => cur.setOpenError('')}
            browseEnabled={browseEnabled}
            osFamily={osFamily}
            onOpenDataset={(payload) => void cur.handleOpenDataset(payload)}
          />
        )}

        {session && exportModal && (
          <ExportModal
            key={`export-${session.session_id}`}
            open={exportModal}
            onOpenChange={setExportModal}
            session={session}
            defaultExportRoot={defaultExportRoot}
            browseEnabled={browseEnabled}
            globalSettings={globalSettings}
            onExport={async (payload) => {
              const res = await studioApi.exportDataset(session.session_id, payload);
              cur.setLastExportResult(res);
              showToast(tr(`导出成功！已生成 ${res.episodes_exported} 条干净数据`, `Export complete: ${res.episodes_exported} clean episodes`));
              if (globalSettings?.auto_open_export_folder && res?.output_dir) {
                void studioApi.openFolder(res.output_dir).catch(() => {});
              }
              return res;
            }}
          />
        )}

        {settingsModal && (
          <SettingsModal
            open={settingsModal}
            onOpenChange={setSettingsModal}
            theme={theme}
            browseEnabled={browseEnabled}
            onToggleTheme={() => setTheme((th) => (th === 'dark' ? 'light' : 'dark'))}
            onSettingsSaved={(res) => {
              const prevDefaultMode = globalSettings?.default_ui_mode;
              setGlobalSettings(res.settings);
              if (res.settings.effective_export_root) {
                setDefaultExportRoot(res.settings.effective_export_root);
              }
              if (
                res.settings.default_ui_mode &&
                res.settings.default_ui_mode !== prevDefaultMode
              ) {
                window.localStorage.removeItem('robodata-studio-ui-mode');
                hadSavedUiModeRef.current = false;
                setUiMode(res.settings.default_ui_mode);
              }
              showToast(tr('全局设置已保存', 'Global settings saved'));
            }}
          />
        )}

        {session && relabelModal && (
          <RelabelModal
            key={`relabel-${session.session_id}`}
            open={relabelModal}
            onOpenChange={setRelabelModal}
            keptCount={session.summary.episodes_after}
            onApply={cur.handleBatchRelabel}
          />
        )}

        {vlmModal && (
          <VlmAssistantModal
            key={`vlm-${session?.session_id || 'none'}`}
            open={vlmModal}
            onOpenChange={setVlmModal}
            session={session}
            selectedEp={cur.selectedEp}
            vlmEnabled={Boolean(globalSettings?.vlm_enabled && globalSettings?.vlm_base_url && globalSettings?.vlm_model)}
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
            onOpenSettingsClick={() => setSettingsModal(true)}
          />
        )}

        {catalogModal && (
          <AssetLibraryModal
            open={catalogModal}
            onOpenChange={setCatalogModal}
            browseEnabled={browseEnabled}
            onOpenDatasetPath={(p) => void cur.handleOpenDataset({ kind: 'local', path: p })}
          />
        )}

        {batchMounted && (
          <BatchPipelineModal
            open={batchModal}
            onOpenChange={setBatchModal}
            defaultExportRoot={defaultExportRoot}
            browseEnabled={browseEnabled}
          />
        )}

        {mergeMounted && (
          <MergeModal
            open={mergeModal}
            onOpenChange={setMergeModal}
            browseEnabled={browseEnabled}
            initialSourcePath={
              session && (session.source_kind === 'local' || session.source_kind === 'demo')
                ? session.root_path
                : undefined
            }
            defaultExportRoot={defaultExportRoot}
            onOpenMergedDataset={(path) => void cur.handleOpenDataset({ kind: 'local', path })}
          />
        )}
      </Suspense>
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
