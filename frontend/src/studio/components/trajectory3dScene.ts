import * as THREE from 'three';
import type { Trajectory3DResponse } from '../types';

export interface TrajectorySceneRig {
  group: THREE.Group;
  frustumGroup: THREE.Group;
  anomalyMeshes: THREE.Mesh[];
  headSphere: THREE.Mesh;
  dropLine: THREE.Line;
}

export function findNearestFrameIndex(indices: number[], target: number): number {
  if (indices.length === 0) return 0;
  let lo = 0;
  let hi = indices.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (indices[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(indices[lo - 1] - target) < Math.abs(indices[lo] - target)) {
    return lo - 1;
  }
  return lo;
}

export function buildTrajectorySceneRig(data: Trajectory3DResponse | null): TrajectorySceneRig {
  const group = new THREE.Group();
  const grid = new THREE.GridHelper(2.2, 14, 0x2a3342, 0x181e29);
  grid.position.y = -0.95;
  group.add(grid);
  group.add(new THREE.AxesHelper(0.85));

  const pts = Array.isArray(data?.points) ? data.points : [];
  const gripArr = Array.isArray(data?.gripper) ? data.gripper : [];
  const frameIdxArr = Array.isArray(data?.frame_indices) ? data.frame_indices : [];
  const jumpArr = Array.isArray(data?.jump_frames) ? data.jump_frames : [];
  const anomalyMeshes: THREE.Mesh[] = [];

  if (pts.length > 0) {
    const positions = new Float32Array(pts.length * 3);
    const colors = new Float32Array(pts.length * 3);
    const col = new THREE.Color();
    for (let i = 0; i < pts.length; i++) {
      const [x, y, z] = pts[i];
      positions[i * 3] = x;
      positions[i * 3 + 1] = y;
      positions[i * 3 + 2] = z;
      const g = Math.max(0, Math.min(1, gripArr[i] ?? 0.5));
      col.setRGB(0.22 + g * 0.74, 0.74 - g * 0.14, 0.97 - g * 0.82);
      colors[i * 3] = col.r;
      colors[i * 3 + 1] = col.g;
      colors[i * 3 + 2] = col.b;
    }
    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    lineGeo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    group.add(new THREE.Line(lineGeo, new THREE.LineBasicMaterial({ vertexColors: true })));

    const jumpSet = new Set(jumpArr);
    const pinGeo = new THREE.SphereGeometry(0.048, 16, 12);
    const pinMat = new THREE.MeshStandardMaterial({
      color: 0xf43f5e,
      emissive: 0xe11d48,
      emissiveIntensity: 0.75,
      roughness: 0.25,
    });
    for (let i = 0; i < frameIdxArr.length; i++) {
      const fIdx = frameIdxArr[i];
      if (!jumpSet.has(fIdx)) continue;
      const [px, py, pz] = pts[Math.min(i, pts.length - 1)];
      const pin = new THREE.Mesh(pinGeo, pinMat);
      pin.position.set(px, py, pz);
      pin.userData.frameIndex = fIdx;
      group.add(pin);
      anomalyMeshes.push(pin);
    }
  }

  const headSphere = new THREE.Mesh(
    new THREE.SphereGeometry(0.056, 20, 16),
    new THREE.MeshStandardMaterial({
      color: 0x38bdf8,
      emissive: 0x0ea5e9,
      emissiveIntensity: 0.85,
      roughness: 0.2,
    }),
  );
  const dropGeo = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(0, -0.95, 0),
    new THREE.Vector3(0, 0, 0),
  ]);
  const dropLine = new THREE.Line(
    dropGeo,
    new THREE.LineDashedMaterial({ color: 0x38bdf8, dashSize: 0.06, gapSize: 0.04, opacity: 0.7, transparent: true }),
  );
  headSphere.visible = pts.length > 0;
  dropLine.visible = pts.length > 0;
  group.add(headSphere, dropLine);

  const frustumGroup = new THREE.Group();
  const frustums = Array.isArray(data?.camera_frustums) ? data.camera_frustums : [];
  for (const fr of frustums) {
    if (!Array.isArray(fr.apex) || !Array.isArray(fr.corners) || fr.corners.length < 4) continue;
    const isEih = fr.mount_type === 'eye_in_hand';
    const colorHex = isEih ? 0xf59e0b : 0x38bdf8;
    const apex = new THREE.Vector3(fr.apex[0], fr.apex[1], fr.apex[2]);
    const corners = fr.corners.slice(0, 4).map((c) => new THREE.Vector3(c[0], c[1], c[2]));
    const segPts: THREE.Vector3[] = [];
    for (let i = 0; i < 4; i++) {
      segPts.push(apex, corners[i]);
      segPts.push(corners[i], corners[(i + 1) % 4]);
    }
    const lineGeo = new THREE.BufferGeometry().setFromPoints(segPts);
    const lineMat = new THREE.LineBasicMaterial({ color: colorHex, transparent: true, opacity: 0.8 });
    const camGroup = new THREE.Group();
    camGroup.name = fr.short_name || fr.camera;
    camGroup.add(new THREE.LineSegments(lineGeo, lineMat));
    const sensor = new THREE.Mesh(
      new THREE.BoxGeometry(0.06, 0.04, 0.045),
      new THREE.MeshStandardMaterial({ color: colorHex, emissive: colorHex, emissiveIntensity: 0.45 }),
    );
    sensor.position.copy(apex);
    camGroup.add(sensor);
    frustumGroup.add(camGroup);
  }
  group.add(frustumGroup);

  return { group, frustumGroup, anomalyMeshes, headSphere, dropLine };
}

export function syncTrajectoryPlayhead(
  rig: TrajectorySceneRig,
  data: Trajectory3DResponse | null,
  currentFrame: number,
): void {
  const pts = Array.isArray(data?.points) ? data.points : [];
  const fIdx = Array.isArray(data?.frame_indices) ? data.frame_indices : [];
  if (pts.length === 0 || fIdx.length === 0) return;
  const idx = findNearestFrameIndex(fIdx, currentFrame);
  const [x, y, z] = pts[Math.min(idx, pts.length - 1)];
  rig.headSphere.position.set(x, y, z);
  const attr = rig.dropLine.geometry.attributes.position as THREE.BufferAttribute;
  attr.setXYZ(0, x, -0.95, z);
  attr.setXYZ(1, x, y, z);
  attr.needsUpdate = true;
  rig.dropLine.computeLineDistances();
}
