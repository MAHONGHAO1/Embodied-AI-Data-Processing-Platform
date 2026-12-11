import { useState } from 'react';
import { CheckCircle2, FolderSearch, Laptop, Loader2 } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { AccelModeOption, HardwareProfile, RobotProfileItem, StudioSettings } from '../types';

interface SettingsGeneralTabProps {
  draft: StudioSettings;
  setDraft: (next: StudioSettings) => void;
  hw?: HardwareProfile;
  robotProfiles?: RobotProfileItem[];
  minFramesInput: string;
  setMinFramesInput: (v: string) => void;
  browseEnabled: boolean;
  onOpenBrowse: () => void;
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
}

export function SettingsGeneralTab({
  draft,
  setDraft,
  hw,
  robotProfiles = [],
  minFramesInput,
  setMinFramesInput,
  browseEnabled,
  onOpenBrowse,
  theme,
  onToggleTheme,
}: SettingsGeneralTabProps) {
  const { lang, toggleLang, t } = useI18n();
  const [creatingShortcut, setCreatingShortcut] = useState(false);
  const [shortcutFeedback, setShortcutFeedback] = useState<{ ok: boolean; text: string } | null>(null);

  const handleCreateDesktopShortcut = async () => {
    setCreatingShortcut(true);
    setShortcutFeedback(null);
    try {
      const res = await studioApi.createDesktopShortcut();
      setShortcutFeedback({
        ok: true,
        text: t(
          `已在电脑桌面生成启动图标：${res.shortcut_path}`,
          `Desktop launcher created at ${res.shortcut_path}`,
        ),
      });
    } catch (err) {
      setShortcutFeedback({
        ok: false,
        text: err instanceof Error ? err.message : t('生成桌面图标失败', 'Failed to create desktop shortcut'),
      });
    } finally {
      setCreatingShortcut(false);
    }
  };

  const accelOptions: Array<{
    id: AccelModeOption;
    title: string;
    desc: string;
    disabled?: boolean;
  }> = [
    {
      id: 'auto',
      title: t('自动自适应（推荐）', 'Auto Adaptive (Recommended)'),
      desc: t('按本机核数、内存、显卡与数据量自动择优，异常无缝回退', 'Auto-picks GPU/multiprocess/threads with safe fallback'),
    },
    {
      id: 'gpu',
      title: t('优先 GPU 硬件编码', 'Prefer GPU Hardware Encode'),
      desc: hw?.gpu_available
        ? t(`优先使用 ${hw.gpu_codec} 硬件加速，撞会话上限时单路自动回退 CPU`, `Prefer ${hw.gpu_codec}; single-stream fallback on limit`)
        : t(hw?.gpu_reason_zh || '当前未检测到可用 NVIDIA NVENC / Apple VideoToolbox', hw?.gpu_reason_en || 'No usable GPU encoder detected'),
      disabled: Boolean(hw && !hw.gpu_available),
    },
    {
      id: 'cpu_mp',
      title: t('强制 CPU 多进程并行', 'Force CPU Multiprocess'),
      desc: t('跳过 GPU，对 ≥2 路压缩 HDF5 相机强制启用多进程绕开 GIL', 'Bypass GPU and run per-camera spawn processes for >=2 cameras'),
    },
    {
      id: 'cpu_compat',
      title: t('纯 CPU 兼容模式', 'CPU Compat Mode'),
      desc: t('单进程多线程 libx264，最低内存占用与最高老设备兼容性', 'Single-process multithread libx264 for lowest RAM & max stability'),
    },
  ];

  return (
    <div className="space-y-5 text-xs">
      {hw && (
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-2">
          <div className="flex items-center justify-between font-semibold text-[var(--fg-primary)]">
            <span>{t('本机硬件自检', 'Local Hardware Self-Check')}</span>
            <span className="font-mono text-[10px] text-[var(--fg-muted)]">{hw.os_family.toUpperCase()}</span>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
              <div className="text-[10px] text-[var(--fg-muted)]">CPU</div>
              <div className="font-mono font-bold text-[var(--fg-primary)]">{hw.cpu_count} {t('核', 'cores')}</div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
              <div className="text-[10px] text-[var(--fg-muted)]">{t('可用内存', 'Free RAM')}</div>
              <div className="font-mono font-bold text-[var(--fg-primary)]">
                {hw.available_mem_gb != null ? `${hw.available_mem_gb} GB` : 'N/A'}
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
              <div className="text-[10px] text-[var(--fg-muted)]">{t('GPU 硬编', 'GPU Encode')}</div>
              <div className={cn('font-mono font-bold', hw.gpu_available ? 'text-emerald-600 dark:text-emerald-400' : 'text-[var(--fg-muted)]')}>
                {hw.gpu_available ? hw.gpu_codec : t('不可用', 'Unavailable')}
              </div>
            </div>
          </div>
          <div className="text-[11px] text-[var(--fg-secondary)]">{lang === 'en' ? hw.gpu_reason_en : hw.gpu_reason_zh}</div>
        </div>
      )}

      <div className="space-y-2">
        <div className="font-semibold text-[var(--fg-primary)]">
          {t('默认导出加速引擎（导出页可单次临时覆盖）', 'Default Export Acceleration Engine')}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {accelOptions.map((opt) => {
            const selected = draft.accel_mode === opt.id || (opt.id === 'cpu_compat' && draft.accel_mode === 'compat');
            return (
              <button
                key={opt.id}
                type="button"
                disabled={opt.disabled}
                onClick={() => setDraft({ ...draft, accel_mode: opt.id })}
                className={cn(
                  'rounded-lg border p-2.5 text-left transition-colors',
                  opt.disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer',
                  selected
                    ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-500/15'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--border-strong)]',
                )}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-semibold text-[var(--fg-primary)]">{opt.title}</span>
                  {selected && <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" />}
                </div>
                <div className="mt-1 text-[11px] leading-snug text-[var(--fg-secondary)]">{opt.desc}</div>
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="sm:col-span-2 space-y-1.5">
          <label className="font-semibold text-[var(--fg-primary)]">{t('默认导出根目录', 'Default Export Root')}</label>
          <div className="flex items-center gap-2">
            <Input
              value={draft.default_export_dir}
              onChange={(e) => setDraft({ ...draft, default_export_dir: e.target.value })}
              placeholder={draft.effective_export_root || t('留空使用工作区默认目录', 'Leave empty for default exports folder')}
              className="h-9 text-xs"
            />
            <Button type="button" variant="outline" size="sm" disabled={!browseEnabled} onClick={onOpenBrowse}>
              <FolderSearch className="h-3.5 w-3.5" />
              <span>{t('浏览…', 'Browse…')}</span>
            </Button>
          </div>
          <p className="text-[11px] text-[var(--fg-muted)]">
            {t('建议与原始数据同盘，可免占系统盘并开启零拷贝硬链接。', 'Use the same drive as raw data to enable zero-copy hardlinks.')}
          </p>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-[var(--fg-primary)]">{t('默认最短帧保护 (min_frames)', 'Default Min Frames')}</label>
          <Input
            type="number"
            min={1}
            max={1000}
            value={minFramesInput}
            onChange={(e) => {
              setMinFramesInput(e.target.value);
              const parsed = Number(e.target.value);
              if (Number.isFinite(parsed) && parsed >= 1 && parsed <= 1000) {
                setDraft({ ...draft, default_min_frames: Math.round(parsed) });
              }
            }}
            className="h-9 text-xs"
          />
        </div>
      </div>

      {/* Physical Robot Profile for Joint-Limit & Velocity Envelope QC */}
      <div className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <label className="font-semibold text-[var(--fg-primary)]">
          {t('机械臂物理红线预设 (robot_profile)', 'Robot Physical Limits Profile (robot_profile)')}
        </label>
        <select
          value={draft.robot_profile || 'auto'}
          onChange={(e) => setDraft({ ...draft, robot_profile: e.target.value })}
          className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-panel)] px-2.5 text-xs text-[var(--fg-primary)]"
        >
          {(robotProfiles.length > 0
            ? robotProfiles
            : [{ id: 'auto', name_zh: '自动（零配置统计推断）', name_en: 'Auto (Zero-Config Empirical)', description_zh: '', description_en: '', dof: null, units: 'auto' }]
          ).map((rp) => (
            <option key={rp.id} value={rp.id}>
              {lang === 'en' ? rp.name_en : rp.name_zh}
            </option>
          ))}
        </select>
        <p className="text-[11px] text-[var(--fg-muted)]">
          {t(
            '默认“自动”零配置通吃所有机械臂；选择具体机型（如 SO-101 / ALOHA / Piper / Franka）可额外校验精确关节软限位与超速包络。',
            'Auto works zero-config on any robot. Selecting a specific model adds exact joint-limit & velocity envelope checks.',
          )}
        </p>
      </div>

      <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="font-semibold text-[var(--fg-primary)]">{t('界面模式与导出联动', 'Workspace Mode & Export Behavior')}</div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
            <span className="font-medium text-[var(--fg-primary)]">{t('默认模式', 'Startup Mode')}</span>
            <div className="flex gap-1">
              <Button
                type="button"
                variant={draft.default_ui_mode === 'simple' ? 'default' : 'outline'}
                size="xs"
                onClick={() => setDraft({ ...draft, default_ui_mode: 'simple' })}
              >
                {t('引导', 'Guided')}
              </Button>
              <Button
                type="button"
                variant={draft.default_ui_mode === 'pro' ? 'default' : 'outline'}
                size="xs"
                onClick={() => setDraft({ ...draft, default_ui_mode: 'pro' })}
              >
                {t('专家', 'Pro')}
              </Button>
            </div>
          </div>
          <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
            <span className="font-medium text-[var(--fg-primary)]">{t('界面语言', 'Language')}</span>
            <Button type="button" variant="outline" size="xs" onClick={toggleLang}>
              {lang === 'zh' ? '中文 → EN' : 'EN → 中文'}
            </Button>
          </div>
          <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
            <span className="font-medium text-[var(--fg-primary)]">{t('界面主题', 'Theme')}</span>
            <Button type="button" variant="outline" size="xs" onClick={onToggleTheme}>
              {theme === 'dark' ? t('深色 → 浅色', 'Dark → Light') : t('浅色 → 深色', 'Light → Dark')}
            </Button>
          </div>
        </div>

        <label className="flex items-center justify-between cursor-pointer pt-1">
          <span className="font-medium text-[var(--fg-primary)]">
            {t('导出时自动保存 QUALITY_REPORT.html 到输出目录', 'Auto-save QUALITY_REPORT.html into export directory')}
          </span>
          <input
            type="checkbox"
            checked={draft.auto_save_html_report}
            onChange={(e) => setDraft({ ...draft, auto_save_html_report: e.target.checked })}
            className="accent-indigo-600"
          />
        </label>
        <label className="flex items-center justify-between cursor-pointer">
          <span className="font-medium text-[var(--fg-primary)]">
            {t('导出完成后自动在文件管理器中打开输出目录', 'Auto-open output folder in Explorer/Finder after export')}
          </span>
          <input
            type="checkbox"
            checked={draft.auto_open_export_folder}
            onChange={(e) => setDraft({ ...draft, auto_open_export_folder: e.target.checked })}
            className="accent-indigo-600"
          />
        </label>
      </div>

      {/* Zero-CLI 1-Click Desktop Launcher Shortcut */}
      <div className="space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="space-y-0.5">
            <div className="flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
              <Laptop className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              <span>{t('免敲命令桌面快捷图标（给不懂命令行的外包/标注员双击启动）', '1-Click Desktop Launcher Icon (Zero-CLI Double-Click Start)')}</span>
            </div>
            <p className="text-[11px] text-[var(--fg-muted)]">
              {t(
                '在电脑桌面放置一个轻量启动图标，以后不用开黑框输命令，直接双击桌面图标就能打开本工作台。',
                'Places a lightweight double-click launcher on your Desktop so anyone can open RoboData without using a terminal.',
              )}
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="create-desktop-shortcut-btn"
            disabled={creatingShortcut || !browseEnabled}
            onClick={() => void handleCreateDesktopShortcut()}
            className="gap-1.5 shrink-0"
          >
            {creatingShortcut ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Laptop className="h-3.5 w-3.5" />}
            <span>{t('在电脑桌面生成启动图标', 'Create Desktop Shortcut')}</span>
          </Button>
        </div>
        {shortcutFeedback && (
          <div
            data-testid="desktop-shortcut-feedback"
            className={cn(
              'rounded-md border px-2.5 py-1.5 text-[11px]',
              shortcutFeedback.ok
                ? 'border-emerald-500/35 bg-[var(--ok-soft)] text-[var(--ok)]'
                : 'border-[var(--danger)]/35 bg-[var(--danger-soft)] text-[var(--danger)]',
            )}
          >
            {shortcutFeedback.text}
          </div>
        )}
      </div>
    </div>
  );
}
