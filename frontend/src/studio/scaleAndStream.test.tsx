import { QueryClient } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { makeMockSession, makeSyntheticEpisodes } from '../__tests__/testFixtures';
import { subscribeSessionEvents } from './api';
import { AnnotateDesktopPicker, AnnotateMobileStrip } from './components/AnnotateEpisodePicker';
import { EpisodeListRail } from './components/EpisodeListRail';
import { StepInspectEpisodeMatrix } from './components/StepInspectEpisodeMatrix';
import { buildInverseUndoEntry, mergeOptimisticRecipePatch, stripUndoEntryId } from './curationRecipeHelpers';
import { I18nProvider } from './i18n';
import { computeDatasetOverviewStats } from './quality';
import type { StudioSessionSnapshot } from './types';
import { useSessionStream } from './useSessionStream';

class FakeEventSource {
  static latest: FakeEventSource | null = null;
  url: string;
  closed = false;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, Array<(ev: MessageEvent) => void>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.latest = this;
  }

  addEventListener(type: string, cb: (ev: MessageEvent) => void) {
    const arr = this.listeners.get(type) ?? [];
    arr.push(cb);
    this.listeners.set(type, arr);
  }

  emit(type: string, payload: unknown) {
    const raw = typeof payload === 'string' ? payload : JSON.stringify(payload);
    for (const cb of this.listeners.get(type) ?? []) {
      cb({ data: raw } as MessageEvent);
    }
  }

  close() {
    this.closed = true;
  }
}

describe('5,000-Episode Virtualized UI & Batched SSE Streaming', () => {
  it('virtualizes StepInspectEpisodeMatrix on 5,000 episodes keeping mounted button count <= 300', () => {
    const eps5k = makeSyntheticEpisodes(5000);
    const session: StudioSessionSnapshot = {
      ...makeMockSession(),
      episodes: eps5k,
      summary: {
        ...makeMockSession().summary,
        episodes_before: 5000,
        episodes_after: 5000,
      },
    };
    const stats = computeDatasetOverviewStats(session);
    const onOpenReview = vi.fn();

    const { container } = render(
      <I18nProvider>
        <StepInspectEpisodeMatrix session={session} stats={stats} onOpenVideoReview={onOpenReview} />
      </I18nProvider>,
    );

    expect(screen.getByTestId('matrix-virtual-scroll')).toBeInTheDocument();
    const buttons = container.querySelectorAll('button');
    // 3 KPI buttons + virtualized rows (<= 14 rows * 12 cols = 168) -> strictly <= 300
    expect(buttons.length).toBeGreaterThan(10);
    expect(buttons.length).toBeLessThanOrEqual(300);

    fireEvent.click(screen.getByRole('button', { name: /#0/ }));
    expect(onOpenReview).toHaveBeenCalledWith('all', 0);
  });

  it('renders static grid directly when episode count <= 180', () => {
    const session = makeMockSession();
    const stats = computeDatasetOverviewStats(session);
    render(
      <I18nProvider>
        <StepInspectEpisodeMatrix session={session} stats={stats} onOpenVideoReview={vi.fn()} />
      </I18nProvider>,
    );
    expect(screen.queryByTestId('matrix-virtual-scroll')).not.toBeInTheDocument();
    expect(screen.getByText('#1')).toBeInTheDocument();
    expect(screen.getByText('#3')).toBeInTheDocument();
    expect(screen.getByText('#7')).toBeInTheDocument();
  });

  it('bounds EpisodeListRail DOM nodes and filters/sorts 5,000 episodes accurately in single pass', () => {
    const eps5k = makeSyntheticEpisodes(5000);
    const recipe = {
      ...makeMockSession().recipe,
      decisions: { '0': 'drop' as const, '1': 'keep' as const },
      trims: { '5': [10, 50] as [number, number] },
    };
    const filteredRef = { current: [] as number[] };
    const { container } = render(
      <I18nProvider>
        <EpisodeListRail
          episodes={eps5k}
          recipe={recipe}
          selectedIndex={0}
          onSelect={vi.fn()}
          onPrefetch={vi.fn()}
          onBatchAction={vi.fn()}
          onOpenRelabelClick={vi.fn()}
          filteredEpisodesRef={filteredRef}
        />
      </I18nProvider>,
    );

    expect(filteredRef.current.length).toBe(5000);
    // Worst-first puts score 55 error episodes before score 100 clean episodes
    expect(filteredRef.current[0]).toBe(0);
    expect(container.querySelectorAll('button').length).toBeLessThanOrEqual(60);

    // Filter kept -> only episode #1
    fireEvent.click(screen.getByRole('button', { name: '保留' }));
    expect(filteredRef.current).toEqual([1]);

    // Filter dropped -> only episode #0
    fireEvent.click(screen.getByRole('button', { name: '剔除' }));
    expect(filteredRef.current).toEqual([0]);

    // Sort by index on All
    fireEvent.click(screen.getByRole('button', { name: /全部 5000/ }));
    fireEvent.click(screen.getByTitle('切换排序方式'));
    expect(filteredRef.current.slice(0, 4)).toEqual([0, 1, 2, 3]);
  });

  it('caps AnnotateMobileStrip to 60 pills and virtualizes AnnotateDesktopPicker on 5,000 episodes', () => {
    const eps5k = makeSyntheticEpisodes(5000);
    const { container } = render(
      <I18nProvider>
        <div>
          <AnnotateMobileStrip
            keptEpisodes={eps5k}
            selectedEp={2500}
            allSegments={{ '2500': [{ start: 0, end: 29, task: 'reach' }] }}
            onSelectEpisode={vi.fn()}
          />
          <AnnotateDesktopPicker
            keptEpisodes={eps5k}
            selectedEp={2500}
            taskOverrides={{ '0': 'Custom prompt' }}
            allSegments={{ '0': [{ start: 0, end: 20, task: 'grasp' }] }}
            onSelectEpisode={vi.fn()}
            onPrefetchEpisode={vi.fn()}
          />
        </div>
      </I18nProvider>,
    );

    // 60 mobile pills + ~22 virtualized desktop buttons -> strictly <= 120 buttons total
    expect(container.querySelectorAll('button').length).toBeLessThanOrEqual(120);
    expect(screen.getByText('#2500')).toBeInTheDocument();
  });

  it('merges batched episode_update SSE payloads, syncs React Query cache, and preserves local recipe on complete', () => {
    const prevES = globalThis.EventSource;
    vi.stubGlobal('EventSource', FakeEventSource);
    try {
      const qc = new QueryClient();
      const base = makeMockSession();
      base.deep_scan = { status: 'running', completed: 0, total: 3, elapsed_ms: null };
      qc.setQueryData(['studio-ep', base.session_id, 1], { episode_index: 1, score: 65 });
      qc.setQueryData(['studio-ep', base.session_id, 3], { episode_index: 3, score: 78 });

      const { result } = renderHook(() => {
        const [sess, setSess] = useState<StudioSessionSnapshot | null>(base);
        useSessionStream(sess, setSess, qc);
        return { sess, setSess };
      });

      const es = FakeEventSource.latest!;
      expect(es).toBeTruthy();

      // Emit a batched episode_update carrying 2 updated episodes at once
      act(() => {
        es.emit('episode_update', {
          episode: { ...base.episodes[1], score: 91 },
          episodes: [
            { ...base.episodes[0], score: 88, deep_scanned: true },
            { ...base.episodes[1], score: 91, deep_scanned: true },
          ],
          completed: 2,
          total: 3,
        });
      });

      expect(result.current.sess?.deep_scan.completed).toBe(2);
      expect(result.current.sess?.episodes.find((e) => e.episode_index === 1)?.score).toBe(88);
      expect(result.current.sess?.episodes.find((e) => e.episode_index === 3)?.score).toBe(91);
      expect((qc.getQueryData(['studio-ep', base.session_id, 1]) as { score: number }).score).toBe(88);

      // Ignore malformed JSON gracefully without crashing
      const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
      act(() => {
        es.emit('episode_update', '{broken-json');
        es.emit('sync', {
          completed: 3,
          total: 3,
          episodes: base.episodes,
          summary: base.summary,
        });
        es.emit('scan_complete', {
          elapsed_ms: 95.4,
          completed: 3,
          total: 3,
          episodes: base.episodes,
          summary: base.summary,
        });
      });
      warnSpy.mockRestore();

      expect(result.current.sess?.deep_scan.status).toBe('completed');
      expect(es.closed).toBe(true);
    } finally {
      vi.stubGlobal('EventSource', prevES);
    }
  });

  it('subscribeSessionEvents triggers onError cleanly when EventSource fails', () => {
    const prevES = globalThis.EventSource;
    vi.stubGlobal('EventSource', FakeEventSource);
    try {
      const onError = vi.fn();
      const unsub = subscribeSessionEvents('sess-err', {
        onEpisodeUpdate: vi.fn(),
        onScanComplete: vi.fn(),
        onError,
      });
      FakeEventSource.latest?.onerror?.();
      expect(onError).toHaveBeenCalledTimes(1);
      expect(FakeEventSource.latest?.closed).toBe(true);
      unsub();
    } finally {
      vi.stubGlobal('EventSource', prevES);
    }
  });

  it('builds exact inverse undo entries and merges/clears optimistic recipe fields without clobbering', () => {
    const initial = makeMockSession().recipe;
    const patched = mergeOptimisticRecipePatch(initial, {
      decisions: { '1': 'drop', '3': 'keep' },
      trims: { '3': [10, 80] },
      task_overrides: { '3': 'Place block' },
      segments: { '3': [{ start: 10, end: 40, task: 'pick' }] },
      spike_repairs: { '1': [{ column: 'action', frame: 42, dims: [2], max_delta: 5.0 }] },
      lag_shifts: { '7': 3 },
      smooth_configs: { '7': { window: 7, polyorder: 2, columns: ['action'] } },
    });

    expect(patched.decisions['1']).toBe('drop');
    expect(patched.trims['3']).toEqual([10, 80]);
    expect(patched.lag_shifts?.['7']).toBe(3);

    const inv = buildInverseUndoEntry(
      {
        decisions: { '1': 'keep' },
        trims: { '3': null },
        task_overrides: { '3': null },
        segments: { '3': null },
        spike_repairs: { '1': null },
        lag_shifts: { '7': null },
        smooth_configs: { '7': null },
      },
      patched,
      42,
    );
    expect(inv.id).toBe(42);
    expect(inv.decisions?.['1']).toBe('drop');
    expect(inv.trims?.['3']).toEqual([10, 80]);

    const cleared = mergeOptimisticRecipePatch(patched, {
      decisions: { '1': 'unreviewed' },
      trims: { '3': null },
      task_overrides: { '3': null },
      segments: { '3': [] },
      spike_repairs: { '1': [] },
      lag_shifts: { '7': 0 },
      smooth_configs: { '7': null },
    });
    expect(cleared.decisions['1']).toBeUndefined();
    expect(cleared.trims['3']).toBeUndefined();
    expect(cleared.lag_shifts?.['7']).toBeUndefined();
    expect(stripUndoEntryId(inv)).not.toHaveProperty('id');
  });
});
