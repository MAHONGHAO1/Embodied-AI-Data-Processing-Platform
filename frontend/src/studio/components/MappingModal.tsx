import { useEffect, useState } from 'react';
import { Camera, Check, Loader2, SlidersHorizontal } from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { FieldMapping, FormatProbe } from '../types';

interface MappingModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  path: string;
  probe: FormatProbe | null;
  loading: boolean;
  error: string;
  onConfirm: (mapping: FieldMapping) => void;
}

export function MappingModal({
  open,
  onOpenChange,
  path,
  probe,
  loading,
  error,
  onConfirm,
}: MappingModalProps) {
  const { t } = useI18n();
  const [stateKey, setStateKey] = useState('');
  const [actionKey, setActionKey] = useState('');
  const [stateKeys, setStateKeys] = useState<string[]>([]);
  const [actionKeys, setActionKeys] = useState<string[]>([]);
  const [clockMode, setClockMode] = useState<'auto' | 'camera' | 'state'>('auto');
  const [cameraKeys, setCameraKeys] = useState<string[]>([]);
  const [fps, setFps] = useState('20');

  useEffect(() => {
    if (!probe) return;
    const validNumKeys = new Set(probe.numeric_candidates.map((c) => c.key));
    const validImgKeys = new Set(probe.image_candidates.map((c) => c.key));
    const fallbackNum = probe.suggested_mapping.state_key || probe.numeric_candidates[0]?.key || '';
    const base = probe.saved_mapping ?? probe.suggested_mapping;
    const safeState = base.state_key && validNumKeys.has(base.state_key) ? base.state_key : fallbackNum;
    const safeAction =
      base.action_key && validNumKeys.has(base.action_key)
        ? base.action_key
        : probe.suggested_mapping.action_key && validNumKeys.has(probe.suggested_mapping.action_key)
          ? probe.suggested_mapping.action_key
          : safeState;
    const rawStateList = (base.state_keys ?? probe.suggested_mapping.state_keys ?? []).filter((k) => validNumKeys.has(k));
    const rawActionList = (base.action_keys ?? probe.suggested_mapping.action_keys ?? []).filter((k) => validNumKeys.has(k));
    const rawCams = base.camera_keys ?? probe.suggested_mapping.camera_keys ?? probe.image_candidates.map((c) => c.key);
    const safeCams = rawCams.filter((k) => validImgKeys.has(k));
    setStateKey(safeState);
    setActionKey(safeAction);
    setStateKeys(rawStateList.length > 0 ? rawStateList : safeState ? [safeState] : []);
    setActionKeys(rawActionList.length > 0 ? rawActionList : safeAction ? [safeAction] : []);
    setClockMode(base.clock_mode ?? probe.suggested_mapping.clock_mode ?? 'auto');
    setCameraKeys(safeCams.length > 0 ? safeCams : probe.suggested_mapping.camera_keys ?? []);
    setFps(String(base.fps || probe.suggested_mapping.fps || 20));
  }, [probe]);

  if (!probe) return null;

  const isTopicFmt = probe.format_kind === 'mcap' || probe.format_kind === 'rosbag';
  const isMultiTopicMcap = probe.format_kind === 'mcap' && probe.numeric_candidates.length >= 3;
  const toggleTopicKey = (list: string[], setter: (next: string[]) => void, key: string) => {
    const next = list.includes(key) ? list.filter((item) => item !== key) : [...list, key];
    if (next.length > 0) setter(next);
  };
  const formatTitle =
    probe.format_kind === 'mcap'
      ? t('ROS 2 MCAP Topic 映射确认', 'ROS 2 MCAP Topic Mapping')
      : probe.format_kind === 'rosbag'
        ? t('ROS 1 Bag Topic 映射确认', 'ROS 1 Bag Topic Mapping')
        : probe.format_kind === 'rlds'
          ? t('RLDS (OXE) 字段映射确认', 'RLDS (OXE) Field Mapping')
          : t('HDF5 字段映射确认', 'HDF5 Field Mapping');
  const toggleCam = (key: string) => {
    setCameraKeys((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key],
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-sky-400" />
            <span>{formatTitle}</span>
            <Badge variant="accent">{t(`${probe.episode_count} 条轨迹`, `${probe.episode_count} eps`)}</Badge>
          </DialogTitle>
          <DialogDescription>
            {t(
              '未命中内置预设命名，请指认哪一路是状态、动作和相机（确认一次后同目录自动记住，源目录 100% 只读）。',
              'Custom schema detected. Select state, action, and camera streams (remembered per folder; source remains 100% read-only).',
            )}
          </DialogDescription>
        </DialogHeader>

        <div className="mb-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--fg-secondary)] truncate">
          {path}
        </div>

        <form
          className="space-y-3.5"
          onSubmit={(e) => {
            e.preventDefault();
            if (loading) return;
            const effStateKeys = isMultiTopicMcap ? stateKeys : stateKey ? [stateKey] : [];
            const effActionKeys = isMultiTopicMcap ? actionKeys : actionKey ? [actionKey] : effStateKeys;
            if (effStateKeys.length === 0) return;
            onConfirm({
              state_key: effStateKeys[0],
              action_key: effActionKeys[0] || effStateKeys[0],
              ...(isMultiTopicMcap ? { state_keys: effStateKeys, action_keys: effActionKeys, clock_mode: clockMode } : {}),
              camera_keys: cameraKeys,
              timestamp_key: probe.suggested_mapping.timestamp_key ?? null,
              fps: Math.max(1, Number(fps) || 20),
            });
          }}
        >
          {isMultiTopicMcap ? (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-[var(--fg-secondary)]">
                    {t(`关节状态拼接（已选 ${stateKeys.length} 路 Topic）`, `State Topics (${stateKeys.length} concatenated)`)}
                  </label>
                  <span className="text-[11px] text-[var(--fg-muted)]">{t('双臂/夹爪可多选自动横向拼接', 'Multi-select for dual-arm + grippers')}</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {probe.numeric_candidates.map((c) => {
                    const selected = stateKeys.includes(c.key);
                    return (
                      <button
                        key={`st-${c.key}`}
                        type="button"
                        onClick={() => toggleTopicKey(stateKeys, setStateKeys, c.key)}
                        className={cn(
                          'inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-mono transition-colors cursor-pointer',
                          selected
                            ? 'border-sky-500/60 bg-sky-500/15 text-[var(--fg-primary)]'
                            : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
                        )}
                      >
                        {selected && <Check className="h-3 w-3 text-sky-400" />}
                        <span>{c.key}</span>
                        <span className="text-[10px] text-[var(--fg-muted)]">{c.length}f</span>
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t(`控制动作拼接（已选 ${actionKeys.length} 路 Topic）`, `Action Topics (${actionKeys.length} concatenated)`)}
                </label>
                <div className="flex flex-wrap gap-1.5">
                  {probe.numeric_candidates.map((c) => {
                    const selected = actionKeys.includes(c.key);
                    return (
                      <button
                        key={`ac-${c.key}`}
                        type="button"
                        onClick={() => toggleTopicKey(actionKeys, setActionKeys, c.key)}
                        className={cn(
                          'inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-mono transition-colors cursor-pointer',
                          selected
                            ? 'border-emerald-500/60 bg-emerald-500/15 text-[var(--fg-primary)]'
                            : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
                        )}
                      >
                        {selected && <Check className="h-3 w-3 text-emerald-400" />}
                        <span>{c.key}</span>
                        <span className="text-[10px] text-[var(--fg-muted)]">{c.length}f</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t('关节状态', 'Joint State')} ({isTopicFmt ? 'State Topic' : 'observation.state'})
                </label>
                <select
                  aria-label={t('关节状态字段', 'Joint state field')}
                  value={stateKey}
                  onChange={(e) => setStateKey(e.target.value)}
                  className="flex h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-2 text-xs text-[var(--fg-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/60"
                >
                  {probe.numeric_candidates.map((c) => (
                    <option key={c.key} value={c.key}>
                      {c.key} ({c.schema ? `${c.schema.split('/').pop()} · ${c.length}` : `${c.shape?.join('×')}`})
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">
                  {t('控制动作', 'Control Action')} ({isTopicFmt ? 'Action Topic' : 'action'})
                </label>
                <select
                  aria-label={t('控制动作字段', 'Control action field')}
                  value={actionKey}
                  onChange={(e) => setActionKey(e.target.value)}
                  className="flex h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-2 text-xs text-[var(--fg-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/60"
                >
                  {probe.numeric_candidates.map((c) => (
                    <option key={c.key} value={c.key}>
                      {c.key} ({c.schema ? `${c.schema.split('/').pop()} · ${c.length}` : `${c.shape?.join('×')}`})
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-[var(--fg-secondary)]">
                {t(
                  `多路相机图像流（已选 ${cameraKeys.length}/${probe.image_candidates.length}）`,
                  `Camera Streams (${cameraKeys.length}/${probe.image_candidates.length} selected)`,
                )}
              </label>
              <span className="text-[11px] text-[var(--fg-muted)]">{t('免全量转码，按帧懒加载直出', 'Zero-transcode lazy frame stream')}</span>
            </div>
            {probe.image_candidates.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--border-strong)] px-3 py-2 text-xs text-[var(--fg-muted)]">
                {t('未检测到图像字段，将以纯关节时序模式打开。', 'No image streams detected; opening in joint-only mode.')}
              </div>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {probe.image_candidates.map((cam) => {
                  const selected = cameraKeys.includes(cam.key);
                  return (
                    <button
                      key={cam.key}
                      type="button"
                      onClick={() => toggleCam(cam.key)}
                      className={cn(
                        'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs transition-colors cursor-pointer',
                        selected
                          ? 'border-sky-500/60 bg-sky-500/15 text-[var(--fg-primary)]'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-muted)] hover:text-[var(--fg-primary)]',
                      )}
                    >
                      {selected ? <Check className="h-3 w-3 text-sky-400" /> : <Camera className="h-3 w-3" />}
                      <span className="font-mono text-[11px]">{cam.key}</span>
                      <span className="text-[10px] text-[var(--fg-muted)]">
                        {cam.width && cam.height ? `${cam.width}×${cam.height}` : `${cam.length}f`}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <div className="w-36 space-y-1">
              <label className="text-xs font-medium text-[var(--fg-secondary)]">{t('采样频率 (FPS)', 'Sampling Rate (FPS)')}</label>
              <Input type="number" min={1} max={240} step="0.5" value={fps} onChange={(e) => setFps(e.target.value)} />
            </div>
            {isMultiTopicMcap && (
              <div className="min-w-[200px] flex-1 space-y-1">
                <label className="text-xs font-medium text-[var(--fg-secondary)]">{t('时间基准时钟', 'Reference Clock')}</label>
                <select
                  aria-label={t('时间基准时钟', 'Reference clock')}
                  value={clockMode}
                  onChange={(e) => setClockMode(e.target.value as 'auto' | 'camera' | 'state')}
                  className="flex h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-2 text-xs text-[var(--fg-primary)]"
                >
                  <option value="camera">{t('按相机时钟对齐（防高频关节重复帧·推荐）', 'Camera clock (avoid duplicate frames · recommended)')}</option>
                  <option value="state">{t('按关节状态时钟对齐（保留全部高频帧）', 'State clock (keep full high-rate joint frames)')}</option>
                  <option value="auto">{t('自动选择（高频关节自动对齐相机）', 'Auto (align high-rate joints to camera)')}</option>
                </select>
              </div>
            )}
          </div>

          {error && (
            <div className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <Button variant="ghost" size="md" onClick={() => onOpenChange(false)}>
              {t('取消', 'Cancel')}
            </Button>
            <Button type="submit" variant="default" size="md" disabled={loading || !stateKey}>
              {loading && <Loader2 className="h-4 w-4 animate-spin" />}
              <span>{loading ? t('正在零拷贝打开…', 'Opening zero-copy…') : t('确认映射并秒开', 'Confirm & Open')}</span>
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
