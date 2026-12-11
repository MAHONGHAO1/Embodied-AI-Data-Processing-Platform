import { useMemo, useState } from 'react';
import { Check, CheckSquare, FolderGit2, Loader2, Search, Square } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { DatasetFormatKey, FsDiscoverItem, FsDiscoverResponse } from '../types';

const FORMAT_BADGE: Record<DatasetFormatKey, { label: string; variant: 'good' | 'accent' | 'warn' }> = {
  lerobot: { label: 'LeRobot', variant: 'good' },
  mcap: { label: 'MCAP', variant: 'warn' },
  hdf5: { label: 'HDF5', variant: 'accent' },
  rosbag: { label: 'ROS1', variant: 'warn' },
  rlds: { label: 'RLDS', variant: 'accent' },
};

const FORMAT_ORDER: DatasetFormatKey[] = ['lerobot', 'mcap', 'hdf5', 'rosbag', 'rlds'];

interface DatasetDiscoverViewProps {
  data: FsDiscoverResponse | null;
  loading: boolean;
  multiSelect: boolean;
  allowedFormats?: DatasetFormatKey[];
  selectedPaths: string[];
  onTogglePath: (path: string) => void;
  onReplaceSelected: (paths: string[]) => void;
  onPickSingle: (path: string) => void;
}

export function DatasetDiscoverView({
  data,
  loading,
  multiSelect,
  allowedFormats,
  selectedPaths,
  onTogglePath,
  onReplaceSelected,
  onPickSingle,
}: DatasetDiscoverViewProps) {
  const { t } = useI18n();
  const [keyword, setKeyword] = useState('');
  const [formatFilter, setFormatFilter] = useState<'all' | DatasetFormatKey>(
    allowedFormats && allowedFormats.length === 1 ? allowedFormats[0] : 'all',
  );

  const allowedSet = useMemo(
    () => (allowedFormats && allowedFormats.length > 0 ? new Set(allowedFormats) : null),
    [allowedFormats],
  );
  const selectedSet = useMemo(() => new Set(selectedPaths), [selectedPaths]);

  const filteredItems = useMemo(() => {
    const items = data?.items ?? [];
    const kw = keyword.trim().toLowerCase();
    return items.filter((item) => {
      if (formatFilter !== 'all' && item.format !== formatFilter) return false;
      if (kw && !item.rel_path.toLowerCase().includes(kw) && !item.name.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [data, formatFilter, keyword]);

  const selectableFiltered = useMemo(
    () => filteredItems.filter((item) => !allowedSet || allowedSet.has(item.format)),
    [filteredItems, allowedSet],
  );

  const handleSelectAllFiltered = () => {
    const merged = new Set(selectedPaths);
    for (const item of selectableFiltered) merged.add(item.path);
    onReplaceSelected(Array.from(merged));
  };

  const renderRow = (item: FsDiscoverItem) => {
    const allowed = !allowedSet || allowedSet.has(item.format);
    const checked = selectedSet.has(item.path);
    const badge = FORMAT_BADGE[item.format] ?? { label: item.format.toUpperCase(), variant: 'accent' as const };
    return (
      <button
        key={item.path}
        type="button"
        disabled={!allowed}
        onClick={() => {
          if (!allowed) return;
          if (multiSelect) {
            onTogglePath(item.path);
          } else {
            onPickSingle(item.path);
          }
        }}
        className={cn(
          'flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-colors',
          allowed ? 'cursor-pointer hover:bg-[var(--bg-elevated)]' : 'cursor-not-allowed opacity-55',
          checked && 'bg-indigo-500/10 ring-1 ring-inset ring-indigo-500/35',
        )}
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {multiSelect ? (
            checked ? (
              <CheckSquare className="h-3.5 w-3.5 shrink-0 text-indigo-500" />
            ) : (
              <Square className="h-3.5 w-3.5 shrink-0 text-[var(--fg-muted)]" />
            )
          ) : (
            <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-sky-400" />
          )}
          <Badge variant={badge.variant} className="shrink-0">
            {badge.label}
          </Badge>
          <span className="truncate font-mono text-[11px] text-[var(--fg-primary)]" title={item.path}>
            {item.rel_path === '.' ? item.name : item.rel_path}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {!allowed && (
            <span className="text-[10px] text-amber-500">
              {t('需先在批处理转 LeRobot', 'Convert in Batch first')}
            </span>
          )}
          {item.episode_count != null && (
            <span className="font-mono text-[10px] text-[var(--fg-muted)]">
              {item.episode_count} eps
            </span>
          )}
          {!multiSelect && allowed && <Check className="h-3.5 w-3.5 text-sky-400 opacity-60" />}
        </div>
      </button>
    );
  };

  return (
    <div className="space-y-2">
      {/* Minimal Filter Bar: Keyword + Format Pills + Select All/Clear */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[180px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--fg-muted)]" />
          <Input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder={t('按路径或名称关键词筛选…', 'Filter by path or name…')}
            aria-label={t('筛选发现的数据集', 'Filter discovered datasets')}
            className="h-7 pl-8 text-xs"
          />
        </div>
        {multiSelect && (
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="secondary"
              size="xs"
              disabled={selectableFiltered.length === 0}
              onClick={handleSelectAllFiltered}
            >
              {t(`全选 (${selectableFiltered.length})`, `Select All (${selectableFiltered.length})`)}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="xs"
              disabled={selectedPaths.length === 0}
              onClick={() => onReplaceSelected([])}
            >
              {t('清空', 'Clear')}
            </Button>
          </div>
        )}
      </div>

      {/* Format Filter Pills */}
      <div className="flex flex-wrap items-center gap-1">
        <button
          type="button"
          onClick={() => setFormatFilter('all')}
          className={cn(
            'rounded-md border px-2 py-0.5 text-[11px] transition-colors cursor-pointer',
            formatFilter === 'all'
              ? 'border-indigo-500/60 bg-indigo-500/15 font-medium text-[var(--fg-primary)]'
              : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
          )}
        >
          {t(`全部 (${data?.total ?? 0})`, `All (${data?.total ?? 0})`)}
        </button>
        {FORMAT_ORDER.map((fmt) => {
          const cnt = data?.counts_by_format?.[fmt] ?? 0;
          if (cnt === 0 && formatFilter !== fmt) return null;
          return (
            <button
              key={fmt}
              type="button"
              onClick={() => setFormatFilter(fmt)}
              className={cn(
                'rounded-md border px-2 py-0.5 text-[11px] transition-colors cursor-pointer',
                formatFilter === fmt
                  ? 'border-indigo-500/60 bg-indigo-500/15 font-medium text-[var(--fg-primary)]'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
              )}
            >
              {FORMAT_BADGE[fmt].label} ({cnt})
            </button>
          );
        })}
      </div>

      {/* Results List */}
      <div className="h-[248px] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1.5">
        {loading ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>{t('正在递归扫描全部子数据集…', 'Recursively scanning datasets…')}</span>
          </div>
        ) : filteredItems.length === 0 ? (
          <div className="flex h-full items-center justify-center text-xs text-[var(--fg-muted)]">
            {data && data.total > 0
              ? t('当前筛选条件下无匹配数据集，可切换格式或清空关键词', 'No datasets match current filter')
              : t('当前目录下未扫描到 LeRobot / MCAP / HDF5 / ROS1 / RLDS 数据集', 'No supported datasets discovered under this folder')}
          </div>
        ) : (
          <div className="space-y-0.5">
            {filteredItems.map(renderRow)}
            {data?.truncated && (
              <div className="px-2 py-1 text-center text-[11px] text-[var(--fg-muted)]">
                {t('已达单次扫描上限（300 个），请进入更深一层子目录精确扫描。', 'Reached 300-dataset scan cap; enter a deeper folder to narrow scope.')}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
