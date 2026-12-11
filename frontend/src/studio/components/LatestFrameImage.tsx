import { useEffect, useRef, useState } from 'react';

interface LatestFrameImageProps {
  src: string;
  alt: string;
  /** Change this key when switching episodes/streams to drop stale frames cleanly */
  resetKey?: string | number;
  className?: string;
  draggable?: boolean;
  onLoad?: () => void;
  onErrorUrl?: (failedUrl: string) => void;
}

/**
 * Single-channel offscreen image loader for lazy frame streams (HDF5 / MCAP / PyAV / Depth).
 *
 * Guarantees at most 1 in-flight HTTP request per camera at any time:
 * - Renders the initial frame immediately on mount/episode switch without extra round-trips
 * - Never aborts an in-flight load when `src` advances rapidly (e.g. 4x/5x playback or fast scrubbing)
 * - Keeps the previous decoded bitmap painted until the new frame finishes loading & decoding
 * - Automatically skips intermediate stale frames and ignores stale errors
 */
export function LatestFrameImage({
  src,
  alt,
  resetKey,
  className,
  draggable = false,
  onLoad,
  onErrorUrl,
}: LatestFrameImageProps) {
  const [displayedSrc, setDisplayedSrc] = useState<string>(src);
  const mountedRef = useRef(true);
  const generationRef = useRef(0);
  const inFlightRef = useRef(false);
  const loadedUrlRef = useRef(src);
  const latestDesiredRef = useRef(src);
  const lastNotifiedLoadRef = useRef('');
  const retainedImgRef = useRef<HTMLImageElement | null>(null);
  const onLoadRef = useRef(onLoad);
  const onErrorUrlRef = useRef(onErrorUrl);

  onLoadRef.current = onLoad;
  onErrorUrlRef.current = onErrorUrl;

  const notifyLoadedOnce = (url: string) => {
    if (!url || lastNotifiedLoadRef.current === url) return;
    lastNotifiedLoadRef.current = url;
    onLoadRef.current?.();
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      generationRef.current += 1;
      inFlightRef.current = false;
      retainedImgRef.current = null;
    };
  }, []);

  const kickFetch = (targetUrl: string, gen: number) => {
    if (!targetUrl || !mountedRef.current || gen !== generationRef.current) return;
    if (inFlightRef.current || targetUrl === loadedUrlRef.current) return;

    inFlightRef.current = true;
    const img = new Image();

    const finishAndCatchUp = (fetchedUrl: string, succeeded: boolean) => {
      if (!mountedRef.current || gen !== generationRef.current) return;
      inFlightRef.current = false;
      if (succeeded) {
        retainedImgRef.current = img;
        loadedUrlRef.current = fetchedUrl;
        setDisplayedSrc(fetchedUrl);
        notifyLoadedOnce(fetchedUrl);
      } else if (fetchedUrl === latestDesiredRef.current) {
        onErrorUrlRef.current?.(fetchedUrl);
      }
      const nextDesired = latestDesiredRef.current;
      if (nextDesired && nextDesired !== fetchedUrl && nextDesired !== loadedUrlRef.current) {
        kickFetch(nextDesired, gen);
      }
    };

    img.onload = () => {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (typeof img.decode === 'function') {
        img
          .decode()
          .catch(() => undefined)
          .finally(() => finishAndCatchUp(targetUrl, true));
      } else {
        finishAndCatchUp(targetUrl, true);
      }
    };

    img.onerror = () => {
      finishAndCatchUp(targetUrl, false);
    };

    img.src = targetUrl;
  };

  // Reset visible bitmap and invalidate in-flight loads when episode/stream identity changes
  useEffect(() => {
    generationRef.current += 1;
    inFlightRef.current = false;
    retainedImgRef.current = null;
    lastNotifiedLoadRef.current = '';
    loadedUrlRef.current = src;
    latestDesiredRef.current = src;
    setDisplayedSrc(src);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  // Queue subsequent frame changes through single-channel offscreen loader without aborting active loads
  useEffect(() => {
    latestDesiredRef.current = src;
    if (!src) return;
    if (!inFlightRef.current && src !== loadedUrlRef.current) {
      kickFetch(src, generationRef.current);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src]);

  if (!displayedSrc) {
    return null;
  }

  return (
    <img
      src={displayedSrc}
      alt={alt}
      className={className}
      draggable={draggable}
      onLoad={() => notifyLoadedOnce(displayedSrc)}
      onError={() => {
        if (loadedUrlRef.current === displayedSrc) {
          loadedUrlRef.current = '';
        }
        const desired = latestDesiredRef.current;
        if (desired && desired !== displayedSrc) {
          if (!inFlightRef.current) {
            kickFetch(desired, generationRef.current);
          }
          return;
        }
        onErrorUrlRef.current?.(displayedSrc);
      }}
    />
  );
}
