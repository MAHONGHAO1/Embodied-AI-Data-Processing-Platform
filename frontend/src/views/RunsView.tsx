import { Activity } from 'lucide-react';
import { StatusTag } from '../components/Common';
import type { JobRecord, RunRecord } from '../types';

interface RunsViewProps {
  jobs: JobRecord[];
  runs: RunRecord[];
  selectedRun: RunRecord | null;
  runEvents: Array<Record<string, unknown>>;
  busy: boolean;
  selectRun: (run: RunRecord) => void;
  jobAction: (job: JobRecord, action: 'cancel' | 'retry') => void;
  recoverRun: () => void;
}

export function RunsView({
  jobs,
  runs,
  selectedRun,
  runEvents,
  busy,
  selectRun,
  jobAction,
  recoverRun,
}: RunsViewProps) {
  return (
    <>
      <section className="panel queue-panel">
        <div className="panel-heading">
          <div>
            <h2>任务队列</h2>
            <p>单机 SQLite · 默认并发 1 · 用 CLI 提交冻结计划</p>
          </div>
          <span className="count-label">{jobs.length} 个任务</span>
        </div>
        {jobs.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>任务</th>
                  <th>状态</th>
                  <th>创建时间</th>
                  <th>结果 / 错误</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {jobs.slice(0, 20).map((job) => (
                  <tr key={job.id}>
                    <td>
                      <code>{job.id.slice(-12)}</code>
                    </td>
                    <td>
                      <StatusTag value={job.state} />
                      {job.cancel_requested && job.state === 'running' && <small className="queue-note">取消中</small>}
                    </td>
                    <td>{job.created_at.replace('T', ' ').slice(0, 19)}</td>
                    <td className="queue-message">
                      {String(job.result?.message || job.error || (job.exit_code != null ? `退出码 ${job.exit_code}` : '等待 worker'))}
                    </td>
                    <td className="queue-actions">
                      {['queued', 'running'].includes(job.state) && (
                        <button className="button subtle" disabled={busy} onClick={() => jobAction(job, 'cancel')}>
                          取消
                        </button>
                      )}
                      {['failed', 'canceled'].includes(job.state) && (
                        <button className="button secondary" disabled={busy} onClick={() => jobAction(job, 'retry')}>
                          重试
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-state">
            <Activity size={24} />
            <strong>队列为空</strong>
            <span>
              用 <code>robodata jobs submit --plan ...</code> 提交任务，worker 会自动领取。
            </span>
          </div>
        )}
      </section>

      <section className="runs-layout">
        <section className="panel runs-list-panel">
          <div className="panel-heading">
            <div>
              <h2>最近运行</h2>
              <p>持久记录的后台操作</p>
            </div>
            <span className="count-label">{runs.length} 条</span>
          </div>
          {runs.length ? (
            runs.slice(0, 30).map((run) => (
              <button
                key={run.run_id}
                className={selectedRun?.run_id === run.run_id ? 'run-row selected' : 'run-row'}
                onClick={() => selectRun(run)}
              >
                <span className="run-type">{run.request?.operation || run.kind || '数据处理'}</span>
                <StatusTag value={run.status} />
                <small>{run.run_id.slice(-12)}</small>
                <span className="run-message">{run.message || '打开查看步骤与日志'}</span>
              </button>
            ))
          ) : (
            <div className="empty-state">
              <Activity size={24} />
              <strong>暂无运行记录</strong>
              <span>导入、质检或转换后将在这里保留过程证据。</span>
            </div>
          )}
        </section>

        <section className="panel run-detail-panel">
          <div className="panel-heading">
            <div>
              <h2>{selectedRun ? '运行步骤' : '选择一条运行'}</h2>
              <p>{selectedRun?.run_id || '查看节点状态、错误诊断和业务登记结果'}</p>
            </div>
            {selectedRun && <StatusTag value={selectedRun.status} />}
          </div>
          {selectedRun ? (
            <>
              <p className="run-status-message">{selectedRun.message || '运行状态持续更新。'}</p>
              {selectedRun.business_registration && (
                <div className="registration-box">
                  <strong>业务登记</strong>
                  <StatusTag value={selectedRun.business_registration.status} />
                  <span>{selectedRun.business_registration.message}</span>
                  {['pending', 'failed'].includes(String(selectedRun.business_registration.status || '')) && (
                    <button className="button secondary" disabled={busy} onClick={recoverRun}>
                      恢复业务登记
                    </button>
                  )}
                </div>
              )}
              <div className="run-nodes">
                {(selectedRun.nodes || []).map((node, index) => (
                  <div className="run-node" key={node.id || `${node.episode_index ?? 'g'}-${node.node_id}`}>
                    <span className="node-number">{String(index + 1).padStart(2, '0')}</span>
                    <div>
                      <strong>{node.label}</strong>
                      <small>{node.message || '等待执行'}</small>
                    </div>
                    <StatusTag value={node.status} />
                  </div>
                ))}
              </div>
              <div className="event-list">
                <h3>运行事件</h3>
                {runEvents
                  .slice(-30)
                  .reverse()
                  .map((event, index) => {
                    const stamp = String(event.timestamp || event.at_utc || '');
                    return (
                      <div key={`${stamp}-${index}`}>
                        <time>{stamp.replace('T', ' ').slice(0, 19)}</time>
                        <span>{String(event.message || event.event || '')}</span>
                      </div>
                    );
                  })}
              </div>
            </>
          ) : (
            <div className="empty-state">
              <Activity size={24} />
              <strong>运行过程会实时更新</strong>
              <span>运行记录会保留独立节点状态、异常信息和业务登记结果。</span>
            </div>
          )}
        </section>
      </section>
    </>
  );
}
