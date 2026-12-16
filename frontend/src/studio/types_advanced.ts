export interface StatsWarning {
  kind: string;
  field: string;
  channels: string[];
  message: string;
}

export interface TimestampVerification {
  ok: boolean;
  checked_segments: number;
  max_duration_drift_s: number;
  issues?: string[];
  skipped_format?: string;
}

export type AccelModeOption = 'auto' | 'gpu' | 'cpu_mp' | 'cpu_compat' | 'compat';

export type ExportFormatOption = 'lerobot_v3' | 'lerobot_v21' | 'aloha_hdf5';

export interface TransformSpec {
  target_fps?: number | null;
  resize_width?: number | null;
  resize_height?: number | null;
  crop_mode?: 'none' | 'center';
  unit_convert?: 'none' | 'deg2rad' | 'rad2deg';
  unit_dims?: number[] | null;
  action_mode?: 'keep' | 'abs_to_delta' | 'delta_to_abs';
}

interface MergeSourceSummary {
  path: string;
  name: string;
  codebase_version: string;
  robot_type: string;
  fps: number;
  total_episodes: number;
  total_frames: number;
  state_dim: number;
  action_dim: number;
  cameras: string[];
  camera_details: Record<
    string,
    { codec: string; width: number | null; height: number | null; time_base: string; fps: number | null }
  >;
  tasks_sample: string[];
}

export interface MergeProbeResponse {
  can_merge: boolean;
  blocking_errors: string[];
  warnings: string[];
  canonical_fps: number;
  canonical_state_dim: number;
  canonical_action_dim: number;
  canonical_cameras: string[];
  suggested_camera_remaps: Record<string, Record<string, string>>;
  time_base_heterogeneous: boolean;
  time_bases_seen: string[];
  codecs_seen: string[];
  total_episodes: number;
  total_frames: number;
  sources: MergeSourceSummary[];
}

export interface MergeRunResponse {
  output_dir: string;
  mode: 'safe_sharded' | 'reencode_h264';
  elapsed_ms: number;
  sources_count: number;
  episodes_merged: number;
  frames_merged: number;
  tasks_merged: number;
  splits: Record<string, string>;
  skipped_short: string[];
  stats_warnings: StatsWarning[];
  timestamp_verification: TimestampVerification;
  video_link_modes: string[];
  cross_device_copy?: boolean;
}

interface DatasetInsightAlert {
  kind: 'duplicate_trajectories' | 'task_imbalance' | 'constant_channels' | 'outlier_squeezed' | string;
  severity: 'warning' | 'error';
  title: string;
  detail: string;
  episodes: number[];
}

interface TaskBalanceItem {
  task: string;
  episodes: number;
  frames: number;
  pct: number;
}

export interface ChannelCoverageItem {
  index: number;
  name: string;
  min: number;
  q01: number;
  q50: number;
  q99: number;
  max: number;
  std: number;
  tail_outlier_ratio: number;
  is_constant: boolean;
  outlier_squeezed: boolean;
  bins: number[];
}

interface DuplicateCluster {
  cluster_id: number;
  kind: 'exact_duplicate' | 'near_duplicate';
  episodes: number[];
  similarity_pct: number;
  mean_rms_dist: number;
}

interface OutcomeFlaggedEpisode {
  episode_index: number;
  task: string;
  confidence: number;
  reasons: string[];
  summary_zh: string;
  summary_en: string;
}

interface OutcomeTriageSummary {
  evaluated_episodes: number;
  confident_completion_count: number;
  suspected_failure_count: number;
  completion_rate_pct: number;
  suspected_episode_indices: number[];
  reason_counts: Record<string, number>;
  flagged_episodes: OutcomeFlaggedEpisode[];
}

export interface ActionConflictItem {
  episode_a: number;
  frame_a: number;
  episode_b: number;
  frame_b: number;
  task: string;
  cosine_sim: number;
  state_dist: number;
}

interface ActionConflictsSummary {
  checked_anchors: number;
  conflict_pair_count: number;
  conflict_episode_count: number;
  conflict_rate_pct: number;
  conflict_episode_indices: number[];
  top_conflicts: ActionConflictItem[];
  flagged: boolean;
}

export interface WorkspaceCoverageSummary {
  projection_mode: 'eef_xy' | 'pca_2d';
  axis_labels: [string, string];
  grid_size: number;
  grid: number[][];
  grid_max: number;
  occupied_cells: number;
  grid_coverage_pct: number;
  spatial_entropy_score: number;
  top2_cell_concentration_pct: number;
  hotspot_flagged: boolean;
  start_points: Array<[number, number]>;
  end_points: Array<[number, number]>;
}

interface DiversitySelectionSummary {
  recommended_keep_indices: number[];
  recommended_drop_indices: number[];
  dedup_savings_count: number;
  cluster_plan: Array<{
    cluster_id: number;
    keep_episode: number;
    drop_episodes: number[];
    keep_score: number;
  }>;
}

export interface DatasetInsights {
  active_episodes: number;
  total_episodes: number;
  diversity_score: number;
  status: 'good' | 'warn';
  elapsed_ms: number;
  alerts: DatasetInsightAlert[];
  task_balance: {
    unique_tasks: number;
    imbalance_ratio: number;
    imbalance_flagged: boolean;
    tasks: TaskBalanceItem[];
  };
  duration_stats: {
    min_s: number;
    p50_s: number;
    p95_s: number;
    max_s: number;
    cv: number;
  };
  channel_coverage: {
    source_field: string;
    total_samples: number;
    constant_channels: number;
    squeezed_channels: number;
    channels: ChannelCoverageItem[];
  };
  duplicate_clusters: {
    checked_episodes: number;
    capped: boolean;
    exact_cluster_count: number;
    near_cluster_count: number;
    duplicate_episode_count: number;
    redundant_episode_indices: number[];
    clusters: DuplicateCluster[];
  };
  outcome_triage?: OutcomeTriageSummary;
  action_conflicts?: ActionConflictsSummary;
  workspace_coverage?: WorkspaceCoverageSummary;
  diversity_selection?: DiversitySelectionSummary;
}

export interface BatchTemplate {
  name: string;
  schema_version: string;
  auto_clean: {
    drop_bad: boolean;
    trim_idle: boolean;
    repair_spikes: boolean;
    align_tail: boolean;
    max_drop_ratio: number;
  };
  export: {
    export_format: ExportFormatOption;
    mode: 'logical' | 'physical';
    subtask_mode: 'split_episodes' | 'dense_task_index';
    min_frames: number;
    skip_short: boolean;
    val_ratio: number;
    accel_mode: AccelModeOption;
    transforms: TransformSpec;
  };
}

interface BatchQueueItem {
  index: number;
  source: string;
  name: string;
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled';
  output_dir: string;
  episodes_before: number;
  episodes_after: number;
  frames_exported: number;
  avg_score_before: number;
  avg_score_after: number;
  elapsed_ms: number;
  error: string;
}

export interface BatchQueueJob {
  job_id: string;
  status: 'queued' | 'running' | 'done' | 'completed_with_errors' | 'cancelled';
  created_at: string;
  finished_at: string | null;
  output_root: string;
  template: BatchTemplate;
  total: number;
  completed: number;
  succeeded: number;
  failed: number;
  cancelled: boolean;
  items: BatchQueueItem[];
}

export interface CameraFrustum3D {
  camera: string;
  short_name: string;
  mount_type: 'eye_to_hand' | 'eye_in_hand' | string;
  parent_frame: string;
  reprojection_error_px: number;
  apex: [number, number, number];
  corners: Array<[number, number, number]>;
}

export interface CalibrationSyncSummary {
  has_calibration: boolean;
  calibration_source: string | null;
  robot_type: string | null;
  camera_count: number;
  cameras: Array<{
    camera: string;
    short_name: string;
    mount_type: string;
    parent_frame: string;
    width: number;
    height: number;
    reprojection_error_px: number;
  }>;
  has_sync_audit: boolean;
  sync_episodes_audited: number;
  max_skew_ms: number | null;
  degraded_episode_indices: number[];
  stale_episode_indices: number[];
}

export interface EpisodeSyncAudit {
  episode_index: number;
  source_episode_index?: number;
  mode?: string;
  max_skew_ms: number;
  p95_skew_ms?: number;
  mean_skew_ms?: number;
  degraded_frames: number;
  stale_frames: number;
  total_frames?: number;
}

export interface Trajectory3DResponse {
  source: 'state' | 'action';
  mode: 'xyz' | 'pca' | 'custom' | 'empty';
  total_frames: number;
  dims: number[];
  channel_names: string[];
  gripper_dim: number | null;
  frame_indices: number[];
  points: Array<[number, number, number]>;
  gripper: number[];
  jump_frames: number[];
  bounds: { min: [number, number, number]; max: [number, number, number] };
  camera_frustums?: CameraFrustum3D[];
  calibration_summary?: CalibrationSyncSummary;
  episode_sync_audit?: EpisodeSyncAudit | null;
}

export interface CatalogAsset {
  asset_id: string;
  path: string;
  name: string;
  format: string;
  kind: 'raw' | 'curated';
  robot_type: string;
  episodes: number;
  frames: number;
  fps: number;
  disk_mb: number;
  disk_mb_truncated?: boolean;
  avg_score: number | null;
  avg_score_before: number | null;
  episodes_before: number | null;
  source_root: string;
  parent_id: string | null;
  parent_name: string | null;
  children_ids: string[];
  tags: string[];
  scanned_at: string;
}

interface CatalogLineageEdge {
  parent_id: string;
  parent_name: string;
  child_id: string;
  child_name: string;
  episodes_before: number | null;
  episodes_after: number | null;
  avg_score_before: number | null;
  avg_score_after: number | null;
}

export interface CatalogResponse {
  assets: CatalogAsset[];
  edges: CatalogLineageEdge[];
  stats: {
    total_assets: number;
    raw_count: number;
    curated_count: number;
    total_episodes: number;
    total_disk_mb: number;
  };
  scanned_root?: string;
  discovered_count?: number;
}
