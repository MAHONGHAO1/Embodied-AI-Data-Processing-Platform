import type { Batch, RouteKey } from '../types';

export const routeLabels: Record<RouteKey, string> = {
  overview: '批次总览',
  episodes: '数据浏览',
  runs: '运行诊断',
  delivery: '交付核验',
};

export type ConflictIntent =
  | { kind: 'quality' }
  | { kind: 'recover'; runId: string }
  | { kind: 'disposition'; episode: number; disposition: string; reason: string };

export function readLocation() {
  const params = new URLSearchParams(window.location.search);
  const route = params.get('view') as RouteKey | null;
  const episode = Number(params.get('ep'));
  return {
    route: route && route in routeLabels ? route : 'overview',
    batch: params.get('batch') || '',
    episode: Number.isInteger(episode) && episode >= 0 ? episode : null,
    run: params.get('run') || '',
  };
}

export function setLocation(route: RouteKey, batch: string, episode?: number, run?: string) {
  const params = new URLSearchParams();
  params.set('view', route);
  if (batch) params.set('batch', batch);
  if (episode && episode > 0) params.set('ep', String(episode));
  if (run) params.set('run', run);
  window.history.pushState({}, '', `${window.location.pathname}?${params.toString()}`);
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : '操作未完成，请刷新后重试';
}

/** 当前仍有效的转换产物与交付包数量：任何 content_version 递增都会让它们失效。 */
export function currentArtifactCount(batch: Batch | null | undefined) {
  return [...(batch?.outputs ?? []), ...(batch?.deliveries ?? [])]
    .filter((item) => (item as { current?: boolean }).current).length;
}

export function statusText(status?: string) {
  const labels: Record<string, string> = {
    passed: '检查通过',
    issues: '发现问题',
    incomplete: '检查不完整',
    load_failed: '读取失败',
    queued: '等待启动',
    running: '运行中',
    completed: '已完成',
    completed_with_errors: '部分步骤失败',
    failed: '运行失败',
    interrupted: '运行中断',
    keep: '保留',
    quarantine: '隔离',
    exclude: '排除',
    approved: '审核通过',
    submitted: '待审核',
    returned: '已退回',
    draft: '草稿',
    registered: '已登记',
    pending: '等待登记',
    stale: '版本已变化',
    succeeded: '已完成',
    canceled: '已取消',
  };
  return labels[status || ''] || status || '未知';
}

export function cssToken(name: string, fallback: string) {
  if (typeof document === 'undefined') return fallback;
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}
