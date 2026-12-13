import { useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Layers,
  Maximize2,
  Minimize2,
  Pause,
  Pencil,
  Play,
  Scissors,
  Sparkles,
  X,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { DecisionState, StudioEpisodeDetail } from '../types';
import { useStudioPlayback, safeSeekVideo } from '../useStudioPlayback';
import { LatestFrameImage } from './LatestFrameImage';

interface CameraStageProps {
  episode: StudioEpisodeDetail;
  fps: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  trim: [number, number] | null;
  decision: DecisionState;
  taskText: string;
  taskOverridden?: boolean;
  segmentCount?: number;
  onTaskChange: (nextTask: string) => void;
  onSplitSubtask: () => void;
  onFrameChange: (frame: number) => void;
  onTogglePlay: () => void;
  onPlaybackRateChange: (rate: number) => void;
  onSetDecision: (decision: DecisionState) => void;
  onSetTrimIn: () => void;
  onSetTrimOut: () => void;
  onAdoptSuggestedTrim: () => void;
}

const SPEEDS = [0.5, 1, 2, 4, 5];

export function CameraStage({
  episode,
  fps,
  currentFrame,
  playing,
  playbackRate,
  trim,
  decision,
  taskText,
  taskOverridden = false,
  segmentCount = 0,
  onTaskChange,
  onSplitSubtask,
  onFrameChange,
  onTogglePlay,
  onPlaybackRateChange,
  onSetDecision,
  onSetTrimIn,
  onSetTrimOut,
  onAdoptSuggestedTrim,
}: CameraStageProps) {
  const { lang, t } = useI18n();
  const [soloCamera, setSoloCamera] = useState<string | null>(null);
  const [editingTask, setEditingTask] = useState(false);
  const [draftTask, setDraftTask] = useState(taskText);
  const cancelBlurRef = useRef(false);
  const [fallbackCams, setFallbackCams] = useState<Record<string, boolean>>({});
  const [camErrors, setCamErrors] = useState<Record<string, string>>({});
  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});
  const episodeIdxRef = useRef(episode.episode_index);
  episodeIdxRef.current = episode.episode_index;

  useEffect(() => {
    setEditingTask(false);
    setDraftTask(taskText);
  }, [episode.episode_index, taskText]);

  useEffect(() => {
    setFallbackCams({});
    setCamErrors({});
  }, [episode.episode_index]);

  const { maxFrame, effectiveIn, effectiveOut, lastFrameRef, playingRef, targetTimeForFrame, clampCameraTime } = useStudioPlayback({
    episode,
    fps,
    currentFrame,
    playing,
    playbackRate,
    trim,
    fallbackCams,
    camErrors,
    videoRefs,
    onFrameChange,
  });
  const hasSuggestedTrim =
    episode.metrics?.suggested_trim_in != null && episode.metrics?.suggested_trim_out != null;

  // Reset solo camera if switching to a dataset without that camera
  useEffect(() => {
    if (soloCamera && !episode.cameras.some((c) => c.name === soloCamera)) {
      setSoloCamera(null);
    }
  }, [episode.cameras, soloCamera]);

  const visibleCameras = soloCamera
    ? episode.cameras.filter((c) => c.name === soloCamera)
    : episode.cameras;

  const gridCols = visibleCameras.length <= 1 ? 'grid-cols-1' : 'grid-cols-2';

  const curTimeS = targetTimeForFrame(currentFrame);

  return (
    <section className="flex min-h-0 flex-1 flex-col bg-[var(--bg-canvas)]">
      {/* Episode Context Strip */}
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)]/70 px-3">
        <div className="flex min-w-0 items-center gap-2">
          <span className="font-mono text-xs font-semibold text-[var(--fg-primary)] shrink-0">
            Episode #{String(episode.episode_index).padStart(3, '0')}
          </span>
          {editingTask ? (
            <form
              className="flex min-w-0 items-center gap-1"
              onSubmit={(e) => {
                e.preventDefault();
                const cleaned = draftTask.trim();
                if (cleaned !== taskText && (cleaned || taskOverridden)) {
                  onTaskChange(cleaned);
                } else if (!cleaned && !taskOverridden) {
                  setDraftTask(taskText);
                }
                setEditingTask(false);
              }}
            >
              <input
                type="text"
                autoFocus
                value={draftTask}
                onChange={(e) => setDraftTask(e.target.value)}
                onBlur={() => {
                  if (cancelBlurRef.current) {
                    cancelBlurRef.current = false;
                    return;
                  }
                  const cleaned = draftTask.trim();
                  if (cleaned !== taskText && (cleaned || taskOverridden)) {
                    onTaskChange(cleaned);
                  } else if (!cleaned && !taskOverridden) {
                    setDraftTask(taskText);
                  }
                  setEditingTask(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    cancelBlurRef.current = true;
                    setDraftTask(taskText);
                    setEditingTask(false);
                  }
                }}
                aria-label={t('编辑当前轨迹任务指令', 'Edit episode task instruction')}
                className="w-56 rounded border border-sky-500/60 bg-[var(--bg-elevated)] px-2 py-0.5 text-xs text-[var(--fg-primary)] outline-none"
              />
            </form>
          ) : (
            <button
              type="button"
              onClick={() => {
                cancelBlurRef.current = false;
                setDraftTask(taskText);
                setEditingTask(true);
              }}
              title={t('点击修改当前轨迹的任务语言指令', 'Click to edit episode task instruction')}
              className="group inline-flex min-w-0 items-center gap-1 rounded px-1.5 py-0.5 text-xs text-[var(--fg-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--fg-primary)] cursor-pointer"
            >
              <span className="truncate max-w-[260px]">{translateBackendText(taskText, lang)}</span>
              <Pencil className="h-3 w-3 shrink-0 opacity-60 group-hover:opacity-100 text-sky-400" />
              {taskOverridden && <Badge variant="accent">{t('已重标', 'Relabeled')}</Badge>}
            </button>
          )}
          {decision === 'keep' && <Badge variant="good">{t('已保留', 'Kept')}</Badge>}
          {decision === 'drop' && <Badge variant="error">{t('已剔除', 'Dropped')}</Badge>}
          {segmentCount > 0 ? (
            <Badge variant="accent">
              <Layers className="h-2.5 w-2.5" />
              {t(`${segmentCount} 段子任务`, `${segmentCount} subtasks`)}
            </Badge>
          ) : trim ? (
            <Badge variant="warn">
              <Scissors className="h-2.5 w-2.5" />
              {t(`裁剪 [${trim[0]}–${trim[1]}] (${trim[1] - trim[0] + 1}f)`, `Trim [${trim[0]}–${trim[1]}] (${trim[1] - trim[0] + 1}f)`)}
            </Badge>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {hasSuggestedTrim && (
            <Button
              variant="warning"
              size="xs"
              onClick={onAdoptSuggestedTrim}
              title={t('采纳自动识别的首尾死区裁剪范围 (快捷键 A)', 'Adopt auto-detected head/tail idle trim (Shortcut A)')}
            >
              <Sparkles className="h-3 w-3" />
              <span>
                {t(`采纳裁剪 [${episode.metrics.suggested_trim_in}–${episode.metrics.suggested_trim_out}] (A)`, `Adopt Trim [${episode.metrics.suggested_trim_in}–${episode.metrics.suggested_trim_out}] (A)`)}
              </span>
            </Button>
          )}
          <Button
            variant={decision === 'keep' ? 'success' : 'secondary'}
            size="xs"
            onClick={() => onSetDecision(decision === 'keep' ? 'unreviewed' : 'keep')}
            title={t('保留当前轨迹（快捷键 K 保留并自动跳下一条）', 'Keep episode (Shortcut K keeps & jumps next)')}
          >
            <Check className="h-3 w-3" />
            <span>{t('保留 (K)', 'Keep (K)')}</span>
          </Button>
          <Button
            variant={decision === 'drop' ? 'danger' : 'secondary'}
            size="xs"
            onClick={() => onSetDecision(decision === 'drop' ? 'unreviewed' : 'drop')}
            title={t('剔除当前坏片（快捷键 X 剔除并自动跳下一条）', 'Drop bad episode (Shortcut X drops & jumps next)')}
          >
            <X className="h-3 w-3" />
            <span>{t('剔除 (X)', 'Drop (X)')}</span>
          </Button>
        </div>
      </div>

      {/* Synchronized Multi-Camera Viewport */}
      <div className={cn('grid min-h-0 flex-1 gap-2 p-2.5', gridCols)}>
        {visibleCameras.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--bg-panel)]/50 text-xs text-[var(--fg-muted)]">
            <span className="font-semibold text-[var(--fg-secondary)]">{t('纯关节时序模式', 'Joint-Only Telemetry Mode')}</span>
            <span>{t('当前数据集未包含相机图像流，可直接通过下方 uPlot 多轨波形审片与裁剪。', 'No camera streams in this dataset; inspect and trim using the uPlot multi-track waveform below.')}</span>
          </div>
        ) : visibleCameras.map((cam) => {
          const isFallback = Boolean(fallbackCams[cam.name] && cam.fallback_frame_url);
          const camErr = camErrors[cam.name];
          return (
          <div
            key={cam.name}
            className="group relative flex min-h-0 items-center justify-center overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-black/95"
          >
            {cam.missing ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-[var(--danger)]">
                <X className="h-5 w-5" />
                <span>{t(`相机文件缺失：${cam.short_name}`, `Missing camera file: ${cam.short_name}`)}</span>
              </div>
            ) : camErr ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-[var(--danger)]">
                <X className="h-5 w-5" />
                <span className="font-semibold">{t(`相机画面无法解码：${cam.short_name}`, `Cannot decode camera: ${cam.short_name}`)}</span>
                <span className="max-w-xs text-[11px] text-slate-300">{camErr}</span>
              </div>
            ) : cam.media_kind === 'frames' || isFallback ? (
              <LatestFrameImage
                src={`${isFallback ? cam.fallback_frame_url : cam.url}/${currentFrame}`}
                alt={cam.short_name}
                resetKey={`${episode.episode_index}-${cam.name}-${isFallback ? 'fb' : 'raw'}`}
                onErrorUrl={(errUrl) => {
                  const reqEp = episode.episode_index;
                  fetch(errUrl)
                    .then(async (r) => {
                      if (r.ok || episodeIdxRef.current !== reqEp) return;
                      let msg = t(`解码失败 (HTTP ${r.status})`, `Decode failed (HTTP ${r.status})`);
                      try {
                        const j = (await r.json()) as { detail?: string };
                        if (typeof j.detail === 'string' && j.detail) msg = j.detail;
                      } catch {
                        // non-JSON response
                      }
                      if (episodeIdxRef.current === reqEp) {
                        setCamErrors((prev) => ({ ...prev, [cam.name]: msg }));
                      }
                    })
                    .catch(() => {
                      if (episodeIdxRef.current === reqEp) {
                        setCamErrors((prev) => ({ ...prev, [cam.name]: t('无法连接后端视频帧流接口', 'Unable to reach backend frame stream API') }));
                      }
                    });
                }}
                className="h-full w-full object-contain select-none"
                draggable={false}
              />
            ) : (
              <video
                ref={(node) => {
                  videoRefs.current[cam.name] = node;
                }}
                src={cam.url}
                muted
                playsInline
                preload="auto"
                onLoadedMetadata={(e) => {
                  const el = e.currentTarget;
                  el.playbackRate = Math.max(0.25, Math.min(16, playbackRate));
                  safeSeekVideo(el, clampCameraTime(cam, targetTimeForFrame(lastFrameRef.current)));
                  if (playingRef.current && effectiveOut > effectiveIn) {
                    el.play().catch(() => {});
                  }
                }}
                onError={() => {
                  if (cam.fallback_frame_url) {
                    setFallbackCams((prev) => ({ ...prev, [cam.name]: true }));
                  } else {
                    setCamErrors((prev) => ({
                      ...prev,
                      [cam.name]: t(`浏览器无法解码该路视频（编码：${cam.codec}）`, `Browser cannot decode this video stream (codec: ${cam.codec})`),
                    }));
                  }
                }}
                className="h-full w-full object-contain"
              />
            )}

            {/* Camera HUD Pill */}
            <div className="pointer-events-none absolute left-2 top-2 flex items-center gap-1.5 rounded bg-black/65 px-2 py-0.5 text-[11px] text-slate-200 backdrop-blur-xs">
              <span className={cn('h-1.5 w-1.5 rounded-full', camErr ? 'bg-rose-400' : isFallback ? 'bg-amber-400' : 'bg-emerald-400')} />
              <span className="font-mono font-medium">{cam.short_name}</span>
              {cam.width > 0 && (
                <span className="font-mono text-[10px] text-slate-400">
                  {cam.width}×{cam.height}
                </span>
              )}
              {cam.media_kind === 'frames' && (
                <span className="rounded bg-sky-500/25 px-1 text-[9px] font-mono text-sky-300">
                  {cam.codec === 'jpeg' ? t('JPEG 懒流', 'JPEG Stream') : t('RAW 懒流', 'RAW Stream')}
                </span>
              )}
              {isFallback && (
                <span
                  className="rounded bg-amber-500/25 px-1 text-[9px] font-mono text-amber-300"
                  title={t('浏览器原生解码器不支持该编码，已自动降级为后端 PyAV 逐帧解码流', 'Browser decoder does not support this codec; automatically fell back to backend PyAV frame streaming')}
                >
                  {t('兼容解码 (PyAV)', 'Compat Decode (PyAV)')}
                </span>
              )}
            </div>

            {episode.cameras.length > 1 && (
              <button
                type="button"
                onClick={() => setSoloCamera((prev) => (prev === cam.name ? null : cam.name))}
                title={soloCamera === cam.name ? t('恢复多路视角', 'Restore multi-camera grid') : t('独显该路相机', 'Solo this camera')}
                className="absolute right-2 top-2 rounded bg-black/65 p-1 text-slate-300 opacity-0 transition-opacity hover:bg-black/90 hover:text-white group-hover:opacity-100 cursor-pointer"
              >
                {soloCamera === cam.name ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
              </button>
            )}
          </div>
          );
        })}
      </div>

      {/* Transport & Playback Control Bar */}
      <div className="flex h-10 shrink-0 items-center justify-between gap-3 border-t border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3">
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => {
              if (playing) onTogglePlay();
              onFrameChange(Math.max(0, currentFrame - 1));
            }}
            title={t('上一帧 (←)', 'Previous frame (←)')}
            aria-label={t('上一帧', 'Previous frame')}
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={onTogglePlay}
            className="w-16"
            title={t('播放 / 暂停 (Space)', 'Play / Pause (Space)')}
          >
            {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            <span>{playing ? t('暂停', 'Pause') : t('播放', 'Play')}</span>
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => {
              if (playing) onTogglePlay();
              onFrameChange(Math.min(maxFrame, currentFrame + 1));
            }}
            title={t('下一帧 (→)', 'Next frame (→)')}
            aria-label={t('下一帧', 'Next frame')}
          >
            <ChevronRight className="h-4 w-4" />
          </Button>

          <div className="ml-2 flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5">
            {SPEEDS.map((spd) => (
              <button
                key={spd}
                type="button"
                onClick={() => onPlaybackRateChange(spd)}
                className={cn(
                  'rounded px-1.5 py-0.5 font-mono text-[11px] transition-colors cursor-pointer',
                  playbackRate === spd
                    ? 'bg-sky-500 text-slate-950 font-semibold'
                    : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                )}
              >
                {spd}x
              </button>
            ))}
          </div>
        </div>

        {/* Live Frame / Timestamp Readout */}
        <div className="flex items-center gap-3 font-mono text-xs text-[var(--fg-primary)]">
          <span>
            Frame <strong className="text-sky-400">{currentFrame}</strong>
            <span className="text-[var(--fg-muted)]"> / {maxFrame}</span>
          </span>
          <span className="text-[var(--fg-muted)]">·</span>
          <span>
            {curTimeS.toFixed(2)}s
            <span className="text-[var(--fg-muted)]"> / {episode.duration_s.toFixed(2)}s</span>
          </span>
        </div>

        {/* Quick In / Out Trim + Subtask Split Buttons */}
        <div className="flex items-center gap-1.5">
          <Button
            variant="secondary"
            size="xs"
            onClick={onSplitSubtask}
            title={t('在当前播放头按帧切分子任务 (快捷键 C)', 'Split subtask at playhead frame (Shortcut C)')}
          >
            <Layers className="h-3 w-3 text-sky-400" />
            <span>{t('切子任务 (C)', 'Split Subtask (C)')}</span>
          </Button>
          <Button variant="secondary" size="xs" onClick={onSetTrimIn} title={t('将当前帧设为裁剪起点 ([)', 'Set current frame as trim start ([)')}>
            <span>{t('设入点 [', 'Set In [')}</span>
          </Button>
          <Button variant="secondary" size="xs" onClick={onSetTrimOut} title={t('将当前帧设为裁剪终点 (])', 'Set current frame as trim end (])')}>
            <span>{t('设出点 ]', 'Set Out ]')}</span>
          </Button>
        </div>
      </div>
    </section>
  );
}
