import { useEffect, useRef, useState } from 'react';
import {
  Database,
  ExternalLink,
  FolderSearch,
  GitBranch,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { CatalogResponse } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface AssetLibraryModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenDatasetPath: (path: string) => void;
}

export function AssetLibraryModal({
  open,
  onOpenChange,
  onOpenDatasetPath,
}: AssetLibraryModalProps) {
  const { t } = useI18n();
  const [scanPath, setScanPath] = useState('');
  const [query, setQuery] = useState('');
  const [kindFilter, setKindFilter] = useState<'' | 'raw' | 'curated'>('');
  const [data, setData] = useState<CatalogResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [browseOpen, setBrowseOpen] = useState(false);
  const [error, setError] = useState('');
  const reqSeqRef = useRef(0);

  const refresh = async (opts?: { q?: string; kind?: string }) => {
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError('');
    try {
      const res = await studioApi.listCatalog({
        q: opts?.q ?? query,
        kind: opts?.kind ?? kindFilter,
      });
      if (seq === reqSeqRef.current) setData(res);
    } catch (err) {
      if (seq === reqSeqRef.current) {
        setError(err instanceof Error ? err.message : t('加载资产库失败', 'Failed to load catalog'));
      }
    } finally {
      if (seq === reqSeqRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setKindFilter('');
    void refresh({ q: '', kind: '' });
  }, [open]);

  // Debounce search query changes to avoid flooding /api/studio/catalog
  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      void refresh({ q: query, kind: kindFilter });
    }, 200);
    return () => window.clearTimeout(timer);
  }, [query, kindFilter, open]);

  const handleScan = async (target?: string) => {
    const p = (target ?? scanPath).trim();
    if (!p) return;
    setScanning(true);
    setError('');
    try {
      await studioApi.scanCatalog({ root_path: p, max_depth: 3 });
      await refresh({ q: query, kind: kindFilter });
    } catch (err) {
      setError(err instanceof Error ? err.message : t('扫描目录失败', 'Scan failed'));
    } finally {
      setScanning(false);
    }
  };

  const handleRemove = async (assetId: string) => {
    try {
      await studioApi.deleteCatalogAsset(assetId);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : t('移除索引失败', 'Remove failed'));
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-4xl max-h-[88vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-base">
              <Database className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
              <span>{t('多数据集资产库 & 数据血缘追踪', 'Dataset Asset Library & Data Lineage')}</span>
            </DialogTitle>
          </DialogHeader>

          <div className="space-y-3 text-xs">
            {/* Scan Root Bar */}
            <div className="flex flex-wrap gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
              <Input
                value={scanPath}
                onChange={(e) => setScanPath(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void handleScan()}
                placeholder={t('输入本地盘或 NAS 共享目录路径一键扫描建库', 'Enter local or NAS root directory to scan & index')}
                className="h-8 flex-1 min-w-[220px] text-xs"
              />
              <Button type="button" variant="outline" size="sm" onClick={() => setBrowseOpen(true)}>
                <FolderSearch className="h-3.5 w-3.5" />
                <span>{t('浏览', 'Browse')}</span>
              </Button>
              <Button type="button" variant="default" size="sm" disabled={scanning || !scanPath.trim()} onClick={() => void handleScan()}>
                {scanning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                <span>{t('扫描建库', 'Scan')}</span>
              </Button>
            </div>

            {/* Stats KPI Strip */}
            {data && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('已索引数据集', 'Indexed Datasets')}</div>
                  <div className="mt-0.5 font-mono text-base font-bold">{data.stats.total_assets}</div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('原始 / 已清洗', 'Raw / Curated')}</div>
                  <div className="mt-0.5 font-mono text-base font-bold">
                    {data.stats.raw_count} / <span className="text-[var(--ok)]">{data.stats.curated_count}</span>
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('总轨迹数', 'Total Episodes')}</div>
                  <div className="mt-0.5 font-mono text-base font-bold">{data.stats.total_episodes}</div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
                  <div className="text-[10px] text-[var(--fg-muted)]">{t('磁盘总占用', 'Total Disk')}</div>
                  <div className="mt-0.5 font-mono text-base font-bold">{data.stats.total_disk_mb} MB</div>
                </div>
              </div>
            )}

            {/* Filter & Search Bar */}
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative flex-1 min-w-[180px]">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--fg-muted)]" />
                <Input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={t('按名称、路径、机器人型号或标签搜索…', 'Search by name, path, robot, or tag…')}
                  className="h-8 pl-8 text-xs"
                />
              </div>
              <div className="flex gap-1">
                {([
                  ['', t('全部', 'All')],
                  ['raw', t('原始数据', 'Raw')],
                  ['curated', t('已清洗成品', 'Curated')],
                ] as const).map(([val, label]) => (
                  <button
                    key={val}
                    type="button"
                    onClick={() => setKindFilter(val)}
                    className={cn(
                      'rounded-md border px-2.5 py-1 text-[11px] font-medium cursor-pointer',
                      kindFilter === val
                        ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/20 dark:text-indigo-200'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {error && (
              <div role="alert" className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-[var(--danger)]">
                {error}
              </div>
            )}

            {/* Asset Cards with Lineage */}
            <div className="max-h-[42vh] overflow-y-auto space-y-2">
              {loading && !data ? (
                <div className="flex items-center justify-center py-8 text-[var(--fg-muted)]">
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                  <span>{t('加载资产列表…', 'Loading catalog…')}</span>
                </div>
              ) : !data || data.assets.length === 0 ? (
                <div className="rounded-lg border border-dashed border-[var(--border-subtle)] py-10 text-center text-[var(--fg-muted)]">
                  {t('暂无已索引数据集，请在上方选择本地或 NAS 目录点击「扫描建库」。', 'No indexed datasets yet. Scan a local or NAS folder above.')}
                </div>
              ) : (
                data.assets.map((asset) => (
                  <div
                    key={asset.asset_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-semibold text-[var(--fg-primary)]">{asset.name}</span>
                        <span className="rounded bg-[var(--bg-panel)] border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px]">
                          {asset.format}
                        </span>
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[10px] font-medium',
                            asset.kind === 'curated'
                              ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                              : 'bg-slate-500/15 text-[var(--fg-secondary)]',
                          )}
                        >
                          {asset.kind === 'curated' ? t('已清洗', 'Curated') : t('原始', 'Raw')}
                        </span>
                        {asset.avg_score != null && (
                          <span className="font-mono text-[10px] text-[var(--ok)]">
                            {asset.avg_score_before != null ? `${asset.avg_score_before}→` : ''}
                            {asset.avg_score}分
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-[10px] text-[var(--fg-muted)] truncate">{asset.path}</div>
                      <div className="flex flex-wrap items-center gap-2 text-[10px] text-[var(--fg-secondary)]">
                        <span>{asset.episodes} eps · {asset.frames}f · {asset.disk_mb} MB</span>
                        {asset.parent_name && (
                          <span className="inline-flex items-center gap-1 text-indigo-600 dark:text-indigo-400">
                            <GitBranch className="h-3 w-3" />
                            <span>{t(`源自：${asset.parent_name}`, `From: ${asset.parent_name}`)}</span>
                          </span>
                        )}
                        {asset.children_ids.length > 0 && (
                          <span className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
                            <GitBranch className="h-3 w-3" />
                            <span>{t(`衍生 ${asset.children_ids.length} 份清洗版`, `${asset.children_ids.length} curated child(ren)`)}</span>
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button
                        type="button"
                        variant="default"
                        size="xs"
                        onClick={() => {
                          onOpenChange(false);
                          onOpenDatasetPath(asset.path);
                        }}
                      >
                        <ExternalLink className="h-3 w-3" />
                        <span>{t('打开', 'Open')}</span>
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        onClick={() => void handleRemove(asset.asset_id)}
                        title={t('仅从资产索引移除（不删除磁盘文件）', 'Remove from catalog index only (files preserved)')}
                      >
                        <Trash2 className="h-3 w-3 text-[var(--fg-muted)] hover:text-[var(--danger)]" />
                      </Button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <DirectoryBrowserModal
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        mode="open"
        title={t('选择要扫描建库的本地/NAS 目录', 'Select Local/NAS Root to Scan')}
        onSelect={(p) => {
          setScanPath(p);
          void handleScan(p);
        }}
      />
    </>
  );
}
