import { useEffect, type Dispatch, type SetStateAction } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { subscribeSessionEvents } from './api';
import type { StudioSessionSnapshot } from './types';

export function useSessionStream(
  session: StudioSessionSnapshot | null,
  setSession: Dispatch<SetStateAction<StudioSessionSnapshot | null>>,
  qc: QueryClient,
) {
  useEffect(() => {
    if (!session || session.deep_scan.status === 'completed') return;
    const sessionId = session.session_id;
    const syncCachedEpisodes = (eps: StudioSessionSnapshot['episodes']) => {
      for (const updatedEp of eps) {
        qc.setQueryData(['studio-ep', sessionId, updatedEp.episode_index], (old: unknown) => {
          if (!old || typeof old !== 'object') return old;
          return { ...(old as Record<string, unknown>), ...updatedEp };
        });
      }
    };
    return subscribeSessionEvents(sessionId, {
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
      onEpisodeUpdate: ({ episode: updatedEp, completed, total }) => {
        setSession((prev) => {
          if (!prev || prev.session_id !== sessionId) return prev;
          const nextEps = prev.episodes.map((item) =>
            item.episode_index === updatedEp.episode_index ? updatedEp : item,
          );
          return {
            ...prev,
            episodes: nextEps,
            deep_scan: { ...prev.deep_scan, completed, total },
          };
        });
        syncCachedEpisodes([updatedEp]);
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
      },
    });
  }, [session?.session_id, session?.deep_scan.status, setSession, qc]);
}
