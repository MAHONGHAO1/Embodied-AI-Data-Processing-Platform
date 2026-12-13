import { useEffect, type Dispatch, type SetStateAction } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { studioApi, subscribeSessionEvents } from './api';
import type { StudioSessionSnapshot } from './types';

export function useSessionStream(
  session: StudioSessionSnapshot | null,
  setSession: Dispatch<SetStateAction<StudioSessionSnapshot | null>>,
  qc: QueryClient,
) {
  useEffect(() => {
    if (!session || !session.deep_scan || session.deep_scan.status === 'completed' || session.deep_scan.status === 'error') {
      return;
    }
    const sessionId = session.session_id;
    let alive = true;
    let fallbackTimer: number | null = null;

    const syncCachedEpisodes = (eps: StudioSessionSnapshot['episodes']) => {
      for (const updatedEp of eps) {
        qc.setQueryData(['studio-ep', sessionId, updatedEp.episode_index], (old: unknown) => {
          if (!old || typeof old !== 'object') return old;
          return { ...(old as Record<string, unknown>), ...updatedEp };
        });
      }
    };

    const pollFallback = () => {
      if (!alive) return;
      studioApi
        .getSession(sessionId)
        .then((snap) => {
          if (!alive || !snap || !Array.isArray(snap.episodes)) return;
          setSession((prev) =>
            prev && prev.session_id === sessionId
              ? { ...snap, recipe: prev ? prev.recipe : snap.recipe }
              : prev,
          );
          syncCachedEpisodes(snap.episodes);
          if (snap.deep_scan.status === 'running') {
            fallbackTimer = window.setTimeout(pollFallback, 1500);
          } else if (snap.deep_scan.status === 'completed') {
            void qc.invalidateQueries({ queryKey: ['studio-insights', sessionId] });
          }
        })
        .catch(() => {
          if (!alive) return;
          setSession((prev) =>
            prev && prev.session_id === sessionId && prev.deep_scan.status === 'running'
              ? { ...prev, deep_scan: { ...prev.deep_scan, status: 'error' } }
              : prev,
          );
        });
    };

    const unsub = subscribeSessionEvents(sessionId, {
      onSync: ({ completed, total, episodes: syncedEps, summary }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          return {
            ...prev,
            episodes: syncedEps.length ? syncedEps : prev.episodes,
            summary,
            deep_scan: { ...prev.deep_scan, completed, total },
          };
        });
        syncCachedEpisodes(syncedEps);
      },
      onEpisodeUpdate: ({ episode: updatedEp, episodes: batchEps, completed, total }) => {
        const batch = Array.isArray(batchEps) && batchEps.length > 0 ? batchEps : [updatedEp];
        const byIndex = new Map(batch.map((ep) => [ep.episode_index, ep]));
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          const nextEps = prev.episodes.map((item) => byIndex.get(item.episode_index) ?? item);
          return {
            ...prev,
            episodes: nextEps,
            deep_scan: { ...prev.deep_scan, completed, total },
          };
        });
        syncCachedEpisodes(batch);
      },
      onScanComplete: ({ elapsed_ms, completed, total, episodes: finalEps, summary }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          return {
            ...prev,
            episodes: finalEps && finalEps.length ? finalEps : prev.episodes,
            summary: summary && Object.keys(summary).length ? summary : prev.summary,
            deep_scan: { status: 'completed', completed, total, elapsed_ms },
          };
        });
        if (finalEps && finalEps.length) syncCachedEpisodes(finalEps);
        void qc.invalidateQueries({ queryKey: ['studio-insights', sessionId] });
      },
      onError: () => {
        if (alive) {
          fallbackTimer = window.setTimeout(pollFallback, 1200);
        }
      },
    });
    return () => {
      alive = false;
      if (fallbackTimer !== null) window.clearTimeout(fallbackTimer);
      unsub();
    };
  }, [session?.session_id, session?.deep_scan?.status, setSession, qc]);
}
