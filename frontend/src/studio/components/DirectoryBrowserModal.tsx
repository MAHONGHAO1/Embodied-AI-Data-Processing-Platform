import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  Check,
  FileCode2,
  Folder,
  FolderOpen,
  HardDrive,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { studioApi } from '../api';
import type { FsBrowseResponse } from '../types';

interface DirectoryBrowserModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: 'open' | 'output_dir';
  initialPath?: string;
  title?: string;
  onSelect: (selectedPath: string) => void;
}

const BADGE_LABEL: Record<string, { text: string; variant: 'accent' | 'good' | 'warn' }> = {
  lerobot: { text: 'LeRobot', variant: 'good' },
  hdf5: { text: 'HDF5', variant: 'accent' },
  mcap: { text: 'MCAP', variant: 'warn' },
};

export function DirectoryBrowserModal({
  open,
  onOpenChange,
  mode,
  initialPath,
  title,
  onSelect,
}: DirectoryBrowserModalProps) {
  const [data, setData] = useState<FsBrowseResponse | null>(null);
  const [pathInput, setPathInput] = useState('');
  const [newFolderName, setNewFolderName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const reqSeqRef = useRef(0);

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
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        setError(err instanceof Error ? err.message : '读取目录失败');
      } finally {
        if (seq === reqSeqRef.current) setLoading(false);
      }
    },
    [mode],
  );

  useEffect(() => {
    if (!open) return;
    setNewFolderName('');
    void loadDir(initialPath?.trim() || undefined);
  }, [open, initialPath, loadDir]);

  const joinPath = (base: string, child: string, osFamily?: string) => {
    const cleanChild = child.trim().replace(/^[/\\]+|[/\\]+$/g, '');
    if (!cleanChild) return base;
    const sep = osFamily === 'windows' || base.includes('\\') ? '\\' : '/';
    const trimmedBase = base.endsWith(sep) ? base.slice(0, -1) : base;
    return `${trimmedBase}${sep}${cleanChild}`;
  };

  const handleConfirmCurrent = () => {
    if (!data) return;
    const chosen =
      mode === 'output_dir' && newFolderName.trim()
        ? joinPath(data.current_path, newFolderName, data.os_family)
        : data.current_path;
    onSelect(chosen);
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderOpen className="h-4 w-4 text-sky-400" />
            <span>{title || (mode === 'open' ? '浏览并选择数据集目录或文件' : '选择目标输出目录')}</span>
          </DialogTitle>
          <DialogDescription>
            {mode === 'open'
              ? '自动识别 LeRobot / HDF5 / MCAP 标识；单击文件夹进入，选定目标后点「选择当前目录」，或直接点选 .hdf5 / .mcap 文件。'
              : '进入父目录后可填写新建子目录名，导出/合并时会自动创建该空目录，原目录 100% 只读。'}
          </DialogDescription>
        </DialogHeader>

        {/* Quick Root Chips */}
        {data && data.roots.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {data.roots.map((r) => (
              <button
                key={r.path}
                type="button"
                onClick={() => void loadDir(r.path)}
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
            void loadDir(pathInput);
          }}
        >
          <Button
            type="button"
            variant="secondary"
            size="icon"
            disabled={!data?.parent_path || loading}
            onClick={() => data?.parent_path && void loadDir(data.parent_path)}
            title="返回上一级目录"
            aria-label="返回上一级目录"
          >
            <ArrowUp className="h-3.5 w-3.5" />
          </Button>
          <Input
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            aria-label="浏览目录路径"
            className="font-mono text-xs"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={loading}>
            跳转
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={loading}
            onClick={() => void loadDir(data?.current_path)}
            title="刷新目录"
            aria-label="刷新目录"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          </Button>
        </form>

        {error && (
          <div className="mb-2.5 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        {/* Entries List */}
        <div className="mb-3 h-[280px] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1.5">
          {loading && !data ? (
            <div className="flex h-full items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>正在读取目录…</span>
            </div>
          ) : data && data.entries.length === 0 ? (
            <div className="flex h-full items-center justify-center text-xs text-[var(--fg-muted)]">
              当前目录为空（或不含支持的子目录 / 数据集文件）
            </div>
          ) : (
            <div className="space-y-0.5">
              {data?.entries.map((entry) => {
                const badgeInfo = entry.badge ? BADGE_LABEL[entry.badge] : null;
                return (
                  <div
                    key={entry.path}
                    className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-xs hover:bg-[var(--bg-elevated)]"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        if (entry.kind === 'dir') {
                          void loadDir(entry.path);
                        } else {
                          onSelect(entry.path);
                          onOpenChange(false);
                        }
                      }}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer"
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
                    {entry.kind === 'dir' && mode === 'open' && entry.badge && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="xs"
                        onClick={() => {
                          onSelect(entry.path);
                          onOpenChange(false);
                        }}
                      >
                        选定
                      </Button>
                    )}
                  </div>
                );
              })}
              {data?.truncated && (
                <div className="px-2 py-1.5 text-center text-[11px] text-[var(--fg-muted)]">
                  仅显示前 400 项，如需访问更深路径请直接在上方输入路径跳转。
                </div>
              )}
            </div>
          )}
        </div>

        {/* Optional subfolder name when picking output_dir */}
        {mode === 'output_dir' && (
          <div className="mb-3 space-y-1">
            <label className="text-[11px] text-[var(--fg-secondary)]">
              新建输出子目录名（可选，留空则直接使用上方当前目录）
            </label>
            <Input
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="例如：so101_cleaned_v3"
              aria-label="新建输出子目录名"
            />
          </div>
        )}

        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5 text-[11px] text-[var(--fg-muted)]">
            {data?.current_badge && BADGE_LABEL[data.current_badge] && (
              <Badge variant={BADGE_LABEL[data.current_badge].variant}>
                当前目录为 {BADGE_LABEL[data.current_badge].text}
              </Badge>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button type="button" variant="default" size="sm" disabled={!data} onClick={handleConfirmCurrent}>
              <Check className="h-3.5 w-3.5" />
              <span>{mode === 'output_dir' && newFolderName.trim() ? '选定并新建子目录' : '选择当前目录'}</span>
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
