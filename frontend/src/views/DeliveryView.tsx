import { Archive, FileCheck2, RefreshCw } from 'lucide-react';
import { StatusTag } from '../components/Common';
import type { Batch } from '../types';
import type { ConflictIntent } from '../utils/workbench';

interface DeliveryViewProps {
  batch: Batch | null;
  busy: boolean;
  verifyPath: string;
  setVerifyPath: (value: string) => void;
  start: (body: Record<string, unknown>, intent?: ConflictIntent) => void;
  startQuality: () => void;
}

export function DeliveryView({
  batch,
  busy,
  verifyPath,
  setVerifyPath,
  start,
  startQuality,
}: DeliveryViewProps) {
  return (
    <section className="view-stack">
      {!batch ? (
        <div className="panel empty-state large-empty">
          <Archive size={28} />
          <strong>请选择一个批次</strong>
          <span>转换和交付依赖当前批次版本与审核证据。</span>
        </div>
      ) : (
        <>
          <section className="panel delivery-summary">
            <div className="panel-heading">
              <div>
                <h2>{batch.label}</h2>
                <p>
                  内容版本 {batch.content_version} · 输入指纹 {String(batch.source.input_fingerprint || '').slice(0, 16)}…
                </p>
              </div>
              <StatusTag value={batch.cleaning_confirmed ? 'passed' : 'pending'} />
            </div>
            <div className="delivery-actions">
              <button
                className="button secondary"
                disabled={busy || !batch.cleaning_confirmed}
                onClick={() => start({ operation: 'conversion', batch_id: batch.batch_id, revision: batch.revision })}
              >
                <RefreshCw size={16} />
                开始格式转换
              </button>
              <button
                className="button secondary"
                disabled={busy || !batch.outputs?.some((item) => item.current)}
                onClick={() => {
                  const output = batch.outputs?.find((item) => item.current);
                  if (output) start({ operation: 'delivery', batch_id: batch.batch_id, revision: batch.revision, output_id: output.output_id });
                }}
              >
                <Archive size={16} />
                打包交付
              </button>
              <button className="button secondary" disabled={busy} onClick={startQuality}>
                运行质检
              </button>
            </div>
          </section>

          <div className="delivery-grid">
            <section className="panel">
              <div className="panel-heading">
                <div>
                  <h2>已验证输出</h2>
                  <p>只有当前批次版本可继续交付</p>
                </div>
                <FileCheck2 size={18} />
              </div>
              {batch.outputs?.length ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>输出编号</th>
                        <th>当前版本</th>
                        <th>官方加载</th>
                        <th>数值一致</th>
                        <th>记录数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {batch.outputs.map((output) => (
                        <tr key={output.output_id}>
                          <td>{output.output_id.slice(-12)}</td>
                          <td>
                            <StatusTag value={output.current ? 'passed' : 'stale'} />
                          </td>
                          <td>
                            <StatusTag value={output.official_loader_passed ? 'passed' : 'pending'} />
                          </td>
                          <td>
                            <StatusTag value={output.numeric_consistency_passed ? 'passed' : 'pending'} />
                          </td>
                          <td>{String(output.row_count || '—')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty-state compact">
                  <FileCheck2 size={22} />
                  <strong>尚无通过验证的转换产物</strong>
                  <span>先完成筛选确认、标注审核和格式转换。</span>
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panel-heading">
                <div>
                  <h2>交付包与独立验包</h2>
                  <p>验证文件清单与官方离线加载结果</p>
                </div>
                <Archive size={18} />
              </div>
              {batch.deliveries?.length ? (
                <div className="evidence-list">
                  {batch.deliveries.map((item, index) => (
                    <div className="evidence-row" key={String(item.delivery_id || index)}>
                      <span>{String(item.delivery_id || item.archive_name || `交付包 ${index + 1}`)}</span>
                      <StatusTag value={item.status as string} />
                      <small>{String(item.artifact_path || '')}</small>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="empty-state compact">
                  <Archive size={22} />
                  <strong>还没有交付包</strong>
                  <span>从已验证输出创建交付包，再执行独立验包。</span>
                </div>
              )}
              <label className="verify-input">
                ZIP 路径
                <input
                  value={verifyPath}
                  onChange={(event) => setVerifyPath(event.target.value)}
                  placeholder="选择或粘贴交付包路径"
                />
              </label>
              <button
                className="button secondary"
                disabled={busy || !verifyPath.trim()}
                onClick={() => start({ operation: 'verify_delivery', archive_path: verifyPath, batch_id: batch.batch_id })}
              >
                独立验包
              </button>
            </section>
          </div>
        </>
      )}
    </section>
  );
}
