import type { Batch, CameraInspection, EpisodeDetail } from '../types';
import { StatusTag } from './Common';

interface InspectorPanelProps {
  batch: Batch | null;
  episode: EpisodeDetail | null;
  episodeIndex: number;
  currentFrame: number;
  playing: boolean;
  cameraInfo: Record<string, CameraInspection>;
  issueCount: number;
  keptCount: number;
}

export function InspectorPanel({
  batch,
  episode,
  episodeIndex,
  currentFrame,
  playing,
  cameraInfo,
  issueCount,
  keptCount,
}: InspectorPanelProps) {
  return (
    <aside className="inspector">
      <div className="insp-h">
        <strong>检视面板</strong>
        <span className="insp-chip">上下文证据</span>
      </div>
      <div className="insp-body">
        <div>
          <div className="insp-t">当前帧</div>
          <dl className="insp-kv">
            <dt>Episode</dt>
            <dd>{episode ? `${episodeIndex} / ${episode.row_count.toLocaleString()} 帧` : '未加载'}</dd>
            <dt>帧号</dt>
            <dd>{episode ? currentFrame : '—'}</dd>
            <dt>时间码</dt>
            <dd>{episode ? `t = ${(currentFrame / (episode.fps || 1)).toFixed(2)} s` : '—'}</dd>
            <dt>FPS</dt>
            <dd>{episode?.fps ?? '—'}</dd>
            <dt>回放</dt>
            <dd>{playing ? '四路同步播放中' : '逐帧核对'}</dd>
          </dl>
        </div>

        <div>
          <div className="insp-t">任务列表 · {batch?.episodes.length || 0} 条</div>
          {batch ? (
            batch.episodes.slice(0, 6).map((item) => (
              <div className={`insp-row${episodeIndex === item.episode_index ? ' on' : ''}`} key={item.episode_index}>
                <span>Episode {item.episode_index}</span>
                <span className="spacer" />
                <StatusTag value={item.quality.status} />
              </div>
            ))
          ) : (
            <p className="insp-note">尚未选择批次。</p>
          )}
        </div>

        <div>
          <div className="insp-t">逐路检查 · {episode?.cameras.length || 0} 路</div>
          {episode ? (
            episode.cameras.map((camera) => {
              const info = cameraInfo[camera.name];
              return (
                <div className="insp-row" key={camera.name}>
                  <span>{camera.name.split('.').at(-1)}</span>
                  <span className="spacer" />
                  <span className="insp-v">
                    {info ? `${Number(info.frame_count || 0).toLocaleString()} 帧` : camera.available ? '检查中' : '文件缺失'}
                  </span>
                </div>
              );
            })
          ) : (
            <p className="insp-note">打开数据浏览并选择一个批次后显示逐路证据。</p>
          )}
        </div>

        <div>
          <div className="insp-t">质检与候选</div>
          <div className="insp-row">
            <span>关联问题</span>
            <span className="spacer" />
            <span className="insp-v">{issueCount}</span>
          </div>
          <div className="insp-row">
            <span>保留任务</span>
            <span className="spacer" />
            <span className="insp-v">{keptCount} / {batch?.episodes.length || 0}</span>
          </div>
          <div className="insp-row">
            <span>当前输出</span>
            <span className="spacer" />
            <span className="insp-v">{batch?.outputs?.length || 0} 项</span>
          </div>
          <div className="insp-bar">
            <i style={{ width: batch?.episodes.length ? `${Math.round((keptCount / batch.episodes.length) * 100)}%` : '0%' }} />
          </div>
        </div>

        <div>
          <div className="insp-t">来源锁定</div>
          <dl className="insp-kv">
            <dt>数据集</dt>
            <dd>{batch?.source?.repo_id || batch?.source?.kind || '—'}</dd>
            <dt>批次版本</dt>
            <dd>{batch?.content_version ?? '—'}</dd>
            <dt>revision</dt>
            <dd>{batch?.revision ?? '—'}</dd>
            <dt>输入指纹</dt>
            <dd>{String(batch?.source?.input_fingerprint || '—').slice(0, 16)}</dd>
            {batch?.source?.kind === 'matching_cable' && (
              <>
                <dt>已写入相机</dt>
                <dd>{(batch?.source?.cameras as string[] | undefined)?.join('、') || '—'}</dd>
                <dt>缺失相机</dt>
                <dd>{(batch?.source?.missing_cameras as string[] | undefined)?.join('、') || '无'}</dd>
                <dt>缺失深度</dt>
                <dd>{(batch?.source?.missing_depth_source_cameras as string[] | undefined)?.join('、') || '无'}</dd>
                <dt>触觉</dt>
                <dd>{String((batch?.source?.tactile as { status?: string } | undefined)?.status || '未提供')}</dd>
              </>
            )}
          </dl>
        </div>

        <p className="insp-note">
          边界：审核门禁由脚本模拟，不代表人工审核或机器人执行结果；逐路文件时间映射检查不代表相机硬件同步。曲线与相机共用同一游标，不推断控制含义。页面仅监听 127.0.0.1。
        </p>
      </div>
    </aside>
  );
}
