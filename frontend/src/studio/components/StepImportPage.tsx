import { useEffect, useState } from 'react';
import {
  ArrowRight,
  Clock,
  CloudDownload,
  FolderGit2,
  FolderOpen,
  FolderSearch,
  Layers,
  Loader2,
  ShieldCheck,
  Sparkles,
  Video,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { studioApi } from '../api';
import type { RecentDatasetEntry, StudioSessionSnapshot } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface StepImportPageProps {
  session: StudioSessionSnapshot | null;
  loading: boolean;
  error: string;
  browseEnabled: boolean;
  osFamily: 'windows' | 'macos' | 'linux';
  onClearError: () => void;
  onOpenDataset: (payload: {
    kind: 'local' | 'hf_repo' | 'demo';
    path?: string;
    hf_repo?: string;
    max_episodes?: number;
    force_probe?: boolean;
  }) => void;
  onOpenMergeClick: () => void;
  onContinueCurrent: () => void;
}

export function StepImportPage({
  session,
  loading,
  error,
  browseEnabled,
  osFamily,
  onClearError,
  onOpenDataset,
  onOpenMergeClick,
  onContinueCurrent,
}: StepImportPageProps) {
  const [localPath, setLocalPath] = useState('');
  const [browseOpen, setBrowseOpen] = useState(false);
  const [showHf, setShowHf] = useState(false);
  const [hfRepo, setHfRepo] = useState('lerobot/aloha_static_coffee');
  const [maxEpisodes, setMaxEpisodes] = useState('12');
  const [recent, setRecent] = useState<RecentDatasetEntry[]>([]);

  useEffect(() => {
    studioApi
      .recentDatasets()
      .then((res) => setRecent(res.items || []))
      .catch(() => setRecent([]));
  }, [session?.session_id]);

  const localPlaceholder =
    osFamily === 'windows'
      ? '选择文件夹或粘贴路径（如 C:\\data\\so100）'
      : osFamily === 'macos'
        ? '选择文件夹或粘贴路径（如 ~/datasets/so100）'
        : '选择文件夹或粘贴路径（如 /data/so100）';

  return (
    <>
      <main className="flex-1 overflow-y-auto px-4 py-6 sm:px-6 lg:flex lg:items-center lg:justify-center lg:py-8">
        <div className="mx-auto w-full max-w-5xl space-y-5">
          {/* Minimalist Title Row */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-[var(--fg-primary)]">
                导入数据
              </h1>
              <span
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 py-0.5 text-[11px] font-medium text-[var(--fg-secondary)]"
                title="源文件夹 100% 只读，任何清洗与导出都不会修改原文件"
              >
                <ShieldCheck className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                <span>原文件只读</span>
              </span>
            </div>

            {session && (
              <Button variant="outline" size="md" onClick={onContinueCurrent} className="gap-1.5">
                <span className="max-w-[180px] truncate">{session.label}</span>
                <ArrowRight className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              </Button>
            )}
          </div>

          {/* 1:1 Truthful Backend Error */}
          {error && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-4 py-2.5 text-sm text-[var(--danger)]"
            >
              {error}
            </div>
          )}

          {/* 16:9 Balanced 2-Column Entry Grid (Stacks cleanly on 9:16) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Local Folder Card */}
            <div className="lg:col-span-7 flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-2xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300">
                    <FolderOpen className="h-4 w-4" />
                  </span>
                  <h2 className="text-base font-bold text-[var(--fg-primary)]">本地数据集</h2>
                </div>
                <div className="flex items-center gap-1">
                  <Badge variant="default">LeRobot</Badge>
                  <Badge variant="default">HDF5</Badge>
                  <Badge variant="default">MCAP</Badge>
                </div>
              </div>

              <form
                className="mt-5 space-y-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!localPath.trim()) return;
                  onClearError();
                  onOpenDataset({ kind: 'local', path: localPath.trim() });
                }}
              >
                <div className="flex items-center gap-2">
                  <Input
                    value={localPath}
                    onChange={(e) => {
                      setLocalPath(e.target.value);
                      if (error) onClearError();
                    }}
                    placeholder={localPlaceholder}
                    className="h-10 text-sm"
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="md"
                    disabled={loading}
                    onClick={() => setBrowseOpen(true)}
                    className="h-10 shrink-0 px-3.5 text-sm"
                    title={browseEnabled ? '打开目录选择窗口' : '远程监听默认关闭目录浏览'}
                  >
                    <FolderSearch className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                    <span>浏览…</span>
                  </Button>
                </div>

                <div className="flex items-center gap-2">
                  <Button
                    type="submit"
                    variant="default"
                    size="lg"
                    disabled={loading || !localPath.trim()}
                    className="flex-1"
                  >
                    {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowRight className="h-4 w-4" />}
                    <span>{loading ? '正在体检…' : '开始自动体检'}</span>
                  </Button>
                  {localPath.trim() && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="md"
                      disabled={loading}
                      onClick={() => onOpenDataset({ kind: 'local', path: localPath.trim(), force_probe: true })}
                    >
                      手动映射
                    </Button>
                  )}
                </div>
              </form>
            </div>

            {/* Demo Card (Zero-Wordiness Visual Spec Chips) */}
            <div className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-indigo-200/80 bg-[var(--bg-panel)] p-5 shadow-2xs dark:border-indigo-500/30">
              <div className="space-y-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-700 text-white dark:bg-indigo-500">
                      <Sparkles className="h-4 w-4" />
                    </span>
                    <h2 className="text-base font-bold text-[var(--fg-primary)]">内置演示集</h2>
                  </div>
                  <Badge variant="accent">SO-100</Badge>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-2 text-center">
                    <div className="text-base font-bold text-[var(--fg-primary)]">12</div>
                    <div className="text-[11px] text-[var(--fg-muted)]">条轨迹</div>
                  </div>
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-2 text-center">
                    <div className="flex items-center justify-center gap-1 text-base font-bold text-[var(--fg-primary)]">
                      <Video className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                      <span>2</span>
                    </div>
                    <div className="text-[11px] text-[var(--fg-muted)]">路相机</div>
                  </div>
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-2 text-center">
                    <div className="flex items-center justify-center gap-1 text-base font-bold text-[var(--fg-primary)]">
                      <Layers className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
                      <span>6</span>
                    </div>
                    <div className="text-[11px] text-[var(--fg-muted)]">类异常</div>
                  </div>
                </div>
              </div>

              <Button
                variant="default"
                size="lg"
                disabled={loading}
                onClick={() => {
                  onClearError();
                  onOpenDataset({ kind: 'demo' });
                }}
                className="mt-5 w-full"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                <span>一键体验演示数据</span>
              </Button>
            </div>
          </div>

          {/* Secondary Compact Tools Row */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <button
              type="button"
              onClick={onOpenMergeClick}
              className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 text-left transition-colors hover:border-indigo-300 dark:hover:border-indigo-500/40 cursor-pointer"
              title="将多个批次的 LeRobot 数据集合并为一套"
            >
              <div className="flex items-center gap-2.5">
                <FolderGit2 className="h-4 w-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
                <span className="text-sm font-semibold text-[var(--fg-primary)]">合并多批次数据</span>
              </div>
              <ArrowRight className="h-4 w-4 text-[var(--fg-muted)] shrink-0" />
            </button>

            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3">
              {!showHf ? (
                <button
                  type="button"
                  onClick={() => setShowHf(true)}
                  className="flex w-full items-center justify-between gap-3 text-left cursor-pointer"
                  title="直接在线拉取 HuggingFace 数据集"
                >
                  <div className="flex items-center gap-2.5">
                    <CloudDownload className="h-4 w-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
                    <span className="text-sm font-semibold text-[var(--fg-primary)]">HuggingFace 在线拉取</span>
                  </div>
                  <ArrowRight className="h-4 w-4 text-[var(--fg-muted)] shrink-0" />
                </button>
              ) : (
                <form
                  className="flex flex-wrap items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!hfRepo.trim()) return;
                    onClearError();
                    const maxN = Math.max(1, Math.min(5000, Number(maxEpisodes) || 12));
                    onOpenDataset({ kind: 'hf_repo', hf_repo: hfRepo.trim(), max_episodes: maxN });
                  }}
                >
                  <Input
                    value={hfRepo}
                    onChange={(e) => setHfRepo(e.target.value)}
                    placeholder="lerobot/aloha_static_coffee"
                    className="h-8 flex-1 min-w-[140px] text-xs"
                  />
                  <Input
                    type="number"
                    min={1}
                    max={5000}
                    value={maxEpisodes}
                    onChange={(e) => setMaxEpisodes(e.target.value)}
                    className="h-8 w-16 text-xs"
                    title="拉取前 N 条"
                  />
                  <Button type="submit" variant="default" size="sm" disabled={loading || !hfRepo.trim()}>
                    拉取
                  </Button>
                </form>
              )}
            </div>
          </div>

          {/* Compact Recent History (Clean Grid, Path in Tooltip) */}
          {recent.length > 0 && (
            <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4">
              <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-muted)]">
                <Clock className="h-3.5 w-3.5" />
                <span>最近打开</span>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {recent.slice(0, 6).map((item) => (
                  <button
                    key={`${item.kind}:${item.target}`}
                    type="button"
                    disabled={loading}
                    title={item.target}
                    onClick={() => {
                      onClearError();
                      if (item.kind === 'hf_repo') {
                        onOpenDataset({ kind: 'hf_repo', hf_repo: item.target });
                      } else {
                        onOpenDataset({ kind: 'local', path: item.target });
                      }
                    }}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-left transition-colors hover:border-indigo-300 hover:bg-[var(--bg-panel)] dark:hover:border-indigo-500/40 cursor-pointer"
                  >
                    <span className="truncate text-xs font-medium text-[var(--fg-primary)]">{item.label}</span>
                    <div className="flex shrink-0 items-center gap-1">
                      {item.format_version && <Badge variant="default">{item.format_version}</Badge>}
                      {item.exists === false && <Badge variant="error">失效</Badge>}
                    </div>
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      </main>

      <DirectoryBrowserModal
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        mode="open"
        initialPath={localPath}
        title="选择机器人数据文件夹或文件"
        onSelect={(selected) => {
          setLocalPath(selected);
          onClearError();
        }}
      />
    </>
  );
}
