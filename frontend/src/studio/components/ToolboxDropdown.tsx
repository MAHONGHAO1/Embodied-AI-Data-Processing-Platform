import { useEffect, useRef, useState } from 'react';
import { Bot, ChevronDown, Database, FolderGit2, Layers, Wrench } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';

interface ToolboxDropdownProps {
  onOpenCatalogClick?: () => void;
  onOpenMergeClick?: () => void;
  onOpenBatchClick?: () => void;
  onOpenVlmClick?: () => void;
  accent?: 'indigo' | 'sky';
}

export function ToolboxDropdown({
  onOpenCatalogClick,
  onOpenMergeClick,
  onOpenBatchClick,
  onOpenVlmClick,
  accent = 'indigo',
}: ToolboxDropdownProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const items = [
    onOpenCatalogClick
      ? {
          id: 'catalog',
          icon: Database,
          title: t('资产库', 'Asset Library'),
          desc: t('扫描管理本地多个数据集与血缘标签', 'Scan local datasets, tags & lineage'),
          onClick: onOpenCatalogClick,
        }
      : null,
    onOpenMergeClick
      ? {
          id: 'merge',
          icon: FolderGit2,
          title: t('多库合并', 'Merge Datasets'),
          desc: t('安全合并多个 LeRobot 批次并对齐相机', 'Merge LeRobot batches with camera remap'),
          onClick: onOpenMergeClick,
        }
      : null,
    onOpenBatchClick
      ? {
          id: 'batch',
          icon: Layers,
          title: t('批处理队列', 'Batch Pipeline'),
          desc: t('按模板批量自动体检、清洗并导出多目录', 'Auto-clean & export multiple folders'),
          onClick: onOpenBatchClick,
        }
      : null,
    onOpenVlmClick
      ? {
          id: 'vlm',
          icon: Bot,
          title: t('VLM 智能助手', 'VLM AI Assistant'),
          desc: t('语义检索、视觉复核与自动切分子任务', 'Semantic search, visual triage & segments'),
          onClick: onOpenVlmClick,
        }
      : null,
  ].filter((item): item is NonNullable<typeof item> => item !== null);

  if (items.length === 0) return null;

  const iconColor = accent === 'sky' ? 'text-sky-500 dark:text-sky-400' : 'text-indigo-600 dark:text-indigo-400';

  return (
    <div ref={rootRef} className="relative">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-testid="toolbox-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title={t('进阶工具箱（资产库、多库合并、批处理队列、VLM 智能助手）', 'Toolbox (Catalog, Merge, Batch, VLM AI)')}
        className="h-8 gap-1.5 px-2.5 text-xs"
      >
        <Wrench className={cn('h-3.5 w-3.5', iconColor)} />
        <span>{t('工具箱', 'Toolbox')}</span>
        <ChevronDown className={cn('h-3 w-3 text-[var(--fg-muted)] transition-transform', open && 'rotate-180')} />
      </Button>

      {open && (
        <div
          role="menu"
          data-testid="toolbox-menu"
          className="absolute right-0 top-full z-50 mt-1.5 w-72 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-1.5 shadow-xl"
        >
          <div className="px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
            {t('进阶工具', 'Advanced Tools')}
          </div>
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                role="menuitem"
                data-testid={`toolbox-item-${item.id}`}
                onClick={() => {
                  setOpen(false);
                  item.onClick();
                }}
                className="flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-muted)] cursor-pointer"
              >
                <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
                  <Icon className={cn('h-3.5 w-3.5', iconColor)} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-xs font-semibold text-[var(--fg-primary)]">{item.title}</span>
                  <span className="mt-0.5 block text-[11px] leading-snug text-[var(--fg-muted)]">{item.desc}</span>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
