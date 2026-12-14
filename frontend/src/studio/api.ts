import type {
  AccelModeOption,
  BatchQueueJob,
  BatchTemplate,
  BeforeAfterSummary,
  CacheUsageSummary,
  CatalogAsset,
  CatalogResponse,
  DatasetInsights,
  DecisionState,
  DeepVisualScanResponse,
  DesktopShortcutResponse,
  ExportFormatOption,
  ExportProgressResponse,
  ExportResponse,
  FieldMapping,
  FsBrowseResponse,
  FsDiscoverResponse,
  MergeProbeResponse,
  MergeRunResponse,
  OpenDatasetResponse,
  OpenProgressResponse,
  RecentDatasetEntry,
  RobotProfileItem,
  SaveSidecarResponse,
  SmoothConfig,
  SpikeRepairEntry,
  StudioEpisodeDetail,
  StudioEpisodeSummary,
  StudioHealthResponse,
  StudioRecipe,
  StudioSessionSnapshot,
  StudioSettingsResponse,
  SubtaskSegment,
  Trajectory3DResponse,
  TransformSpec,
  VlmAutoSegmentResponse,
  VlmSearchResponse,
  VlmTestResponse,
  VlmTriageResponse,
} from './types';
import { translateBackendText } from './i18n_messages';

function getActiveApiLang(): 'zh' | 'en' {
  if (typeof window === 'undefined') return 'zh';
  try {
    const saved = window.localStorage.getItem('robodata-studio-lang');
    if (saved === 'en' || saved === 'zh') return saved;
    const nav = (window.navigator?.language || '').toLowerCase();
    if (nav && !nav.startsWith('zh')) return 'en';
  } catch {
    // ignore storage errors
  }
  return 'zh';
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const lang = getActiveApiLang();
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'Accept-Language': lang === 'en' ? 'en-US,en;q=0.9' : 'zh-CN,zh;q=0.9',
      ...(init?.headers ?? {}),
    },
  });
  const text = await res.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>;
    } catch {
      throw new Error(
        lang === 'en' ? `Server returned non-JSON response (${res.status})` : `接口返回非 JSON 响应 (${res.status})`,
      );
    }
  }
  if (!res.ok) {
    let detail = lang === 'en' ? `Request failed (${res.status})` : `请求失败 (${res.status})`;
    if (typeof data.detail === 'string') {
      detail = translateBackendText(data.detail, lang);
    } else if (Array.isArray(data.detail)) {
      const parts = data.detail
        .map((item) => {
          if (typeof item === 'string') return translateBackendText(item, lang);
          if (item && typeof item === 'object') {
            const rec = item as Record<string, unknown>;
            const loc = Array.isArray(rec.loc) ? rec.loc.filter((x) => x !== 'body').join('.') : '';
            const rawMsg = typeof rec.msg === 'string' ? rec.msg : JSON.stringify(rec);
            const msg = translateBackendText(rawMsg, lang);
            return loc ? `${loc}: ${msg}` : msg;
          }
          return '';
        })
        .filter(Boolean);
      if (parts.length) detail = parts.join(lang === 'en' ? '; ' : '；');
    }
    const apiErr = new Error(detail) as Error & { status?: number };
    apiErr.status = res.status;
    throw apiErr;
  }
  return data as unknown as T;
}

export function computePollDelayMs(attempt: number): number {
  const hidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
  if (hidden) return 3000;
  if (attempt < 4) return 500;
  if (attempt < 10) return 900;
  return 1500;
}

function sleepMs(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function waitAsyncOpenJob(jobId: string): Promise<OpenDatasetResponse> {
  const lang = getActiveApiLang();
  let attempt = 0;
  let consecutiveErrs = 0;
  while (true) {
    await sleepMs(computePollDelayMs(attempt));
    attempt += 1;
    try {
      const prog = await requestJson<OpenProgressResponse>('/api/studio/open-progress');
      consecutiveErrs = 0;
      if (prog.job_id && prog.job_id !== jobId) {
        throw new Error(lang === 'en' ? 'Dataset open was superseded by a newer request' : '打开任务已被新的请求覆盖');
      }
      if ((prog.status === 'ready' || prog.status === 'needs_mapping') && prog.result) {
        return prog.result;
      }
      if (prog.status === 'error') {
        const err = new Error(
          translateBackendText(prog.error || (lang === 'en' ? 'Failed to open dataset' : '打开数据集失败'), lang),
        ) as Error & { status?: number };
        err.status = prog.error_status ?? 422;
        throw err;
      }
    } catch (err) {
      if ((err as { status?: number } | null)?.status != null) throw err;
      consecutiveErrs += 1;
      if (consecutiveErrs >= 6) throw err;
    }
  }
}

async function waitAsyncExportJob(sessionId: string, jobId: string): Promise<ExportResponse> {
  const lang = getActiveApiLang();
  let attempt = 0;
  let consecutiveErrs = 0;
  while (true) {
    await sleepMs(computePollDelayMs(attempt));
    attempt += 1;
    try {
      const prog = await requestJson<ExportProgressResponse>(
        `/api/studio/sessions/${encodeURIComponent(sessionId)}/export-progress`,
      );
      consecutiveErrs = 0;
      if (prog.job_id && prog.job_id !== jobId) {
        throw new Error(lang === 'en' ? 'Export job was superseded' : '导出任务已被新任务替换');
      }
      if (prog.status === 'done' && prog.result) {
        return prog.result;
      }
      if (prog.status === 'cancelled') {
        const err = new Error(lang === 'en' ? 'Export cancelled' : '已取消导出') as Error & { cancelled?: boolean };
        err.cancelled = true;
        throw err;
      }
      if (prog.status === 'error') {
        const err = new Error(
          translateBackendText(prog.error || (lang === 'en' ? 'Export failed' : '导出失败'), lang),
        ) as Error & { status?: number };
        err.status = 422;
        throw err;
      }
    } catch (err) {
      if ((err as { status?: number; cancelled?: boolean } | null)?.status != null) throw err;
      if ((err as { cancelled?: boolean } | null)?.cancelled) throw err;
      consecutiveErrs += 1;
      if (consecutiveErrs >= 6) throw err;
    }
  }
}

export const studioApi = {
  health: (openToken?: string) =>
    requestJson<StudioHealthResponse>(
      openToken ? `/api/studio/health?open_token=${encodeURIComponent(openToken)}` : '/api/studio/health',
    ),

  getSettings: () => requestJson<StudioSettingsResponse>('/api/studio/settings'),

  robotProfiles: () => requestJson<{ profiles: RobotProfileItem[] }>('/api/studio/robot-profiles'),

  patchSettings: (payload: Record<string, unknown>) =>
    requestJson<StudioSettingsResponse>('/api/studio/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  clearCache: () =>
    requestJson<{ removed: string[]; freed_mb: number; cache: CacheUsageSummary }>('/api/studio/cache/clear', {
      method: 'POST',
    }),

  openFolder: (path: string) =>
    requestJson<{ ok: boolean; path: string; dry_run?: boolean }>('/api/studio/fs/open-folder', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),

  openProgress: () => requestJson<OpenProgressResponse>('/api/studio/open-progress'),

  browseFs: (path?: string, includeFiles = true) => {
    const params = new URLSearchParams();
    if (path && path.trim()) params.set('path', path.trim());
    params.set('include_files', includeFiles ? 'true' : 'false');
    return requestJson<FsBrowseResponse>(`/api/studio/fs/browse?${params.toString()}`);
  },

  discoverFs: (path: string, maxDepth = 4) => {
    const params = new URLSearchParams({ path: path.trim(), max_depth: String(maxDepth) });
    return requestJson<FsDiscoverResponse>(`/api/studio/fs/discover?${params.toString()}`);
  },

  recentDatasets: () => requestJson<{ items: RecentDatasetEntry[] }>('/api/studio/recent'),

  open: async (payload: {
    kind: 'local' | 'hf_repo' | 'demo';
    path?: string;
    hf_repo?: string;
    hf_revision?: string;
    max_episodes?: number;
    mapping?: FieldMapping;
    force_probe?: boolean;
  }): Promise<OpenDatasetResponse> => {
    const res = await requestJson<OpenDatasetResponse | { status: 'pending'; job_id: string }>('/api/studio/open', {
      method: 'POST',
      body: JSON.stringify({ ...payload, async_job: true }),
    });
    if (res && typeof res === 'object' && 'status' in res && res.status === 'pending' && 'job_id' in res) {
      return waitAsyncOpenJob(res.job_id);
    }
    return res as OpenDatasetResponse;
  },

  getSession: (sessionId: string) =>
    requestJson<StudioSessionSnapshot>(`/api/studio/sessions/${encodeURIComponent(sessionId)}`),

  insights: (sessionId: string) =>
    requestJson<DatasetInsights>(`/api/studio/sessions/${encodeURIComponent(sessionId)}/insights`),

  episode: (sessionId: string, episodeIndex: number) =>
    requestJson<StudioEpisodeDetail>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/episodes/${episodeIndex}`,
    ),

  deepVisualScan: (sessionId: string, episodeIndex: number, sampleFps = 2.0) =>
    requestJson<DeepVisualScanResponse>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/episodes/${episodeIndex}/deep-visual-scan`,
      {
        method: 'POST',
        body: JSON.stringify({ sample_fps: sampleFps }),
      },
    ),

  patchCuration: (
    sessionId: string,
    payload: {
      decisions?: Record<string, DecisionState>;
      trims?: Record<string, [number, number] | null>;
      task_overrides?: Record<string, string | null>;
      segments?: Record<string, SubtaskSegment[] | null>;
      spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
      lag_shifts?: Record<string, number | null>;
      smooth_configs?: Record<string, SmoothConfig | null>;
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
      action:
        | 'drop_below_score'
        | 'drop_hard_errors'
        | 'adopt_all_trims'
        | 'align_tail_mismatches'
        | 'repair_all_spikes'
        | 'adopt_lag_alignments'
        | 'smooth_high_jerk'
        | 'apply_diversity_dedup'
        | 'relabel_tasks'
        | 'reset_all';
      score_threshold?: number;
      task_text?: string;
      find_text?: string;
      replace_text?: string;
      episode_indices?: number[];
    },
  ) =>
    requestJson<{ affected: number; recipe: StudioRecipe; summary: BeforeAfterSummary }>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/batch-action`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  exportProgress: (sessionId: string) =>
    requestJson<ExportProgressResponse>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/export-progress`,
    ),

  cancelExport: (sessionId: string) =>
    requestJson<{ ok: boolean; cancelled: boolean; session_id: string; job_id?: string | null }>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/export-cancel`,
      { method: 'POST' },
    ),

  exportDataset: async (
    sessionId: string,
    payload: {
      output_dir?: string;
      export_format?: ExportFormatOption;
      mode: 'logical' | 'physical';
      subtask_mode?: 'split_episodes' | 'dense_task_index';
      min_frames?: number;
      skip_short?: boolean;
      val_ratio?: number;
      accel_mode?: AccelModeOption;
      video_preset?: 'ultrafast' | 'veryfast' | 'fast';
      video_crf?: number;
      transforms?: TransformSpec;
    },
  ): Promise<ExportResponse> => {
    const useAdvanced =
      (payload.export_format && payload.export_format !== 'lerobot_v3') ||
      Boolean(
        payload.transforms &&
          (payload.transforms.target_fps != null ||
            payload.transforms.resize_width != null ||
            payload.transforms.resize_height != null ||
            (payload.transforms.unit_convert && payload.transforms.unit_convert !== 'none') ||
            (payload.transforms.action_mode && payload.transforms.action_mode !== 'keep')),
      );
    const endpoint = useAdvanced
      ? `/api/studio/sessions/${encodeURIComponent(sessionId)}/export-advanced`
      : `/api/studio/sessions/${encodeURIComponent(sessionId)}/export`;
    const res = await requestJson<ExportResponse | { status: 'pending'; job_id: string }>(endpoint, {
      method: 'POST',
      body: JSON.stringify({ ...payload, async_job: true }),
    });
    if (res && typeof res === 'object' && 'status' in res && res.status === 'pending' && 'job_id' in res) {
      return waitAsyncExportJob(sessionId, res.job_id);
    }
    return res as ExportResponse;
  },

  getDefaultBatchTemplate: () =>
    requestJson<{ template: BatchTemplate }>('/api/studio/batch-queue/template-default'),

  validateBatchTemplate: (template: unknown) =>
    requestJson<{ template: BatchTemplate }>('/api/studio/batch-queue/template-validate', {
      method: 'POST',
      body: JSON.stringify({ template }),
    }),

  startBatchQueue: (payload: { sources: string[]; output_root?: string; template?: BatchTemplate }) =>
    requestJson<BatchQueueJob>('/api/studio/batch-queue/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listBatchQueue: () => requestJson<{ jobs: BatchQueueJob[] }>('/api/studio/batch-queue'),

  getBatchQueueJob: (jobId: string) =>
    requestJson<BatchQueueJob>(`/api/studio/batch-queue/${encodeURIComponent(jobId)}`),

  cancelBatchQueueJob: (jobId: string) =>
    requestJson<BatchQueueJob>(`/api/studio/batch-queue/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
    }),

  getTrajectory3D: (
    sessionId: string,
    episodeIndex: number,
    opts?: { source?: 'state' | 'action'; dims?: [number, number, number] },
  ) => {
    const qs = new URLSearchParams();
    if (opts?.source) qs.set('source', opts.source);
    if (opts?.dims) qs.set('dims', opts.dims.join(','));
    const q = qs.toString();
    return requestJson<Trajectory3DResponse>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/episodes/${episodeIndex}/trajectory3d${q ? `?${q}` : ''}`,
    );
  },

  colormapFrameUrl: (
    sessionId: string,
    episodeIndex: number,
    camera: string,
    frame: number,
    colormap: 'none' | 'turbo' | 'inferno' = 'turbo',
  ) =>
    `/api/studio/sessions/${encodeURIComponent(sessionId)}/episodes/${episodeIndex}/frame-colormap?camera=${encodeURIComponent(camera)}&frame=${Math.max(0, Math.round(frame))}&colormap=${colormap}`,

  scanCatalog: (payload: { root_path: string; max_depth?: number }) =>
    requestJson<CatalogResponse>('/api/studio/catalog/scan', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listCatalog: (params?: { q?: string; fmt?: string; kind?: string; tag?: string }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set('q', params.q);
    if (params?.fmt) qs.set('fmt', params.fmt);
    if (params?.kind) qs.set('kind', params.kind);
    if (params?.tag) qs.set('tag', params.tag);
    const q = qs.toString();
    return requestJson<CatalogResponse>(`/api/studio/catalog${q ? `?${q}` : ''}`);
  },

  updateCatalogTags: (assetId: string, tags: string[]) =>
    requestJson<CatalogAsset>(`/api/studio/catalog/${encodeURIComponent(assetId)}/tags`, {
      method: 'PATCH',
      body: JSON.stringify({ tags }),
    }),

  deleteCatalogAsset: (assetId: string) =>
    requestJson<{ removed: string; path: string }>(`/api/studio/catalog/${encodeURIComponent(assetId)}`, {
      method: 'DELETE',
    }),

  testVlm: () => requestJson<VlmTestResponse>('/api/studio/vlm/test', { method: 'POST' }),

  vlmTriage: (sessionId: string, episodeIndex: number, camera?: string) =>
    requestJson<VlmTriageResponse>(`/api/studio/sessions/${encodeURIComponent(sessionId)}/vlm/triage`, {
      method: 'POST',
      body: JSON.stringify({ episode_index: episodeIndex, camera }),
    }),

  vlmAutoSegment: (sessionId: string, episodeIndex: number, camera?: string) =>
    requestJson<VlmAutoSegmentResponse>(`/api/studio/sessions/${encodeURIComponent(sessionId)}/vlm/auto-segment`, {
      method: 'POST',
      body: JSON.stringify({ episode_index: episodeIndex, camera }),
    }),

  vlmSearch: (sessionId: string, query: string, limit = 20) =>
    requestJson<VlmSearchResponse>(`/api/studio/sessions/${encodeURIComponent(sessionId)}/vlm/search`, {
      method: 'POST',
      body: JSON.stringify({ query, limit }),
    }),

  probeMerge: (sources: string[]) =>
    requestJson<MergeProbeResponse>('/api/studio/merge/probe', {
      method: 'POST',
      body: JSON.stringify({ sources }),
    }),

  runMerge: (payload: {
    sources: string[];
    output_dir?: string;
    mode: 'safe_sharded' | 'reencode_h264';
    camera_remaps?: Record<string, Record<string, string>>;
    task_overrides?: Record<string, string>;
    min_frames?: number;
    skip_short?: boolean;
    val_ratio?: number;
    target_width?: number;
    target_height?: number;
  }) =>
    requestJson<MergeRunResponse>('/api/studio/merge/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  saveRecipeSidecar: (sessionId: string) =>
    requestJson<SaveSidecarResponse>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/recipe/save-sidecar`,
      { method: 'POST' },
    ),

  importRecipe: (sessionId: string, recipe: unknown) =>
    requestJson<StudioSessionSnapshot>(
      `/api/studio/sessions/${encodeURIComponent(sessionId)}/recipe/import`,
      {
        method: 'POST',
        body: JSON.stringify({ recipe }),
      },
    ),

  createDesktopShortcut: () =>
    requestJson<DesktopShortcutResponse>('/api/studio/desktop-shortcut', {
      method: 'POST',
    }),

  desktopHeartbeat: (payload: { client_id: string; event: 'ping' | 'closing' }) =>
    requestJson<{ ok: boolean; active_clients: number; desktop_app: boolean }>('/api/studio/desktop/heartbeat', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  desktopShutdown: (force = false) =>
    requestJson<{ ok: boolean; shutting_down: boolean }>('/api/studio/desktop/shutdown', {
      method: 'POST',
      body: JSON.stringify({ confirm: true, force }),
    }),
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
      episodes?: StudioEpisodeSummary[];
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
    } catch (err) {
      console.warn('[SSE] Malformed sync payload ignored:', err);
    }
  });
  source.addEventListener('episode_update', (evt) => {
    try {
      handlers.onEpisodeUpdate(JSON.parse((evt as MessageEvent).data));
    } catch (err) {
      console.warn('[SSE] Malformed episode_update payload ignored:', err);
    }
  });
  source.addEventListener('scan_complete', (evt) => {
    try {
      handlers.onScanComplete(JSON.parse((evt as MessageEvent).data));
    } catch (err) {
      console.warn('[SSE] Malformed scan_complete payload ignored:', err);
    }
    source.close();
  });
  source.onerror = () => {
    source.close();
    handlers.onError?.();
  };
  return () => source.close();
}
