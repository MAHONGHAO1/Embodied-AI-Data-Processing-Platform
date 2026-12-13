import { useEffect, useState } from 'react';
import {
  Check,
  CheckCircle2,
  Download,
  FolderOpen,
  FolderPlus,
  FolderSearch,
  Layers,
  Loader2,
  Play,
  Square,
  Trash2,
  Upload,
  XCircle,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { AccelModeOption, BatchQueueJob, BatchTemplate } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';
import { triggerJsonDownload } from './RecipeHandoffPopover';
import { TransformToolboxPanel, validateTransformSpec } from './TransformToolboxPanel';

interface BatchPipelineModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  defaultExportRoot: string;
  browseEnabled?: boolean;
}

export function BatchPipelineModal({
  open,
  onOpenChange,
  defaultExportRoot,
  browseEnabled = true,
}: BatchPipelineModalProps) {
  const { lang, t } = useI18n();
  const [sources, setSources] = useState<string[]>([]);
  const [newPath, setNewPath] = useState('');
  const [outputRoot, setOutputRoot] = useState('');
  const [template, setTemplate] = useState<BatchTemplate | null>(null);
  const [minFramesInput, setMinFramesInput] = useState('16');
  const [browseKind, setBrowseKind] = useState<'source' | 'batch_scan' | 'output' | null>(null);
  const [activeJob, setActiveJob] = useState<BatchQueueJob | null>(null);
  const [starting, setStarting] = useState(false);
  const [canceling, setCanceling] = useState(false);
  const [openingFolder, setOpeningFolder] = useState(false);
  const [openedFolderOk, setOpenedFolderOk] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setError('');
    setNotice('');
    setOpenedFolderOk(false);
    studioApi
      .getDefaultBatchTemplate()
      .then((res) => {
        if (!alive) return;
        setTemplate((prev) => {
          if (prev) return prev;
          setMinFramesInput(String(res.template.export.min_frames ?? 16));
          return res.template;
        });
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : String(err));
      });
    studioApi
      .listBatchQueue()
      .then((res) => {
        if (alive && res.jobs.length > 0) {
          setActiveJob((prev) => (prev ? res.jobs.find((j) => j.job_id === prev.job_id) ?? res.jobs[0] : res.jobs[0]));
        }
      })
      .catch((err) => {
        if (alive) console.warn('[BatchPipeline] Failed to load batch queue:', err);
      });
    return () => {
      alive = false;
    };
  }, [open]);

  const isJobActive = activeJob?.status === 'running' || activeJob?.status === 'queued';

  useEffect(() => {
    if (!open || !activeJob || !isJobActive) return;
    let alive = true;
    const timer = window.setInterval(() => {
      studioApi
        .getBatchQueueJob(activeJob.job_id)
        .then((job) => {
          if (alive) setActiveJob(job);
        })
        .catch((err) => {
          if (alive) console.warn('[BatchPipeline] Job poll failed:', err);
        });
    }, 600);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [open, activeJob?.job_id, isJobActive]);

  const addSource = (p: string) => {
    const clean = p.trim();
    if (!clean) return;
    setSources((prev) => (prev.includes(clean) ? prev : [...prev, clean]));
    setNewPath('');
  };

  const addManySources = (paths: string[]) => {
    setSources((prev) => {
      const next = [...prev];
      for (const raw of paths) {
        const clean = raw.trim();
        if (clean && !next.includes(clean)) next.push(clean);
      }
      return next;
    });
  };

  const handleExportTemplate = () => {
    if (!template) return;
    const parsedMinFrames = Number(minFramesInput);
    const exportTpl =
      minFramesInput.trim() && Number.isInteger(parsedMinFrames) && parsedMinFrames >= 1 && parsedMinFrames <= 10000
        ? { ...template, export: { ...template.export, min_frames: parsedMinFrames } }
        : template;
    triggerJsonDownload(`robodata-template-${template.name.replace(/\s+/g, '_')}.json`, exportTpl);
    setError('');
    setNotice(t('已开始下载批处理模板 JSON', 'Started downloading batch template JSON'));
  };

  const handleImportTemplateFile = async (file: File | undefined) => {
    if (!file) return;
    setError('');
    setNotice('');
    try {
      const txt = await file.text();
      const parsed = JSON.parse(txt);
      const res = await studioApi.validateBatchTemplate(parsed);
      setTemplate(res.template);
      setMinFramesInput(String(res.template.export.min_frames ?? 16));
      setNotice(t('已成功导入批处理模板 JSON', 'Imported batch template JSON'));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('模板 JSON 格式非法', 'Invalid template JSON'));
    }
  };

  const handleStart = async () => {
    if (sources.length === 0 || !template) return;
    const trErr = validateTransformSpec(template.export.transforms, lang);
    if (trErr) {
      setError(trErr);
      return;
    }
    const parsedMinFrames = Number(minFramesInput);
    if (!minFramesInput.trim() || !Number.isInteger(parsedMinFrames) || parsedMinFrames < 1 || parsedMinFrames > 10000) {
      setError(t('最短帧数 (min_frames) 必须是 1 到 10000 之间的整数', 'Min frames must be an integer between 1 and 10000'));
      return;
    }
    const effectiveTemplate: BatchTemplate = {
      ...template,
      export: { ...template.export, min_frames: parsedMinFrames },
    };
    setTemplate(effectiveTemplate);
    setStarting(true);
    setError('');
    setNotice('');
    try {
      const job = await studioApi.startBatchQueue({
        sources,
        output_root: outputRoot.trim() || undefined,
        template: effectiveTemplate,
      });
      setActiveJob(job);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('启动批处理失败', 'Failed to start batch queue'));
    } finally {
      setStarting(false);
    }
  };

  const handleCancel = async () => {
    if (!activeJob || canceling) return;
    setCanceling(true);
    setError('');
    try {
      const job = await studioApi.cancelBatchQueueJob(activeJob.job_id);
      setActiveJob(job);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('停止队列失败', 'Failed to cancel batch queue'));
    } finally {
      setCanceling(false);
    }
  };

  const handleOpenOutputFolder = async (outPath: string) => {
    if (openingFolder) return;
    setOpeningFolder(true);
    setError('');
    try {
      await studioApi.openFolder(outPath);
      setOpenedFolderOk(true);
      window.setTimeout(() => setOpenedFolderOk(false), 1800);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('无法打开输出目录', 'Failed to open output folder'));
    } finally {
      setOpeningFolder(false);
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-3xl max-h-[88vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-base">
              <Layers className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
              <span>{t('多目录批处理队列 & 共享清洗模板', 'Batch Queue Pipeline & Shareable Templates')}</span>
            </DialogTitle>
            <DialogDescription className="sr-only">
              {t('按统一质检与变换模板批量清洗导出多个数据集目录', 'Run automated curation and export across multiple dataset folders')}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 text-xs">
            {/* Step 1: Source Dataset List */}
            <div className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-[var(--fg-primary)]">
                  {t(`1. 待处理数据集队列（已选 ${sources.length} 个）`, `1. Dataset Queue (${sources.length} selected)`)}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button type="button" variant="outline" size="xs" disabled={!browseEnabled} onClick={() => setBrowseKind('batch_scan')}>
                    <FolderSearch className="h-3.5 w-3.5 text-sky-400" />
                    <span>{t('扫描总目录批量添加', 'Scan Folder & Multi-Select')}</span>
                  </Button>
                  <Button type="button" variant="outline" size="xs" disabled={!browseEnabled} onClick={() => setBrowseKind('source')}>
                    <FolderPlus className="h-3.5 w-3.5" />
                    <span>{t('浏览添加目录', 'Browse & Add')}</span>
                  </Button>
                </div>
              </div>
              <div className="flex gap-1.5">
                <Input
                  value={newPath}
                  onChange={(e) => setNewPath(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && addSource(newPath)}
                  placeholder={t('粘贴本地数据集目录路径后回车添加', 'Paste local dataset folder path and press Enter')}
                  className="h-8 text-xs"
                />
                <Button type="button" variant="secondary" size="sm" onClick={() => addSource(newPath)}>
                  {t('添加', 'Add')}
                </Button>
              </div>
              {sources.length > 0 && (
                <div className="max-h-32 overflow-y-auto space-y-1">
                  {sources.map((src) => (
                    <div
                      key={src}
                      className="flex items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-1.5 font-mono text-[11px]"
                    >
                      <span className="truncate">{src}</span>
                      <button
                        type="button"
                        onClick={() => setSources((prev) => prev.filter((x) => x !== src))}
                        className="text-[var(--fg-muted)] hover:text-[var(--danger)] cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Step 2: Template & Transforms */}
            {template && (
              <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[var(--fg-primary)]">
                    {t('2. 清洗规则与导出模板（支持团队导入/导出 JSON）', '2. Curation & Export Recipe Template')}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <label className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 py-1 text-[11px] cursor-pointer hover:border-indigo-400">
                      <Upload className="h-3 w-3" />
                      <span>{t('导入模板', 'Import JSON')}</span>
                      <input
                        type="file"
                        accept=".json"
                        className="hidden"
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          e.target.value = '';
                          void handleImportTemplateFile(file);
                        }}
                      />
                    </label>
                    <Button type="button" variant="outline" size="xs" onClick={handleExportTemplate}>
                      <Download className="h-3 w-3" />
                      <span>{t('导出模板', 'Export JSON')}</span>
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {([
                    ['trim_idle', t('自动裁头尾发呆', 'Trim idle')],
                    ['repair_spikes', t('修复孤立飞点', 'Repair spikes')],
                    ['align_tail', t('截齐相机尾差', 'Align tails')],
                    ['drop_bad', t('剔除 D 级坏片', 'Drop Grade D')],
                  ] as const).map(([key, label]) => (
                    <label key={key} className="flex items-center gap-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 py-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={template.auto_clean[key]}
                        onChange={(e) =>
                          setTemplate({
                            ...template,
                            auto_clean: { ...template.auto_clean, [key]: e.target.checked },
                          })
                        }
                        className="accent-indigo-600"
                      />
                      <span>{label}</span>
                    </label>
                  ))}
                </div>

                <TransformToolboxPanel
                  exportFormat={template.export.export_format}
                  onExportFormatChange={(fmt) =>
                    setTemplate({
                      ...template,
                      export: {
                        ...template.export,
                        export_format: fmt,
                        mode: fmt !== 'lerobot_v3' ? 'physical' : template.export.mode,
                      },
                    })
                  }
                  transforms={template.export.transforms}
                  onTransformsChange={(tr) => {
                    const hasTr = Boolean(
                      tr.target_fps != null ||
                        tr.resize_width != null ||
                        tr.resize_height != null ||
                        (tr.unit_convert && tr.unit_convert !== 'none') ||
                        (tr.action_mode && tr.action_mode !== 'keep'),
                    );
                    setTemplate({
                      ...template,
                      export: {
                        ...template.export,
                        transforms: tr,
                        mode: hasTr ? 'physical' : template.export.mode,
                      },
                    });
                  }}
                />

                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1">
                    <label className="text-[11px] text-[var(--fg-muted)]">{t('最短帧保护 (min_frames)', 'Min Frames')}</label>
                    <Input
                      type="number"
                      min={1}
                      max={10000}
                      value={minFramesInput}
                      onChange={(e) => {
                        const v = e.target.value;
                        setMinFramesInput(v);
                        const n = Number(v);
                        if (v.trim() && Number.isInteger(n) && n >= 1 && n <= 10000) {
                          setTemplate({
                            ...template,
                            export: { ...template.export, min_frames: n },
                          });
                        }
                      }}
                      className="h-8 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] text-[var(--fg-muted)]">{t('加速引擎', 'Acceleration')}</label>
                    <select
                      value={template.export.accel_mode || 'auto'}
                      onChange={(e) =>
                        setTemplate({
                          ...template,
                          export: { ...template.export, accel_mode: e.target.value as AccelModeOption },
                        })
                      }
                      className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 text-xs"
                    >
                      <option value="auto">{t('自动自适应', 'Auto')}</option>
                      <option value="gpu">{t('优先 GPU', 'Prefer GPU')}</option>
                      <option value="cpu_mp">{t('CPU 多进程', 'CPU Multi-Proc')}</option>
                      <option value="cpu_compat">{t('CPU 兼容', 'CPU Compat')}</option>
                    </select>
                  </div>
                </div>

                <div className="flex gap-1.5">
                  <Input
                    value={outputRoot}
                    onChange={(e) => setOutputRoot(e.target.value)}
                    placeholder={`${t('批量输出根目录（留空默认：', 'Batch output root (default: ')}${defaultExportRoot})`}
                    className="h-8 text-xs"
                  />
                  <Button type="button" variant="outline" size="sm" disabled={!browseEnabled} onClick={() => setBrowseKind('output')}>
                    {t('选目录', 'Browse')}
                  </Button>
                </div>
              </div>
            )}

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

            <div className="flex items-center justify-end gap-2">
              {isJobActive && (
                <Button type="button" variant="outline" size="sm" disabled={canceling} onClick={() => void handleCancel()}>
                  {canceling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5 text-[var(--danger)]" />}
                  <span>{canceling ? t('正在停止…', 'Canceling…') : t('停止剩余队列', 'Cancel Remaining')}</span>
                </Button>
              )}
              <Button
                type="button"
                variant="default"
                size="sm"
                disabled={starting || sources.length === 0 || !template || isJobActive}
                onClick={() => void handleStart()}
              >
                {starting || isJobActive ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                <span>{t(`启动批量清洗 (${sources.length} 个目录)`, `Run Batch Queue (${sources.length})`)}</span>
              </Button>
            </div>

            {/* Live Per-Dataset Queue Status Table */}
            {activeJob && (
              <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="font-semibold text-[var(--fg-primary)]">
                    {t(
                      `队列进度：${activeJob.completed}/${activeJob.total}（成功 ${activeJob.succeeded} · 失败 ${activeJob.failed}）`,
                      `Progress: ${activeJob.completed}/${activeJob.total} (${activeJob.succeeded} ok · ${activeJob.failed} failed)`,
                    )}
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    disabled={openingFolder}
                    onClick={() => void handleOpenOutputFolder(activeJob.output_root)}
                  >
                    {openingFolder ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : openedFolderOk ? (
                      <Check className="h-3 w-3 text-[var(--ok)]" />
                    ) : (
                      <FolderOpen className="h-3 w-3" />
                    )}
                    <span>{openedFolderOk ? t('已打开 ✓', 'Opened ✓') : t('打开输出目录', 'Open Output')}</span>
                  </Button>
                </div>
                <div className="space-y-1.5">
                  {activeJob.items.map((it) => (
                    <div
                      key={it.index}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-1.5"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        {it.status === 'done' && <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ok)] shrink-0" />}
                        {it.status === 'failed' && <XCircle className="h-3.5 w-3.5 text-[var(--danger)] shrink-0" />}
                        {it.status === 'running' && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500 shrink-0" />}
                        <span className="font-medium truncate">{it.name}</span>
                      </div>
                      <div className="font-mono text-[11px] text-[var(--fg-muted)]">
                        {it.status === 'done'
                          ? `${it.episodes_before}→${it.episodes_after} eps · ${it.frames_exported}f · ${it.avg_score_before}→${it.avg_score_after} (${it.elapsed_ms}ms)`
                          : it.status === 'failed'
                            ? it.error
                            : it.status}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      <DirectoryBrowserModal
        open={browseKind !== null}
        onOpenChange={(o) => !o && setBrowseKind(null)}
        mode={browseKind === 'output' ? 'output_dir' : 'open'}
        multiSelect={browseKind === 'batch_scan'}
        defaultScanMode={browseKind === 'batch_scan'}
        initialPath={browseKind === 'output' ? outputRoot || defaultExportRoot : undefined}
        title={
          browseKind === 'output'
            ? t('选择批量输出目录', 'Select Batch Output Root')
            : browseKind === 'batch_scan'
              ? t('扫描总目录并批量勾选入队数据集（支持全部格式）', 'Scan Root Folder & Multi-Select Datasets')
              : t('选择数据集目录加入队列', 'Add Dataset to Batch Queue')
        }
        onSelect={(p) => {
          if (browseKind === 'output') setOutputRoot(p);
          else addSource(p);
        }}
        onSelectMany={(paths) => addManySources(paths)}
      />
    </>
  );
}
