import { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  AlertTriangle,
  ArrowDownUp,
  CheckCircle2,
  Layers,
  RotateCcw,
  Scissors,
  Tags,
  Trash2,
  XCircle,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import { getEffectiveEpisodeStatus, getPlainRuleLabel } from '../quality';
import type { DecisionState, StudioEpisodeSummary, StudioRecipe } from '../types';

export type FilterMode = 'all' | 'issues' | 'low' | 'kept' | 'dropped' | 'unreviewed';
export type SortMode = 'bad_first' | 'index';

interface EpisodeListRailProps {
  episodes: StudioEpisodeSummary[];
  recipe: StudioRecipe;
  selectedIndex: number;
  onSelect: (episodeIndex: number) => void;
  onPrefetch: (episodeIndex: number) => void;
  onBatchAction: (action: 'drop_below_score' | 'drop_hard_errors' | 'adopt_all_trims' | 'reset_all', threshold?: number) => void;
  onOpenRelabelClick: () => void;
  busyBatch?: boolean;
  filteredEpisodesRef?: React.MutableRefObject<number[]>;
}

export function EpisodeListRail({
  episodes,
  recipe,
  selectedIndex,
  onSelect,
  onPrefetch,
  onBatchAction,
  onOpenRelabelClick,
  busyBatch = false,
  filteredEpisodesRef,
}: EpisodeListRailProps) {
  const { lang, t } = useI18n();
  const [filter, setFilter] = useState<FilterMode>('all');
  const [sortMode, setSortMode] = useState<SortMode>('bad_first');
  const [confirmResetAll, setConfirmResetAll] = useState(false);
  const scrollParentRef = useRef<HTMLDivElement>(null);

  const { visibleEpisodes, effByEp } = useMemo(() => {
    const decisions = recipe.decisions || {};
    const effMap = new Map<number, ReturnType<typeof getEffectiveEpisodeStatus>>();
    const decorated: Array<{
      ep: StudioEpisodeSummary;
      eff: ReturnType<typeof getEffectiveEpisodeStatus>;
    }> = [];
    for (const ep of episodes) {
      const dec: DecisionState = decisions[String(ep.episode_index)] ?? 'unreviewed';
      const eff = getEffectiveEpisodeStatus(ep, recipe);
      effMap.set(ep.episode_index, eff);
      let keep = true;
      if (filter === 'issues') keep = ep.issues.length > 0 && eff.grade !== 'good';
      else if (filter === 'low') keep = eff.score < 80;
      else if (filter === 'kept') keep = dec === 'keep';
      else if (filter === 'dropped') keep = dec === 'drop';
      else if (filter === 'unreviewed') keep = dec === 'unreviewed';
      if (keep) decorated.push({ ep, eff });
    }
    if (sortMode === 'index') {
      decorated.sort((a, b) => a.ep.episode_index - b.ep.episode_index);
    } else {
      const rank = { error: 0, warn: 1, good: 2 };
      decorated.sort(
        (a, b) =>
          rank[a.eff.grade] - rank[b.eff.grade] ||
          a.eff.score - b.eff.score ||
          a.ep.episode_index - b.ep.episode_index,
      );
    }
    return { visibleEpisodes: decorated.map((d) => d.ep), effByEp: effMap };
  }, [episodes, recipe, filter, sortMode]);

  if (filteredEpisodesRef) {
    filteredEpisodesRef.current = visibleEpisodes.map((e) => e.episode_index);
  }

  const virtualizer = useVirtualizer({
    count: visibleEpisodes.length,
    getScrollElement: () => scrollParentRef.current,
    estimateSize: () => 68,
    overscan: 8,
    initialRect: { width: 280, height: 540 },
  });

  useEffect(() => {
    if (!scrollParentRef.current || scrollParentRef.current.clientHeight <= 0) return;
    const idx = visibleEpisodes.findIndex((e) => e.episode_index === selectedIndex);
    if (idx >= 0) virtualizer.scrollToIndex(idx, { align: 'auto' });
  }, [selectedIndex, visibleEpisodes, virtualizer]);

  const issueCount = useMemo(
    () => episodes.filter((e) => getEffectiveEpisodeStatus(e, recipe).grade !== 'good').length,
    [episodes, recipe],
  );
  const hasAnyEdits =
    Object.keys(recipe.decisions || {}).length > 0 ||
    Object.keys(recipe.trims || {}).length > 0 ||
    Object.keys(recipe.task_overrides || {}).length > 0 ||
    Object.keys(recipe.segments || {}).length > 0 ||
    Object.keys(recipe.spike_repairs || {}).length > 0 ||
    Object.keys(recipe.lag_shifts || {}).length > 0 ||
    Object.keys(recipe.smooth_configs || {}).length > 0;

  useEffect(() => {
    if (!hasAnyEdits) setConfirmResetAll(false);
  }, [hasAnyEdits]);
  const suggestTrimCount = useMemo(
    () => episodes.filter((e) => e.metrics.suggested_trim_in !== null && e.metrics.suggested_trim_out !== null).length,
    [episodes],
  );

  return (
    <aside className="flex h-full w-[280px] shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-panel)]">
      {/* Filter & Sort Controls */}
      <div className="space-y-2 border-b border-[var(--border-subtle)] p-2.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
            {t(`轨迹列表 (${visibleEpisodes.length}/${episodes.length})`, `Episodes (${visibleEpisodes.length}/${episodes.length})`)}
          </span>
          <Button
            variant="ghost"
            size="xs"
            onClick={() => setSortMode((m) => (m === 'bad_first' ? 'index' : 'bad_first'))}
            title={t('切换排序方式', 'Toggle sort order')}
          >
            <ArrowDownUp className="h-3 w-3" />
            <span>{sortMode === 'bad_first' ? t('烂片置顶', 'Worst First') : t('编号正序', 'By Index')}</span>
          </Button>
        </div>

        <div className="flex flex-wrap gap-1">
          {(
            [
              ['all', t(`全部 ${episodes.length}`, `All ${episodes.length}`)],
              ['issues', t(`异常 ${issueCount}`, `Issues ${issueCount}`)],
              ['low', t('<80分', '<80')],
              ['kept', t('保留', 'Kept')],
              ['dropped', t('剔除', 'Dropped')],
            ] as Array<[FilterMode, string]>
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setFilter(key)}
              className={cn(
                'rounded px-2 py-0.5 text-[11px] transition-colors cursor-pointer',
                filter === key
                  ? 'bg-sky-500/20 text-sky-400 font-medium border border-sky-500/35'
                  : 'bg-[var(--bg-muted)] text-[var(--fg-secondary)] hover:text-[var(--fg-primary)] border border-transparent',
              )}
            >
              {label}
            </button>
          ))}
        </div>

        {/* One-Click Batch Actions */}
        <div className="grid grid-cols-2 gap-1.5 pt-0.5">
          <Button
            variant="danger"
            size="xs"
            disabled={busyBatch}
            onClick={() => onBatchAction('drop_below_score', 70)}
            title={t('一键将所有质量分低于 70 的轨迹标为剔除', 'Mark all episodes with score below 70 as dropped')}
          >
            <Trash2 className="h-3 w-3" />
            <span>{t('剔除 <70 分', 'Drop <70')}</span>
          </Button>
          <Button
            variant="warning"
            size="xs"
            disabled={busyBatch || suggestTrimCount === 0}
            onClick={() => onBatchAction('adopt_all_trims')}
            title={t('对所有检测到首尾静止死区的未剔除轨迹一键应用自动裁剪', 'Auto-trim head/tail idle dead zones on all kept episodes')}
          >
            <Scissors className="h-3 w-3" />
            <span>{t(`全集掐头去尾 (${suggestTrimCount})`, `Auto-Trim All (${suggestTrimCount})`)}</span>
          </Button>
          <Button
            variant="secondary"
            size="xs"
            disabled={busyBatch}
            onClick={onOpenRelabelClick}
            className="col-span-2"
            title={t('批量统一修改或查找替换任务语言指令', 'Batch overwrite or find-and-replace task instructions')}
          >
            <Tags className="h-3 w-3 text-sky-400" />
            <span>{t('批量改任务指令', 'Batch Relabel Tasks')}</span>
          </Button>
        </div>
      </div>

      {/* Virtualized Episode List */}
      <div ref={scrollParentRef} className="flex-1 overflow-y-auto px-1.5 py-1.5">
        {visibleEpisodes.length === 0 ? (
          <div className="flex h-32 items-center justify-center text-xs text-[var(--fg-muted)]">
            {t('当前筛选条件下无轨迹', 'No episodes match current filter')}
          </div>
        ) : (
          <div
            style={{
              height: `${virtualizer.getTotalSize()}px`,
              width: '100%',
              position: 'relative',
            }}
          >
            {virtualizer.getVirtualItems().map((vRow) => {
              const ep = visibleEpisodes[vRow.index];
              const isSelected = ep.episode_index === selectedIndex;
              const decision = recipe.decisions?.[String(ep.episode_index)] ?? 'unreviewed';
              const trim = recipe.trims?.[String(ep.episode_index)];
              const segs = recipe.segments?.[String(ep.episode_index)];
              const eff = effByEp.get(ep.episode_index) ?? getEffectiveEpisodeStatus(ep, recipe);
              const primaryIssue = ep.issues.find((i) => i.severity !== 'info');

              return (
                <div
                  key={ep.episode_index}
                  style={{
                    position: 'absolute',
                    top: 0,
                    left: 0,
                    width: '100%',
                    height: `${vRow.size}px`,
                    transform: `translateY(${vRow.start}px)`,
                  }}
                  className="pb-1"
                >
                  <button
                    type="button"
                    onClick={() => onSelect(ep.episode_index)}
                    onMouseEnter={() => onPrefetch(ep.episode_index)}
                    className={cn(
                      'flex h-full w-full flex-col justify-between rounded-lg border px-2.5 py-1.5 text-left transition-all cursor-pointer',
                      isSelected
                        ? 'border-sky-500/60 bg-sky-500/10 shadow-xs'
                        : 'border-transparent bg-[var(--bg-elevated)]/60 hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]',
                      decision === 'drop' && 'opacity-55',
                    )}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="font-mono text-xs font-semibold text-[var(--fg-primary)]">
                          #{String(ep.episode_index).padStart(3, '0')}
                        </span>
                        {decision === 'keep' && (
                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ok)] shrink-0" aria-label={t('已保留', 'Kept')} />
                        )}
                        {decision === 'drop' && (
                          <XCircle className="h-3.5 w-3.5 text-[var(--danger)] shrink-0" aria-label={t('已剔除', 'Dropped')} />
                        )}
                        {segs && segs.length > 0 ? (
                          <span className="inline-flex items-center gap-0.5 rounded bg-sky-500/15 px-1 py-0.5 text-[10px] font-mono text-sky-400">
                            <Layers className="h-2.5 w-2.5" />
                            {t(`${segs.length}段`, `${segs.length} seg`)}
                          </span>
                        ) : trim ? (
                          <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1 py-0.5 text-[10px] font-mono text-amber-400">
                            <Scissors className="h-2.5 w-2.5" />
                            {trim[1] - trim[0] + 1}f
                          </span>
                        ) : null}
                      </div>

                      <Badge variant={eff.grade === 'error' ? 'error' : eff.grade === 'warn' ? 'warn' : 'good'}>
                        <span className="font-mono">{eff.score}</span>
                      </Badge>
                    </div>

                    <div className="flex items-center justify-between gap-2 text-[11px]">
                      <span className="truncate text-[var(--fg-secondary)]">
                        {primaryIssue ? (
                          <span className="inline-flex items-center gap-1">
                            <AlertTriangle
                              className={cn(
                                'h-3 w-3 shrink-0',
                                primaryIssue.severity === 'error' ? 'text-[var(--danger)]' : 'text-[var(--warn)]',
                              )}
                            />
                            <span className="truncate">
                              {getPlainRuleLabel(primaryIssue.rule, translateBackendText(primaryIssue.label, lang), lang)}
                            </span>
                          </span>
                        ) : (
                          <span className="text-[var(--ok)]">{t('信号平滑正常', 'Smooth & healthy')}</span>
                        )}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] text-[var(--fg-muted)]">
                        {ep.row_count}f · {ep.duration_s.toFixed(1)}s
                      </span>
                    </div>
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Reset footer */}
      {hasAnyEdits && (
        <div className="border-t border-[var(--border-subtle)] p-2 space-y-1.5">
          {confirmResetAll ? (
            <div role="alertdialog" aria-label={t('确认重置全部标记', 'Confirm reset all marks')} className="space-y-1.5 rounded-md border border-amber-500/40 bg-[var(--warn-soft)] p-2 text-[11px]">
              <div className="text-[var(--fg-primary)]">
                {t('确定清空全部筛片与裁剪标记？（不可撤销）', 'Reset all curation & trim marks? (Not undoable)')}
              </div>
              <div className="flex items-center justify-end gap-1.5">
                <Button type="button" variant="outline" size="xs" onClick={() => setConfirmResetAll(false)}>
                  {t('取消', 'Cancel')}
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  size="xs"
                  data-testid="rail-confirm-reset-all-btn"
                  disabled={busyBatch}
                  onClick={() => {
                    setConfirmResetAll(false);
                    onBatchAction('reset_all');
                  }}
                >
                  {t('确认重置', 'Confirm Reset')}
                </Button>
              </div>
            </div>
          ) : (
            <Button
              variant="ghost"
              size="xs"
              className="w-full justify-center text-[var(--fg-muted)]"
              disabled={busyBatch}
              onClick={() => setConfirmResetAll(true)}
            >
              <RotateCcw className="h-3 w-3" />
              <span>{t('重置全部筛选与裁剪标记', 'Reset All Curation & Trim Marks')}</span>
            </Button>
          )}
        </div>
      )}
    </aside>
  );
}
