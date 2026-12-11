import { useCallback, useEffect, useRef, type MutableRefObject } from 'react';
import type { StudioEpisodeDetail } from './types';

export interface VideoSyncCheckInput {
  playing: boolean;
  seeking: boolean;
  currentTime: number;
  desiredTime: number;
  fps: number;
  playbackRate: number;
  nowMs: number;
  lastSeekMs: number;
}

/**
 * Safely seek an HTMLVideoElement without throwing on non-finite timestamps or unloaded media.
 */
export function safeSeekVideo(el: HTMLVideoElement, targetTime: number): boolean {
  if (!Number.isFinite(targetTime) || targetTime < 0) return false;
  try {
    el.currentTime = targetTime;
    return true;
  } catch {
    return false;
  }
}

/**
 * Decide whether an HTMLVideoElement needs a `currentTime` correction.
 *
 * While playing at high speeds (4x / 5x), hammering `el.currentTime` on every rAF tick
 * forces the decoder to flush and stall in `seeking` state. We guard with `!seeking`,
 * enforce a 350ms cooldown between drift corrections, and scale drift tolerance with speed.
 */
export function shouldSyncVideoTime({
  playing,
  seeking,
  currentTime,
  desiredTime,
  fps,
  playbackRate,
  nowMs,
  lastSeekMs,
}: VideoSyncCheckInput): boolean {
  const drift = Math.abs(currentTime - desiredTime);
  if (!playing) {
    return drift > 0.005;
  }
  if (seeking) {
    return false;
  }
  if (nowMs - lastSeekMs < 350) {
    return false;
  }
  const safeFps = Math.max(1, fps);
  const safeRate = Math.max(0.25, playbackRate);
  const tolerance = Math.max(0.25, 0.12 * safeRate, (3 * safeRate) / safeFps);
  return drift > tolerance;
}

interface UseStudioPlaybackOptions {
  episode: StudioEpisodeDetail;
  fps: number;
  currentFrame: number;
  playing: boolean;
  playbackRate: number;
  trim: [number, number] | null;
  fallbackCams: Record<string, boolean>;
  camErrors: Record<string, string>;
  videoRefs: MutableRefObject<Record<string, HTMLVideoElement | null>>;
  onFrameChange: (frame: number) => void;
}

/**
 * Shared playback clock, safe MP4 <video> drift sync, and debounced/bounded lookahead preload
 * used by both SimpleVideoPlayer and CameraStage.
 */
export function useStudioPlayback({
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
}: UseStudioPlaybackOptions) {
  const lastFrameRef = useRef(currentFrame);
  lastFrameRef.current = currentFrame;
  const playingRef = useRef(playing);
  playingRef.current = playing;
  const onFrameChangeRef = useRef(onFrameChange);
  onFrameChangeRef.current = onFrameChange;
  const lastSeekTsRef = useRef<Record<string, number>>({});
  const preloadedUrlsRef = useRef<Set<string>>(new Set());

  const maxFrame = Math.max(0, episode.row_count - 1);
  const effectiveIn = trim ? trim[0] : 0;
  const effectiveOut = trim ? trim[1] : maxFrame;
  const safePlaybackRate = Math.max(0.25, Math.min(16, playbackRate));

  useEffect(() => {
    lastSeekTsRef.current = {};
    preloadedUrlsRef.current.clear();
  }, [episode.episode_index]);

  const targetTimeForFrame = useCallback(
    (frame: number) => {
      const clamped = Math.max(0, Math.min(maxFrame, frame));
      const t0 = episode.timestamps[0] ?? 0;
      const raw = episode.timestamps[clamped];
      return Number.isFinite(raw) ? Math.max(0, raw - t0) : clamped / Math.max(fps, 1);
    },
    [episode.timestamps, fps, maxFrame],
  );

  const clampCameraTime = useCallback(
    (cam: { segment_start: number; segment_end: number | null }, relTime: number) => {
      const rawTarget = cam.segment_start + relTime;
      if (cam.segment_end != null && Number.isFinite(cam.segment_end)) {
        const upper = Math.max(cam.segment_start, cam.segment_end - 0.5 / Math.max(fps, 1));
        return Math.min(upper, rawTarget);
      }
      return rawTarget;
    },
    [fps],
  );

  // Gentle 1-frame lookahead ONLY when paused (120ms debounced so scrubbing never floods sockets)
  // or playing at <= 1x. At 2x/4x/5x, LatestFrameImage skips directly to the latest frame.
  useEffect(() => {
    if (playing && safePlaybackRate > 1) return;
    const nextF = currentFrame + 1;
    if (nextF > maxFrame) return;

    const runPreload = () => {
      for (const cam of episode.cameras) {
        if (cam.missing || camErrors[cam.name]) continue;
        if (cam.media_kind !== 'frames' && !fallbackCams[cam.name]) continue;
        const baseFrameUrl = cam.media_kind === 'frames' ? cam.url : cam.fallback_frame_url;
        if (!baseFrameUrl) continue;
        const url = `${baseFrameUrl}/${nextF}`;
        if (preloadedUrlsRef.current.has(url)) continue;
        if (preloadedUrlsRef.current.size > 160) {
          preloadedUrlsRef.current.clear();
        }
        preloadedUrlsRef.current.add(url);
        const img = new Image();
        img.src = url;
      }
    };

    if (!playing) {
      const timer = window.setTimeout(runPreload, 120);
      return () => window.clearTimeout(timer);
    }
    runPreload();
  }, [currentFrame, maxFrame, episode.cameras, fallbackCams, camErrors, playing, safePlaybackRate]);

  // Sync HTML5 <video> elements to currentFrame with anti-seek-thrashing guard
  useEffect(() => {
    const relTime = targetTimeForFrame(currentFrame);
    const nowMs = performance.now();
    for (const cam of episode.cameras) {
      if (cam.media_kind === 'frames' || cam.missing || fallbackCams[cam.name]) continue;
      const el = videoRefs.current[cam.name];
      if (!el) continue;
      if (el.playbackRate !== safePlaybackRate) {
        el.playbackRate = safePlaybackRate;
      }
      const desired = clampCameraTime(cam, relTime);
      const lastSeekMs = lastSeekTsRef.current[cam.name] ?? 0;
      if (
        el.readyState >= 1 &&
        shouldSyncVideoTime({
          playing,
          seeking: el.seeking,
          currentTime: el.currentTime,
          desiredTime: desired,
          fps,
          playbackRate: safePlaybackRate,
          nowMs,
          lastSeekMs,
        })
      ) {
        lastSeekTsRef.current[cam.name] = nowMs;
        safeSeekVideo(el, desired);
        if (playing && (el.paused || el.ended) && effectiveOut > effectiveIn) {
          el.play().catch(() => {});
        }
      }
    }
  }, [
    currentFrame,
    episode.episode_index,
    episode.cameras,
    fps,
    safePlaybackRate,
    playing,
    fallbackCams,
    effectiveIn,
    effectiveOut,
    targetTimeForFrame,
    clampCameraTime,
    videoRefs,
  ]);

  // Smooth rAF playback clock supporting 0.5x ~ 5x cleanly
  useEffect(() => {
    const canAdvance = playing && maxFrame > 0 && effectiveOut > effectiveIn;
    let startFrame = lastFrameRef.current;
    if (playing && (startFrame < effectiveIn || startFrame > effectiveOut)) {
      startFrame = effectiveIn;
      onFrameChangeRef.current(effectiveIn);
    }

    const nowMs = performance.now();
    for (const cam of episode.cameras) {
      if (cam.media_kind === 'frames' || cam.missing || fallbackCams[cam.name]) continue;
      const el = videoRefs.current[cam.name];
      if (!el) continue;
      el.playbackRate = safePlaybackRate;
      if (canAdvance) {
        const desired = clampCameraTime(cam, targetTimeForFrame(startFrame));
        if (el.readyState >= 1 && !el.seeking && Math.abs(el.currentTime - desired) > 0.2) {
          lastSeekTsRef.current[cam.name] = nowMs;
          safeSeekVideo(el, desired);
        }
        el.play().catch(() => {});
      } else {
        el.pause();
      }
    }

    if (!canAdvance) return;

    let rafId = 0;
    let lastTs = performance.now();
    let accFrame = startFrame;

    const tick = (now: number) => {
      // Clamp lower bound to 0 because rAF's VSync timestamp can precede performance.now() on frame 0
      const dt = Math.max(0, Math.min(0.1, (now - lastTs) / 1000));
      lastTs = now;
      accFrame += dt * fps * safePlaybackRate;
      if (accFrame > effectiveOut) {
        accFrame = effectiveIn;
        const loopRel = targetTimeForFrame(effectiveIn);
        const loopNow = performance.now();
        for (const cam of episode.cameras) {
          if (cam.media_kind === 'frames' || cam.missing || fallbackCams[cam.name]) continue;
          const el = videoRefs.current[cam.name];
          if (el && el.readyState >= 1) {
            lastSeekTsRef.current[cam.name] = loopNow;
            safeSeekVideo(el, clampCameraTime(cam, loopRel));
            if (el.paused || el.ended) {
              el.play().catch(() => {});
            }
          }
        }
      }
      const nextInt = Math.max(effectiveIn, Math.min(effectiveOut, Math.floor(accFrame)));
      if (nextInt !== lastFrameRef.current) {
        onFrameChangeRef.current(nextInt);
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [
    playing,
    safePlaybackRate,
    fps,
    effectiveIn,
    effectiveOut,
    maxFrame,
    episode.episode_index,
    episode.cameras,
    fallbackCams,
    targetTimeForFrame,
    clampCameraTime,
    videoRefs,
  ]);

  return {
    maxFrame,
    effectiveIn,
    effectiveOut,
    lastFrameRef,
    playingRef,
    targetTimeForFrame,
    clampCameraTime,
  };
}
