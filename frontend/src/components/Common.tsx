import { Check } from 'lucide-react';
import ReactECharts from '../Chart';
import type { Issue } from '../types';
import { cssToken, statusText } from '../utils/workbench';

export function StatusTag({ value }: { value?: string }) {
  const tone = value === 'passed' || value === 'completed' || value === 'succeeded' || value === 'registered' || value === 'approved'
    ? 'good'
    : value === 'running' || value === 'queued' || value === 'submitted'
      ? 'active'
      : value === 'issues' || value === 'incomplete' || value === 'pending' || value === 'returned'
        ? 'warning'
        : value === 'failed' || value === 'load_failed' || value === 'stale'
          ? 'danger'
          : 'quiet';
  return <span className={`status-tag ${tone}`}>{statusText(value)}</span>;
}

export function EChart({ option, height = 300 }: { option: object; height?: number }) {
  const colors = [
    cssToken('--color-accent', '#26766a'),
    cssToken('--color-chart-secondary', '#a85f26'),
    cssToken('--color-info', '#365f8b'),
    cssToken('--color-success', '#276844'),
  ];
  return <ReactECharts option={{ color: colors, ...option }} style={{ height, width: '100%' }} notMerge lazyUpdate />;
}

export function IssueList({ issues }: { issues: Issue[] }) {
  if (!issues.length) {
    return (
      <div className="no-issues">
        <Check size={16} />
        <span>当前没有关联问题记录</span>
      </div>
    );
  }
  return (
    <div className="issue-list">
      {issues.slice(0, 6).map((issue, index) => (
        <div key={`${issue.rule}-${issue.frame_index}-${index}`}>
          <span className="issue-location">{issue.frame_index == null ? '—' : `帧 ${issue.frame_index}`}</span>
          <strong>{issue.message || issue.rule || '数据问题'}</strong>
          <small>{issue.rule || 'quality'} · {issue.severity || 'info'}</small>
        </div>
      ))}
    </div>
  );
}
