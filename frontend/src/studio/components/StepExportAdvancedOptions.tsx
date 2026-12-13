import { Check, ChevronDown, ChevronRight, Copy, HardDrive, Zap } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { translateBackendText } from '../i18n_messages';
import type { AccelModeOption, ExportFormatOption, TransformSpec } from '../types';
import { TransformToolboxPanel } from './TransformToolboxPanel';

interface StepExportAdvancedOptionsProps {
  advancedOpen: boolean;
  onToggleOpen: () => void;
  requiresPhysical: boolean;
  mode: 'logical' | 'physical';
  onModeChange: (mode: 'logical' | 'physical') => void;
  exportFormat: ExportFormatOption;
  onExportFormatChange: (fmt: ExportFormatOption) => void;
  transforms: TransformSpec;
  onTransformsChange: (next: TransformSpec) => void;
  sourceFps: number;
  accelMode: AccelModeOption;
  onAccelModeChange: (mode: AccelModeOption) => void;
  onOpenSettingsClick?: () => void;
  minFrames: string;
  onMinFramesChange: (val: string) => void;
  skipShort: boolean;
  onSkipShortChange: (checked: boolean) => void;
  valRatio: string;
  onValRatioChange: (val: string) => void;
  hasSegments: boolean;
  subtaskMode: 'split_episodes' | 'dense_task_index';
  onSubtaskModeChange: (mode: 'split_episodes' | 'dense_task_index') => void;
  lerobotEditCommand: string;
  copiedCli: boolean;
  onCopyCli: () => void;
}

export function StepExportAdvancedOptions({
  advancedOpen,
  onToggleOpen,
  requiresPhysical,
  mode,
  onModeChange,
  exportFormat,
  onExportFormatChange,
  transforms,
  onTransformsChange,
  sourceFps,
  accelMode,
  onAccelModeChange,
  onOpenSettingsClick,
  minFrames,
  onMinFramesChange,
  skipShort,
  onSkipShortChange,
  valRatio,
  onValRatioChange,
  hasSegments,
  subtaskMode,
  onSubtaskModeChange,
  lerobotEditCommand,
  copiedCli,
  onCopyCli,
}: StepExportAdvancedOptionsProps) {
  const { lang, t } = useI18n();

  return (
    <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60">
      <button
        type="button"
        onClick={onToggleOpen}
        className="flex w-full items-center justify-between px-3.5 py-2 text-xs font-medium text-[var(--fg-secondary)] hover:text-[var(--fg-primary)] cursor-pointer"
      >
        <span>{t('更多高级设置', 'Advanced Options')}</span>
        {advancedOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      </button>

      {advancedOpen && (
        <div className="border-t border-[var(--border-subtle)] p-3.5 space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={requiresPhysical}
              onClick={() => !requiresPhysical && onModeChange('logical')}
              className={cn(
                'flex items-center gap-1.5 rounded-lg border px-3 py-2 text-left font-medium',
                requiresPhysical ? 'opacity-45 cursor-not-allowed' : 'cursor-pointer',
                !requiresPhysical && mode === 'logical'
                  ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
              )}
            >
              <Zap className="h-3.5 w-3.5 shrink-0" />
              <span>{t('极速硬链接', 'Zero-Copy Hardlink')}</span>
            </button>

            <button
              type="button"
              onClick={() => onModeChange('physical')}
              className={cn(
                'flex items-center gap-1.5 rounded-lg border px-3 py-2 text-left font-medium cursor-pointer',
                requiresPhysical || mode === 'physical'
                  ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
              )}
            >
              <HardDrive className="h-3.5 w-3.5 shrink-0" />
              <span>{t('物理重切打包', 'Physical Re-Cut H.264')}</span>
            </button>
          </div>

          <TransformToolboxPanel
            exportFormat={exportFormat}
            onExportFormatChange={onExportFormatChange}
            transforms={transforms}
            onTransformsChange={onTransformsChange}
            sourceFps={sourceFps}
          />

          {(requiresPhysical || mode === 'physical') && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-[11px] text-[var(--fg-muted)]">
                <span>{t('加速引擎（本次覆盖）', 'Acceleration Engine (Override)')}</span>
                {onOpenSettingsClick && (
                  <button
                    type="button"
                    onClick={onOpenSettingsClick}
                    className="text-indigo-600 dark:text-indigo-400 hover:underline cursor-pointer"
                  >
                    {t('查看硬件自检 / 全局设置', 'Hardware check & global settings')}
                  </button>
                )}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
                {([
                  { id: 'auto', zh: '自动自适应', en: 'Auto' },
                  { id: 'gpu', zh: '优先 GPU', en: 'Prefer GPU' },
                  { id: 'cpu_mp', zh: 'CPU 多进程', en: 'CPU Multi-Proc' },
                  { id: 'cpu_compat', zh: 'CPU 兼容', en: 'CPU Compat' },
                ] as const).map((opt) => {
                  const active = accelMode === opt.id || (opt.id === 'cpu_compat' && accelMode === 'compat');
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => onAccelModeChange(opt.id)}
                      className={cn(
                        'rounded-lg border px-2 py-1.5 text-center font-medium cursor-pointer text-[11px]',
                        active
                          ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                      )}
                    >
                      {lang === 'en' ? opt.en : opt.zh}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--fg-muted)]">{t('最短帧数', 'Min Frames')}</label>
              <Input
                type="number"
                min={1}
                max={10000}
                value={minFrames}
                onChange={(e) => onMinFramesChange(e.target.value)}
                className="h-8 text-xs"
              />
              <label className="inline-flex items-center gap-1 text-[11px] text-[var(--fg-muted)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={skipShort}
                  onChange={(e) => onSkipShortChange(e.target.checked)}
                />
                <span>{t('跳过过短', 'Skip short')}</span>
              </label>
            </div>

            <div className="space-y-1">
              <label className="text-[11px] text-[var(--fg-muted)]">{t('验证集比例', 'Val Split Ratio')}</label>
              <Input
                type="number"
                min={0}
                max={0.45}
                step={0.05}
                value={valRatio}
                onChange={(e) => onValRatioChange(e.target.value)}
                className="h-8 text-xs"
              />
            </div>

            {hasSegments && (
              <div className="space-y-1">
                <label className="text-[11px] text-[var(--fg-muted)]">{t('子任务模式', 'Subtask Mode')}</label>
                <div className="flex gap-1">
                  <Button
                    variant={subtaskMode === 'split_episodes' ? 'default' : 'secondary'}
                    size="xs"
                    onClick={() => onSubtaskModeChange('split_episodes')}
                  >
                    {t('拆分', 'Split')}
                  </Button>
                  <Button
                    variant={subtaskMode === 'dense_task_index' ? 'default' : 'secondary'}
                    size="xs"
                    onClick={() => onSubtaskModeChange('dense_task_index')}
                  >
                    {t('稠密', 'Dense')}
                  </Button>
                </div>
              </div>
            )}
          </div>

          <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[11px] text-[var(--fg-muted)]">LeRobot CLI</span>
              <Button variant="ghost" size="xs" onClick={onCopyCli}>
                {copiedCli ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
                <span>{copiedCli ? t('已复制', 'Copied') : t('复制', 'Copy')}</span>
              </Button>
            </div>
            <pre className="overflow-x-auto rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2 font-mono text-[11px] text-[var(--fg-secondary)]">
              {translateBackendText(lerobotEditCommand, lang)}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
