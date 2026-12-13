import { useEffect, useState } from 'react';
import { Clock, CloudDownload, FolderOpen, FolderSearch, Loader2, Sparkles } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { RecentDatasetEntry } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface OpenDatasetModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  loading: boolean;
  error: string;
  onClearError?: () => void;
  browseEnabled?: boolean;
  osFamily?: 'windows' | 'macos' | 'linux';
  onOpenDataset: (payload: {
    kind: 'local' | 'hf_repo' | 'demo';
    path?: string;
    hf_repo?: string;
    max_episodes?: number;
    force_probe?: boolean;
  }) => void;
}

export function OpenDatasetModal({
  open,
  onOpenChange,
  loading,
  error,
  onClearError,
  browseEnabled = true,
  osFamily = 'linux',
  onOpenDataset,
}: OpenDatasetModalProps) {
  const { lang, t } = useI18n();
  const [tab, setTab] = useState<'demo' | 'local' | 'hf_repo'>('demo');
  const [localPath, setLocalPath] = useState('');
  const [hfRepo, setHfRepo] = useState('lerobot/aloha_static_coffee');
  const [maxEpisodes, setMaxEpisodes] = useState('10');
  const [recent, setRecent] = useState<RecentDatasetEntry[]>([]);
  const [browseOpen, setBrowseOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    onClearError?.();
    studioApi
      .recentDatasets()
      .then((res) => setRecent(res.items || []))
      .catch(() => setRecent([]));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSwitchTab = (next: 'demo' | 'local' | 'hf_repo') => {
    setTab(next);
    onClearError?.();
  };

  const localPlaceholder =
    osFamily === 'windows'
      ? t('例如：C:\\data\\aloha_hdf5 或 C:\\bags\\demo.mcap 或 C:\\data\\so100', 'e.g. C:\\data\\aloha_hdf5 or C:\\bags\\demo.mcap or C:\\data\\so100')
      : osFamily === 'macos'
        ? t('例如：~/datasets/aloha_hdf5 或 /Users/you/bags/demo.mcap', 'e.g. ~/datasets/aloha_hdf5 or /Users/you/bags/demo.mcap')
        : t('例如：~/datasets/aloha_hdf5 或 /data/bags/demo.mcap 或 /data/so100', 'e.g. ~/datasets/aloha_hdf5 or /data/bags/demo.mcap or /data/so100');

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{t('零拷贝秒开具身数据集', 'Zero-Copy Open Robotics Dataset')}</DialogTitle>
            <DialogDescription>
              {t(
                '原目录 100% 只读不复制文件，首屏毫秒级出 23 项体检评分与首尾死区裁剪建议。',
                'Source directory is 100% read-only with zero file copying; 23-point quality scores and dead-zone trim suggestions appear in milliseconds.',
              )}
            </DialogDescription>
          </DialogHeader>

          {/* Source Kind Tabs */}
          <div className="mb-4 grid grid-cols-3 gap-1.5 rounded-lg bg-[var(--bg-muted)] p-1 text-xs">
            {(
              [
                ['demo', t('内置坏片 Demo', 'Built-in Demo'), Sparkles],
                ['local', t('本地目录', 'Local Path'), FolderOpen],
                ['hf_repo', 'HuggingFace', CloudDownload],
              ] as const
            ).map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => handleSwitchTab(key)}
                className={cn(
                  'flex items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-colors cursor-pointer',
                  tab === key
                    ? 'bg-[var(--bg-elevated)] text-[var(--fg-primary)] shadow-xs'
                    : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{label}</span>
              </button>
            ))}
          </div>

          {tab === 'demo' && (
            <div className="space-y-3">
              <div className="rounded-lg border border-sky-500/25 bg-sky-500/8 p-3 text-xs leading-relaxed text-[var(--fg-secondary)]">
                <div className="font-semibold text-[var(--fg-primary)]">
                  {t('SO-101 双相机真机实拍演示集（8 条轨迹 · 30 FPS）', 'SO-101 Dual-Camera Real Robot Demo (8 Episodes · 30 FPS)')}
                </div>
                <p className="mt-1">
                  {lang === 'en' ? (
                    <>
                      Includes 8 real 4:3 dual-camera SO-101 manipulation episodes covering{' '}
                      <strong>head/tail idle dead zones</strong>, <strong>single-frame signal spikes</strong>,{' '}
                      <strong>teleop jitter &amp; follower servo lag</strong>, and clean pick-and-place trajectories so you can try worst-first triage and shortcut trimming right away.
                    </>
                  ) : (
                    <>
                      收录 8 条 SO-101 双 4:3 相机 30 FPS 真机抓取轨迹，涵盖 <strong>首尾静止发呆死区</strong>、
                      <strong>单帧毛刺突变</strong>、<strong>遥操作抖动与跟随延迟</strong> 及干净基准演示，一键即可体验坏片置顶与快捷键洗片。
                    </>
                  )}
                </p>
              </div>
              <Button
                variant="default"
                size="md"
                className="w-full"
                disabled={loading}
                onClick={() => onOpenDataset({ kind: 'demo' })}
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                <span>{loading ? t('正在秒开演示集…', 'Opening demo dataset…') : t('一键秒开内置坏片 Demo', 'Open Built-in Demo')}</span>
              </Button>
            </div>
          )}

          {tab === 'local' && (
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (loading || !localPath.trim()) return;
                onOpenDataset({ kind: 'local', path: localPath.trim() });
              }}
            >
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t('本地路径（支持 LeRobot v2/v3 目录、ALOHA/Robomimic .hdf5、ROS 2 .mcap）', 'Local path (LeRobot v2/v3 directory, ALOHA/Robomimic .hdf5, ROS 2 .mcap)')}
                </label>
                <div className="flex items-center gap-1.5">
                  <Input
                    value={localPath}
                    onChange={(e) => setLocalPath(e.target.value)}
                    placeholder={localPlaceholder}
                    autoFocus
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    size="md"
                    disabled={loading || !browseEnabled}
                    onClick={() => setBrowseOpen(true)}
                    title={
                      browseEnabled
                        ? t('可视化浏览目录或 .hdf5 / .mcap 文件', 'Browse directories or .hdf5 / .mcap files')
                        : t('远程监听默认关闭目录浏览', 'Directory browsing is disabled on remote hosts')
                    }
                  >
                    <FolderSearch className="h-4 w-4 text-sky-400" />
                    <span>{t('浏览…', 'Browse…')}</span>
                  </Button>
                </div>
                <p className="text-[11px] text-[var(--fg-muted)]">
                  {t('可直接粘贴 Windows「复制文件地址」带引号路径或 ~/ 路径；源目录 100% 只读。', 'Supports quoted Windows "Copy as path" or ~/ paths; source directory stays 100% read-only.')}
                </p>
              </div>
              <div className="flex gap-2">
                <Button type="submit" variant="default" size="md" className="flex-1" disabled={loading || !localPath.trim()}>
                  {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderOpen className="h-4 w-4" />}
                  <span>{loading ? t('正在嗅探与读取…', 'Probing & loading…') : t('零拷贝秒开本地数据', 'Zero-Copy Open Local Data')}</span>
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="md"
                  disabled={loading || !localPath.trim()}
                  onClick={() => onOpenDataset({ kind: 'local', path: localPath.trim(), force_probe: true })}
                  title={t('强制弹出字段/Topic 映射指认卡', 'Force open field/topic mapping dialog')}
                >
                  {t('手动映射', 'Manual Map')}
                </Button>
              </div>
            </form>
          )}

          {tab === 'hf_repo' && (
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (loading || !hfRepo.trim()) return;
                const maxN = Math.max(1, Math.min(5000, Number(maxEpisodes) || 10));
                onOpenDataset({ kind: 'hf_repo', hf_repo: hfRepo.trim(), max_episodes: maxN });
              }}
            >
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t('HuggingFace 数据集仓库 ID', 'HuggingFace Dataset Repo ID')}
                </label>
                <Input
                  value={hfRepo}
                  onChange={(e) => setHfRepo(e.target.value)}
                  placeholder="lerobot/aloha_static_coffee"
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t('抽检前 N 条轨迹（快速预览）', 'Sample first N episodes (quick preview)')}
                </label>
                <Input
                  type="number"
                  min={1}
                  max={5000}
                  value={maxEpisodes}
                  onChange={(e) => setMaxEpisodes(e.target.value)}
                />
              </div>
              <Button type="submit" variant="default" size="md" className="w-full" disabled={loading || !hfRepo.trim()}>
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <CloudDownload className="h-4 w-4" />}
                <span>{loading ? t('正在拉取并体检…', 'Fetching & inspecting…') : t('在线拉取并秒开', 'Fetch & Open Online')}</span>
              </Button>
            </form>
          )}

          {/* Recent Datasets Quick Picker */}
          {recent.length > 0 && (
            <div className="mt-4 space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--fg-muted)]">
                <Clock className="h-3 w-3" />
                <span>{t('最近打开', 'Recently Opened')}</span>
              </div>
              <div className="max-h-28 space-y-1 overflow-y-auto">
                {recent.slice(0, 5).map((item) => (
                  <button
                    key={`${item.kind}:${item.target}`}
                    type="button"
                    disabled={loading || item.exists === false}
                    onClick={() => {
                      if (item.exists === false) return;
                      if (item.kind === 'hf_repo') {
                        onOpenDataset({ kind: 'hf_repo', hf_repo: item.target });
                      } else {
                        onOpenDataset({ kind: 'local', path: item.target });
                      }
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-2.5 py-1.5 text-left text-[11px] hover:border-sky-500/45 hover:bg-[var(--bg-elevated)] cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-[var(--fg-primary)]">{item.label}</div>
                      <div className="truncate font-mono text-[10px] text-[var(--fg-muted)]">{item.target}</div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      {item.format_version && <Badge variant="default">{item.format_version}</Badge>}
                      {item.exists === false && <Badge variant="error">{t('已移动', 'Moved')}</Badge>}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {error && (
            <div className="mt-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
              {error}
            </div>
          )}
        </DialogContent>
      </Dialog>

      <DirectoryBrowserModal
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        mode="open"
        initialPath={localPath}
        onSelect={(selected) => setLocalPath(selected)}
      />
    </>
  );
}
