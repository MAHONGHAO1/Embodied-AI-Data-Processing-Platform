import { Check, Moon, Power, Settings, SlidersHorizontal, Sun, Zap } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { formatSessionLabel, type WizardStep } from '../quality';
import type { StudioSessionSnapshot } from '../types';
import { RecipeHandoffButton } from './RecipeHandoffPopover';
import { ToolboxDropdown } from './ToolboxDropdown';

interface SimpleTopBarProps {
  session: StudioSessionSnapshot | null;
  appVersion?: string;
  step: WizardStep;
  hasExported: boolean;
  theme: 'dark' | 'light';
  onStepChange: (next: WizardStep) => void;
  onToggleTheme: () => void;
  onSwitchToPro: () => void;
  onOpenMergeClick?: () => void;
  onOpenBatchClick?: () => void;
  onOpenCatalogClick?: () => void;
  onOpenVlmClick?: () => void;
  onOpenSettingsClick?: () => void;
  onSaveSidecar?: () => Promise<void>;
  onImportRecipe?: (raw: unknown) => Promise<boolean | void>;
  onDownloadRecipe?: () => void;
  desktopApp?: boolean;
  quittingDesktop?: boolean;
  exporting?: boolean;
  onQuitDesktopApp?: () => void;
}

interface StepDef {
  id: WizardStep;
  titleZh: string;
  titleEn: string;
  shortZh: string;
  shortEn: string;
  roleKind: 'auto' | 'mixed' | 'human';
  hintZh: string;
  hintEn: string;
}

const STEPS: StepDef[] = [
  { id: 1, titleZh: '导入对齐', titleEn: 'Import', shortZh: '导入', shortEn: 'Import', roleKind: 'auto', hintZh: '机器自动：格式识别与对齐', hintEn: 'Auto: format detection & alignment' },
  { id: 2, titleZh: '体检洗片', titleEn: 'Inspect', shortZh: '洗片', shortEn: 'Inspect', roleKind: 'mixed', hintZh: '自动体检 + 人工抽查', hintEn: 'Auto triage + visual review' },
  { id: 3, titleZh: '标注切段', titleEn: 'Relabel', shortZh: '标注', shortEn: 'Relabel', roleKind: 'human', hintZh: '人工介入（选做，可跳过）', hintEn: 'Optional human step (skippable)' },
  { id: 4, titleZh: '终检导出', titleEn: 'Export', shortZh: '导出', shortEn: 'Export', roleKind: 'auto', hintZh: '机器自动：终检并打包', hintEn: 'Auto: verify & export LeRobot v3' },
];

export function SimpleTopBar({
  session,
  appVersion,
  step,
  hasExported,
  theme,
  onStepChange,
  onToggleTheme,
  onSwitchToPro,
  onOpenMergeClick,
  onOpenBatchClick,
  onOpenCatalogClick,
  onOpenVlmClick,
  onOpenSettingsClick,
  onSaveSidecar,
  onImportRecipe,
  onDownloadRecipe,
  desktopApp,
  quittingDesktop,
  exporting = false,
  onQuitDesktopApp,
}: SimpleTopBarProps) {
  const { lang, toggleLang, t } = useI18n();
  const summary = session?.summary;
  const cleanedAny = Boolean(
    summary &&
      (summary.dropped_count > 0 ||
        summary.trimmed_episodes > 0 ||
        (summary.repaired_spike_episodes ?? 0) > 0 ||
        (summary.lag_aligned_episodes ?? 0) > 0 ||
        (summary.smoothed_episodes ?? 0) > 0),
  );
  const annotatedAny = Boolean(
    summary && ((summary.relabeled_episodes ?? 0) > 0 || (summary.segmented_episodes ?? 0) > 0),
  );

  const isDone = (id: WizardStep): boolean => {
    if (!session) return false;
    if (id === 1) return true;
    if (id === 2) return cleanedAny || step > 2;
    if (id === 3) return annotatedAny || step > 3;
    if (id === 4) return hasExported;
    return false;
  };

  return (
    <header className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)]">
      <div className="flex h-13 items-center justify-between gap-2 px-3 sm:px-5">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            disabled={exporting}
            onClick={() => !exporting && onStepChange(1)}
            className="flex items-center gap-2 rounded-lg py-1 pr-1.5 text-left transition-opacity hover:opacity-80 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
            title={exporting ? t('正在导出，请稍候…', 'Export in progress…') : t('返回导入页', 'Back to Import')}
          >
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-700 text-white dark:bg-indigo-500">
              <Zap className="h-3.5 w-3.5" />
            </span>
            <span className="text-sm font-bold tracking-tight text-[var(--fg-primary)]">RoboData</span>
            {appVersion && (
              <span
                className="rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[var(--fg-muted)]"
                title={t(`当前运行版本 v${appVersion}`, `Running version v${appVersion}`)}
              >
                v{appVersion}
              </span>
            )}
          </button>

          {session && (
            <button
              type="button"
              disabled={exporting}
              onClick={() => !exporting && onStepChange(1)}
              className="hidden xl:inline-flex max-w-[190px] items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-xs text-[var(--fg-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--fg-primary)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
              title={t(`切换数据集：${session.label}`, `Switch dataset: ${formatSessionLabel(session, lang)}`)}
            >
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-600 dark:bg-indigo-400" />
              <span className="truncate">{formatSessionLabel(session, lang)}</span>
            </button>
          )}
        </div>

        <nav aria-label={t('数据后处理四步流程', '4-step data workflow')} className="hidden md:flex items-center gap-1">
          {STEPS.map((item, idx) => {
            const active = step === item.id;
            const done = isDone(item.id) && !active;
            const clickable = !exporting && (item.id === 1 || Boolean(session));

            return (
              <div key={item.id} className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => clickable && onStepChange(item.id)}
                  title={t(item.hintZh, item.hintEn)}
                  aria-current={active ? 'step' : undefined}
                  className={cn(
                    'flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs transition-all select-none',
                    clickable ? 'cursor-pointer' : 'cursor-not-allowed opacity-35',
                    active
                      ? 'bg-indigo-50 text-indigo-800 ring-1 ring-indigo-200 font-semibold dark:bg-indigo-500/15 dark:text-indigo-200 dark:ring-indigo-400/35'
                      : done
                        ? 'text-[var(--fg-primary)] hover:bg-[var(--bg-muted)]'
                        : 'text-[var(--fg-muted)] hover:bg-[var(--bg-muted)] hover:text-[var(--fg-secondary)]',
                  )}
                >
                  <span
                    className={cn(
                      'flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold',
                      active
                        ? 'bg-indigo-700 text-white dark:bg-indigo-500'
                        : done
                          ? 'bg-emerald-600 text-white'
                          : 'bg-[var(--bg-muted)] text-[var(--fg-muted)]',
                    )}
                  >
                    {done ? <Check className="h-2.5 w-2.5 stroke-[2.5]" /> : item.id}
                  </span>
                  <span className="whitespace-nowrap">{t(item.titleZh, item.titleEn)}</span>
                  <span
                    className={cn(
                      'h-1.5 w-1.5 rounded-full',
                      item.roleKind === 'human'
                        ? 'bg-amber-600 dark:bg-amber-400'
                        : 'bg-indigo-600/75 dark:bg-indigo-400',
                    )}
                  />
                </button>
                {idx < STEPS.length - 1 && <div className="h-px w-4 bg-[var(--border-subtle)]" />}
              </div>
            );
          })}
        </nav>

        <div className="flex shrink-0 items-center gap-1.5">
          {session && onSaveSidecar && onImportRecipe && onDownloadRecipe && (
            <RecipeHandoffButton
              session={session}
              onSaveSidecar={onSaveSidecar}
              onImportRecipe={onImportRecipe}
              onDownloadRecipe={onDownloadRecipe}
            />
          )}

          <ToolboxDropdown
            accent="indigo"
            onOpenCatalogClick={onOpenCatalogClick}
            onOpenMergeClick={onOpenMergeClick}
            onOpenBatchClick={onOpenBatchClick}
            onOpenVlmClick={onOpenVlmClick}
          />

          <Button
            variant="outline"
            size="sm"
            disabled={exporting}
            onClick={onSwitchToPro}
            title={t('切换专业模式（多轨波形图、全量诊断、快捷键）', 'Switch to Pro Mode (uPlot waveforms, full diagnostics, shortcuts)')}
            className="h-8 gap-1.5 px-2.5 text-xs"
          >
            <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--fg-secondary)]" />
            <span>{t('专业模式', 'Pro Mode')}</span>
          </Button>

          <Button
            variant="ghost"
            size="sm"
            onClick={toggleLang}
            title={t('Switch to English UI', '切换中文界面')}
            aria-label={t('切换语言', 'Switch language')}
            className="h-8 px-2 font-mono text-xs font-semibold text-[var(--fg-secondary)]"
          >
            {lang === 'zh' ? 'EN' : '中文'}
          </Button>

          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleTheme}
            title={theme === 'dark' ? t('切换浅色模式', 'Switch to light theme') : t('切换深色模式', 'Switch to dark theme')}
            aria-label={t('切换主题', 'Toggle theme')}
          >
            {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>

          {onOpenSettingsClick && (
            <Button
              variant="ghost"
              size="icon"
              onClick={onOpenSettingsClick}
              title={t('全局设置（硬件加速、导出目录、缓存、HF 镜像）', 'Global Settings (Hardware accel, export dir, cache, HF mirror)')}
              aria-label={t('全局设置', 'Settings')}
            >
              <Settings className="h-4 w-4" />
            </Button>
          )}

          {desktopApp && onQuitDesktopApp && (
            <Button
              variant="outline"
              size="sm"
              disabled={quittingDesktop}
              onClick={onQuitDesktopApp}
              title={t('安全停止后台服务并关闭软件', 'Safely stop background server and quit')}
              aria-label={t('退出软件', 'Quit')}
              className="h-8 gap-1.5 border-rose-500/30 px-2.5 text-xs text-rose-600 hover:bg-rose-500/10 dark:text-rose-400"
            >
              <Power className="h-3.5 w-3.5" />
              <span>{quittingDesktop ? t('退出中…', 'Quitting…') : t('退出软件', 'Quit')}</span>
            </Button>
          )}
        </div>
      </div>

      <nav
        aria-label={t('移动端四步导航', 'Mobile 4-step navigation')}
        className="grid grid-cols-4 gap-1 border-t border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 px-2 py-1.5 md:hidden"
      >
        {STEPS.map((item) => {
          const active = step === item.id;
          const done = isDone(item.id) && !active;
          const clickable = item.id === 1 || Boolean(session);
          return (
            <button
              key={item.id}
              type="button"
              disabled={!clickable}
              onClick={() => clickable && onStepChange(item.id)}
              className={cn(
                'flex items-center justify-center gap-1 rounded-md py-1.5 text-[11px] font-medium transition-colors',
                clickable ? 'cursor-pointer' : 'cursor-not-allowed opacity-35',
                active
                  ? 'bg-indigo-700 text-white font-semibold dark:bg-indigo-500'
                  : done
                    ? 'bg-[var(--bg-panel)] text-[var(--fg-primary)] border border-[var(--border-subtle)]'
                    : 'text-[var(--fg-muted)]',
              )}
            >
              <span>{done ? '✓' : item.id}</span>
              <span>{t(item.shortZh, item.shortEn)}</span>
            </button>
          );
        })}
      </nav>
    </header>
  );
}
