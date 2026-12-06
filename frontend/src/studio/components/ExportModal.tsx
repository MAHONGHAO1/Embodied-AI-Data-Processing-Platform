import { useState } from 'react';
import { Check, Copy, Download, FileJson, HardDrive, Loader2, Sparkles, Zap } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import type { ExportResponse, StudioSessionSnapshot } from '../types';

interface ExportModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  session: StudioSessionSnapshot;
  defaultExportRoot: string;
  onExport: (payload: { output_dir?: string; mode: 'logical' | 'physical' }) => Promise<ExportResponse>;
}

export function ExportModal({
  open,
  onOpenChange,
  session,
  defaultExportRoot,
  onExport,
}: ExportModalProps) {
  const isFrameSource = session.media_kind === 'frames';
  const [mode, setMode] = useState<'logical' | 'physical'>(isFrameSource ? 'physical' : 'logical');
  const [outputDir, setOutputDir] = useState('');
  const [exporting, setExporting] = useState(false);
  const [result, setResult] = useState<ExportResponse | null>(null);
  const [error, setError] = useState('');
  const [copiedCmd, setCopiedCmd] = useState(false);

  const s = session.summary;

  const handleRunExport = async () => {
    setExporting(true);
    setError('');
    setResult(null);
    try {
      const res = await onExport({
        output_dir: outputDir.trim() || undefined,
        mode,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : '导出失败');
    } finally {
      setExporting(false);
    }
  };

  const handleCopyCli = async () => {
    try {
      await navigator.clipboard.writeText(s.lerobot_edit_command);
      setCopiedCmd(true);
      setTimeout(() => setCopiedCmd(false), 1800);
    } catch {
      // clipboard unavailable in headless test
    }
  };

  const handleDownloadRecipe = () => {
    const blob = new Blob([JSON.stringify({ summary: s, recipe: session.recipe }, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `robodata-curation-${session.session_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>清洗前后对比战报 &amp; 导出标准 LeRobot v3.0</DialogTitle>
          <DialogDescription>
            原始目录保持 100% 只读不变；导出目录附带 QUALITY_REPORT.json / .md 体检证书，可直接喂给 lerobot-train。
          </DialogDescription>
        </DialogHeader>

        {/* Before / After Summary Hero Card */}
        <div className="mb-4 grid grid-cols-4 gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3">
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">有效轨迹数</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.episodes_before} → <span className="text-sky-400">{s.episodes_after}</span>
            </div>
            <div className="text-[10px] text-[var(--danger)]">剔除 {s.dropped_count} 条坏片</div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">总训练帧数</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.frames_before} → <span className="text-sky-400">{s.frames_after}</span>
            </div>
            <div className="text-[10px] text-[var(--warn)]">
              裁剪 {s.trimmed_episodes} 条 · 省 {s.frame_savings_pct}% 脏帧
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">平均质量分</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--ok)]">
              {s.avg_score_before} → {s.avg_score_after}
            </div>
            <div className="text-[10px] text-[var(--ok)]">
              {s.score_delta >= 0 ? `+${s.score_delta}` : s.score_delta} 分提升
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[var(--fg-muted)]">硬故障残留</div>
            <div className="mt-1 font-mono text-sm font-bold text-[var(--fg-primary)]">
              {s.hard_errors_before} →{' '}
              <span className={s.hard_errors_after === 0 ? 'text-[var(--ok)]' : 'text-[var(--danger)]'}>
                {s.hard_errors_after}
              </span>
            </div>
            <div className="text-[10px] text-[var(--fg-muted)]">
              {s.hard_errors_after === 0 ? '已全部清零' : '仍有未剔除故障'}
            </div>
          </div>
        </div>

        {/* Dual Export Mode Selection */}
        {isFrameSource ? (
          <div className="mb-4 rounded-lg border border-sky-500/40 bg-sky-500/10 p-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
                <Sparkles className="h-3.5 w-3.5 text-sky-400" />
                统一洗练转码导出标准 LeRobot v3.0
              </span>
              <Badge variant="accent">{session.format_version} → v3.0</Badge>
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
              一步完成「剔除坏片 + 首尾裁剪 + 格式转换」：将保留帧自动编码为标准 H264 MP4 与对齐 Parquet，直接喂给 lerobot-train / OpenPI。
            </p>
          </div>
        ) : (
        <div className="mb-4 grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={() => setMode('logical')}
            className={cn(
              'rounded-lg border p-3 text-left transition-all cursor-pointer',
              mode === 'logical'
                ? 'border-sky-500/60 bg-sky-500/10'
                : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]',
            )}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                <Zap className="h-3.5 w-3.5 text-sky-400" />
                极速逻辑导出 (默认)
              </span>
              <Badge variant="accent">~0.2s</Badge>
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
              硬链接原 MP4 零重编码损耗，精准收紧 v3.0 起止时间戳与干净 Parquet，秒出即训。
            </p>
          </button>

          <button
            type="button"
            onClick={() => setMode('physical')}
            className={cn(
              'rounded-lg border p-3 text-left transition-all cursor-pointer',
              mode === 'physical'
                ? 'border-sky-500/60 bg-sky-500/10'
                : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]',
            )}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg-primary)]">
                <HardDrive className="h-3.5 w-3.5 text-amber-400" />
                物理瘦身导出
              </span>
              <Badge variant="warn">省磁盘</Badge>
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--fg-secondary)]">
              用 PyAV 物理重切重编码视频，把剔除的坏片和裁掉的发呆帧彻底从 MP4 字节中移除。
            </p>
          </button>
        </div>
        )}

        {/* Target Directory */}
        <div className="mb-4 space-y-1.5">
          <label className="text-xs font-medium text-[var(--fg-secondary)]">
            目标导出目录（留空则自动生成在默认导出目录）
          </label>
          <Input
            value={outputDir}
            onChange={(e) => setOutputDir(e.target.value)}
            placeholder={`留空默认写入 ${defaultExportRoot}`}
          />
        </div>

        {/* Official CLI Command Copy Box */}
        <div className="mb-4 space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium text-[var(--fg-muted)]">
              官方 lerobot-edit-dataset 等效命令
            </span>
            <div className="flex items-center gap-1.5">
              <Button variant="ghost" size="xs" onClick={handleDownloadRecipe}>
                <FileJson className="h-3 w-3" />
                <span>下载 JSON 配方</span>
              </Button>
              <Button variant="ghost" size="xs" onClick={handleCopyCli}>
                {copiedCmd ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
                <span>{copiedCmd ? '已复制' : '复制命令'}</span>
              </Button>
            </div>
          </div>
          <pre className="overflow-x-auto rounded-md border border-[var(--border-subtle)] bg-black/30 p-2 font-mono text-[11px] text-[var(--fg-secondary)]">
            {s.lerobot_edit_command}
          </pre>
        </div>

        {error && (
          <div className="mb-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        {result && (
          <div className="mb-3 rounded-lg border border-[var(--ok)]/35 bg-[var(--ok-soft)] p-3 text-xs text-[var(--ok)]">
            <div className="flex items-center gap-1.5 font-semibold">
              <Sparkles className="h-4 w-4" />
              <span>
                导出成功！（{result.mode === 'logical' ? '极速逻辑' : '物理瘦身'} · 耗时 {result.elapsed_ms} ms）
              </span>
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--fg-primary)] break-all">
              {result.output_dir}
            </div>
            <div className="mt-1 text-[11px] text-[var(--fg-secondary)]">
              已写出 {result.episodes_exported} 条干净轨迹 / {result.frames_exported} 帧，已附带 QUALITY_REPORT.json。
            </div>
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="md" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          <Button
            variant="default"
            size="md"
            disabled={exporting || s.episodes_after === 0}
            onClick={handleRunExport}
          >
            {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
            <span>
              {exporting ? '正在导出 LeRobot v3.0…' : `一键导出 ${s.episodes_after} 条干净 LeRobot v3.0`}
            </span>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
