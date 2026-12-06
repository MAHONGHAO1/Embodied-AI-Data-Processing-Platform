import type {
  BeforeAfterSummary,
  DecisionState,
  ExportResponse,
  FieldMapping,
  OpenDatasetResponse,
  StudioEpisodeDetail,
  StudioEpisodeSummary,
  StudioHealthResponse,
  StudioRecipe,
  StudioSessionSnapshot,
} from './types';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  const text = await res.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>;
    } catch {
      throw new Error(`接口返回非 JSON 响应 (${res.status})`);
    }
  }
  if (!res.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : `请求失败 (${res.status})`;
    throw new Error(detail);
  }
  return data as unknown as T;
}

export const studioApi = {
  health: () => requestJson<StudioHealthResponse>('/api/studio/health'),

  open: (payload: {
    kind: 'local' | 'hf_repo' | 'demo';
    path?: string;
    hf_repo?: string;
    hf_revision?: string;
    max_episodes?: number;
    mapping?: FieldMapping;
    force_probe?: boolean;
  }) =>
    requestJson<OpenDatasetResponse>('/api/studio/open', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  session: (sessionId: string) =>
    requestJson<StudioSessionSnapshot>(`/api/studio/sessions/${encodeURIComponent(sessionId)}`),

  episode: (sessionId: string, episodeIndex: number) =>
    requestJson<StudioEpisodeDetail>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/episodes/${episodeIndex}`,
    ),

  patchCuration: (
    sessionId: string,
    payload: {
      decisions?: Record<string, DecisionState>;
      trims?: Record<string, [number, number] | null>;
    },
  ) =>
    requestJson<{ recipe: StudioRecipe; summary: BeforeAfterSummary }>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/curation`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      },
    ),

  batchAction: (
    sessionId: string,
    payload: {
      action: 'drop_below_score' | 'drop_hard_errors' | 'adopt_all_trims' | 'reset_all';
      score_threshold?: number;
    },
  ) =>
    requestJson<{ affected: number; recipe: StudioRecipe; summary: BeforeAfterSummary }>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/batch-action`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  exportDataset: (
    sessionId: string,
    payload: { output_dir?: string; mode: 'logical' | 'physical' },
  ) =>
    requestJson<ExportResponse>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/export`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),
};

export function subscribeSessionEvents(
  sessionId: string,
  handlers: {
    onSync?: (data: {
      completed: number;
      total: number;
      episodes: StudioEpisodeSummary[];
      summary: BeforeAfterSummary;
    }) => void;
    onEpisodeUpdate: (data: {
      episode: StudioEpisodeSummary;
      completed: number;
      total: number;
    }) => void;
    onScanComplete: (data: {
      elapsed_ms: number;
      completed: number;
      total: number;
      episodes?: StudioEpisodeSummary[];
      summary: BeforeAfterSummary;
    }) => void;
    onError?: () => void;
  },
): () => void {
  if (typeof EventSource === 'undefined') {
    return () => {};
  }
  const source = new EventSource(`/api/studio/sessions/${encodeURIComponent(sessionId)}/events`);
  source.addEventListener('sync', (evt) => {
    try {
      handlers.onSync?.(JSON.parse((evt as MessageEvent).data));
    } catch {
      // ignore malformed SSE chunk
    }
  });
  source.addEventListener('episode_update', (evt) => {
    try {
      handlers.onEpisodeUpdate(JSON.parse((evt as MessageEvent).data));
    } catch {
      // ignore malformed SSE chunk
    }
  });
  source.addEventListener('scan_complete', (evt) => {
    try {
      handlers.onScanComplete(JSON.parse((evt as MessageEvent).data));
    } catch {
      // ignore malformed SSE chunk
    }
    source.close();
  });
  source.onerror = () => {
    source.close();
    handlers.onError?.();
  };
  return () => source.close();
}
