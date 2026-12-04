import type { MutableRefObject } from 'react';
import { Database, FileCheck2, Search, Video } from 'lucide-react';
import { EChart, IssueList, StatusTag } from '../components/Common';
import type { Batch, CameraInspection, EpisodeDetail } from '../types';
import { cssToken, statusText } from '../utils/workbench';

interface EpisodesViewProps {
  batch: Batch | null;
  episode: EpisodeDetail | null;
  episodeIndex: number;
  cursorFrame: number;
  focusedCamera: string | null;
  cameraInfo: Record<string, CameraInspection>;
  videoRefs: MutableRefObject<Record<string, HTMLVideoElement | null>>;
  busy: boolean;
  disposition: string;
  dispositionReason: string;
  annotationTask: string;
  annotationOutcome: string;
  annotationTags: string;
  annotationNotes: string;
  reviewReason: string;
  setEpisodeIndex: (index: number) => void;
  setCurrentFrame: (frame: number) => void;
  setPlaying: (playing: boolean) => void;
  setFocusedCamera: (updater: (current: string | null) => string | null) => void;
  setDisposition: (value: string) => void;
  setDispositionReason: (value: string) => void;
  setAnnotationTask: (value: string) => void;
  setAnnotationOutcome: (value: string) => void;
  setAnnotationTags: (value: string) => void;
  setAnnotationNotes: (value: string) => void;
  setReviewReason: (value: string) => void;
  saveDisposition: () => void;
  saveAnnotation: () => void;
  submitAnnotation: () => void;
  reviewAnnotation: (approve: boolean) => void;
  restoreFromServer: () => void;
  startQuality: () => void;
  confirmCleaning: () => void;
}

export function EpisodesView({
  batch,
  episode,
  episodeIndex,
  cursorFrame,
  focusedCamera,
  cameraInfo,
  videoRefs,
  busy,
  disposition,
  dispositionReason,
  annotationTask,
  annotationOutcome,
  annotationTags,
  annotationNotes,
  reviewReason,
  setEpisodeIndex,
  setCurrentFrame,
  setPlaying,
  setFocusedCamera,
  setDisposition,
  setDispositionReason,
  setAnnotationTask,
  setAnnotationOutcome,
  setAnnotationTags,
  setAnnotationNotes,
  setReviewReason,
  saveDisposition,
  saveAnnotation,
  submitAnnotation,
  reviewAnnotation,
  restoreFromServer,
  startQuality,
  confirmCleaning,
}: EpisodesViewProps) {
  return (
    <section className="explorer-grid">
      {!batch ? (
        <div className="panel empty-state large-empty">
          <Database size={28} />
          <strong>请选择一个批次</strong>
          <span>从顶部批次选择器打开数据浏览。</span>
        </div>
      ) : (
        <>
          <aside className="panel episode-list-panel">
            <div className="panel-heading">
              <div>
                <h2>任务列表</h2>
                <p>{batch.episodes.length} 个 episode</p>
              </div>
              <Search size={17} />
            </div>
            <div className="episode-list">
              {batch.episodes.map((item) => (
                <button
                  className={episodeIndex === item.episode_index ? 'episode-row selected' : 'episode-row'}
                  key={item.episode_index}
                  onClick={() => {
                    setEpisodeIndex(item.episode_index);
                    setCurrentFrame(0);
                    setPlaying(false);
                  }}
                >
                  <span className="episode-number">{String(item.episode_index).padStart(3, '0')}</span>
                  <span className="episode-copy">
                    <strong>Episode {item.episode_index}</strong>
                    <small>
                      {item.row_count.toLocaleString()} 帧 · {statusText(item.disposition)}
                    </small>
                  </span>
                  <StatusTag value={item.quality.status} />
                </button>
              ))}
            </div>
          </aside>

          <div className="episode-main">
            <section className="panel video-panel">
              <div className="panel-heading">
                <div>
                  <h2>多相机回放</h2>
                  <p>
                    {batch.source.repo_id || batch.source.kind || '本机数据'} · {episode?.fps || batch.source.fps || '—'} FPS
                  </p>
                </div>
                <span className="mapping-note">文件时间映射检查不等于硬件同步</span>
              </div>
              {episode ? (
                <div className={`camera-grid${episode.cameras.length > 1 ? '' : ' single-camera'}${focusedCamera ? ' focused' : ''}`}>
                  {episode.cameras.map((camera) => {
                    const info = cameraInfo[camera.name];
                    return (
                      <div
                        className={`camera-frame${focusedCamera === camera.name ? ' big' : ''}`}
                        key={camera.name}
                        onClick={() => setFocusedCamera((current) => (current === camera.name ? null : camera.name))}
                      >
                        {camera.available ? (
                          <video
                            ref={(element) => {
                              videoRefs.current[camera.name] = element;
                            }}
                            src={camera.video_url}
                            muted
                            playsInline
                            preload="metadata"
                            onLoadedMetadata={(event) => {
                              event.currentTarget.currentTime = camera.from_timestamp;
                            }}
                            onTimeUpdate={(event) => {
                              if (episode.cameras[0]?.name !== camera.name) return;
                              const frame = Math.round(
                                Math.max(0, event.currentTarget.currentTime - camera.from_timestamp) * episode.fps,
                              );
                              setCurrentFrame(Math.min(frame, episode.row_count - 1));
                            }}
                          />
                        ) : (
                          <div className="video-missing">
                            <Video size={24} />
                            <span>视频缺失</span>
                          </div>
                        )}
                        <div className="camera-caption">
                          <strong>{camera.name.split('.').at(-1)}</strong>
                          <span>
                            {info
                              ? `${info.width} × ${info.height} · ${info.fps?.toFixed(1) || '—'} FPS`
                              : camera.available
                                ? '读取相机信息…'
                                : '文件缺失'}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="loading-state">正在读取 episode 和相机信息…</div>
              )}
            </section>

            {episode && (
              <>
                <section className="panel chart-panel">
                  <div className="panel-heading">
                    <div>
                      <h2>状态与动作信号</h2>
                      <p>按当前 episode 的样本帧绘制</p>
                    </div>
                    <span className="count-label">{episode.samples.length.toLocaleString()} 个采样点</span>
                  </div>
                  <EChart
                    height={200}
                    option={{
                      tooltip: { trigger: 'axis' },
                      legend: { type: 'scroll', bottom: 0 },
                      grid: { left: 48, right: 18, top: 18, bottom: 48 },
                      xAxis: { type: 'category', data: episode.samples.map((item) => item.frame_index) },
                      yAxis: { type: 'value', scale: true },
                      series: [
                        ...episode.state_names.slice(0, 6).map((name, index) => ({
                          name: `状态 · ${name}`,
                          type: 'line',
                          showSymbol: false,
                          data: episode.samples.map((item) =>
                            Array.isArray(item['observation.state']) ? (item['observation.state'] as number[])[index] : null,
                          ),
                        })),
                        ...episode.action_names.slice(0, 6).map((name, index) => ({
                          name: `动作 · ${name}`,
                          type: 'line',
                          showSymbol: false,
                          lineStyle: { type: 'dashed' },
                          data: episode.samples.map((item) =>
                            Array.isArray(item.action) ? (item.action as number[])[index] : null,
                          ),
                        })),
                        {
                          name: '当前帧',
                          type: 'line',
                          data: [],
                          markLine: {
                            silent: true,
                            symbol: 'none',
                            label: { show: false },
                            lineStyle: { color: cssToken('--color-focus', '#a85f26'), width: 1.5, type: 'solid' },
                            data: [{ xAxis: cursorFrame }],
                          },
                        },
                      ],
                    }}
                  />
                </section>

                <div className="review-grid">
                  <section className="panel form-panel">
                    <div className="panel-heading">
                      <div>
                        <h2>筛选与标注</h2>
                        <p>标注会进入候选集版本记录</p>
                      </div>
                      <FileCheck2 size={18} />
                    </div>
                    <label>
                      筛选决定
                      <select value={disposition} onChange={(event) => setDisposition(event.target.value)}>
                        <option value="keep">保留</option>
                        <option value="quarantine">隔离</option>
                        <option value="exclude">排除</option>
                      </select>
                    </label>
                    {disposition !== 'keep' && (
                      <label>
                        原因
                        <input
                          value={dispositionReason}
                          onChange={(event) => setDispositionReason(event.target.value)}
                          placeholder="说明隔离或排除原因"
                        />
                      </label>
                    )}
                    <button className="button secondary" disabled={busy} onClick={saveDisposition}>
                      保存筛选决定
                    </button>
                    <label>
                      任务描述
                      <input
                        value={annotationTask}
                        onChange={(event) => setAnnotationTask(event.target.value)}
                        placeholder="说明演示任务内容"
                      />
                    </label>
                    <div className="form-row">
                      <label>
                        执行结果
                        <select value={annotationOutcome} onChange={(event) => setAnnotationOutcome(event.target.value)}>
                          <option value="success">成功</option>
                          <option value="failure">失败</option>
                          <option value="uncertain">不确定</option>
                          <option value="unlabeled">未标注</option>
                        </select>
                      </label>
                      <label>
                        问题标签
                        <input
                          value={annotationTags}
                          onChange={(event) => setAnnotationTags(event.target.value)}
                          placeholder="用顿号分隔"
                        />
                      </label>
                    </div>
                    <label>
                      备注
                      <textarea value={annotationNotes} onChange={(event) => setAnnotationNotes(event.target.value)} rows={2} />
                    </label>
                    <div className="button-row">
                      <button className="button secondary" disabled={busy} onClick={saveAnnotation}>
                        保存草稿
                      </button>
                      <button
                        className="button primary"
                        disabled={busy || !['draft', 'returned'].includes(episode.review.status || '')}
                        onClick={submitAnnotation}
                      >
                        提交审核
                      </button>
                    </div>
                    <p className="form-footnote">
                      表单草稿仅保存在本机，业务状态始终以服务器为准。
                      <button type="button" className="text-link" onClick={restoreFromServer}>
                        恢复服务器内容
                      </button>
                    </p>
                    <div className="review-inline">
                      <span>审核状态</span>
                      <StatusTag value={episode.review.status} />
                      {episode.review.reason && <small>{episode.review.reason}</small>}
                    </div>
                    {episode.review.status === 'submitted' && (
                      <>
                        <label>
                          审核意见
                          <input
                            value={reviewReason}
                            onChange={(event) => setReviewReason(event.target.value)}
                            placeholder="退回时必填"
                          />
                        </label>
                        <div className="button-row">
                          <button className="button secondary" disabled={busy} onClick={() => reviewAnnotation(false)}>
                            退回标注
                          </button>
                          <button className="button primary" disabled={busy} onClick={() => reviewAnnotation(true)}>
                            通过审核
                          </button>
                        </div>
                      </>
                    )}
                  </section>

                  <section className="panel quality-panel">
                    <div className="panel-heading">
                      <div>
                        <h2>质检记录</h2>
                        <p>问题与检查覆盖来自当前批次运行</p>
                      </div>
                      <StatusTag value={episode.quality.status} />
                    </div>
                    <div className="quality-summary">
                      <strong>{episode.quality.issues?.length || 0}</strong>
                      <span>关联问题</span>
                      <button className="button secondary" disabled={busy} onClick={startQuality}>
                        运行批次质检
                      </button>
                    </div>
                    <IssueList issues={episode.quality.issues || []} />
                    <div className="camera-evidence">
                      {episode.cameras.map((camera) => (
                        <div key={camera.name}>
                          <span>{camera.name.split('.').at(-1)}</span>
                          <StatusTag value={cameraInfo[camera.name] ? 'passed' : camera.available ? 'running' : 'load_failed'} />
                          <small>
                            {cameraInfo[camera.name]
                              ? `${cameraInfo[camera.name].frame_count.toLocaleString()} 帧 · ${cameraInfo[camera.name].mapping_claim}`
                              : '等待视频检查'}
                          </small>
                        </div>
                      ))}
                    </div>
                    <button className="button subtle" disabled={busy || !batch.episodes.length} onClick={confirmCleaning}>
                      确认当前筛选候选集
                    </button>
                  </section>
                </div>
              </>
            )}
          </div>
        </>
      )}
    </section>
  );
}
