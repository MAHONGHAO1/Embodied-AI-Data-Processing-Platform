import { useEffect, useRef, useState } from 'react';
import { Box, Eye, RotateCcw } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { Trajectory3DResponse } from '../types';
import { LatestFrameImage } from './LatestFrameImage';

interface SpatialTrajectory3DProps {
  sessionId: string;
  episodeIndex: number;
  currentFrame: number;
  cameras?: string[];
  onJumpToFrame?: (frame: number) => void;
}

export function SpatialTrajectory3D({
  sessionId,
  episodeIndex,
  currentFrame,
  cameras = [],
  onJumpToFrame,
}: SpatialTrajectory3DProps) {
  const { t } = useI18n();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [source, setSource] = useState<'state' | 'action'>('state');
  const [data, setData] = useState<Trajectory3DResponse | null>(null);
  const [yaw, setYaw] = useState(0.65);
  const [pitch, setPitch] = useState(0.45);
  const [zoom, setZoom] = useState(1.0);
  const [depthCam, setDepthCam] = useState<string>('');
  const [colormap, setColormap] = useState<'turbo' | 'inferno'>('turbo');
  const [throttledFrame, setThrottledFrame] = useState<number>(currentFrame);
  const depthContextKey = `${sessionId}-${episodeIndex}-${depthCam}-${colormap}`;
  const [prevDepthContextKey, setPrevDepthContextKey] = useState<string>(depthContextKey);
  const [trajError, setTrajError] = useState<string>('');
  const [depthError, setDepthError] = useState<boolean>(false);

  // Synchronously align depth frame & clear stale error on context switch before child LatestFrameImage mounts
  if (prevDepthContextKey !== depthContextKey) {
    setPrevDepthContextKey(depthContextKey);
    setDepthError(false);
    setThrottledFrame(currentFrame);
  }

  const lastDepthTickRef = useRef<number>(0);
  const dragRef = useRef<{ x: number; y: number; yaw: number; pitch: number } | null>(null);
  const backdropRef = useRef<{
    canvas: HTMLCanvasElement;
    projected: Array<[number, number, number]>;
    w: number;
    h: number;
  } | null>(null);

  useEffect(() => {
    if (depthCam && !cameras.includes(depthCam)) {
      setDepthCam('');
    }
  }, [cameras, depthCam]);

  // Reset throttle timestamp whenever depth stream context changes
  useEffect(() => {
    if (depthCam) {
      lastDepthTickRef.current = Date.now();
    }
  }, [depthContextKey, depthCam]);

  // Throttle depth colormap requests to ~6-7 fps during playback to avoid connection/thread starvation
  useEffect(() => {
    if (!depthCam) return;
    const now = Date.now();
    const elapsed = now - lastDepthTickRef.current;
    if (elapsed >= 150) {
      lastDepthTickRef.current = now;
      setThrottledFrame(currentFrame);
      return;
    }
    const timer = window.setTimeout(() => {
      lastDepthTickRef.current = Date.now();
      setThrottledFrame(currentFrame);
    }, 150 - elapsed);
    return () => window.clearTimeout(timer);
  }, [currentFrame, depthCam]);

  // Non-passive native wheel listener so zoom blocks InspectorRail scrolling cleanly
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setZoom((z) => Math.max(0.5, Math.min(2.4, z * (e.deltaY > 0 ? 0.92 : 1.08))));
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, []);

  useEffect(() => {
    let alive = true;
    setTrajError('');
    studioApi
      .getTrajectory3D(sessionId, episodeIndex, { source })
      .then((res) => {
        if (alive) setData(res);
      })
      .catch((err) => {
        if (alive) {
          setData(null);
          setTrajError(err instanceof Error ? err.message : t('加载 3D 轨迹失败', 'Failed to load 3D trajectory'));
        }
      });
    return () => {
      alive = false;
    };
  }, [sessionId, episodeIndex, source, t]);

  // Pre-render static 3D axes + trajectory polyline into an offscreen canvas only when view/data changes
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || typeof document === 'undefined') return;
    const dpr = typeof window !== 'undefined' ? Math.min(2, window.devicePixelRatio || 1) : 1;
    const w = canvas.clientWidth || 260;
    const h = canvas.clientHeight || 190;
    const off = document.createElement('canvas');
    off.width = Math.round(w * dpr);
    off.height = Math.round(h * dpr);
    const ctx = off.getContext('2d');
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#0b1220';
    ctx.fillRect(0, 0, w, h);

    if (!data || data.points.length === 0) {
      ctx.fillStyle = '#94a3b8';
      ctx.font = '11px sans-serif';
      ctx.fillText(trajError || t('暂无 3D 轨迹点', 'No 3D trajectory points'), 14, h * 0.5);
      backdropRef.current = { canvas: off, projected: [], w, h };
      return;
    }

    const cy = Math.cos(yaw);
    const sy = Math.sin(yaw);
    const cp = Math.cos(pitch);
    const sp = Math.sin(pitch);
    const scale = Math.min(w, h) * 0.38 * zoom;

    const project = (pt: [number, number, number]): [number, number, number] => {
      const x1 = pt[0] * cy - pt[2] * sy;
      const z1 = pt[0] * sy + pt[2] * cy;
      const y2 = pt[1] * cp - z1 * sp;
      const z2 = pt[1] * sp + z1 * cp;
      const persp = 3.2 / Math.max(1.2, 3.2 - z2 * 0.6);
      return [w * 0.5 + x1 * scale * persp, h * 0.52 - y2 * scale * persp, z2];
    };

    const origin = project([0, 0, 0]);
    const axes: Array<[[number, number, number], string, string]> = [
      [[0.9, 0, 0], '#f87171', 'X'],
      [[0, 0.9, 0], '#4ade80', 'Y'],
      [[0, 0, 0.9], '#60a5fa', 'Z'],
    ];
    ctx.lineWidth = 1;
    ctx.font = '10px ui-monospace, monospace';
    for (const [vec, color, label] of axes) {
      const end = project(vec);
      ctx.strokeStyle = color + '77';
      ctx.beginPath();
      ctx.moveTo(origin[0], origin[1]);
      ctx.lineTo(end[0], end[1]);
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.fillText(label, end[0] + 2, end[1] - 2);
    }

    const projected = data.points.map(project);
    const grip = data.gripper;
    ctx.lineWidth = 2;
    for (let i = 1; i < projected.length; i++) {
      const g = grip[i] ?? 0.5;
      const r = Math.round(56 + g * 195);
      const gr = Math.round(189 - g * 60);
      const b = Math.round(248 - g * 200);
      ctx.strokeStyle = `rgb(${r},${gr},${b})`;
      ctx.beginPath();
      ctx.moveTo(projected[i - 1][0], projected[i - 1][1]);
      ctx.lineTo(projected[i][0], projected[i][1]);
      ctx.stroke();
    }

    const jumpSet = new Set(data.jump_frames);
    ctx.fillStyle = '#ef4444';
    for (let i = 0; i < data.frame_indices.length; i++) {
      if (jumpSet.has(data.frame_indices[i])) {
        const [px, py] = projected[i];
        ctx.beginPath();
        ctx.arc(px, py, 3.2, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    backdropRef.current = { canvas: off, projected, w, h };
  }, [data, yaw, pitch, zoom, trajError, t]);

  // Fast O(log N) playhead overlay blit on every currentFrame tick (avoids O(N) trig/stroke redraws)
  useEffect(() => {
    const canvas = canvasRef.current;
    const cached = backdropRef.current;
    if (!canvas || !cached) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = typeof window !== 'undefined' ? Math.min(2, window.devicePixelRatio || 1) : 1;
    const { w, h, projected } = cached;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.drawImage(cached.canvas, 0, 0, w, h);

    if (!data || projected.length === 0 || data.frame_indices.length === 0) return;

    const indices = data.frame_indices;
    const maxIdx = Math.min(indices.length, projected.length) - 1;
    let lo = 0;
    let hi = maxIdx;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (indices[mid] < currentFrame) lo = mid + 1;
      else hi = mid;
    }
    let nearestIdx = lo;
    if (lo > 0 && Math.abs(indices[lo - 1] - currentFrame) < Math.abs(indices[lo] - currentFrame)) {
      nearestIdx = lo - 1;
    }
    const [hx, hy] = projected[Math.min(nearestIdx, projected.length - 1)];
    ctx.fillStyle = '#22d3ee';
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.arc(hx, hy, 5.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }, [data, yaw, pitch, zoom, currentFrame, trajError, t]);

  return (
    <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 space-y-2 text-xs">
      <div className="flex items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
          <Box className="h-3.5 w-3.5 text-sky-400" />
          <span>{t('3D 空间轨迹', '3D Trajectory')}</span>
          {data && (
            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-400">
              {data.mode.toUpperCase()}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setSource((s) => (s === 'state' ? 'action' : 'state'))}
            className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px] hover:border-sky-400 cursor-pointer"
          >
            {source}
          </button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => {
              setYaw(0.65);
              setPitch(0.45);
              setZoom(1.0);
            }}
            title={t('重置视角', 'Reset 3D view')}
          >
            <RotateCcw className="h-3 w-3" />
          </Button>
        </div>
      </div>

      <canvas
        ref={canvasRef}
        className="h-[180px] w-full rounded-md border border-[var(--border-subtle)] cursor-grab active:cursor-grabbing"
        onPointerDown={(e) => {
          dragRef.current = { x: e.clientX, y: e.clientY, yaw, pitch };
          (e.currentTarget as HTMLCanvasElement).setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (!dragRef.current) return;
          const dx = e.clientX - dragRef.current.x;
          const dy = e.clientY - dragRef.current.y;
          setYaw(dragRef.current.yaw + dx * 0.01);
          setPitch(Math.max(-1.4, Math.min(1.4, dragRef.current.pitch + dy * 0.01)));
        }}
        onPointerUp={() => {
          dragRef.current = null;
        }}
        onPointerCancel={() => {
          dragRef.current = null;
        }}
      />

      <div className="flex items-center justify-between text-[10px] text-[var(--fg-muted)]">
        <span>{t('拖拽旋转 · 滚轮缩放 · 蓝→橙=夹爪开合', 'Drag orbit · Wheel zoom · Blue→Orange=Gripper')}</span>
        {data && data.jump_frames.length > 0 && onJumpToFrame && (
          <button
            type="button"
            onClick={() => onJumpToFrame(data.jump_frames[0])}
            className="text-[var(--danger)] hover:underline cursor-pointer"
          >
            {t(`跳至跳变帧 #${data.jump_frames[0]}`, `Jump #${data.jump_frames[0]}`)}
          </button>
        )}
      </div>

      {/* Optional Depth / Grayscale Pseudo-Color LUT Preview */}
      {cameras.length > 0 && (
        <div className="border-t border-[var(--border-subtle)] pt-2 space-y-1.5">
          <div className="flex items-center justify-between gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] text-[var(--fg-secondary)]">
              <Eye className="h-3 w-3 text-indigo-400" />
              <span>{t('伪彩透视 (Turbo/Inferno)', 'Depth Colormap')}</span>
            </span>
            <div className="flex items-center gap-1">
              <select
                value={depthCam}
                onChange={(e) => setDepthCam(e.target.value)}
                className="h-6 max-w-[115px] rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1 text-[10px]"
              >
                <option value="">{t('关闭', 'Off')}</option>
                {cameras.map((c) => (
                  <option key={c} value={c}>
                    {c.split('.').pop() || c}
                  </option>
                ))}
              </select>
              {depthCam && (
                <button
                  type="button"
                  onClick={() => setColormap((c) => (c === 'turbo' ? 'inferno' : 'turbo'))}
                  className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px] cursor-pointer"
                >
                  {colormap}
                </button>
              )}
            </div>
          </div>
          {depthCam && (
            depthError ? (
              <div className="rounded border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-2.5 py-2 text-[11px] text-[var(--danger)]">
                {t('伪彩深度帧渲染失败，该相机流可能缺失或无法解码', 'Failed to render colormap frame for this camera')}
              </div>
            ) : (
              <LatestFrameImage
                src={studioApi.colormapFrameUrl(sessionId, episodeIndex, depthCam, throttledFrame, colormap)}
                alt={`${depthCam} ${colormap}`}
                resetKey={`${sessionId}-${episodeIndex}-${depthCam}-${colormap}`}
                onErrorUrl={() => setDepthError(true)}
                className="w-full rounded border border-[var(--border-subtle)] object-contain max-h-36 bg-black"
              />
            )
          )}
        </div>
      )}
    </div>
  );
}
