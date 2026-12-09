import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  FolderGit2,
  FolderOpen,
  FolderSearch,
  HardDrive,
  Loader2,
  Plus,
  SearchCheck,
  Sparkles,
  Trash2,
  Zap,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import type { MergeProbeResponse, MergeRunResponse } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

interface MergeModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  browseEnabled?: boolean;
  initialSourcePath?: string;
  defaultExportRoot: string;
  onOpenMergedDataset: (path: string) => void;
}

export function MergeModal({
  open,
  onOpenChange,
  browseEnabled = true,
  initialSourcePath,
  defaultExportRoot,
  onOpenMergedDataset,
}: MergeModalProps) {
  const [sources, setSources] = useState<string[]>([initialSourcePath || '', '']);
  const [probe, setProbe] = useState<MergeProbeResponse | null>(null);
  const [probing, setProbing] = useState(false);
  const [probeError, setProbeError] = useState('');

  const [mode, setMode] = useState<'safe_sharded' | 'reencode_h264'>('safe_sharded');
  const [cameraRemaps, setCameraRemaps] = useState<Record<string, Record<string, string>>>({});
  const [taskOverrides, setTaskOverrides] = useState<Record<string, string>>({});
  const [outputDir, setOutputDir] = useState('');
  const [minFrames, setMinFrames] = useState('16');
  const [skipShort, setSkipShort] = useState(true);
  const [valRatio, setValRatio] = useState('0');
  const [targetWidth, setTargetWidth] = useState('');
  const [targetHeight, setTargetHeight] = useState('');

  const [merging, setMerging] = useState(false);
  const [mergeError, setMergeError] = useState('');
  const [result, setResult] = useState<MergeRunResponse | null>(null);
  const [browseTarget, setBrowseTarget] = useState<null | { kind: 'source'; idx: number } | { kind: 'output' }>(null);

  useEffect(() => {
    if (!open) return;
    setResult(null);
    setMergeError('');
    setProbeError('');
    if (initialSourcePath) {
      setSources((prev) => {
        if (!prev[0]?.trim()) {
          return [initialSourcePath, ...prev.slice(1)];
        }
        return prev;
      });
    }
  }, [open, initialSourcePath]);

  const invalidateProbe = () => {
    setProbe(null);
    setCameraRemaps({});
    setTaskOverrides({});
    setMergeError('');
    setResult(null);
  };

  const updateSource = (idx: number, val: string) => {
    setSources((prev) => prev.map((s, i) => (i === idx ? val : s)));
    invalidateProbe();
  };

  const handleProbe = async () => {
    const clean = sources.map((s) => s.trim()).filter(Boolean);
    if (clean.length < 2) {
      setProbeError('请至少填写 2 个本地 LeRobot 数据集目录路径');
      return;
    }
    setProbing(true);
    setProbeError('');
    setMergeError('');
    setResult(null);
    try {
      const res = await studioApi.probeMerge(clean);
      setProbe(res);
      setCameraRemaps(res.suggested_camera_remaps || {});
      setTaskOverrides({});
    } catch (err) {
      setProbeError(err instanceof Error ? err.message : '预检失败');
    } finally {
      setProbing(false);
    }
  };

  const handleRunMerge = async () => {
    const clean = sources.map((s) => s.trim()).filter(Boolean);
    if (clean.length < 2) return;
    const parsedMinFrames = Number(minFrames);
    if (!minFrames.trim() || !Number.isInteger(parsedMinFrames) || parsedMinFrames < 1 || parsedMinFrames > 10000) {
      setMergeError('最短轨迹保护 (min_frames) 必须是 1 到 10000 之间的整数');
      return;
    }
    const parsedValRatio = Number(valRatio);
    if (!valRatio.trim() || !Number.isFinite(parsedValRatio) || parsedValRatio < 0 || parsedValRatio >= 0.5) {
      setMergeError('验证集切分比例 (val_ratio) 必须在 0 到 0.49 之间');
      return;
    }
    let parsedW: number | undefined;
    let parsedH: number | undefined;
    if (mode === 'reencode_h264') {
      const hasW = Boolean(targetWidth.trim());
      const hasH = Boolean(targetHeight.trim());
      if (hasW !== hasH) {
        setMergeError('目标视频宽度和高度必须同时填写或同时留空');
        return;
      }
      if (hasW && hasH) {
        const w = Number(targetWidth);
        const h = Number(targetHeight);
        if (!Number.isInteger(w) || !Number.isInteger(h) || w < 32 || w > 4096 || h < 32 || h > 4096) {
          setMergeError('目标视频宽高必须是 32 到 4096 之间的整数像素');
          return;
        }
        parsedW = w;
        parsedH = h;
      }
    }
    setMerging(true);
    setMergeError('');
    setResult(null);
    try {
      const res = await studioApi.runMerge({
        sources: clean,
        output_dir: outputDir.trim() || undefined,
        mode,
        camera_remaps: cameraRemaps,
        task_overrides: taskOverrides,
        min_frames: parsedMinFrames,
        skip_short: skipShort,
        val_ratio: parsedValRatio,
        target_width: parsedW,
        target_height: parsedH,
      });
      setResult(res);
    } catch (err) {
      setMergeError(err instanceof Error ? err.message : '合并失败');
    } finally {
      setMerging(false);
    }
  };

  return (
    <>
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[88vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderGit2 className="h-4 w-4 text-sky-400" />
            <span>多批次安全合并为标准 LeRobot v3.0</span>
          </DialogTitle>
          <DialogDescription>
            专治多天 / 多机合并时的视频 time_base 冲突与 FrameTimestampError（#5576 / #3177）：自动预检 FPS 与维度、映射对齐相机名并重算 meta/stats.json。
          </DialogDescription>
        </DialogHeader>

        {/* Step 1: Source directories */}
        <div className="mb-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[var(--fg-primary)]">
              1. 添加要合并的本地 LeRobot v2/v3 目录（原目录 100% 只读）
            </span>
            <Button
              variant="ghost"
              size="xs"
              onClick={() => {
                setSources((prev) => [...prev, '']);
                invalidateProbe();
              }}
            >
              <Plus className="h-3 w-3" />
              <span>增加源集</span>
            </Button>
          </div>
          {sources.map((src, idx) => (
            <div key={idx} className="flex items-center gap-2">
              <span className="w-12 shrink-0 font-mono text-[11px] text-[var(--fg-muted)]">
                源 #{idx}
              </span>
              <Input
                value={src}
                onChange={(e) => updateSource(idx, e.target.value)}
                placeholder={idx === 0 ? '基准数据集目录路径（定义目标相机名与 FPS）' : `第 ${idx + 1} 个待合并数据集目录路径`}
              />
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!browseEnabled}
                onClick={() => setBrowseTarget({ kind: 'source', idx })}
                title="浏览选择源数据集目录"
              >
                <FolderSearch className="h-3.5 w-3.5 text-sky-400" />
                <span>浏览</span>
              </Button>
              {sources.length > 2 && (
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`删除源 #${idx}`}
                  title="移除此源集"
                  onClick={() => {
                    setSources((prev) => prev.filter((_, i) => i !== idx));
                    invalidateProbe();
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-[var(--fg-muted)]" />
                </Button>
              )}
            </div>
          ))}
          <div className="flex justify-end">
            <Button variant="secondary" size="sm" disabled={probing} onClick={() => void handleProbe()}>
              {probing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <SearchCheck className="h-3.5 w-3.5 text-sky-400" />}
              <span>{probing ? '正在预检兼容性…' : '预检 FPS / 维度 / 相机 / Time-Base'}</span>
            </Button>
          </div>
        </div>

        {probeError && (
          <div className="mb-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {probeError}
          </div>
        )}

        {/* Step 2: Preflight Result + Camera Remap */}
        {probe && (
          <div className="mb-4 space-y-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold">
                <span>2. 兼容性预检结果</span>
                {probe.can_merge ? (
                  <Badge variant="good">可安全合并</Badge>
                ) : (
                  <Badge variant="error">存在冲突已拦截</Badge>
                )}
              </div>
              <div className="font-mono text-[11px] text-[var(--fg-secondary)]">
                合计 {probe.total_episodes} 条 / {probe.total_frames} 帧 · {probe.canonical_fps} FPS · DoF {probe.canonical_state_dim}/{probe.canonical_action_dim}
              </div>
            </div>

            {probe.blocking_errors.length > 0 && (
              <div className="space-y-1 rounded-md border border-[var(--danger)]/40 bg-[var(--danger-soft)] p-2.5 text-xs text-[var(--danger)]">
                {probe.blocking_errors.map((err, i) => (
                  <div key={i} className="flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>{err}</span>
                  </div>
                ))}
              </div>
            )}

            {probe.warnings.length > 0 && (
              <div className="space-y-1 rounded-md border border-amber-500/35 bg-amber-500/10 p-2.5 text-[11px] text-amber-300">
                {probe.warnings.map((w, i) => (
                  <div key={i}>• {w}</div>
                ))}
              </div>
            )}

            {/* Per-source schema + camera remap controls */}
            <div className="space-y-2">
              {probe.sources.map((src, sIdx) => (
                <div
                  key={`${sIdx}-${src.path}`}
                  className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 text-[11px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--fg-primary)]">
                      源 #{sIdx} · {src.name}{' '}
                      <span className="font-mono font-normal text-[var(--fg-muted)]">
                        ({src.codebase_version} · {src.total_episodes} ep / {src.total_frames}f · {src.fps} FPS)
                      </span>
                    </span>
                    <input
                      type="text"
                      value={taskOverrides[String(sIdx)] || ''}
                      onChange={(e) =>
                        setTaskOverrides((prev) => ({ ...prev, [String(sIdx)]: e.target.value }))
                      }
                      placeholder="可选：统一覆写该源集任务指令"
                      className="w-56 rounded border border-[var(--border-subtle)] bg-black/20 px-2 py-0.5 text-[11px] text-[var(--fg-primary)] outline-none focus:border-sky-400"
                    />
                  </div>
                  {sIdx > 0 &&
                    (src.cameras.some((c) => !probe.canonical_cameras.includes(c)) ||
                      probe.canonical_cameras.some((c) => !src.cameras.includes(c))) && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-2">
                      <span className="text-[var(--warn)]">相机映射对齐：</span>
                      {src.cameras.map((srcCam) => {
                        const mapped = cameraRemaps[String(sIdx)]?.[srcCam] ?? (probe.canonical_cameras.includes(srcCam) ? srcCam : '');
                        return (
                          <label key={srcCam} className="inline-flex items-center gap-1 font-mono">
                            <span className="text-[var(--fg-muted)]">{srcCam.replace('observation.images.', '')} →</span>
                            <select
                              value={mapped}
                              onChange={(e) =>
                                setCameraRemaps((prev) => ({
                                  ...prev,
                                  [String(sIdx)]: {
                                    ...(prev[String(sIdx)] || {}),
                                    [srcCam]: e.target.value,
                                  },
                                }))
                              }
                              className="rounded border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[11px] text-[var(--fg-primary)]"
                            >
                              <option value="">（忽略此路）</option>
                              {probe.canonical_cameras.map((cc) => (
                                <option key={cc} value={cc}>
                                  {cc.replace('observation.images.', '')}
                                </option>
                              ))}
                            </select>
                          </label>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Step 3: Merge Mode & Zero-Crash Options */}
        {probe?.can_merge && (
          <div className="mb-4 space-y-3">
            <div className="grid grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={() => setMode('safe_sharded')}
                className={cn(
                  'rounded-lg border p-2.5 text-left transition-all cursor-pointer',
                  mode === 'safe_sharded'
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)]',
                )}
              >
                <div className="flex items-center justify-between text-xs font-semibold">
                  <span className="inline-flex items-center gap-1.5">
                    <Zap className="h-3.5 w-3.5 text-sky-400" />
                    极速分片安全模式 (默认)
                  </span>
                  <Badge variant="accent">~0.5s 零漂移</Badge>
                </div>
                <p className="mt-1 text-[11px] text-[var(--fg-secondary)]">
                  各源 MP4 硬链接保留独立分片，绝不硬拼异构 time_base，彻底根除 FrameTimestampError。
                </p>
              </button>

              <button
                type="button"
                onClick={() => setMode('reencode_h264')}
                className={cn(
                  'rounded-lg border p-2.5 text-left transition-all cursor-pointer',
                  mode === 'reencode_h264'
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)]',
                )}
              >
                <div className="flex items-center justify-between text-xs font-semibold">
                  <span className="inline-flex items-center gap-1.5">
                    <HardDrive className="h-3.5 w-3.5 text-amber-400" />
                    统一 H.264 重编码
                  </span>
                  <Badge variant="warn">统一编码/分辨率</Badge>
                </div>
                <p className="mt-1 text-[11px] text-[var(--fg-secondary)]">
                  用 PyAV 按整数 PTS 重编码为单文件 H.264 yuv420p，自动对齐分辨率。
                </p>
              </button>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="space-y-1">
                <label className="text-[11px] text-[var(--fg-muted)]">最短轨迹保护 (min_frames)</label>
                <Input
                  type="number"
                  min={1}
                  max={10000}
                  aria-label="合并最短轨迹保护"
                  value={minFrames}
                  onChange={(e) => setMinFrames(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label className="text-[11px] text-[var(--fg-muted)]">验证集切分比例 (0–0.45)</label>
                <Input
                  type="number"
                  step="0.05"
                  min={0}
                  max={0.45}
                  aria-label="合并验证集切分比例"
                  value={valRatio}
                  onChange={(e) => setValRatio(e.target.value)}
                />
              </div>
              <div className="flex items-end pb-2">
                <label className="inline-flex items-center gap-1.5 text-[11px] text-[var(--fg-secondary)] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={skipShort}
                    onChange={(e) => setSkipShort(e.target.checked)}
                    className="accent-sky-500"
                  />
                  <span>自动跳过过短轨迹</span>
                </label>
              </div>
            </div>

            {mode === 'reencode_h264' && (
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div className="space-y-1">
                  <label className="text-[11px] text-[var(--fg-muted)]">目标宽度（可选，留空沿用源 #0）</label>
                  <Input
                    type="number"
                    min={16}
                    max={4096}
                    aria-label="目标视频宽度"
                    placeholder="例如：640"
                    value={targetWidth}
                    onChange={(e) => setTargetWidth(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[var(--fg-muted)]">目标高度（可选，留空沿用源 #0）</label>
                  <Input
                    type="number"
                    min={16}
                    max={4096}
                    aria-label="目标视频高度"
                    placeholder="例如：480"
                    value={targetHeight}
                    onChange={(e) => setTargetHeight(e.target.value)}
                  />
                </div>
              </div>
            )}

            <div className="space-y-1">
              <label className="text-[11px] text-[var(--fg-muted)]">目标合并目录（留空则自动写入默认导出目录）</label>
              <div className="flex items-center gap-1.5">
                <Input
                  value={outputDir}
                  onChange={(e) => setOutputDir(e.target.value)}
                  placeholder={`留空默认写入 ${defaultExportRoot}`}
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!browseEnabled}
                  onClick={() => setBrowseTarget({ kind: 'output' })}
                >
                  <FolderSearch className="h-3.5 w-3.5 text-sky-400" />
                  <span>浏览…</span>
                </Button>
              </div>
            </div>
          </div>
        )}

        {mergeError && (
          <div className="mb-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {mergeError}
          </div>
        )}

        {result && (
          <div className="mb-3 space-y-1.5 rounded-lg border border-[var(--ok)]/35 bg-[var(--ok-soft)] p-3 text-xs text-[var(--ok)]">
            <div className="flex items-center justify-between font-semibold">
              <span className="inline-flex items-center gap-1.5">
                <Sparkles className="h-4 w-4" />
                合并成功！（{result.episodes_merged} 条 / {result.frames_merged} 帧 · {result.elapsed_ms} ms）
              </span>
              <Button
                variant="default"
                size="xs"
                onClick={() => {
                  onOpenMergedDataset(result.output_dir);
                  onOpenChange(false);
                }}
              >
                <FolderOpen className="h-3 w-3" />
                <span>立即在 Studio 打开</span>
              </Button>
            </div>
            <div className="font-mono text-[11px] text-[var(--fg-primary)] break-all">{result.output_dir}</div>
            <div className="text-[11px] text-[var(--fg-secondary)]">
              已重算 meta/stats.json · 时间戳自检：{result.timestamp_verification.ok ? 'PASS' : 'WARN'}（最大漂移 {result.timestamp_verification.max_duration_drift_s}s）
            </div>
            {result.cross_device_copy && (
              <div className="text-[11px] text-amber-300">
                ℹ 检测到跨磁盘合并，已自动将 MP4 分片切换为安全文件拷贝（原目录仍 100% 只读）。
              </div>
            )}
            {result.stats_warnings.length > 0 && (
              <div className="text-[11px] text-amber-300">
                {result.stats_warnings.map((w, i) => (
                  <div key={i}>⚠ {w.message}</div>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="md" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          <Button
            variant="default"
            size="md"
            disabled={!probe?.can_merge || merging}
            onClick={() => void handleRunMerge()}
          >
            {merging ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderGit2 className="h-4 w-4" />}
            <span>{merging ? '正在安全合并…' : '一键安全合并 LeRobot v3.0'}</span>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
    <DirectoryBrowserModal
      open={browseTarget !== null}
      onOpenChange={(isOpen) => {
        if (!isOpen) setBrowseTarget(null);
      }}
      mode={browseTarget?.kind === 'output' ? 'output_dir' : 'open'}
      initialPath={
        browseTarget?.kind === 'source'
          ? sources[browseTarget.idx] || initialSourcePath
          : outputDir || defaultExportRoot
      }
      title={browseTarget?.kind === 'output' ? '选择合并输出目录' : '选择待合并的 LeRobot 源目录'}
      onSelect={(selected) => {
        if (browseTarget?.kind === 'source') {
          updateSource(browseTarget.idx, selected);
        } else if (browseTarget?.kind === 'output') {
          setOutputDir(selected);
        }
      }}
    />
    </>
  );
}
