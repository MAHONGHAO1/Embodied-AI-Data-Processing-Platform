import { describe, expect, it, afterEach, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { LatestFrameImage } from './components/LatestFrameImage';
import { safeSeekVideo, shouldSyncVideoTime } from './useStudioPlayback';

describe('shouldSyncVideoTime (MP4 high-speed anti-seek-lock)', () => {
  it('seeks immediately when paused if drift exceeds 5ms', () => {
    expect(
      shouldSyncVideoTime({
        playing: false,
        seeking: true,
        currentTime: 1.0,
        desiredTime: 1.03,
        fps: 30,
        playbackRate: 1,
        nowMs: 100,
        lastSeekMs: 90,
      }),
    ).toBe(true);
  });

  it('never interrupts an active seek while playing at 4x or 5x', () => {
    expect(
      shouldSyncVideoTime({
        playing: true,
        seeking: true,
        currentTime: 1.0,
        desiredTime: 4.5,
        fps: 30,
        playbackRate: 5,
        nowMs: 5000,
        lastSeekMs: 0,
      }),
    ).toBe(false);
  });

  it('respects 350ms cooldown and speed-scaled drift tolerance at 4x/5x', () => {
    // Within 350ms cooldown -> blocked
    expect(
      shouldSyncVideoTime({
        playing: true,
        seeking: false,
        currentTime: 1.0,
        desiredTime: 2.5,
        fps: 30,
        playbackRate: 5,
        nowMs: 1300,
        lastSeekMs: 1000,
      }),
    ).toBe(false);

    // At 5x (30fps), tolerance = max(0.25, 0.60, 0.50) = 0.60s -> 0.45s drift does NOT seek
    expect(
      shouldSyncVideoTime({
        playing: true,
        seeking: false,
        currentTime: 1.0,
        desiredTime: 1.45,
        fps: 30,
        playbackRate: 5,
        nowMs: 2000,
        lastSeekMs: 1000,
      }),
    ).toBe(false);

    // Drift exceeds 0.60s and cooldown passed -> seeks cleanly
    expect(
      shouldSyncVideoTime({
        playing: true,
        seeking: false,
        currentTime: 1.0,
        desiredTime: 1.75,
        fps: 30,
        playbackRate: 5,
        nowMs: 2000,
        lastSeekMs: 1000,
      }),
    ).toBe(true);
  });
});

describe('LatestFrameImage (single-channel 4x/5x frame skipping)', () => {
  const OriginalImage = globalThis.Image;

  afterEach(() => {
    globalThis.Image = OriginalImage;
  });

  it('keeps at most 1 in-flight request and skips stale intermediate frames at 5x', async () => {
    const requests: Array<{ src: string; onload: (() => void) | null; onerror: (() => void) | null }> = [];

    class FakeImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private _src = '';
      set src(val: string) {
        this._src = val;
        requests.push(this as unknown as { src: string; onload: (() => void) | null; onerror: (() => void) | null });
      }
      get src() {
        return this._src;
      }
    }
    vi.stubGlobal('Image', FakeImage);

    const onLoad = vi.fn();
    const { rerender } = render(
      <LatestFrameImage src="/frames/cam0/0" alt="cam0" resetKey="ep-0" onLoad={onLoad} />,
    );

    // Frame 0 renders immediately on the visible <img> without duplicate offscreen fetch
    expect(screen.getByRole('img', { name: 'cam0' }).getAttribute('src')).toBe('/frames/cam0/0');
    expect(requests).toHaveLength(0);

    // Simulate 5x playback advancing rapidly before frame 2 completes
    rerender(<LatestFrameImage src="/frames/cam0/2" alt="cam0" resetKey="ep-0" onLoad={onLoad} />);
    rerender(<LatestFrameImage src="/frames/cam0/5" alt="cam0" resetKey="ep-0" onLoad={onLoad} />);
    rerender(<LatestFrameImage src="/frames/cam0/8" alt="cam0" resetKey="ep-0" onLoad={onLoad} />);

    // Still ONLY 1 in-flight offscreen request — visible <img> stays painted on frame 0 without aborting!
    expect(requests.map((r) => r.src)).toEqual(['/frames/cam0/2']);
    expect(screen.getByRole('img', { name: 'cam0' }).getAttribute('src')).toBe('/frames/cam0/0');

    // Complete frame 2 -> swaps to frame 2 and jumps straight to frame 8 (skipping stale frame 5!)
    act(() => {
      requests[0].onload?.();
    });

    expect(screen.getByRole('img', { name: 'cam0' }).getAttribute('src')).toBe('/frames/cam0/2');
    expect(onLoad).toHaveBeenCalledTimes(1);
    expect(requests.map((r) => r.src)).toEqual(['/frames/cam0/2', '/frames/cam0/8']);

    // Complete frame 8 -> atomic swap to frame 8
    act(() => {
      requests[1].onload?.();
    });
    expect(screen.getByRole('img', { name: 'cam0' }).getAttribute('src')).toBe('/frames/cam0/8');
  });

  it('ignores stale frame errors after advancing and safely guards non-finite video seeks', () => {
    const requests: Array<{ src: string; onload: (() => void) | null; onerror: (() => void) | null }> = [];
    class FakeImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private _src = '';
      set src(val: string) {
        this._src = val;
        requests.push(this as unknown as { src: string; onload: (() => void) | null; onerror: (() => void) | null });
      }
      get src() {
        return this._src;
      }
    }
    vi.stubGlobal('Image', FakeImage);

    const onErrorUrl = vi.fn();
    const { rerender } = render(
      <LatestFrameImage src="/frames/cam0/0" alt="cam0" resetKey="ep-1" onErrorUrl={onErrorUrl} />,
    );
    rerender(<LatestFrameImage src="/frames/cam0/3" alt="cam0" resetKey="ep-1" onErrorUrl={onErrorUrl} />);
    rerender(<LatestFrameImage src="/frames/cam0/9" alt="cam0" resetKey="ep-1" onErrorUrl={onErrorUrl} />);

    // Frame 3 fails while desired is already frame 9 -> stale error ignored, catches up to frame 9
    act(() => {
      requests[0].onerror?.();
    });
    expect(onErrorUrl).not.toHaveBeenCalled();
    expect(requests.map((r) => r.src)).toEqual(['/frames/cam0/3', '/frames/cam0/9']);

    // safeSeekVideo rejects NaN / negative and catches setter exceptions
    const fakeVideo = { currentTime: 1.5 } as HTMLVideoElement;
    expect(safeSeekVideo(fakeVideo, Number.NaN)).toBe(false);
    expect(safeSeekVideo(fakeVideo, -1)).toBe(false);
    expect(safeSeekVideo(fakeVideo, 2.25)).toBe(true);
    expect(fakeVideo.currentTime).toBe(2.25);
  });
});
