import { ArrowUpRight, ChevronRight, Database, RefreshCw, Upload } from 'lucide-react';
import { StatusTag } from '../components/Common';
import { deriveStages } from '../progress';
import type { Batch, RouteKey, RunRecord } from '../types';

export type SourceKindOption = 'hdf5' | 'so100' | 'aloha' | 'lerobot_v21' | 'matching_cable';

interface OverviewViewProps {
  batches: Batch[];
  batchErrors: Array<{ batch_id: string; message: string }>;
  batch: Batch | null;
  runs: RunRecord[];
  activeBatchId: string;
  activeRuns: number;
  keptCount: number;
  issueCount: number;
  loading: boolean;
  busy: boolean;
  sourceKind: SourceKindOption;
  sourcePath: string;
  batchLabel: string;
  uploadFile: File | null;
  setSourceKind: (value: SourceKindOption) => void;
  setSourcePath: (value: string) => void;
  setBatchLabel: (value: string) => void;
  setUploadFile: (file: File | null) => void;
  pickBatch: (id: string) => void;
  go: (next: RouteKey) => void;
  importBatch: () => void;
}

export function OverviewView({
  batches,
  batchErrors,
  batch,
  runs,
  activeBatchId,
  activeRuns,
  keptCount,
  issueCount,
  loading,
  busy,
  sourceKind,
  sourcePath,
  batchLabel,
  uploadFile,
  setSourceKind,
  setSourcePath,
  setBatchLabel,
  setUploadFile,
  pickBatch,
  go,
  importBatch,
}: OverviewViewProps) {
  return (
    <section className="view-stack">
      <div className="summary-strip">
        <div>
          <span>已登记批次</span>
          <strong>{batches.length}</strong>
          <small>原始样本按内容指纹追踪</small>
        </div>
        <div>
          <span>运行中</span>
          <strong>{activeRuns}</strong>
          <small>后台运行记录持续更新</small>
        </div>
        <div>
          <span>当前候选任务</span>
          <strong>{keptCount}</strong>
          <small>{batch?.label || '选择一个批次查看'}</small>
        </div>
        <div>
          <span>质检问题</span>
          <strong>{issueCount}</strong>
          <small>问题记录与 episode 关联</small>
        </div>
      </div>

      <div className="overview-grid">
        <section className="panel batches-panel">
          <div className="panel-heading">
            <div>
              <h2>批次</h2>
              <p>公开样例与本机输入分别记录来源</p>
            </div>
            <span className="count-label">{batches.length} 个</span>
          </div>
          {batches.length ? (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>批次名称</th>
                    <th>来源</th>
                    <th>任务</th>
                    <th>候选</th>
                    <th>最近阶段</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {batches.map((item) => (
                    <tr key={item.batch_id} className={item.batch_id === activeBatchId ? 'row-selected' : ''}>
                      <td>
                        <button className="text-link" onClick={() => pickBatch(item.batch_id)}>
                          {item.label}
                        </button>
                        <small className="table-meta">
                          版本 {item.content_version} · {item.batch_id.slice(-8)}
                        </small>
                      </td>
                      <td>
                        <span className="source-label">
                          {item.source.kind === 'aloha'
                            ? 'ALOHA Coffee'
                            : item.source.kind === 'so100'
                              ? 'SO-100'
                              : item.source.kind === 'lerobot_v21'
                                ? 'LeRobot v2.1'
                                : item.source.kind === 'matching_cable'
                                  ? 'Matching Cable'
                                  : 'HDF5'}
                        </span>
                      </td>
                      <td>
                        {item.total_episodes || item.episodes.length} <small>tasks</small>
                      </td>
                      <td>
                        {item.counts?.keep?.episodes || 0} / {item.episodes.length}
                      </td>
                      <td>
                        <StatusTag value={item.cleaning_confirmed ? 'passed' : 'pending'} />
                      </td>
                      <td>
                        <button
                          className="icon-button small"
                          aria-label={`浏览 ${item.label}`}
                          onClick={() => {
                            pickBatch(item.batch_id);
                            go('episodes');
                          }}
                        >
                          <ArrowUpRight size={15} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : loading ? (
            <div className="empty-state">
              <RefreshCw size={24} />
              <strong>正在读取本机数据…</strong>
              <span>首次加载会读取批次快照与运行记录。</span>
            </div>
          ) : (
            <div className="empty-state">
              <Database size={24} />
              <strong>还没有登记批次</strong>
              <span>导入公开样例，或选择本机已有的数据目录。</span>
            </div>
          )}
          {batchErrors.map((item) => (
            <p className="inline-warning" key={item.batch_id}>
              {item.message} · {item.batch_id}
            </p>
          ))}
        </section>

        <section className="panel import-panel">
          <div className="panel-heading">
            <div>
              <h2>导入数据</h2>
              <p>创建新的可追溯批次</p>
            </div>
            <Upload size={18} />
          </div>
          <label>
            数据来源
            <select
              value={sourceKind}
              onChange={(event) => {
                const nextKind = event.target.value as SourceKindOption;
                setSourceKind(nextKind);
                if (nextKind !== 'hdf5') setUploadFile(null);
              }}
            >
              <option value="aloha">ALOHA Coffee · 固定公开版本</option>
              <option value="so100">SO-100 本机目录</option>
              <option value="lerobot_v21">LeRobot v2.1 · 通用目录</option>
              <option value="hdf5">HDF5 本机路径</option>
              <option value="matching_cable">Matching Cable · 单帧 HDF5 遥操目录</option>
            </select>
          </label>
          <label>
            批次名称
            <input value={batchLabel} onChange={(event) => setBatchLabel(event.target.value)} />
          </label>
          {sourceKind !== 'aloha' && (
            <label>
              本机文件或目录路径
              <input
                value={sourcePath}
                onChange={(event) => setSourcePath(event.target.value)}
                placeholder="例如 C:\\datasets\\robot-data"
              />
            </label>
          )}
          {sourceKind === 'hdf5' && (
            <label className="file-input-label">
              或上传 HDF5 文件
              <input type="file" accept=".h5,.hdf5" onChange={(event) => setUploadFile(event.target.files?.[0] || null)} />
            </label>
          )}
          {sourceKind === 'aloha' && (
            <div className="source-note">
              <strong>固定样例</strong>
              <span>4 路相机 · 50 FPS · Episode 0–4</span>
              <span>首次导入需联网下载并逐文件校验。</span>
            </div>
          )}
          {sourceKind === 'matching_cable' && (
            <div className="source-note">
              <strong>帧目录</strong>
              <span>68–74 各为一条 Episode</span>
              <span>每个 HDF5 一帧 · 20 FPS · 主臂 action / 从臂 state</span>
            </div>
          )}
          <button
            className="button primary full-button"
            disabled={busy || !batchLabel.trim() || (sourceKind !== 'aloha' && !sourcePath.trim() && !(sourceKind === 'hdf5' && uploadFile))}
            onClick={importBatch}
          >
            <Upload size={16} />
            {busy ? '正在提交…' : '开始导入'}
          </button>
          <p className="form-footnote">导入只复制和检查输入；源文件保持只读。</p>
        </section>
      </div>

      {batch && (
        <section className="panel process-panel">
          <div className="panel-heading">
            <div>
              <h2>批次处理流程</h2>
              <p>
                {batch.label} · {batch.total_rows?.toLocaleString() || '—'} 帧记录
              </p>
            </div>
            <button className="button secondary" onClick={() => go('episodes')}>
              打开任务浏览器 <ChevronRight size={16} />
            </button>
          </div>
          <div className="stage-track">
            {deriveStages(batch, runs).map((item, index) => (
              <div className={`stage-item ${item.state}`} key={item.name}>
                <span>{String(index + 1).padStart(2, '0')}</span>
                <strong>{item.name}</strong>
                <small>{item.detail}</small>
              </div>
            ))}
          </div>
        </section>
      )}
    </section>
  );
}
