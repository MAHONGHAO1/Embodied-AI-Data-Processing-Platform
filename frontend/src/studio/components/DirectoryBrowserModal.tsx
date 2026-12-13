import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  Check,
  FileCode2,
  Folder,
  FolderOpen,
  FolderSearch,
  HardDrive,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { DatasetFormatKey, FsBrowseResponse, FsDiscoverResponse } from '../types';
import { DatasetDiscoverView } from './DatasetDiscoverView';

interface DirectoryBrowserModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: 'open' | 'output_dir';
  initialPath?: string;
  title?: string;
  multiSelect?: boolean;
  allowedFormats?: DatasetFormatKey[];
  defaultScanMode?: boolean;
  onSelect: (selectedPath: string) => void;
  onSelectMany?: (selectedPaths: string[]) => void;
}

const BADGE_LABEL: Record<string, { text: string; variant: 'accent' | 'good' | 'warn' }> = {
  lerobot: { text: 'LeRobot', variant: 'good' },
  hdf5: { text: 'HDF5', variant: 'accent' },
  rlds: { text: 'RLDS', variant: 'accent' },
  mcap: { text: 'MCAP', variant: 'warn' },
  rosbag: { text: 'ROS1', variant: 'warn' },
};

export function DirectoryBrowserModal({
  open,
  onOpenChange,
  mode,
  initialPath,
  title,
  multiSelect = false,
  allowedFormats,
  defaultScanMode = false,
  onSelect,
  onSelectMany,
}: DirectoryBrowserModalProps) {
  const { t } = useI18n();
  const [data, setData] = useState<FsBrowseResponse | null>(null);
  const [viewMode, setViewMode] = useState<'browse' | 'discover'>('browse');
  const [discoverData, setDiscoverData] = useState<FsDiscoverResponse | null>(null);
  const [discoverLoading, setDiscoverLoading] = useState(false);
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [pathInput, setPathInput] = useState('');
  const [newFolderName, setNewFolderName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const reqSeqRef = useRef(0);
  const scanSeqRef = useRef(0);

  const runDiscover = useCallback(
    async (targetPath: string) => {
      const clean = targetPath.trim();
      if (!clean) return;
      const seq = ++scanSeqRef.current;
      setSelectedPaths([]);
      setDiscoverData(null);
      setDiscoverLoading(true);
      setError('');
      try {
        const res = await studioApi.discoverFs(clean);
        if (seq !== scanSeqRef.current) return;
        setDiscoverData(res);
      } catch (err) {
        if (seq !== scanSeqRef.current) return;
        setError(err instanceof Error ? err.message : t('递归扫描目录失败', 'Failed to scan datasets'));
      } finally {
        if (seq === scanSeqRef.current) setDiscoverLoading(false);
      }
    },
    [t],
  );

  const loadDir = useCallback(
    async (targetPath?: string) => {
      const seq = ++reqSeqRef.current;
      setLoading(true);
      setError('');
      try {
        const res = await studioApi.browseFs(targetPath, mode === 'open');
        if (seq !== reqSeqRef.current) return;
        setData(res);
        setPathInput(res.current_path);
        return res.current_path;
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        setError(err instanceof Error ? err.message : t('读取目录失败', 'Failed to read directory'));
        return null;
      } finally {
        if (seq === reqSeqRef.current) setLoading(false);
      }
    },
    [mode, t],
  );

  useEffect(() => {
    scanSeqRef.current += 1;
    if (!open) {
      reqSeqRef.current += 1;
      setDiscoverLoading(false);
      setLoading(false);
      return;
    }
    setNewFolderName('');
    setSelectedPaths([]);
    setDiscoverData(null);
    setDiscoverLoading(false);
    const startDiscover = mode === 'open' && defaultScanMode;
    setViewMode(startDiscover ? 'discover' : 'browse');
    void loadDir(initialPath?.trim() || undefined).then((resolved) => {
      if (startDiscover && resolved) void runDiscover(resolved);
    });
  }, [open, initialPath, mode, defaultScanMode, loadDir, runDiscover]);

  const joinPath = (base: string, child: string, osFamily?: string) => {
    const cleanChild = child.trim().replace(/^[/\\]+|[/\\]+$/g, '');
    if (!cleanChild) return base;
    const sep = osFamily === 'windows' || base.includes('\\') ? '\\' : '/';
    const trimmedBase = base.endsWith(sep) ? base.slice(0, -1) : base;
    return `${trimmedBase}${sep}${cleanChild}`;
  };

  const isFormatAllowed = (badge?: string | null): boolean => {
    if (!allowedFormats || allowedFormats.length === 0) return true;
    return Boolean(badge && allowedFormats.includes(badge as DatasetFormatKey));
  };

  const handleConfirmCurrent = () => {
    if (!data) return;
    if (mode === 'open' && allowedFormats && allowedFormats.length > 0 && !isFormatAllowed(data.current_badge)) {
      const allowedText = allowedFormats.map((f) => BADGE_LABEL[f]?.text || f).join(' / ');
      setError(t(`当前位置仅支持选择 ${allowedText} 格式目录`, `Only ${allowedText} dataset folders can be selected here`));
      return;
    }
    if (mode === 'output_dir' && newFolderName.trim()) {
      const folder = newFolderName.trim();
      if (folder === '.' || folder === '..' || /[/\\:*?"<>|]/.test(folder) || folder.includes('..')) {
        setError(t('新建子目录名不能包含 ..、/、\\ 或非法文件名字符 (: * ? " < > |)', 'Subfolder name cannot contain .., /, \\, or illegal filename characters'));
        return;
      }
      onSelect(joinPath(data.current_path, folder, data.os_family));
      onOpenChange(false);
      return;
    }
    onSelect(data.current_path);
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderOpen className="h-4 w-4 text-sky-400" />
            <span>
              {title ||
                (mode === 'open'
                  ? t('浏览并选择数据集目录或文件', 'Select Dataset Folder or File')
                  : t('选择目标输出目录', 'Select Target Output Directory'))}
            </span>
          </DialogTitle>
          <DialogDescription>
            {mode === 'open'
              ? t(
                  '自动识别 LeRobot / HDF5 / MCAP 标识；单击文件夹进入，选定目标后点「选择当前目录」，或直接点选 .hdf5 / .mcap 文件。',
                  'Auto-detects LeRobot / HDF5 / MCAP badges. Click a folder to enter, click "Select Current Folder", or pick an .hdf5 / .mcap file.',
                )
              : t(
                  '进入父目录后可填写新建子目录名，导出/合并时会自动创建该空目录，原目录 100% 只读。',
                  'Choose a parent folder and optionally enter a new subfolder name (source dataset remains 100% read-only).',
                )}
          </DialogDescription>
        </DialogHeader>

        {/* Quick Root Chips */}
        {data && data.roots.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {data.roots.map((r) => (
              <button
                key={r.path}
                type="button"
                onClick={() => {
                  void loadDir(r.path).then((resolved) => {
                    if (viewMode === 'discover' && resolved) void runDiscover(resolved);
                  });
                }}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[11px] text-[var(--fg-secondary)] hover:border-sky-500/45 hover:text-[var(--fg-primary)] cursor-pointer"
              >
                <HardDrive className="h-3 w-3 text-sky-400" />
                <span>{r.label}</span>
              </button>
            ))}
          </div>
        )}

        {/* Path Navigation Bar */}
        <form
          className="mb-2.5 flex items-center gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            void loadDir(pathInput).then((resolved) => {
              if (viewMode === 'discover' && resolved) void runDiscover(resolved);
            });
          }}
        >
          <Button
            type="button"
            variant="secondary"
            size="icon"
            disabled={!data?.parent_path || loading}
            onClick={() => {
              if (!data?.parent_path) return;
              void loadDir(data.parent_path).then((resolved) => {
                if (viewMode === 'discover' && resolved) void runDiscover(resolved);
              });
            }}
            title={t('返回上一级目录', 'Parent directory')}
            aria-label={t('返回上一级目录', 'Parent directory')}
          >
            <ArrowUp className="h-3.5 w-3.5" />
          </Button>
          <Input
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            aria-label={t('浏览目录路径', 'Directory path')}
            className="font-mono text-xs"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={loading || discoverLoading}>
            {t('跳转', 'Go')}
          </Button>
          {mode === 'open' && (
            <Button
              type="button"
              variant={viewMode === 'discover' ? 'default' : 'outline'}
              size="sm"
              disabled={!data || discoverLoading}
              onClick={() => {
                if (viewMode === 'discover') {
                  setViewMode('browse');
                } else if (data?.current_path) {
                  setViewMode('discover');
                  void runDiscover(data.current_path);
                }
              }}
              className="shrink-0 gap-1"
              title={t('递归扫描当前目录下全部层级的数据集（适合 OSS 嵌套下载目录）', 'Recursively scan all nested datasets under current folder')}
            >
              <FolderSearch className="h-3.5 w-3.5" />
              <span>{viewMode === 'discover' ? t('返回目录树', 'Folder Tree') : t('扫描全部子集', 'Scan All')}</span>
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={loading || discoverLoading}
            onClick={() => {
              if (viewMode === 'discover' && data?.current_path) {
                void runDiscover(data.current_path);
              } else {
                void loadDir(data?.current_path);
              }
            }}
            title={t('刷新目录', 'Refresh')}
            aria-label={t('刷新目录', 'Refresh')}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', (loading || discoverLoading) && 'animate-spin')} />
          </Button>
        </form>

        {error && (
          <div className="mb-2.5 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        {/* Entries List or Recursive Discover View */}
        {mode === 'open' && viewMode === 'discover' ? (
          <div className="mb-3">
            <DatasetDiscoverView
              data={discoverData}
              loading={discoverLoading}
              multiSelect={multiSelect}
              allowedFormats={allowedFormats}
              selectedPaths={selectedPaths}
              onTogglePath={(p) =>
                setSelectedPaths((prev) => (prev.includes(p) ? prev.filter((x) => x !== p) : [...prev, p]))
              }
              onReplaceSelected={setSelectedPaths}
              onPickSingle={(p) => {
                onSelect(p);
                onOpenChange(false);
              }}
            />
          </div>
        ) : (
        <div className="mb-3 h-[280px] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1.5">
          {loading && !data ? (
            <div className="flex h-full items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>{t('正在读取目录…', 'Reading directory…')}</span>
            </div>
          ) : data && data.entries.length === 0 ? (
            <div className="flex h-full items-center justify-center text-xs text-[var(--fg-muted)]">
              {t('当前目录为空（或不含支持的子目录 / 数据集文件）', 'Directory is empty (or has no matching subfolders / dataset files)')}
            </div>
          ) : (
            <div className="space-y-0.5">
              {data?.entries.map((entry) => {
                const badgeInfo = entry.badge ? BADGE_LABEL[entry.badge] : null;
                const fileBlocked = entry.kind !== 'dir' && !isFormatAllowed(entry.badge);
                return (
                  <div
                    key={entry.path}
                    className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-xs hover:bg-[var(--bg-elevated)]"
                  >
                    <button
                      type="button"
                      disabled={fileBlocked}
                      onClick={() => {
                        if (entry.kind === 'dir') {
                          void loadDir(entry.path);
                        } else if (!fileBlocked) {
                          onSelect(entry.path);
                          onOpenChange(false);
                        }
                      }}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                    >
                      {entry.kind === 'dir' ? (
                        <Folder className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                      ) : (
                        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                      )}
                      <span className="truncate font-mono text-[var(--fg-primary)]">{entry.name}</span>
                      {badgeInfo && <Badge variant={badgeInfo.variant}>{badgeInfo.text}</Badge>}
                      {entry.size_mb != null && (
                        <span className="shrink-0 font-mono text-[10px] text-[var(--fg-muted)]">
                          {entry.size_mb} MB
                        </span>
                      )}
                    </button>
                    {entry.kind === 'dir' && mode === 'open' && entry.badge && isFormatAllowed(entry.badge) && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="xs"
                        onClick={() => {
                          onSelect(entry.path);
                          onOpenChange(false);
                        }}
                      >
                        {t('选定', 'Select')}
                      </Button>
                    )}
                  </div>
                );
              })}
              {data?.truncated && (
                <div className="px-2 py-1.5 text-center text-[11px] text-[var(--fg-muted)]">
                  {t('仅显示前 400 项，如需访问更深路径请直接在上方输入路径跳转。', 'Showing first 400 entries. Enter a deeper path above to jump directly.')}
                </div>
              )}
            </div>
          )}
        </div>
        )}

        {/* Optional subfolder name when picking output_dir */}
        {mode === 'output_dir' && (
          <div className="mb-3 space-y-1">
            <label className="text-[11px] text-[var(--fg-secondary)]">
              {t('新建输出子目录名（可选，留空则直接使用上方当前目录）', 'New output subfolder name (optional)')}
            </label>
            <Input
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder={t('例如：so101_cleaned_v3', 'e.g. so101_cleaned_v3')}
              aria-label={t('新建输出子目录名', 'New output subfolder name')}
            />
          </div>
        )}

        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5 text-[11px] text-[var(--fg-muted)]">
            {data?.current_badge && BADGE_LABEL[data.current_badge] && (
              <Badge variant={BADGE_LABEL[data.current_badge].variant}>
                {t(`当前目录为 ${BADGE_LABEL[data.current_badge].text}`, `Detected ${BADGE_LABEL[data.current_badge].text}`)}
              </Badge>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              {t('取消', 'Cancel')}
            </Button>
            {mode === 'open' && viewMode === 'discover' && multiSelect ? (
              <Button
                type="button"
                variant="default"
                size="sm"
                disabled={selectedPaths.length === 0}
                onClick={() => {
                  if (onSelectMany) {
                    onSelectMany(selectedPaths);
                  } else if (selectedPaths[0]) {
                    onSelect(selectedPaths[0]);
                  }
                  onOpenChange(false);
                }}
              >
                <Check className="h-3.5 w-3.5" />
                <span>{t(`批量添加所选 (${selectedPaths.length})`, `Add Selected (${selectedPaths.length})`)}</span>
              </Button>
            ) : (
              <Button type="button" variant="default" size="sm" disabled={!data} onClick={handleConfirmCurrent}>
                <Check className="h-3.5 w-3.5" />
                <span>
                  {mode === 'output_dir' && newFolderName.trim()
                    ? t('选定并新建子目录', 'Select & Create Subfolder')
                    : t('选择当前目录', 'Select Current Folder')}
                </span>
              </Button>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
