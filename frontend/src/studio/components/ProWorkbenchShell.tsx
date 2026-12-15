import { Suspense, lazy, type MutableRefObject } from 'react';
import { FolderOpen, Loader2, Sparkles, Zap } from 'lucide-react';
import { Group, Panel, Separator } from 'react-resizable-panels';
import { Button } from '../../components/ui/button';
import { useI18n } from '../i18n';
import type {
  DecisionState,
  StudioEpisodeDetail,
  StudioSessionSnapshot,
  SubtaskSegment,
} from '../types';

const CameraStage = lazy(() => import('./CameraStage').then((m) => ({ default: m.CameraStage })));
const EpisodeListRail = lazy(() => import('./EpisodeListRail').then((m) => ({ default: m.EpisodeListRail })));
const InspectorRail = lazy(() => import('./InspectorRail').then((m) => ({ default: m.InspectorRail })));
const SubtaskBar = lazy(() => import('./SubtaskBar').then((m) => ({ default: m.SubtaskBar })));
const TimelinePlot = lazy(() => import('./TimelinePlot').then((m) => ({ default: m.TimelinePlot })));

interface ProWorkbenchShellProps {
  session: StudioSessionSnapshot | null;
  episodeDetail: StudioEpisodeDetail | null | undefined;
  theme: 'dark' | 'light';
  inspectorOpen: boolean;
  opening: boolean;
  openError: string;
  selectedEp: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  currentTrim: [number, number] | null;
  currentDecision: DecisionState;
  currentTaskText: string;
  taskOverridden: boolean;
  currentSegments: SubtaskSegment[];
  busyBatch: boolean;
  filteredEpisodesRef: MutableRefObject<number[]>;
  onOpenDemo: () => void;
  onOpenDatasetClick: () => void;
  onSelectEpisode: (epIdx: number) => void;
  onPrefetchEpisode: (epIdx: number) => void;
  onBatchAction: (action: 'drop_hard_errors' | 'drop_below_score' | 'adopt_all_trims' | 'reset_all', threshold?: number) => Promise<void>;
  onOpenRelabelClick: () => void;
  onTaskChange: (text: string) => void;
  onSplitSubtask: () => void;
  onFrameChange: (frame: number) => void;
  onSeekFrame: (frame: number) => void;
  onTogglePlay: () => void;
  onPlaybackRateChange: (rate: number) => void;
  onSetDecision: (decision: DecisionState) => void;
  onSetTrimIn: () => void;
  onSetTrimOut: () => void;
  onTrimChange: (trim: [number, number] | null) => void;
  onAdoptSuggestedTrim: () => void;
  onToggleLagAlign?: (episodeIndex: number, suggestedShift: number) => void;
  onToggleSmooth?: (episodeIndex: number) => void;
  onDeepVisualScan?: (episodeIndex: number) => Promise<void>;
  onUpdateSegmentTask: (idx: number, task: string) => void;
  onDeleteSegment: (idx: number) => void;
  onClearSegments: () => void;
}

export function ProWorkbenchShell({
  session,
  episodeDetail,
  theme,
  inspectorOpen,
  opening,
  openError,
  selectedEp,
  currentFrame,
  playing,
  playbackRate,
  currentTrim,
  currentDecision,
  currentTaskText,
  taskOverridden,
  currentSegments,
  busyBatch,
  filteredEpisodesRef,
  onOpenDemo,
  onOpenDatasetClick,
  onSelectEpisode,
  onPrefetchEpisode,
  onBatchAction,
  onOpenRelabelClick,
  onTaskChange,
  onSplitSubtask,
  onFrameChange,
  onSeekFrame,
  onTogglePlay,
  onPlaybackRateChange,
  onSetDecision,
  onSetTrimIn,
  onSetTrimOut,
  onTrimChange,
  onAdoptSuggestedTrim,
  onToggleLagAlign,
  onToggleSmooth,
  onDeepVisualScan,
  onUpdateSegmentTask,
  onDeleteSegment,
  onClearSegments,
}: ProWorkbenchShellProps) {
  const { t } = useI18n();

  if (!session) {
    return (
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
              '零拷贝原地秒开 LeRobot v2/v3、HuggingFace、ALOHA/Robomimic HDF5 与 ROS 2 .mcap · 自动计算 23 项具身遥操作体检评分并把烂片置顶 · 键盘流掐头去尾裁剪并统一导出标准 LeRobot v3.0 训练集。',
              'Open LeRobot v2/v3, HuggingFace, ALOHA/Robomimic HDF5, and ROS 2 .mcap in-place with zero copies · Run 23 teleoperation quality checks · Trim, repair spikes, and export training-ready LeRobot v3.0.',
            )}
          </p>

          <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
            <Button variant="default" size="md" disabled={opening} onClick={onOpenDemo} className="px-5">
              {opening ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
              <span>{t('一键体验内置坏片 Demo', 'Try Built-in SO-101 Demo')}</span>
            </Button>
            <Button variant="outline" size="md" onClick={onOpenDatasetClick}>
              <FolderOpen className="h-4 w-4" />
              <span>{t('打开本地目录 / HuggingFace', 'Open Local / HuggingFace')}</span>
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
              <div className="mt-0.5 text-[var(--fg-muted)]">{t('原地只读秒开，零文件复制', 'Zero-copy in-place read-only open')}</div>
            </div>
            <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
              <div className="font-mono font-semibold text-amber-400">{t('23 项体检', '23 Checks')}</div>
              <div className="mt-0.5 text-[var(--fg-muted)]">{t('首尾死区、Jerk、黑屏、夹爪抽搐', 'Idle ends, jerk, blackout, chatter')}</div>
            </div>
            <div className="rounded-lg bg-[var(--bg-elevated)] p-2.5">
              <div className="font-mono font-semibold text-emerald-400">{t('0.2s 导出', '0.2s Export')}</div>
              <div className="mt-0.5 text-[var(--fg-muted)]">{t('硬链接逻辑导出或物理重切 v3.0', 'Hardlink or H.264 re-cut LeRobot v3.0')}</div>
            </div>
          </div>
        </div>
      </main>
    );
  }

  return (
    <Suspense
      fallback={
        <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>{t('正在加载专业工作台…', 'Loading Pro Workbench…')}</span>
        </div>
      }
    >
      <Group orientation="horizontal" className="min-h-0 flex-1 overflow-hidden">
        <Panel defaultSize="20%" minSize={220} maxSize="34%">
          <EpisodeListRail
            key={session.session_id}
            episodes={session.episodes}
            recipe={session.recipe}
            selectedIndex={selectedEp}
            onSelect={onSelectEpisode}
            onPrefetch={onPrefetchEpisode}
            onBatchAction={onBatchAction}
            onOpenRelabelClick={onOpenRelabelClick}
            busyBatch={busyBatch}
            filteredEpisodesRef={filteredEpisodesRef}
          />
        </Panel>

        <Separator className="dock-separator-h" />

        <Panel defaultSize={inspectorOpen && episodeDetail ? '55%' : '80%'} minSize="38%">
          <main className="flex h-full min-w-0 flex-col overflow-hidden">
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
                  taskOverridden={taskOverridden}
                  segmentCount={currentSegments.length}
                  onTaskChange={onTaskChange}
                  onSplitSubtask={onSplitSubtask}
                  onFrameChange={onFrameChange}
                  onTogglePlay={onTogglePlay}
                  onPlaybackRateChange={onPlaybackRateChange}
                  onSetDecision={onSetDecision}
                  onSetTrimIn={onSetTrimIn}
                  onSetTrimOut={onSetTrimOut}
                  onAdoptSuggestedTrim={onAdoptSuggestedTrim}
                />
                <TimelinePlot
                  episode={episodeDetail}
                  theme={theme}
                  currentFrame={currentFrame}
                  trim={currentTrim}
                  onSeekFrame={onSeekFrame}
                  onTrimChange={onTrimChange}
                />
                <SubtaskBar
                  segments={currentSegments}
                  currentFrame={currentFrame}
                  onSeekFrame={onSeekFrame}
                  onSplitAtPlayhead={onSplitSubtask}
                  onUpdateSegmentTask={onUpdateSegmentTask}
                  onDeleteSegment={onDeleteSegment}
                  onClearSegments={onClearSegments}
                />
              </>
            ) : (
              <div className="flex flex-1 items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>{t('正在加载轨迹波形…', 'Loading trajectory waveforms…')}</span>
              </div>
            )}
          </main>
        </Panel>

        {inspectorOpen && episodeDetail && (
          <>
            <Separator className="dock-separator-h" />
            <Panel defaultSize="25%" minSize={280} maxSize="42%">
              <InspectorRail
                sessionId={session.session_id}
                currentFrame={currentFrame}
                cameras={session.cameras}
                episode={episodeDetail}
                recipe={session.recipe}
                onJumpToFrame={onSeekFrame}
                onAdoptSuggestedTrim={onAdoptSuggestedTrim}
                onToggleLagAlign={onToggleLagAlign}
                onToggleSmooth={onToggleSmooth}
                onDeepVisualScan={onDeepVisualScan}
              />
            </Panel>
          </>
        )}
      </Group>
    </Suspense>
  );
}
