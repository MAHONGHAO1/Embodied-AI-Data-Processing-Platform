import { Suspense, lazy } from 'react';
import { studioApi } from '../api';
import type {
  ExportResponse,
  FormatProbe,
  StudioSessionSnapshot,
  StudioSettings,
  StudioSettingsResponse,
  SubtaskSegment,
} from '../types';
import { MappingModal } from './MappingModal';
import type { SettingsTab } from './SettingsModal';

const AssetLibraryModal = lazy(() => import('./AssetLibraryModal').then((m) => ({ default: m.AssetLibraryModal })));
const BatchPipelineModal = lazy(() => import('./BatchPipelineModal').then((m) => ({ default: m.BatchPipelineModal })));
const ExportModal = lazy(() => import('./ExportModal').then((m) => ({ default: m.ExportModal })));
const MergeModal = lazy(() => import('./MergeModal').then((m) => ({ default: m.MergeModal })));
const OpenDatasetModal = lazy(() => import('./OpenDatasetModal').then((m) => ({ default: m.OpenDatasetModal })));
const RelabelModal = lazy(() => import('./RelabelModal').then((m) => ({ default: m.RelabelModal })));
const SettingsModal = lazy(() => import('./SettingsModal').then((m) => ({ default: m.SettingsModal })));
const VlmAssistantModal = lazy(() => import('./VlmAssistantModal').then((m) => ({ default: m.VlmAssistantModal })));

interface StudioModalsHostProps {
  session: StudioSessionSnapshot | null;
  selectedEp: number;
  theme: 'dark' | 'light';
  browseEnabled: boolean;
  osFamily: 'windows' | 'macos' | 'linux';
  defaultExportRoot: string;
  globalSettings: StudioSettings | null;
  opening: boolean;
  openError: string;
  onClearOpenError: () => void;
  openModal: boolean;
  setOpenModal: (v: boolean) => void;
  mappingModal: boolean;
  setMappingModal: (v: boolean) => void;
  pendingMappingPath: string;
  pendingProbe: FormatProbe | null;
  exportModal: boolean;
  setExportModal: (v: boolean) => void;
  settingsModal: boolean;
  settingsInitialTab?: SettingsTab;
  setSettingsModal: (v: boolean) => void;
  onOpenSettingsTab: (tab: SettingsTab) => void;
  relabelModal: boolean;
  setRelabelModal: (v: boolean) => void;
  vlmModal: boolean;
  setVlmModal: (v: boolean) => void;
  catalogModal: boolean;
  setCatalogModal: (v: boolean) => void;
  batchModal: boolean;
  batchMounted: boolean;
  setBatchModal: (v: boolean) => void;
  mergeModal: boolean;
  mergeMounted: boolean;
  setMergeModal: (v: boolean) => void;
  onToggleTheme: () => void;
  onOpenDataset: (payload: Parameters<typeof studioApi.open>[0]) => Promise<void>;
  onBatchRelabel: (payload: { task_text?: string; find_text?: string; replace_text?: string }) => Promise<void>;
  onExportComplete: (res: ExportResponse, sourceSessionId: string) => void;
  onExportingChange?: (active: boolean) => void;
  onMergingChange?: (active: boolean) => void;
  onSettingsSaved: (res: StudioSettingsResponse, opts?: { silent?: boolean }) => void;
  onJumpToEpisodeFrame: (epIdx: number, frameIdx: number) => void;
  onApplySegments: (epIdx: number, segs: SubtaskSegment[]) => Promise<void>;
}

export function StudioModalsHost({
  session,
  selectedEp,
  theme,
  browseEnabled,
  osFamily,
  defaultExportRoot,
  globalSettings,
  opening,
  openError,
  onClearOpenError,
  openModal,
  setOpenModal,
  mappingModal,
  setMappingModal,
  pendingMappingPath,
  pendingProbe,
  exportModal,
  setExportModal,
  settingsModal,
  settingsInitialTab = 'general',
  setSettingsModal,
  onOpenSettingsTab,
  relabelModal,
  setRelabelModal,
  vlmModal,
  setVlmModal,
  catalogModal,
  setCatalogModal,
  batchModal,
  batchMounted,
  setBatchModal,
  mergeModal,
  mergeMounted,
  setMergeModal,
  onToggleTheme,
  onOpenDataset,
  onBatchRelabel,
  onExportComplete,
  onExportingChange,
  onMergingChange,
  onSettingsSaved,
  onJumpToEpisodeFrame,
  onApplySegments,
}: StudioModalsHostProps) {
  return (
    <>
      <MappingModal
        open={mappingModal}
        onOpenChange={(v) => {
          if (!v) onClearOpenError();
          setMappingModal(v);
        }}
        path={pendingMappingPath}
        probe={pendingProbe}
        loading={opening}
        error={openError}
        onConfirm={(mapping) => void onOpenDataset({ kind: 'local', path: pendingMappingPath, mapping })}
      />

      <Suspense fallback={null}>
        {openModal && (
          <OpenDatasetModal
            open={openModal}
            onOpenChange={setOpenModal}
            loading={opening}
            error={openError}
            onClearError={onClearOpenError}
            browseEnabled={browseEnabled}
            osFamily={osFamily}
            onOpenDataset={(payload) => void onOpenDataset(payload)}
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
            onExportingChange={onExportingChange}
            onExport={async (payload) => {
              const targetSid = session.session_id;
              const res = await studioApi.exportDataset(targetSid, payload);
              onExportComplete(res, targetSid);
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
            initialTab={settingsInitialTab}
            featureNames={session?.feature_names}
            onToggleTheme={onToggleTheme}
            onSettingsSaved={onSettingsSaved}
          />
        )}

        {session && relabelModal && (
          <RelabelModal
            key={`relabel-${session.session_id}`}
            open={relabelModal}
            onOpenChange={setRelabelModal}
            keptCount={session.summary.episodes_after}
            onApply={onBatchRelabel}
          />
        )}

        {vlmModal && (
          <VlmAssistantModal
            key={`vlm-${session?.session_id || 'none'}`}
            open={vlmModal}
            onOpenChange={setVlmModal}
            session={session}
            selectedEp={selectedEp}
            vlmEnabled={Boolean(globalSettings?.vlm_enabled && globalSettings?.vlm_base_url && globalSettings?.vlm_model)}
            onJumpToEpisodeFrame={onJumpToEpisodeFrame}
            onApplySegments={onApplySegments}
            onOpenSettingsClick={() => onOpenSettingsTab('advanced')}
          />
        )}

        {catalogModal && (
          <AssetLibraryModal
            open={catalogModal}
            onOpenChange={setCatalogModal}
            browseEnabled={browseEnabled}
            onOpenDatasetPath={(p) => void onOpenDataset({ kind: 'local', path: p })}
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
            onMergingChange={onMergingChange}
            initialSourcePath={
              session && (session.source_kind === 'local' || session.source_kind === 'demo')
                ? session.root_path
                : undefined
            }
            defaultExportRoot={defaultExportRoot}
            onOpenMergedDataset={(path) => void onOpenDataset({ kind: 'local', path })}
          />
        )}
      </Suspense>
    </>
  );
}
