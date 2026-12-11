import { useEffect, useRef, useState } from 'react';
import { Loader2, Maximize2, Minimize2, X } from 'lucide-react';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { StudioEpisodeDetail } from '../types';
import { useStudioPlayback, safeSeekVideo } from '../useStudioPlayback';
import { LatestFrameImage } from './LatestFrameImage';

interface SimpleVideoPlayerProps {
  episode: StudioEpisodeDetail;
  fps: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  trim: [number, number] | null;
  onFrameChange: (frame: number) => void;
}

/**
 * Native aspect-ratio synchronized multi-camera video/frame stage:
 * - Respects each camera's real aspect ratio (4:3, 16:9, 3:4) with zero black pillarboxes
 * - Supports 1-click or double-click solo camera zoom & restore
 * - Smooth per-camera loading indicator + automatic PyAV fallback + truthful backend error display
 */
export function SimpleVideoPlayer({
  episode,
  fps,
  currentFrame,
  playing,
  playbackRate,
  trim,
  onFrameChange,
}: SimpleVideoPlayerProps) {
  const { t } = useI18n();
  const [soloCamera, setSoloCamera] = useState<string | null>(null);
  const [fallbackCams, setFallbackCams] = useState<Record<string, boolean>>({});
  const [camErrors, setCamErrors] = useState<Record<string, string>>({});
  const [loadedCams, setLoadedCams] = useState<Record<string, boolean>>({});
  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});
  const episodeIdxRef = useRef(episode.episode_index);
  episodeIdxRef.current = episode.episode_index;

  useEffect(() => {
    setFallbackCams({});
    setCamErrors({});
    setLoadedCams({});
  }, [episode.episode_index]);

  useEffect(() => {
    if (soloCamera && !episode.cameras.some((c) => c.name === soloCamera)) {
      setSoloCamera(null);
    }
  }, [episode.cameras, soloCamera]);

  const { lastFrameRef, playingRef, effectiveIn, effectiveOut, targetTimeForFrame, clampCameraTime } = useStudioPlayback({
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

  const visibleCameras = soloCamera
    ? episode.cameras.filter((c) => c.name === soloCamera)
    : episode.cameras;

  if (visibleCameras.length === 0) {
    return (
      <div className="flex min-h-[240px] flex-1 flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-muted)]/40 text-sm text-[var(--fg-muted)]">
        <span className="font-semibold text-[var(--fg-secondary)]">
          {t('纯关节数据（不含相机视频）', 'Joint-only trajectory (no camera streams)')}
        </span>
      </div>
    );
  }

  const isSingle = visibleCameras.length === 1;
  const isFourOrMore = visibleCameras.length >= 3;

  return (
    <div
      className={cn(
        'grid items-center justify-items-center gap-3',
        isSingle
          ? 'grid-cols-1'
          : 'grid-cols-1 sm:grid-cols-2',
      )}
    >
      {visibleCameras.map((cam) => {
        const isFallback = Boolean(fallbackCams[cam.name] && cam.fallback_frame_url);
        const camErr = camErrors[cam.name];
        const isReady = Boolean(loadedCams[cam.name]) || cam.missing || Boolean(camErr);
        const aspectRatio =
          cam.width > 0 && cam.height > 0 ? `${cam.width} / ${cam.height}` : '4 / 3';
        const toggleSolo = () => {
          if (episode.cameras.length > 1) {
            setSoloCamera((prev) => (prev === cam.name ? null : cam.name));
          }
        };

        return (
          <div
            key={cam.name}
            style={{ aspectRatio }}
            onDoubleClick={toggleSolo}
            className={cn(
              'group relative flex w-full items-center justify-center overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-slate-950 shadow-2xs',
              isSingle
                ? 'max-h-[58vh] max-w-full'
                : isFourOrMore
                  ? 'max-h-[34vh]'
                  : 'max-h-[52vh]',
            )}
          >
            {cam.missing ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-rose-400">
                <X className="h-5 w-5" />
                <span>{t(`视频文件缺失：${cam.short_name}`, `Missing video: ${cam.short_name}`)}</span>
              </div>
            ) : camErr ? (
              <div className="flex flex-col items-center gap-1.5 px-4 text-center text-xs text-rose-400">
                <X className="h-5 w-5" />
                <span className="font-semibold">{t(`画面无法解码：${cam.short_name}`, `Decode error: ${cam.short_name}`)}</span>
                <span className="max-w-xs text-[11px] text-slate-300">{camErr}</span>
              </div>
            ) : cam.media_kind === 'frames' || isFallback ? (
              <LatestFrameImage
                src={`${isFallback ? cam.fallback_frame_url : cam.url}/${currentFrame}`}
                alt={cam.short_name}
                resetKey={`${episode.episode_index}-${cam.name}-${isFallback ? 'fb' : 'raw'}`}
                onLoad={() => setLoadedCams((prev) => (prev[cam.name] ? prev : { ...prev, [cam.name]: true }))}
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
                        // non-json
                      }
                      if (episodeIdxRef.current === reqEp) {
                        setCamErrors((prev) => ({ ...prev, [cam.name]: msg }));
                      }
                    })
                    .catch(() => {
                      if (episodeIdxRef.current === reqEp) {
                        setCamErrors((prev) => ({
                          ...prev,
                          [cam.name]: t('无法连接后端视频帧流接口', 'Unable to reach backend frame stream API'),
                        }));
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
                onLoadedData={() => setLoadedCams((prev) => ({ ...prev, [cam.name]: true }))}
                onCanPlay={() => setLoadedCams((prev) => (prev[cam.name] ? prev : { ...prev, [cam.name]: true }))}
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

            {/* Smooth Loading Overlay while buffering first frame */}
            {!isReady && (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center gap-1.5 bg-slate-950/70 text-xs text-slate-300 backdrop-blur-[1px]">
                <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
                <span>{t('加载中…', 'Loading…')}</span>
              </div>
            )}

            {/* Camera Label Pill */}
            <div className="pointer-events-none absolute left-2 top-2 flex items-center gap-1.5 rounded-md bg-black/60 px-2 py-0.5 text-[11px] text-white backdrop-blur-xs">
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  camErr ? 'bg-rose-400' : isFallback ? 'bg-amber-400' : 'bg-emerald-400',
                )}
              />
              <span className="font-mono font-medium">{cam.short_name}</span>
              {cam.width > 0 && cam.height > 0 && (
                <span className="hidden sm:inline font-mono text-[10px] text-slate-300">
                  {cam.width}×{cam.height}
                </span>
              )}
              {isFallback && (
                <span className="rounded bg-amber-500/30 px-1 text-[10px] text-amber-200">
                  {t('兼容解码 (PyAV)', 'PyAV Fallback')}
                </span>
              )}
              {cam.media_kind === 'frames' && (
                <span className="rounded bg-sky-500/30 px-1 text-[10px] text-sky-200">
                  {cam.codec === 'jpeg' ? t('JPEG 懒流', 'JPEG Stream') : t('RAW 懒流', 'RAW Stream')}
                </span>
              )}
            </div>

            {/* Always-Accessible Solo Zoom Toggle (Click or Double-Click) */}
            {episode.cameras.length > 1 && (
              <button
                type="button"
                onClick={toggleSolo}
                title={soloCamera === cam.name ? t('恢复多路视图', 'Restore multi-camera view') : t('单路放大查看', 'Zoom single camera')}
                className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-black/60 px-2 py-1 text-[11px] text-slate-100 backdrop-blur-xs transition-colors hover:bg-black/85 cursor-pointer"
              >
                {soloCamera === cam.name ? (
                  <>
                    <Minimize2 className="h-3 w-3" />
                    <span>{t('多路', 'Grid')}</span>
                  </>
                ) : (
                  <>
                    <Maximize2 className="h-3 w-3" />
                    <span>{t('放大', 'Zoom')}</span>
                  </>
                )}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
