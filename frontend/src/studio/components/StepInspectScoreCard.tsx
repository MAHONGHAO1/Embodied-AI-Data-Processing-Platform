import { useState } from 'react';
import { Activity, AlertTriangle, Clock, Info, Layers, Loader2, RefreshCw, Scissors, Video } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import { formatDurationCN, getPlainRuleLabel, type DatasetOverviewStats, type DimensionScoreItem } from '../quality';
import type { StudioSessionSnapshot } from '../types';

interface StepInspectScoreCardProps {
  formatVersion: string;
  summary: StudioSessionSnapshot['summary'];
  dimensions: DimensionScoreItem[];
  stats: DatasetOverviewStats;
}

export function StepInspectScoreCard({
  formatVersion,
  summary: s,
  dimensions,
  stats,
}: StepInspectScoreCardProps) {
  const { lang, t } = useI18n();
  const scoreDisplay = s.avg_score_after;
  const scoreImproved = s.score_delta > 0.4;
  const ringStroke =
    scoreDisplay >= 85
      ? 'stroke-indigo-700 dark:stroke-indigo-400'
      : scoreDisplay >= 70
        ? 'stroke-amber-600 dark:stroke-amber-400'
        : 'stroke-rose-700 dark:stroke-rose-400';

  const ringRadius = 52;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringDashOffset = ringCircumference * (1 - Math.max(0, Math.min(100, scoreDisplay)) / 100);

  return (
    <section className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-2xs">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-bold text-[var(--fg-primary)]">{t('四维具身数据健康评分', '4D Embodied Quality Score')}</h2>
        <span className="rounded-md bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[11px] text-[var(--fg-secondary)]">
          {formatVersion}
        </span>
      </div>

      {/* Score Ring */}
      <div className="my-5 flex flex-col items-center justify-center">
        <div className="relative flex h-32 w-32 items-center justify-center">
          <svg className="h-32 w-32 -rotate-90" viewBox="0 0 124 124" aria-hidden="true">
            <circle
              cx="62"
              cy="62"
              r={ringRadius}
              fill="none"
              stroke="currentColor"
              strokeWidth="8"
              className="text-slate-100 dark:text-slate-800"
            />
            <circle
              cx="62"
              cy="62"
              r={ringRadius}
              fill="none"
              strokeWidth="8"
              strokeLinecap="round"
              strokeDasharray={ringCircumference}
              strokeDashoffset={ringDashOffset}
              className={cn('transition-all duration-500 ease-out', ringStroke)}
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="font-mono text-4xl font-extrabold tracking-tight leading-none text-[var(--fg-primary)]">
              {Math.round(scoreDisplay)}
            </span>
            <span className="mt-1 text-[11px] font-medium text-[var(--fg-muted)]">{t('综合评分', 'Overall')}</span>
          </div>
        </div>

        {scoreImproved && (
          <div className="mt-2 inline-flex items-center gap-1 rounded-md bg-[var(--ok-soft)] px-2 py-0.5 font-mono text-xs font-semibold text-[var(--ok)]">
            <span>{Math.round(s.avg_score_before)} → {Math.round(scoreDisplay)}</span>
            <span>(+{Math.round(s.score_delta)})</span>
          </div>
        )}
      </div>

      {/* 3 Minimalist Dimension Bars (Zero Filler Subtitles; Details on Hover) */}
      <div className="space-y-3">
        {dimensions.map((dim) => {
          const barColor =
            dim.after >= 85
              ? 'bg-indigo-700 dark:bg-indigo-400'
              : dim.after >= 70
                ? 'bg-amber-600 dark:bg-amber-400'
                : 'bg-rose-700 dark:bg-rose-400';
          return (
            <div key={dim.key} title={dim.subtitle} className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--fg-primary)]">{dim.title}</span>
                <span className="font-mono font-semibold text-[var(--fg-primary)]">
                  {dim.after > dim.before && (
                    <span className="mr-1.5 font-normal text-[var(--fg-muted)] line-through">{dim.before}</span>
                  )}
                  {dim.after}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
                <div
                  className={cn('h-full rounded-full transition-all duration-500', barColor)}
                  style={{ width: `${dim.after}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {/* Compact Icon Facts Footer */}
      <div className="mt-5 grid grid-cols-3 gap-2 border-t border-[var(--border-subtle)] pt-3.5 text-xs text-[var(--fg-secondary)]">
        <div className="flex items-center gap-1.5" title={t('保留轨迹 / 总轨迹数', 'Kept / total episodes')}>
          <Layers className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
          <span className="font-mono font-semibold text-[var(--fg-primary)]">
            {stats.keptEpisodes}/{stats.totalEpisodes}
          </span>
        </div>
        <div className="flex items-center gap-1.5" title={t('总时长', 'Total duration')}>
          <Clock className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
          <span className="font-mono">{formatDurationCN(stats.totalDurationS, lang)}</span>
        </div>
        <div className="flex items-center gap-1.5 justify-end" title={t('相机数与任务数', 'Cameras & tasks')}>
          <Video className="h-3.5 w-3.5 text-[var(--fg-muted)] shrink-0" />
          <span className="font-mono">{t(`${stats.cameraCount}机·${stats.uniqueTasksCount}任务`, `${stats.cameraCount} cam · ${stats.uniqueTasksCount} task`)}</span>
        </div>
      </div>
    </section>
  );
}

interface StepInspectStatusBannersProps {
  deepScan: StudioSessionSnapshot['deep_scan'];
  stats: DatasetOverviewStats;
  newlyFoundAlert: number;
  busy: boolean;
  onRetryDeepScan?: () => Promise<boolean | void>;
  onEditMappingClick?: () => void;
  onAlignTailMismatches?: () => Promise<void>;
  onDropNewlyFound: () => Promise<void>;
  onAlignHardwareLag: () => Promise<void>;
}

export function StepInspectStatusBanners({
  deepScan,
  stats,
  newlyFoundAlert,
  busy,
  onRetryDeepScan,
  onEditMappingClick,
  onAlignTailMismatches,
  onDropNewlyFound,
  onAlignHardwareLag,
}: StepInspectStatusBannersProps) {
  const { lang, t } = useI18n();
  const [retryingScan, setRetryingScan] = useState(false);

  return (
    <>
      {deepScan.status === 'running' && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3.5 py-2 text-xs text-indigo-800 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-200">
          <div className="flex items-center gap-2 font-medium">
            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
            <span>{t(`视频深度扫描 ${deepScan.completed}/${deepScan.total}`, `Deep Video Scan ${deepScan.completed}/${deepScan.total}`)}</span>
          </div>
          <div className="h-1.5 w-28 sm:w-40 overflow-hidden rounded-full bg-indigo-200/70 dark:bg-indigo-950">
            <div className="h-full rounded-full bg-indigo-700 dark:bg-indigo-400 transition-all" style={{ width: `${Math.round((deepScan.completed / Math.max(1, deepScan.total)) * 100)}%` }} />
          </div>
        </div>
      )}
      {deepScan.status === 'error' && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/80 bg-[var(--warn-soft)] px-3.5 py-2 text-xs text-[var(--warn)]">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>{t('Stage 2 视频深检连接中断，可点击右侧按钮重新同步进度。', 'Stage 2 deep video scan stream was interrupted. Click Retry to resync.')}</span>
          </div>
          {onRetryDeepScan && (
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={retryingScan}
              onClick={() => {
                setRetryingScan(true);
                void Promise.resolve(onRetryDeepScan()).finally(() => setRetryingScan(false));
              }}
            >
              <RefreshCw className={`h-3 w-3 ${retryingScan ? 'animate-spin' : ''}`} />
              <span>{t('重新同步', 'Retry')}</span>
            </Button>
          )}
        </div>
      )}
      {stats.systemicHardError && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-300/80 bg-rose-50/80 px-3.5 py-2.5 text-xs text-rose-800 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-200">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              {t(
                `全集 ${stats.systemicHardError.count}/${stats.systemicHardError.total} 条（${Math.round(stats.systemicHardError.ratio * 100)}%）均命中同一硬错误「${stats.systemicHardError.label}」——疑似字段映射或目录结构不匹配，建议先检查映射而非直接删除。`,
                `${stats.systemicHardError.count}/${stats.systemicHardError.total} episodes (${Math.round(stats.systemicHardError.ratio * 100)}%) hit the same hard error "${getPlainRuleLabel(stats.systemicHardError.rule, stats.systemicHardError.label, lang)}" — likely a schema mapping or folder layout mismatch. Check mapping before dropping.`,
              )}
            </span>
          </div>
          {onEditMappingClick && (
            <Button variant="outline" size="xs" onClick={onEditMappingClick}>
              {t('检查字段映射', 'Inspect Field Mapping')}
            </Button>
          )}
        </div>
      )}
      {stats.tailMismatchUnalignedCount > 0 && onAlignTailMismatches && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/80 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
          <div className="flex items-center gap-2 font-medium">
            <Scissors className="h-3.5 w-3.5 shrink-0 text-amber-700 dark:text-amber-300" />
            <span>
              {t(
                `检测到 ${stats.tailMismatchUnalignedCount} 条轨迹相机画面帧数少于关节表（常见于停录截断），原样导出会触发帧数越界报错。`,
                `${stats.tailMismatchUnalignedCount} episode(s) have fewer camera frames than tabular rows (typical Ctrl+C stop cutoff). Unaligned export will fail.`,
              )}
            </span>
          </div>
          <Button variant="warning" size="xs" disabled={busy} onClick={() => void onAlignTailMismatches()}>
            {t('一键按最短流安全截齐', '1-Click Align Tail Frames')}
          </Button>
        </div>
      )}
      {newlyFoundAlert > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/70 bg-[var(--warn-soft)] px-3.5 py-2 text-xs text-[var(--warn)]">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>{t(`视频深检新发现 ${newlyFoundAlert} 条故障轨迹`, `Deep scan found ${newlyFoundAlert} more faulty episodes`)}</span>
          </div>
          <Button variant="warning" size="xs" disabled={busy} onClick={() => void onDropNewlyFound()}>
            {t('一并剔除', 'Drop All')}
          </Button>
        </div>
      )}
      {stats.hardwareLagCount > 0 && (
        <div
          data-testid="hardware-lag-info-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-300/80 bg-sky-50/80 px-3.5 py-2.5 text-xs text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200"
        >
          <div className="flex items-center gap-2 font-medium">
            <Info className="h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" />
            <span>
              {t(
                `机型特性提示：检测到全批稳定存在约 ${stats.hardwareLagFrames} 帧（约 ${stats.hardwareLagSeconds} 秒）马达轻微跟随延迟，属于该硬件正常体质，未扣健康分。`,
                `Hardware Characteristic: Uniform ~${stats.hardwareLagFrames}-frame (~${stats.hardwareLagSeconds}s) follower servo delay detected across batch (normal hardware behavior, no score penalty).`,
              )}
            </span>
          </div>
          <Button
            variant="outline"
            size="xs"
            data-testid="align-hardware-lag-btn"
            disabled={busy}
            onClick={() => void onAlignHardwareLag()}
            className="gap-1 border-sky-400/50"
          >
            <Activity className="h-3 w-3 text-sky-600 dark:text-sky-400" />
            <span>{t(`可选：一键对齐延迟 (${stats.hardwareLagCount})`, `Optional: Align Lag (${stats.hardwareLagCount})`)}</span>
          </Button>
        </div>
      )}
    </>
  );
}
