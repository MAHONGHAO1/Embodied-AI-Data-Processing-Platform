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
import type { DecisionState, StudioEpisodeDetail } from '../types';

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
  const [soloCamera, setSoloCamera] = useState<string | null>(null);
  const [editingTask, setEditingTask] = useState(false);
  const [draftTask, setDraftTask] = useState(taskText);
  const [fallbackCams, setFallbackCams] = useState<Record<string, boolean>>({});
  const [camErrors, setCamErrors] = useState<Record<string, string>>({});
  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});

  useEffect(() => {
    setEditingTask(false);
    setDraftTask(taskText);
  }, [episode.episode_index, taskText]);

  useEffect(() => {
    setFallbackCams({});
    setCamErrors({});
  }, [episode.episode_index]);
  const lastFrameRef = useRef(currentFrame);
  lastFrameRef.current = currentFrame;

  const maxFrame = Math.max(0, episode.row_count - 1);
  const effectiveIn = trim ? trim[0] : 0;
  const effectiveOut = trim ? trim[1] : maxFrame;
  const hasSuggestedTrim =
    episode.metrics?.suggested_trim_in != null && episode.metrics?.suggested_trim_out != null;

  const targetTimeForFrame = (frame: number) => {
    const clamped = Math.max(0, Math.min(maxFrame, frame));
    const t0 = episode.timestamps[0] ?? 0;
    const raw = episode.timestamps[clamped];
    const rel = Number.isFinite(raw) ? Math.max(0, raw - t0) : clamped / Math.max(fps, 1);
    return rel;
  };

  const clampCameraTime = (cam: { segment_start: number; segment_end: number | null }, relTime: number) => {
    const rawTarget = cam.segment_start + relTime;
    if (cam.segment_end != null && Number.isFinite(cam.segment_end)) {
      const upper = Math.max(cam.segment_start, cam.segment_end - 0.5 / Math.max(fps, 1));
      return Math.min(upper, rawTarget);
    }
    return rawTarget;
  };

  // Preload next frames for smooth HDF5 / MCAP lazy frames OR PyAV software-fallback video decoding
  useEffect(() => {
    for (const cam of episode.cameras) {
      if (cam.missing || camErrors[cam.name]) continue;
      const baseFrameUrl =
        cam.media_kind === 'frames'
          ? cam.url
          : fallbackCams[cam.name] && cam.fallback_frame_url
            ? cam.fallback_frame_url
            : null;
      if (!baseFrameUrl) continue;
      const lookahead = cam.media_kind === 'frames' ? 4 : 2;
      for (let delta = 1; delta <= lookahead; delta++) {
        const nextF = currentFrame + delta;
        if (nextF > maxFrame) break;
        const img = new Image();
        img.src = `${baseFrameUrl}/${nextF}`;
      }
    }
  }, [currentFrame, maxFrame, episode.cameras, fallbackCams, camErrors]);

  // Sync all <video> elements to currentFrame when paused or scrubbed
  useEffect(() => {
    const relTime = targetTimeForFrame(currentFrame);
    for (const cam of episode.cameras) {
      if (cam.media_kind === 'frames') continue;
      const el = videoRefs.current[cam.name];
      if (!el || cam.missing) continue;
      el.playbackRate = playbackRate;
      const desired = clampCameraTime(cam, relTime);
      if (!playing || Math.abs(el.currentTime - desired) > Math.max(0.12, 2.5 / Math.max(fps, 1))) {
        try {
          if (el.readyState >= 1) {
            el.currentTime = desired;
          }
        } catch {
          // ignore seek error before metadata loads
        }
      }
    }
  }, [currentFrame, episode.episode_index, episode.cameras, fps, playbackRate, playing]);

  // Smooth 60fps playback clock driving frame index + syncing videos
  useEffect(() => {
    // If user starts playing outside active trim bounds, snap immediately to effectiveIn
    let startFrame = lastFrameRef.current;
    if (playing && (startFrame < effectiveIn || startFrame > effectiveOut)) {
      startFrame = effectiveIn;
      onFrameChange(effectiveIn);
    }
    for (const cam of episode.cameras) {
      if (cam.media_kind === 'frames') continue;
      const el = videoRefs.current[cam.name];
      if (!el || cam.missing) continue;
      el.playbackRate = playbackRate;
      if (playing) {
        const relTime = targetTimeForFrame(startFrame);
        const desired = clampCameraTime(cam, relTime);
        if (Math.abs(el.currentTime - desired) > 0.15 && el.readyState >= 1) {
          el.currentTime = desired;
        }
        el.play().catch(() => {});
      } else {
        el.pause();
      }
    }

    if (!playing || maxFrame <= 0) return;

    let rafId = 0;
    let lastTs = performance.now();
    let accFrame = startFrame;

    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - lastTs) / 1000);
      lastTs = now;
      accFrame += dt * fps * playbackRate;
      if (accFrame > effectiveOut) {
        accFrame = effectiveIn;
        // Loop videos back to trim in-point cleanly (and resume if browser hit EOF!)
        const loopRel = targetTimeForFrame(effectiveIn);
        for (const cam of episode.cameras) {
          if (cam.media_kind === 'frames') continue;
          const el = videoRefs.current[cam.name];
          if (el && !cam.missing && el.readyState >= 1) {
            el.currentTime = clampCameraTime(cam, loopRel);
            if (el.paused || el.ended) {
              el.play().catch(() => {});
            }
          }
        }
      }
      const nextInt = Math.max(effectiveIn, Math.min(effectiveOut, Math.floor(accFrame)));
      if (nextInt !== lastFrameRef.current) {
        onFrameChange(nextInt);
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [playing, playbackRate, fps, effectiveIn, effectiveOut, maxFrame, episode.episode_index, episode.cameras]);

  // Reset solo camera if switching to a dataset without that camera
  useEffect(() => {
    if (soloCamera && !episode.cameras.some((c) => c.name === soloCamera)) {
      setSoloCamera(null);
    }
  }, [episode.cameras, soloCamera]);

  const visibleCameras = soloCamera
    ? episode.cameras.filter((c) => c.name === soloCamera)
    : episode.cameras;

  const gridCols =
    visibleCameras.length <= 1
      ? 'grid-cols-1'
      : visibleCameras.length === 2
        ? 'grid-cols-2'
        : 'grid-cols-2';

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
                if (cleaned !== taskText) {
                  onTaskChange(cleaned);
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
                  const cleaned = draftTask.trim();
                  if (cleaned !== taskText) {
                    onTaskChange(cleaned);
                  }
                  setEditingTask(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    setDraftTask(taskText);
                    setEditingTask(false);
                  }
                }}
                aria-label="编辑当前轨迹任务指令"
                className="w-56 rounded border border-sky-500/60 bg-[var(--bg-elevated)] px-2 py-0.5 text-xs text-[var(--fg-primary)] outline-none"
              />
            </form>
          ) : (
            <button
              type="button"
              onClick={() => {
                setDraftTask(taskText);
                setEditingTask(true);
              }}
              title="点击修改当前轨迹的任务语言指令"
              className="group inline-flex min-w-0 items-center gap-1 rounded px-1.5 py-0.5 text-xs text-[var(--fg-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--fg-primary)] cursor-pointer"
            >
              <span className="truncate max-w-[260px]">{taskText}</span>
              <Pencil className="h-3 w-3 shrink-0 opacity-60 group-hover:opacity-100 text-sky-400" />
              {taskOverridden && <Badge variant="accent">已重标</Badge>}
            </button>
          )}
          {decision === 'keep' && <Badge variant="good">已保留</Badge>}
          {decision === 'drop' && <Badge variant="error">已剔除</Badge>}
          {segmentCount > 0 ? (
            <Badge variant="accent">
              <Layers className="h-2.5 w-2.5" />
              {segmentCount} 段子任务
            </Badge>
          ) : trim ? (
            <Badge variant="warn">
              <Scissors className="h-2.5 w-2.5" />
              裁剪 [{trim[0]}–{trim[1]}] ({trim[1] - trim[0] + 1}f)
            </Badge>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {hasSuggestedTrim && (
            <Button
              variant="warning"
              size="xs"
              onClick={onAdoptSuggestedTrim}
              title="采纳自动识别的首尾死区裁剪范围 (快捷键 A)"
            >
              <Sparkles className="h-3 w-3" />
              <span>
                采纳裁剪 [{episode.metrics.suggested_trim_in}–{episode.metrics.suggested_trim_out}] (A)
              </span>
            </Button>
          )}
          <Button
            variant={decision === 'keep' ? 'success' : 'secondary'}
            size="xs"
            onClick={() => onSetDecision(decision === 'keep' ? 'unreviewed' : 'keep')}
            title="保留当前轨迹并跳下一条 (快捷键 K)"
          >
            <Check className="h-3 w-3" />
            <span>保留 (K)</span>
          </Button>
          <Button
            variant={decision === 'drop' ? 'danger' : 'secondary'}
            size="xs"
            onClick={() => onSetDecision(decision === 'drop' ? 'unreviewed' : 'drop')}
            title="剔除当前坏片并跳下一条 (快捷键 X)"
          >
            <X className="h-3 w-3" />
            <span>剔除 (X)</span>
          </Button>
        </div>
      </div>

      {/* Synchronized Multi-Camera Viewport */}
      <div className={cn('grid min-h-0 flex-1 gap-2 p-2.5', gridCols)}>
        {visibleCameras.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--bg-panel)]/50 text-xs text-[var(--fg-muted)]">
            <span className="font-semibold text-[var(--fg-secondary)]">纯关节时序模式</span>
            <span>当前数据集未包含相机图像流，可直接通过下方 uPlot 多轨波形审片与裁剪。</span>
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
                <span>相机文件缺失：{cam.short_name}</span>
              </div>
            ) : camErr ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-[var(--danger)]">
                <X className="h-5 w-5" />
                <span className="font-semibold">相机画面无法解码：{cam.short_name}</span>
                <span className="max-w-xs text-[11px] text-slate-300">{camErr}</span>
              </div>
            ) : cam.media_kind === 'frames' || isFallback ? (
              <img
                src={`${isFallback ? cam.fallback_frame_url : cam.url}/${currentFrame}`}
                alt={cam.short_name}
                onError={() => {
                  const errUrl = `${isFallback ? cam.fallback_frame_url : cam.url}/${currentFrame}`;
                  fetch(errUrl)
                    .then(async (r) => {
                      if (r.ok) return;
                      let msg = `解码失败 (HTTP ${r.status})`;
                      try {
                        const j = (await r.json()) as { detail?: string };
                        if (typeof j.detail === 'string' && j.detail) msg = j.detail;
                      } catch {
                        // non-JSON response
                      }
                      setCamErrors((prev) => ({ ...prev, [cam.name]: msg }));
                    })
                    .catch(() => {
                      setCamErrors((prev) => ({ ...prev, [cam.name]: '无法连接后端视频帧流接口' }));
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
                  el.playbackRate = playbackRate;
                  el.currentTime = cam.segment_start + targetTimeForFrame(lastFrameRef.current);
                }}
                onError={() => {
                  if (cam.fallback_frame_url) {
                    setFallbackCams((prev) => ({ ...prev, [cam.name]: true }));
                  } else {
                    setCamErrors((prev) => ({
                      ...prev,
                      [cam.name]: `浏览器无法解码该路视频（编码：${cam.codec}）`,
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
                  {cam.codec === 'jpeg' ? 'JPEG 懒流' : 'RAW 懒流'}
                </span>
              )}
              {isFallback && (
                <span
                  className="rounded bg-amber-500/25 px-1 text-[9px] font-mono text-amber-300"
                  title="浏览器原生解码器不支持该编码，已自动降级为后端 PyAV 逐帧解码流"
                >
                  兼容解码 (PyAV)
                </span>
              )}
            </div>

            {episode.cameras.length > 1 && (
              <button
                type="button"
                onClick={() => setSoloCamera((prev) => (prev === cam.name ? null : cam.name))}
                title={soloCamera === cam.name ? '恢复多路视角' : '独显该路相机'}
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
            onClick={() => onFrameChange(Math.max(0, currentFrame - 1))}
            title="上一帧 (←)"
            aria-label="上一帧"
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={onTogglePlay}
            className="w-16"
            title="播放 / 暂停 (Space)"
          >
            {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            <span>{playing ? '暂停' : '播放'}</span>
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => onFrameChange(Math.min(maxFrame, currentFrame + 1))}
            title="下一帧 (→)"
            aria-label="下一帧"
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
            title="在当前播放头按帧切分子任务 (快捷键 C)"
          >
            <Layers className="h-3 w-3 text-sky-400" />
            <span>切子任务 (C)</span>
          </Button>
          <Button variant="secondary" size="xs" onClick={onSetTrimIn} title="将当前帧设为裁剪起点 ([)">
            <span>设入点 [</span>
          </Button>
          <Button variant="secondary" size="xs" onClick={onSetTrimOut} title="将当前帧设为裁剪终点 (])">
            <span>设出点 ]</span>
          </Button>
        </div>
      </div>
    </section>
  );
}
