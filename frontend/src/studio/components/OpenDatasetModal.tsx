import { useState } from 'react';
import { CloudDownload, FolderOpen, Loader2, Sparkles } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';

interface OpenDatasetModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  loading: boolean;
  error: string;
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
  onOpenDataset,
}: OpenDatasetModalProps) {
  const [tab, setTab] = useState<'demo' | 'local' | 'hf_repo'>('demo');
  const [localPath, setLocalPath] = useState('');
  const [hfRepo, setHfRepo] = useState('lerobot/aloha_static_coffee');
  const [maxEpisodes, setMaxEpisodes] = useState('10');

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>零拷贝秒开具身数据集</DialogTitle>
          <DialogDescription>
            原目录 100% 只读不复制文件，首屏毫秒级出 17 项体检评分与首尾死区裁剪建议。
          </DialogDescription>
        </DialogHeader>

        {/* Source Kind Tabs */}
        <div className="mb-4 grid grid-cols-3 gap-1.5 rounded-lg bg-[var(--bg-muted)] p-1 text-xs">
          {(
            [
              ['demo', '内置坏片 Demo', Sparkles],
              ['local', '本地目录', FolderOpen],
              ['hf_repo', 'HuggingFace', CloudDownload],
            ] as const
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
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
              <div className="font-semibold text-[var(--fg-primary)]">SO-100 双相机内置坏片演示集（12 条轨迹）</div>
              <p className="mt-1">
                包含真实构造的 <strong>相机黑屏</strong>、<strong>关节单帧毛刺</strong>、<strong>死锁不动</strong>、
                <strong>首尾超长发呆死区</strong>、<strong>遥操作高频手抖 Jerk</strong>、<strong>夹爪反复抽搐</strong> 以及 5 条干净演示，打开即可体验坏片置顶与快捷键裁剪。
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
              <span>{loading ? '正在秒开演示集…' : '一键秒开内置坏片 Demo'}</span>
            </Button>
          </div>
        )}

        {tab === 'local' && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!localPath.trim()) return;
              onOpenDataset({ kind: 'local', path: localPath.trim() });
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-secondary)]">
                本地路径（支持 LeRobot v2/v3 目录、ALOHA/Robomimic .hdf5、ROS 2 .mcap）
              </label>
              <Input
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder="例如：C:\data\aloha_hdf5 或 C:\bags\demo.mcap 或 C:\data\so100"
                autoFocus
              />
              <p className="text-[11px] text-[var(--fg-muted)]">
                主流格式自动匹配免配置直开；自定义 HDF5 / MCAP 字段将弹出 3 秒下拉指认卡，源目录 100% 只读。
              </p>
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="default" size="md" className="flex-1" disabled={loading || !localPath.trim()}>
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderOpen className="h-4 w-4" />}
                <span>{loading ? '正在嗅探与读取…' : '零拷贝秒开本地数据'}</span>
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="md"
                disabled={loading || !localPath.trim()}
                onClick={() => onOpenDataset({ kind: 'local', path: localPath.trim(), force_probe: true })}
                title="强制弹出字段/Topic 映射指认卡"
              >
                手动映射
              </Button>
            </div>
          </form>
        )}

        {tab === 'hf_repo' && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!hfRepo.trim()) return;
              const maxN = Number(maxEpisodes) > 0 ? Number(maxEpisodes) : 10;
              onOpenDataset({ kind: 'hf_repo', hf_repo: hfRepo.trim(), max_episodes: maxN });
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-secondary)]">HuggingFace 数据集仓库 ID</label>
              <Input
                value={hfRepo}
                onChange={(e) => setHfRepo(e.target.value)}
                placeholder="lerobot/aloha_static_coffee"
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-secondary)]">抽检前 N 条轨迹（快速预览）</label>
              <Input
                type="number"
                min={1}
                max={200}
                value={maxEpisodes}
                onChange={(e) => setMaxEpisodes(e.target.value)}
              />
            </div>
            <Button type="submit" variant="default" size="md" className="w-full" disabled={loading || !hfRepo.trim()}>
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <CloudDownload className="h-4 w-4" />}
              <span>{loading ? '正在拉取并体检…' : '在线拉取并秒开'}</span>
            </Button>
          </form>
        )}

        {error && (
          <div className="mt-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
