import { useState } from 'react';
import { ChevronDown, ChevronRight, SlidersHorizontal } from 'lucide-react';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { ExportFormatOption, TransformSpec } from '../types';

interface TransformToolboxPanelProps {
  exportFormat: ExportFormatOption;
  onExportFormatChange: (fmt: ExportFormatOption) => void;
  transforms: TransformSpec;
  onTransformsChange: (next: TransformSpec) => void;
  sourceFps?: number;
}

export function validateTransformSpec(spec: TransformSpec, lang: 'zh' | 'en' = 'zh'): string | null {
  if (spec.target_fps != null) {
    if (!Number.isFinite(spec.target_fps) || !Number.isInteger(spec.target_fps) || spec.target_fps < 1 || spec.target_fps > 240) {
      return lang === 'en'
        ? 'Target FPS must be an integer between 1 and 240 Hz'
        : '目标帧率必须是 1 到 240 之间的整数 (Hz)';
    }
  }
  const hasW = spec.resize_width != null;
  const hasH = spec.resize_height != null;
  if (hasW !== hasH) {
    return lang === 'en'
      ? 'Resize width and height must both be provided or both be blank'
      : '缩放宽度和高度必须同时填写或同时留空';
  }
  if (hasW && hasH) {
    const w = spec.resize_width!;
    const h = spec.resize_height!;
    if (!Number.isInteger(w) || !Number.isInteger(h) || w < 32 || w > 3840 || h < 32 || h > 3840) {
      return lang === 'en'
        ? 'Resize dimensions must be integers between 32 and 3840 px'
        : '缩放宽高必须是 32 到 3840 之间的整数像素';
    }
  }
  return null;
}

export function TransformToolboxPanel({
  exportFormat,
  onExportFormatChange,
  transforms,
  onTransformsChange,
  sourceFps,
}: TransformToolboxPanelProps) {
  const { lang, t } = useI18n();
  const [open, setOpen] = useState(false);
  const validationError = validateTransformSpec(transforms, lang);

  const hasActive = Boolean(
    transforms.target_fps != null ||
      transforms.resize_width != null ||
      transforms.resize_height != null ||
      (transforms.unit_convert && transforms.unit_convert !== 'none') ||
      (transforms.action_mode && transforms.action_mode !== 'keep'),
  );

  return (
    <div className="space-y-2.5 text-xs">
      {/* Multi-Format Export Target Selector */}
      <div className="space-y-1">
        <div className="text-[11px] font-medium text-[var(--fg-muted)]">
          {t('导出目标格式', 'Target Export Format')}
        </div>
        <div className="grid grid-cols-3 gap-1.5">
          {([
            { id: 'lerobot_v3', zh: 'LeRobot v3.0', en: 'LeRobot v3.0', hint: 'OpenPI / v0.4+' },
            { id: 'lerobot_v21', zh: 'LeRobot v2.1', en: 'LeRobot v2.1', hint: 'Legacy ACT/DP' },
            { id: 'aloha_hdf5', zh: 'ALOHA HDF5', en: 'ALOHA HDF5', hint: 'episode_i.hdf5' },
          ] as const).map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => onExportFormatChange(opt.id)}
              className={cn(
                'rounded-lg border px-2.5 py-1.5 text-left cursor-pointer',
                exportFormat === opt.id
                  ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/20 dark:text-indigo-200'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--fg-secondary)]',
              )}
            >
              <div className="font-semibold text-[11px]">{lang === 'en' ? opt.en : opt.zh}</div>
              <div className="text-[10px] opacity-75">{opt.hint}</div>
            </button>
          ))}
        </div>
      </div>

      {/* Collapsible Post-Processing Transform Toolbox */}
      <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center justify-between px-3 py-2 text-left text-[11px] font-medium text-[var(--fg-primary)] cursor-pointer"
        >
          <span className="inline-flex items-center gap-1.5">
            <SlidersHorizontal className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
            <span>{t('后处理变换工具箱（降频 / 缩放 / 单位 / 增量动作）', 'Transform Toolbox (FPS / Resize / Units / Delta)')}</span>
            {hasActive && (
              <span className="rounded-full bg-indigo-600/15 px-1.5 py-0.5 text-[10px] text-indigo-700 dark:text-indigo-300">
                {t('已启用', 'Active')}
              </span>
            )}
          </span>
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>

        {open && (
          <div className="border-t border-[var(--border-subtle)] p-3 space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {/* FPS Resample */}
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11px] text-[var(--fg-muted)]">
                  <span>{t('目标帧率重采样 (Hz)', 'Target FPS Resample')}</span>
                  <div className="flex gap-1">
                    {[10, 20, 30].map((hz) => (
                      <button
                        key={hz}
                        type="button"
                        onClick={() => onTransformsChange({ ...transforms, target_fps: hz })}
                        className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] hover:border-indigo-400 cursor-pointer"
                      >
                        {hz}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => onTransformsChange({ ...transforms, target_fps: null })}
                      className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] cursor-pointer"
                    >
                      {t('原速', 'Orig')}
                    </button>
                  </div>
                </div>
                <Input
                  type="number"
                  min={1}
                  max={240}
                  step={1}
                  value={transforms.target_fps ?? ''}
                  placeholder={sourceFps ? `${sourceFps} Hz (${t('保持原速', 'keep')})` : t('留空保持原帧率', 'Keep source FPS')}
                  onChange={(e) => {
                    const v = e.target.value.trim();
                    const n = v ? Number(v) : null;
                    onTransformsChange({ ...transforms, target_fps: n != null && Number.isFinite(n) ? n : null });
                  }}
                  className="h-8 text-xs"
                />
              </div>

              {/* Resolution Resize + Center Crop */}
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11px] text-[var(--fg-muted)]">
                  <span>{t('统一图像分辨率', 'Resize Video')}</span>
                  <div className="flex gap-1">
                    {([
                      [224, 224],
                      [320, 240],
                      [640, 480],
                    ] as const).map(([w, h]) => (
                      <button
                        key={`${w}x${h}`}
                        type="button"
                        onClick={() => onTransformsChange({ ...transforms, resize_width: w, resize_height: h })}
                        className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] hover:border-indigo-400 cursor-pointer"
                      >
                        {w}×{h}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => onTransformsChange({ ...transforms, resize_width: null, resize_height: null, crop_mode: 'none' })}
                      className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] cursor-pointer"
                    >
                      {t('原图', 'Orig')}
                    </button>
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <Input
                    type="number"
                    min={32}
                    max={3840}
                    step={2}
                    placeholder="W"
                    value={transforms.resize_width ?? ''}
                    onChange={(e) =>
                      onTransformsChange({ ...transforms, resize_width: e.target.value.trim() ? Number(e.target.value) : null })
                    }
                    className="h-8 text-xs"
                  />
                  <span className="text-[var(--fg-muted)]">×</span>
                  <Input
                    type="number"
                    min={32}
                    max={3840}
                    step={2}
                    placeholder="H"
                    value={transforms.resize_height ?? ''}
                    onChange={(e) =>
                      onTransformsChange({ ...transforms, resize_height: e.target.value.trim() ? Number(e.target.value) : null })
                    }
                    className="h-8 text-xs"
                  />
                  <select
                    value={transforms.crop_mode || 'none'}
                    onChange={(e) => onTransformsChange({ ...transforms, crop_mode: e.target.value as 'none' | 'center' })}
                    className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 text-[11px]"
                  >
                    <option value="none">{t('直接缩放', 'Stretch')}</option>
                    <option value="center">{t('居中裁剪', 'Center Crop')}</option>
                  </select>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div className="space-y-1">
                <label className="text-[11px] text-[var(--fg-muted)]">{t('关节角度单位换算', 'Joint Unit Conversion')}</label>
                <select
                  value={transforms.unit_convert || 'none'}
                  onChange={(e) =>
                    onTransformsChange({ ...transforms, unit_convert: e.target.value as TransformSpec['unit_convert'] })
                  }
                  className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 text-xs"
                >
                  <option value="none">{t('保持原单位', 'Keep Original')}</option>
                  <option value="deg2rad">{t('角度 → 弧度 (deg → rad)', 'Degrees → Radians')}</option>
                  <option value="rad2deg">{t('弧度 → 角度 (rad → deg)', 'Radians → Degrees')}</option>
                </select>
              </div>
              <div className="space-y-1">
                <label className="text-[11px] text-[var(--fg-muted)]">{t('动作空间表示', 'Action Representation')}</label>
                <select
                  value={transforms.action_mode || 'keep'}
                  onChange={(e) =>
                    onTransformsChange({ ...transforms, action_mode: e.target.value as TransformSpec['action_mode'] })
                  }
                  className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 text-xs"
                >
                  <option value="keep">{t('保持原样', 'Keep Original')}</option>
                  <option value="abs_to_delta">{t('绝对动作 → 增量动作 (Delta)', 'Absolute → Delta')}</option>
                  <option value="delta_to_abs">{t('增量动作 → 绝对动作 (Abs)', 'Delta → Absolute')}</option>
                </select>
              </div>
            </div>

            {validationError && (
              <div role="alert" className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-2.5 py-1.5 text-[11px] text-[var(--danger)]">
                {validationError}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
