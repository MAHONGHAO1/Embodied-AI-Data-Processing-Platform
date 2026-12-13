import { useState } from 'react';
import {
  Download,
  FolderOpen,
  Loader2,
  Moon,
  PanelRightClose,
  PanelRightOpen,
  Power,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Undo2,
  Zap,
} from 'lucide-react';
import { Badge } from '../../components/ui/badge';
import { Button } from '../../components/ui/button';
import { useI18n } from '../i18n';
import { formatSessionLabel } from '../quality';
import type { StudioSessionSnapshot } from '../types';
import { RecipeHandoffButton } from './RecipeHandoffPopover';
import { ToolboxDropdown } from './ToolboxDropdown';

interface TopBarProps {
  session: StudioSessionSnapshot | null;
  appVersion?: string;
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
  onSwitchToSimple?: () => void;
  onOpenDatasetClick: () => void;
  onOpenMergeClick: () => void;
  onOpenBatchClick?: () => void;
  onOpenCatalogClick?: () => void;
  onOpenVlmClick?: () => void;
  onEditMappingClick?: () => void;
  onOpenExportClick: () => void;
  onOpenSettingsClick?: () => void;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  canUndo: boolean;
  onUndo: () => void;
  onSaveSidecar?: () => Promise<void>;
  onImportRecipe?: (raw: unknown) => Promise<boolean | void>;
  onDownloadRecipe?: () => void;
  onRetryDeepScan?: () => Promise<boolean | void>;
  desktopApp?: boolean;
  quittingDesktop?: boolean;
  onQuitDesktopApp?: () => void;
}

export function TopBar({
  session,
  appVersion,
  theme,
  onToggleTheme,
  onSwitchToSimple,
  onOpenDatasetClick,
  onOpenMergeClick,
  onOpenBatchClick,
  onOpenCatalogClick,
  onOpenVlmClick,
  onEditMappingClick,
  onOpenExportClick,
  onOpenSettingsClick,
  inspectorOpen,
  onToggleInspector,
  canUndo,
  onUndo,
  onSaveSidecar,
  onImportRecipe,
  onDownloadRecipe,
  onRetryDeepScan,
  desktopApp,
  quittingDesktop,
  onQuitDesktopApp,
}: TopBarProps) {
  const { lang, toggleLang, t } = useI18n();
  const [retryingScan, setRetryingScan] = useState(false);
  const deepScan = session?.deep_scan;
  const summary = session?.summary;

  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3">
      <div className="flex min-w-0 items-center gap-2.5">
        <div className="flex items-center gap-1.5 font-semibold tracking-tight text-sm text-[var(--fg-primary)]">
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-sky-500/15 text-sky-400 border border-sky-500/30">
            <Zap className="h-3.5 w-3.5" />
          </span>
          <span>RoboData</span>
          <span className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 text-[10px] font-mono text-[var(--fg-muted)]">
            {appVersion ? `v${appVersion}` : 'Studio'}
          </span>
        </div>

        <div className="h-4 w-px bg-[var(--border-subtle)]" />

        <Button variant="secondary" size="sm" onClick={onOpenDatasetClick} className="max-w-[260px]">
          <FolderOpen className="h-3.5 w-3.5 text-sky-400 shrink-0" />
          <span className="truncate">{session ? formatSessionLabel(session, lang) : t('打开数据集 / 体验 Demo', 'Open Dataset / Demo')}</span>
        </Button>

        {session?.media_kind === 'frames' && onEditMappingClick && (
          <Button variant="ghost" size="xs" onClick={onEditMappingClick} title={t('修改 HDF5 / ROS 2 MCAP 字段与相机映射', 'Edit HDF5 / MCAP field mapping')}>
            <SlidersHorizontal className="h-3 w-3 text-sky-400" />
            <span>{t('字段映射', 'Mapping')}</span>
          </Button>
        )}

        {session && (
          <div className="hidden 2xl:flex items-center gap-1.5 text-[11px] text-[var(--fg-muted)] whitespace-nowrap shrink-0">
            <Badge variant="default">{session.format_version}</Badge>
            <Badge variant="default">{session.fps} FPS</Badge>
            <Badge variant="default">{t(`${session.cameras.length} 相机`, `${session.cameras.length} cams`)}</Badge>
            <span className="font-mono text-[10px] text-[var(--fg-muted)]" title={t('Stage 1 首屏表格扫描耗时', 'Stage 1 table scan latency')}>
              {t(`首屏 ${session.stage1_ms.toFixed(0)}ms`, `${session.stage1_ms.toFixed(0)}ms`)}
            </span>
          </div>
        )}
      </div>

      <div className="flex items-center gap-2">
        {session && deepScan && (
          deepScan.status === 'running' ? (
            <Badge variant="accent" className="gap-1.5 py-1 px-2">
              <Loader2 className="h-3 w-3 animate-spin" />
              <span>
                {t(`视频深检 ${deepScan.completed}/${deepScan.total}`, `Deep Scan ${deepScan.completed}/${deepScan.total}`)}
              </span>
            </Badge>
          ) : deepScan.status === 'error' ? (
            <div className="hidden md:inline-flex items-center gap-1">
              <Badge variant="warn" className="gap-1 py-1 px-2" title={t('Stage 2 视频深检连接中断，点击右侧按钮重试', 'Stage 2 deep scan interrupted; click retry')}>
                <span>{t('深检中断', 'Scan Interrupted')}</span>
              </Badge>
              {onRetryDeepScan && (
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  disabled={retryingScan}
                  onClick={() => {
                    setRetryingScan(true);
                    void Promise.resolve(onRetryDeepScan()).finally(() => setRetryingScan(false));
                  }}
                  title={t('重新同步视频深检进度', 'Retry syncing deep scan status')}
                >
                  <RefreshCw className={`h-3 w-3 ${retryingScan ? 'animate-spin' : ''}`} />
                  <span>{t('重试', 'Retry')}</span>
                </Button>
              )}
            </div>
          ) : (
            <Badge variant="good" className="hidden md:inline-flex gap-1 py-1 px-2" title={t('Stage 2 视频拆包 PTS 与黑屏/冻帧抽检已完成', 'Stage 2 PTS & blackout/freeze deep scan complete')}>
              <Sparkles className="h-3 w-3" />
              <span>
                {t('23 项体检就绪', '23 checks ready')}{deepScan.elapsed_ms ? ` · ${(deepScan.elapsed_ms / 1000).toFixed(1)}s` : ''}
              </span>
            </Badge>
          )
        )}

        {summary && (
          <div className="hidden lg:flex items-center gap-2 whitespace-nowrap shrink-0 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1 text-[11px]">
            <span className="font-mono text-[var(--fg-primary)]">
              {t(`${summary.episodes_after}/${summary.episodes_before} 条`, `${summary.episodes_after}/${summary.episodes_before} eps`)}
            </span>
            {summary.dropped_count > 0 && (
              <span className="text-[var(--danger)] font-mono">{t(`-${summary.dropped_count} 烂片`, `-${summary.dropped_count} drop`)}</span>
            )}
            {summary.trimmed_frames > 0 && (
              <span className="hidden xl:inline text-[var(--warn)] font-mono">-{summary.trimmed_frames}f</span>
            )}
            <span className="text-[var(--ok)] font-mono">
              {t(`均分 ${summary.avg_score_before}→${summary.avg_score_after}`, `Avg ${summary.avg_score_before}→${summary.avg_score_after}`)}
            </span>
          </div>
        )}

        {canUndo && (
          <Button variant="ghost" size="sm" onClick={onUndo} title={t('撤销上一步筛片/裁剪 (Ctrl+Z)', 'Undo last action (Ctrl+Z)')}>
            <Undo2 className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">{t('撤销', 'Undo')}</span>
          </Button>
        )}

        {session && onSaveSidecar && onImportRecipe && onDownloadRecipe && (
          <RecipeHandoffButton
            session={session}
            onSaveSidecar={onSaveSidecar}
            onImportRecipe={onImportRecipe}
            onDownloadRecipe={onDownloadRecipe}
          />
        )}

        {session && (
          <Button variant="default" size="sm" onClick={onOpenExportClick}>
            <Download className="h-3.5 w-3.5" />
            <span>{t('导出干净数据集', 'Export Clean')}</span>
          </Button>
        )}

        <ToolboxDropdown
          accent="sky"
          onOpenCatalogClick={onOpenCatalogClick}
          onOpenMergeClick={onOpenMergeClick}
          onOpenBatchClick={onOpenBatchClick}
          onOpenVlmClick={onOpenVlmClick}
        />

        {onSwitchToSimple && (
          <Button
            variant="outline"
            size="sm"
            onClick={onSwitchToSimple}
            title={t('切回默认 4 步简洁向导模式', 'Switch back to 4-step Guided Mode')}
          >
            <Sparkles className="h-3.5 w-3.5 text-sky-500" />
            <span className="hidden sm:inline">{t('简洁模式', 'Guided')}</span>
          </Button>
        )}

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
          title={theme === 'dark' ? t('切换暖白浅色模式', 'Switch to light theme') : t('切换专业深色导播台', 'Switch to dark theme')}
          aria-label={t('切换主题', 'Toggle theme')}
        >
          {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>

        {onOpenSettingsClick && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onOpenSettingsClick}
            title={t('全局设置（硬件加速、默认导出路径、缓存与 HF 镜像）', 'Global Settings')}
            aria-label={t('全局设置', 'Settings')}
          >
            <Settings className="h-4 w-4" />
          </Button>
        )}

        {session && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleInspector}
            title={inspectorOpen ? t('收起右侧诊断面板', 'Hide inspector') : t('展开右侧诊断面板', 'Show inspector')}
            aria-label={t('切换右侧诊断面板', 'Toggle inspector')}
          >
            {inspectorOpen ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />}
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
            <span className="hidden sm:inline">{quittingDesktop ? t('退出中…', 'Quitting…') : t('退出软件', 'Quit')}</span>
          </Button>
        )}
      </div>
    </header>
  );
}
