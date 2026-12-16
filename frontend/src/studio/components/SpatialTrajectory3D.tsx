import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { Box, Eye, RotateCcw } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { Trajectory3DResponse } from '../types';
import { LatestFrameImage } from './LatestFrameImage';
import {
  buildTrajectorySceneRig,
  syncTrajectoryPlayhead,
  type TrajectorySceneRig,
} from './trajectory3dScene';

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
  const hostRef = useRef<HTMLDivElement | null>(null);
  const controlsRef = useRef<{ cam: THREE.PerspectiveCamera; ctrl: OrbitControls } | null>(null);
  const rigRef = useRef<TrajectorySceneRig | null>(null);
  const onJumpRef = useRef(onJumpToFrame);
  onJumpRef.current = onJumpToFrame;

  const [source, setSource] = useState<'state' | 'action'>('state');
  const [showFrustums, setShowFrustums] = useState(true);
  const [data, setData] = useState<Trajectory3DResponse | null>(null);
  const [webglReady, setWebglReady] = useState(true);
  const [depthCam, setDepthCam] = useState<string>('');
  const [colormap, setColormap] = useState<'turbo' | 'inferno'>('turbo');
  const [throttledFrame, setThrottledFrame] = useState<number>(currentFrame);
  const depthContextKey = `${sessionId}-${episodeIndex}-${depthCam}-${colormap}`;
  const [prevDepthContextKey, setPrevDepthContextKey] = useState<string>(depthContextKey);
  const [trajError, setTrajError] = useState<string>('');
  const [depthError, setDepthError] = useState<boolean>(false);

  if (prevDepthContextKey !== depthContextKey) {
    setPrevDepthContextKey(depthContextKey);
    setDepthError(false);
    setThrottledFrame(currentFrame);
  }

  const lastDepthTickRef = useRef<number>(0);

  useEffect(() => {
    if (depthCam && !cameras.includes(depthCam)) setDepthCam('');
  }, [cameras, depthCam]);

  useEffect(() => {
    if (depthCam) lastDepthTickRef.current = Date.now();
  }, [depthContextKey, depthCam]);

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

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const probe = document.createElement('canvas');
    const glProbe = probe.getContext?.('webgl2') || probe.getContext?.('webgl');
    if (!glProbe || typeof (glProbe as WebGLRenderingContext).getExtension !== 'function') {
      setWebglReady(false);
      return;
    }
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
    } catch {
      setWebglReady(false);
      return;
    }
    setWebglReady(true);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x080a0d, 1);
    el.innerHTML = '';
    el.appendChild(renderer.domElement);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.display = 'block';

    const scene = new THREE.Scene();
    const cam = new THREE.PerspectiveCamera(44, 1.35, 0.02, 30);
    cam.position.set(1.65, 1.35, 1.85);
    const controls = new OrbitControls(cam, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.target.set(0, 0, 0);
    controls.update();
    controlsRef.current = { cam, ctrl: controls };

    scene.add(new THREE.AmbientLight(0xdbeafe, 0.9));
    const dirLight = new THREE.DirectionalLight(0xffffff, 1.1);
    dirLight.position.set(2, 3, 2);
    scene.add(dirLight);

    const rig = buildTrajectorySceneRig(data);
    rig.frustumGroup.visible = showFrustums;
    scene.add(rig.group);
    rigRef.current = rig;

    const raycaster = new THREE.Raycaster();
    const onPointerClick = (ev: MouseEvent) => {
      if (rig.anomalyMeshes.length === 0 || !onJumpRef.current) return;
      const rect = renderer.domElement.getBoundingClientRect();
      const ndc = new THREE.Vector2(
        ((ev.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
        -((ev.clientY - rect.top) / Math.max(1, rect.height)) * 2 + 1,
      );
      raycaster.setFromCamera(ndc, cam);
      const hits = raycaster.intersectObjects(rig.anomalyMeshes, false);
      if (hits.length > 0) {
        const fIdx = hits[0].object.userData.frameIndex as number | undefined;
        if (typeof fIdx === 'number') onJumpRef.current(fIdx);
      }
    };
    renderer.domElement.addEventListener('click', onPointerClick);

    const resize = () => {
      const w = Math.max(200, el.clientWidth);
      const h = Math.max(170, el.clientHeight);
      cam.aspect = w / h;
      cam.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    resize();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    ro?.observe(el);

    let rafId = 0;
    const loop = () => {
      controls.update();
      renderer.render(scene, cam);
      rafId = window.requestAnimationFrame(loop);
    };
    rafId = window.requestAnimationFrame(loop);

    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      renderer.domElement.removeEventListener('click', onPointerClick);
      controls.dispose();
      renderer.dispose();
      controlsRef.current = null;
      rigRef.current = null;
    };
  }, [data]);

  useEffect(() => {
    if (rigRef.current) syncTrajectoryPlayhead(rigRef.current, data, currentFrame);
  }, [data, currentFrame]);

  useEffect(() => {
    if (rigRef.current) rigRef.current.frustumGroup.visible = showFrustums;
  }, [showFrustums]);

  const safePts = Array.isArray(data?.points) ? data.points : [];
  const safeJumps = Array.isArray(data?.jump_frames) ? data.jump_frames : [];
  const safeMode = typeof data?.mode === 'string' && data.mode ? data.mode.toUpperCase() : 'PCA';
  const safeFrustums = Array.isArray(data?.camera_frustums) ? data.camera_frustums : [];
  const calibSum = data?.calibration_summary;
  const syncAudit = data?.episode_sync_audit;

  return (
    <div
      data-testid="spatial-trajectory-3d"
      className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2 space-y-2 text-xs"
    >
      <div className="flex items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
          <Box className="h-3.5 w-3.5 text-sky-400" />
          <span>{t('3D 空间轨迹', '3D Trajectory')}</span>
          {data && data.mode && (
            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-400">
              {safeMode}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          {safeFrustums.length > 0 && (
            <button
              type="button"
              data-testid="toggle-3d-frustums"
              onClick={() => setShowFrustums((v) => !v)}
              className={`rounded border px-1.5 py-0.5 font-mono text-[10px] cursor-pointer ${
                showFrustums
                  ? 'border-sky-400/60 bg-sky-500/15 text-sky-400'
                  : 'border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--fg-muted)]'
              }`}
              title={t('显示/隐藏相机 3D 视锥体', 'Toggle calibrated camera frustums')}
            >
              CAM {safeFrustums.length}
            </button>
          )}
          <button
            type="button"
            onClick={() => setSource((s) => (s === 'state' ? 'action' : 'state'))}
            className="rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 py-0.5 font-mono text-[10px] hover:border-sky-400 cursor-pointer"
          >
            {source}
          </button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => {
              if (controlsRef.current) {
                controlsRef.current.cam.position.set(1.65, 1.35, 1.85);
                controlsRef.current.ctrl.target.set(0, 0, 0);
                controlsRef.current.ctrl.update();
              }
            }}
            title={t('重置视角', 'Reset 3D view')}
          >
            <RotateCcw className="h-3 w-3" />
          </Button>
        </div>
      </div>

      <div className="relative h-[200px] w-full rounded border border-[var(--border-subtle)] overflow-hidden bg-[#080a0d]">
        <div ref={hostRef} className="h-full w-full cursor-grab active:cursor-grabbing" />
        {(!webglReady || safePts.length === 0) && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-3 text-center font-mono text-[11px] text-slate-400">
            <span>
              {trajError ||
                (safePts.length ? `3D ${safeMode} (${safePts.length} pts)` : t('暂无 3D 轨迹点', 'No 3D trajectory points'))}
            </span>
          </div>
        )}
      </div>

      <div className="flex items-center justify-between text-[10px] text-[var(--fg-muted)]">
        <span>{t('拖拽旋转 · 滚轮缩放 · 点击红球跳异常帧', 'Orbit · Zoom · Click red pin to jump')}</span>
        {safeJumps.length > 0 && onJumpToFrame && (
          <button
            type="button"
            onClick={() => onJumpToFrame(safeJumps[0])}
            className="font-mono text-[var(--danger)] hover:underline cursor-pointer"
          >
            {t(`跳至跳变帧 #${safeJumps[0]}`, `Jump #${safeJumps[0]}`)}
          </button>
        )}
      </div>

      {(calibSum?.has_calibration || syncAudit) && (
        <div
          data-testid="calib-sync-strip"
          className="flex flex-wrap items-center gap-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 font-mono text-[10px]"
        >
          {calibSum?.has_calibration && (
            <span className="text-sky-400">
              CALIB · {calibSum.camera_count} cams ({calibSum.calibration_source})
            </span>
          )}
          {syncAudit && (
            <span className={syncAudit.degraded_frames > 0 ? 'text-amber-400' : 'text-emerald-400'}>
              · SYNC max={syncAudit.max_skew_ms.toFixed(1)}ms
              {syncAudit.degraded_frames > 0 ? ` (${syncAudit.degraded_frames} degraded)` : ' (OK)'}
            </span>
          )}
        </div>
      )}

      {cameras.length > 0 && (
        <div className="border-t border-[var(--border-subtle)] pt-2 space-y-1.5">
          <div className="flex items-center justify-between gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] text-[var(--fg-secondary)]">
              <Eye className="h-3 w-3 text-sky-400" />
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
          {depthCam &&
            (depthError ? (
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
            ))}
        </div>
      )}
    </div>
  );
}
