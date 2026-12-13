import { useEffect, useRef, useState } from 'react';
import {
  Database,
  ExternalLink,
  FolderSearch,
  GitBranch,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { CatalogAsset, CatalogResponse } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface AssetLibraryModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  browseEnabled?: boolean;
  onOpenDatasetPath: (path: string) => void;
}

export function AssetLibraryModal({
  open,
  onOpenChange,
  browseEnabled = true,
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
  const [editingTagAssetId, setEditingTagAssetId] = useState<string | null>(null);
  const [newTagText, setNewTagText] = useState('');
  const [mutatingAssetId, setMutatingAssetId] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const reqSeqRef = useRef(0);
  const didInitOpenRef = useRef(false);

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
    if (!open) {
      didInitOpenRef.current = false;
      return;
    }
    setQuery('');
    setKindFilter('');
    setNotice('');
    setEditingTagAssetId(null);
    setNewTagText('');
    didInitOpenRef.current = true;
    void refresh({ q: '', kind: '' });
  }, [open]);

  // Debounce subsequent search/filter changes (skip the initial open reset)
  useEffect(() => {
    if (!open) return;
    if (didInitOpenRef.current && query === '' && kindFilter === '') {
      didInitOpenRef.current = false;
      return;
    }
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
    setNotice('');
    try {
      const scanned = await studioApi.scanCatalog({ root_path: p, max_depth: 3 });
      const found = scanned.discovered_count ?? 0;
      setNotice(
        found > 0
          ? t(`扫描完成：共发现 ${found} 个数据集并写入索引`, `Scan complete: indexed ${found} dataset(s)`)
          : t('扫描完成：该目录下未发现受支持的数据集', 'Scan complete: no supported datasets found'),
      );
      await refresh({ q: query, kind: kindFilter });
    } catch (err) {
      setError(err instanceof Error ? err.message : t('扫描目录失败', 'Scan failed'));
    } finally {
      setScanning(false);
    }
  };

  const handleUpdateTags = async (asset: CatalogAsset, nextTags: string[]) => {
    if (mutatingAssetId) return;
    setMutatingAssetId(asset.asset_id);
    setError('');
    try {
      const updated = await studioApi.updateCatalogTags(asset.asset_id, nextTags);
      setData((prev) =>
        prev
          ? { ...prev, assets: prev.assets.map((a) => (a.asset_id === asset.asset_id ? { ...a, tags: updated.tags } : a)) }
          : prev,
      );
      setEditingTagAssetId(null);
      setNewTagText('');
    } catch (err) {
      setError(err instanceof Error ? err.message : t('更新标签失败', 'Failed to update tags'));
    } finally {
      setMutatingAssetId(null);
    }
  };

  const handleRemove = async (assetId: string) => {
    if (mutatingAssetId) return;
    setMutatingAssetId(assetId);
    setError('');
    try {
      await studioApi.deleteCatalogAsset(assetId);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : t('移除索引失败', 'Remove failed'));
    } finally {
      setMutatingAssetId(null);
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
            <DialogDescription className="sr-only">
              {t('扫描本地或 NAS 数据集、管理标签并追踪清洗血缘', 'Scan local or NAS datasets, edit tags, and trace curation lineage')}
            </DialogDescription>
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
              <Button type="button" variant="outline" size="sm" disabled={!browseEnabled} onClick={() => setBrowseOpen(true)}>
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
            {notice && (
              <div className="rounded-md border border-emerald-500/35 bg-[var(--ok-soft)] px-3 py-2 text-[var(--ok)]">
                {notice}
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
                            {t(`${asset.avg_score}分`, `${asset.avg_score}/100`)}
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-[10px] text-[var(--fg-muted)] truncate">{asset.path}</div>
                      <div className="flex flex-wrap items-center gap-2 text-[10px] text-[var(--fg-secondary)]">
                        <span>{asset.episodes} eps · {asset.frames}f · {asset.disk_mb_truncated ? '≥' : ''}{asset.disk_mb} MB</span>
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
                      {/* Editable Asset Tags */}
                      <div className="flex flex-wrap items-center gap-1 pt-0.5">
                        {(asset.tags || []).map((tg) => (
                          <span
                            key={tg}
                            className="inline-flex items-center gap-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1.5 py-0.5 text-[10px] text-[var(--fg-secondary)]"
                          >
                            <span>#{tg}</span>
                            <button
                              type="button"
                              disabled={mutatingAssetId === asset.asset_id}
                              aria-label={t(`删除标签 ${tg}`, `Remove tag ${tg}`)}
                              onClick={() => void handleUpdateTags(asset, asset.tags.filter((x) => x !== tg))}
                              className="text-[var(--fg-muted)] hover:text-[var(--danger)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                            >
                              <X className="h-2.5 w-2.5" />
                            </button>
                          </span>
                        ))}
                        {editingTagAssetId === asset.asset_id ? (
                          <form
                            className="inline-flex items-center gap-1"
                            onSubmit={(e) => {
                              e.preventDefault();
                              const clean = newTagText.trim();
                              if (clean) void handleUpdateTags(asset, [...asset.tags, clean]);
                              else setEditingTagAssetId(null);
                            }}
                          >
                            <Input
                              value={newTagText}
                              onChange={(e) => setNewTagText(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Escape') {
                                  setEditingTagAssetId(null);
                                  setNewTagText('');
                                }
                              }}
                              placeholder={t('输入标签回车', 'Tag name')}
                              aria-label={t('新增资产标签', 'Add asset tag')}
                              autoFocus
                              className="h-5 w-24 px-1.5 text-[10px]"
                            />
                            <Button type="submit" variant="outline" size="xs" disabled={mutatingAssetId === asset.asset_id} className="h-5 px-1.5 text-[10px]">
                              {t('保存', 'Add')}
                            </Button>
                          </form>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingTagAssetId(asset.asset_id);
                              setNewTagText('');
                            }}
                            className="inline-flex items-center gap-0.5 rounded-full border border-dashed border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--fg-muted)] hover:border-indigo-400 hover:text-[var(--fg-primary)] cursor-pointer"
                          >
                            <Plus className="h-2.5 w-2.5" />
                            <span>{t('标签', 'Tag')}</span>
                          </button>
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
                        disabled={mutatingAssetId === asset.asset_id}
                        onClick={() => void handleRemove(asset.asset_id)}
                        title={t('仅从资产索引移除（不删除磁盘文件）', 'Remove from catalog index only (files preserved)')}
                      >
                        {mutatingAssetId === asset.asset_id ? (
                          <Loader2 className="h-3 w-3 animate-spin text-[var(--fg-muted)]" />
                        ) : (
                          <Trash2 className="h-3 w-3 text-[var(--fg-muted)] hover:text-[var(--danger)]" />
                        )}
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
