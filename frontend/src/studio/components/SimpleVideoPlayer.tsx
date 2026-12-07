import { useEffect, useRef, useState } from 'react';
import { Maximize2, Minimize2, X } from 'lucide-react';
import { cn } from '../../lib/utils';
import type { StudioEpisodeDetail } from '../types';

interface SimpleVideoPlayerProps {
  episode: StudioEpisodeDetail;
  fps: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  trim: [number, number] | null;
  onFrameChange: (frame: number) => void;
  compact?: boolean;
}

/**
 * Clean, zero-chrome synchronized multi-camera video/frame viewport
 * with automatic PyAV software-fallback and 1:1 truthful error display.
 */
export function SimpleVideoPlayer({
  episode,
  fps,
  currentFrame,
  playing,
  playbackRate,
  trim,
  onFrameChange,
  compact = false,
}: SimpleVideoPlayerProps) {
  const [soloCamera, setSoloCamera] = useState<string | null>(null);
  const [fallbackCams, setFallbackCams] = useState<Record<string, boolean>>({});
  const [camErrors, setCamErrors] = useState<Record<string, string>>({});
  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});
  const lastFrameRef = useRef(currentFrame);
  lastFrameRef.current = currentFrame;

  const maxFrame = Math.max(0, episode.row_count - 1);
  const effectiveIn = trim ? trim[0] : 0;
  const effectiveOut = trim ? trim[1] : maxFrame;

  useEffect(() => {
    setFallbackCams({});
    setCamErrors({});
  }, [episode.episode_index]);

  useEffect(() => {
    if (soloCamera && !episode.cameras.some((c) => c.name === soloCamera)) {
      setSoloCamera(null);
    }
  }, [episode.cameras, soloCamera]);

  const targetTimeForFrame = (frame: number) => {
    const clamped = Math.max(0, Math.min(maxFrame, frame));
    const t0 = episode.timestamps[0] ?? 0;
    const raw = episode.timestamps[clamped];
    return Number.isFinite(raw) ? Math.max(0, raw - t0) : clamped / Math.max(fps, 1);
  };

  const clampCameraTime = (cam: { segment_start: number; segment_end: number | null }, relTime: number) => {
    const rawTarget = cam.segment_start + relTime;
    if (cam.segment_end != null && Number.isFinite(cam.segment_end)) {
      const upper = Math.max(cam.segment_start, cam.segment_end - 0.5 / Math.max(fps, 1));
      return Math.min(upper, rawTarget);
    }
    return rawTarget;
  };

  // Preload lookahead frames for lazy frame streams or PyAV fallback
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

  // Sync video elements to currentFrame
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
          if (el.readyState >= 1) el.currentTime = desired;
        } catch {
          // ignore pre-metadata seek
        }
      }
    }
  }, [currentFrame, episode.episode_index, episode.cameras, fps, playbackRate, playing]);

  // Playback clock
  useEffect(() => {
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
        const desired = clampCameraTime(cam, targetTimeForFrame(startFrame));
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
        const loopRel = targetTimeForFrame(effectiveIn);
        for (const cam of episode.cameras) {
          if (cam.media_kind === 'frames') continue;
          const el = videoRefs.current[cam.name];
          if (el && !cam.missing && el.readyState >= 1) {
            el.currentTime = clampCameraTime(cam, loopRel);
            if (el.paused || el.ended) el.play().catch(() => {});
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

  const visibleCameras = soloCamera
    ? episode.cameras.filter((c) => c.name === soloCamera)
    : episode.cameras;

  const gridCols = visibleCameras.length <= 1 ? 'grid-cols-1' : 'grid-cols-1 sm:grid-cols-2';

  if (visibleCameras.length === 0) {
    return (
      <div
        className={cn(
          'flex flex-col items-center justify-center gap-1.5 rounded-2xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-muted)]/40 text-sm text-[var(--fg-muted)]',
          compact ? 'h-48' : 'min-h-[260px] flex-1',
        )}
      >
        <span className="font-semibold text-[var(--fg-secondary)]">纯关节数据（不含相机视频）</span>
        <span className="text-xs">你可以直接用下方彩色时间轴查看有效段，或切到右上角「专业模式」看关节曲线。</span>
      </div>
    );
  }

  return (
    <div className={cn('grid gap-3', gridCols, compact ? 'h-56 sm:h-64' : 'min-h-[260px] flex-1')}>
      {visibleCameras.map((cam) => {
        const isFallback = Boolean(fallbackCams[cam.name] && cam.fallback_frame_url);
        const camErr = camErrors[cam.name];
        return (
          <div
            key={cam.name}
            className="group relative flex min-h-0 items-center justify-center overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-slate-950"
          >
            {cam.missing ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-rose-400">
                <X className="h-5 w-5" />
                <span>找不到视频文件：{cam.short_name}</span>
              </div>
            ) : camErr ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-rose-400">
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
                        // non-json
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
                  el.currentTime = clampCameraTime(cam, targetTimeForFrame(lastFrameRef.current));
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

            {/* Minimal Camera Label Pill */}
            <div className="pointer-events-none absolute left-2.5 top-2.5 flex items-center gap-1.5 rounded-full bg-black/60 px-2.5 py-0.5 text-[11px] text-white backdrop-blur-xs">
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  camErr ? 'bg-rose-400' : isFallback ? 'bg-amber-400' : 'bg-emerald-400',
                )}
              />
              <span className="font-medium">{cam.short_name}</span>
              {isFallback && (
                <span className="rounded-full bg-amber-500/30 px-1.5 text-[10px] text-amber-200">
                  兼容解码 (PyAV)
                </span>
              )}
              {cam.media_kind === 'frames' && (
                <span className="rounded-full bg-sky-500/30 px-1.5 text-[10px] text-sky-200">
                  {cam.codec === 'jpeg' ? 'JPEG 懒流' : 'RAW 懒流'}
                </span>
              )}
            </div>

            {episode.cameras.length > 1 && (
              <button
                type="button"
                onClick={() => setSoloCamera((prev) => (prev === cam.name ? null : cam.name))}
                title={soloCamera === cam.name ? '恢复全部视角' : '放大看这路相机'}
                className="absolute right-2.5 top-2.5 rounded-full bg-black/60 p-1.5 text-slate-200 opacity-0 transition-opacity hover:bg-black/85 hover:text-white group-hover:opacity-100 cursor-pointer"
              >
                {soloCamera === cam.name ? (
                  <Minimize2 className="h-3.5 w-3.5" />
                ) : (
                  <Maximize2 className="h-3.5 w-3.5" />
                )}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
