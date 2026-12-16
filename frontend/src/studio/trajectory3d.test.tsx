import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResp } from '../__tests__/testFixtures';
import { SpatialTrajectory3D } from './components/SpatialTrajectory3D';
import {
  buildTrajectorySceneRig,
  findNearestFrameIndex,
  syncTrajectoryPlayhead,
} from './components/trajectory3dScene';
import { I18nProvider } from './i18n';

describe('Three.js WebGL2 SpatialTrajectory3D & Scene Rig', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('fetches 3D trajectory points, toggles state/action source, builds scene rig, and syncs playhead', async () => {
    const requestedUrls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url.includes('/trajectory3d')) {
          return jsonResp({
            source: url.includes('source=action') ? 'action' : 'state',
            mode: 'xyz',
            total_frames: 4,
            dims: [0, 1, 2],
            channel_names: ['eef_x', 'eef_y', 'eef_z'],
            gripper_dim: 5,
            frame_indices: [0, 1, 2, 3],
            points: [
              [0, 0, 0],
              [0.1, 0.1, 0.2],
              [0.2, 0.2, 0.3],
              [0.3, 0.25, 0.1],
            ],
            gripper: [0, 0, 1, 1],
            jump_frames: [2],
            bounds: { min: [0, 0, 0], max: [0.3, 0.25, 0.3] },
            camera_frustums: [
              {
                camera: 'observation.images.cam_front',
                short_name: 'cam_front',
                mount_type: 'eye_to_hand',
                parent_frame: 'base',
                reprojection_error_px: 0.0,
                apex: [0.5, 0.4, 0.5],
                corners: [[0.2, 0.2, 0.2], [0.4, 0.2, 0.2], [0.4, 0.4, 0.2], [0.2, 0.4, 0.2]],
              },
            ],
            calibration_summary: {
              has_calibration: true,
              calibration_source: 'mujoco_ground_truth',
              robot_type: 'franka_panda',
              camera_count: 1,
              cameras: [],
              has_sync_audit: true,
              sync_episodes_audited: 2,
              max_skew_ms: 1.2,
              degraded_episode_indices: [],
              stale_episode_indices: [],
            },
            episode_sync_audit: {
              episode_index: 1,
              max_skew_ms: 1.2,
              degraded_frames: 0,
              stale_frames: 0,
            },
          });
        }
        return jsonResp({});
      }),
    );

    const onJump = vi.fn();
    render(
      <I18nProvider>
        <SpatialTrajectory3D
          sessionId="sess-3d"
          episodeIndex={1}
          currentFrame={2}
          cameras={['observation.images.cam_depth']}
          onJumpToFrame={onJump}
        />
      </I18nProvider>,
    );

    expect(await screen.findByText('XYZ')).toBeInTheDocument();
    expect(screen.getByTestId('calib-sync-strip')).toHaveTextContent('mujoco_ground_truth');
    fireEvent.click(screen.getByTestId('toggle-3d-frustums'));
    fireEvent.click(await screen.findByRole('button', { name: /跳至跳变帧 #2/ }));
    expect(onJump).toHaveBeenCalledWith(2);

    fireEvent.click(screen.getByRole('button', { name: 'state' }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('source=action'))).toBe(true);
    });
    const depthSelect = screen.getByRole('combobox');
    fireEvent.change(depthSelect, { target: { value: 'observation.images.cam_depth' } });
    fireEvent.click(screen.getByTitle('重置视角'));

    const trajPayload = {
      source: 'state' as const,
      mode: 'xyz' as const,
      total_frames: 4,
      dims: [0, 1, 2],
      channel_names: ['eef_x', 'eef_y', 'eef_z'],
      gripper_dim: 5,
      frame_indices: [0, 1, 2, 3],
      points: [
        [0, 0, 0] as [number, number, number],
        [0.1, 0.1, 0.2] as [number, number, number],
        [0.2, 0.2, 0.3] as [number, number, number],
        [0.3, 0.25, 0.1] as [number, number, number],
      ],
      gripper: [0, 0, 1, 1],
      jump_frames: [2],
      bounds: { min: [0, 0, 0] as [number, number, number], max: [0.3, 0.25, 0.3] as [number, number, number] },
      camera_frustums: [
        {
          camera: 'observation.images.cam_front',
          short_name: 'cam_front',
          mount_type: 'eye_to_hand',
          parent_frame: 'base',
          reprojection_error_px: 0.0,
          apex: [0.5, 0.4, 0.5] as [number, number, number],
          corners: [
            [0.2, 0.2, 0.2] as [number, number, number],
            [0.4, 0.2, 0.2] as [number, number, number],
            [0.4, 0.4, 0.2] as [number, number, number],
            [0.2, 0.4, 0.2] as [number, number, number],
          ],
        },
      ],
    };
    const rig = buildTrajectorySceneRig(trajPayload);
    expect(rig.frustumGroup.children).toHaveLength(1);
    expect(rig.anomalyMeshes).toHaveLength(1);
    expect(rig.anomalyMeshes[0].userData.frameIndex).toBe(2);
    expect(findNearestFrameIndex([0, 10, 20], 14)).toBe(1);
    syncTrajectoryPlayhead(rig, trajPayload, 2);
    expect(rig.headSphere.position.x).toBeCloseTo(0.2, 4);
  });
});
