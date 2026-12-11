export type DecisionState = 'keep' | 'drop' | 'unreviewed';
export type EpisodeGrade = 'error' | 'warn' | 'good';

export interface SubtaskSegment {
  start: number;
  end: number;
  task: string;
}

export interface StudioIssue {
  rule: string;
  label: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  frame_index: number | null;
  timestamp: number | null;
  evidence: Record<string, unknown>;
}

export interface SpikeRepairEntry {
  column: 'observation.state' | 'action';
  frame: number;
  dims: number[];
  max_delta?: number;
}

export interface StudioMetrics {
  idle_head_frames: number;
  idle_tail_frames: number;
  idle_ratio: number;
  suggested_trim_in: number | null;
  suggested_trim_out: number | null;
  head_tail_idle_flagged: boolean;
  jerk_index: number;
  jerk_reversal_rate: number;
  jerk_peak_frames: number[];
  high_action_jerk_flagged: boolean;
  gripper_reversals: number;
  gripper_window_reversals: number;
  gripper_chatter_flagged: boolean;
  spike_frames: number[];
  spike_targets?: SpikeRepairEntry[];
  repairable_spikes?: SpikeRepairEntry[];
  repairable_spike_count?: number;
  min_stream_frames?: number;
  camera_blackout_frames: number[];
  camera_freeze_runs: Array<{ camera: string; start_frame: number; end_frame: number }>;
  action_space?: string;
  lag_frames?: number;
  lag_ms?: number;
  lag_flagged?: boolean;
  lag_is_hardware_characteristic?: boolean;
  suggested_lag_shift?: number;
  custom_rule_violations?: number;
  tracking_nrmse?: number;
  stall_runs?: Array<{ start_frame: number; end_frame: number; length: number }>;
  stall_flagged?: boolean;
  joint_limit_flagged?: boolean;
  saturation_hits?: Array<{ dim: number; mode: string; frame: number; length: number }>;
  velocity_hits?: Array<{ dim: number; frame: number; peak_vel: number; limit_vel: number }>;
  robot_profile_used?: string;
  sparc_score?: number | null;
  ldj_score?: number | null;
  visual_blur_frames?: number[];
  visual_exposure_frames?: number[];
  visual_occlusion_frames?: number[];
  visual_sharpness_median?: number | null;
  deep_visual_scanned?: boolean;
}

export interface SmoothConfig {
  window: 5 | 7 | 9;
  polyorder: number;
  columns: Array<'action' | 'observation.state'>;
}

export interface RobotProfileItem {
  id: string;
  name_zh: string;
  name_en: string;
  description_zh: string;
  description_en: string;
  dof: number | null;
  units: string;
}

export interface DeepVisualScanResponse {
  episode: StudioEpisodeSummary;
  summary: BeforeAfterSummary;
  audit: {
    sample_fps: number;
    elapsed_ms: number;
    issues: StudioIssue[];
    blur_frames: number[];
    exposure_frames: number[];
    occlusion_frames: number[];
    sharpness_median: number | null;
    cameras: Record<string, {
      sampled_frames: number;
      sharpness_median: number | null;
      blur_frames: number[];
      exposure_frames: number[];
      occlusion_frames: number[];
    }>;
  };
}

export interface StudioEpisodeSummary {
  episode_index: number;
  task: string;
  row_count: number;
  duration_s: number;
  score: number;
  grade: EpisodeGrade;
  issues: StudioIssue[];
  metrics: StudioMetrics;
  deep_scanned: boolean;
}

export interface StudioCameraStream {
  name: string;
  short_name: string;
  media_kind?: 'video' | 'frames';
  url: string;
  fallback_frame_url?: string | null;
  segment_start: number;
  segment_end: number | null;
  width: number;
  height: number;
  fps: number;
  codec: string;
  missing: boolean;
}

export interface SpikeRepairOverlayItem {
  column: 'observation.state' | 'action';
  dim: number;
  frame: number;
  before: number;
  after: number;
  semantics?: string;
}

export interface StudioEpisodeDetail extends StudioEpisodeSummary {
  decision: DecisionState;
  trim: [number, number] | null;
  task_override?: string | null;
  segments?: SubtaskSegment[];
  spike_repairs?: SpikeRepairEntry[];
  lag_shift?: number;
  smooth_config?: SmoothConfig | null;
  repair_overlay?: SpikeRepairOverlayItem[];
  channel_names: string[];
  timestamps: number[];
  frame_indices: number[];
  state_series: Array<Array<number | null>>;
  action_series: Array<Array<number | null>>;
  cameras: StudioCameraStream[];
}

export interface StudioRecipe {
  schema_version: number;
  session_id: string;
  source_root: string;
  updated_at: string | null;
  decisions: Record<string, DecisionState>;
  trims: Record<string, [number, number]>;
  task_overrides?: Record<string, string>;
  segments?: Record<string, SubtaskSegment[]>;
  spike_repairs?: Record<string, SpikeRepairEntry[]>;
  lag_shifts?: Record<string, number>;
  smooth_configs?: Record<string, SmoothConfig>;
}

export interface BeforeAfterSummary {
  episodes_before: number;
  episodes_after: number;
  exported_episodes_split?: number;
  dropped_count: number;
  dropped_indices: number[];
  trimmed_episodes: number;
  trimmed_frames: number;
  repaired_spike_episodes?: number;
  repaired_spike_count?: number;
  lag_aligned_episodes?: number;
  smoothed_episodes?: number;
  tail_mismatch_unaligned?: number;
  relabeled_episodes?: number;
  segmented_episodes?: number;
  subtask_segments_total?: number;
  short_episodes_count?: number;
  short_episode_indices?: number[];
  frames_before: number;
  frames_after: number;
  removed_frames: number;
  frame_savings_pct: number;
  avg_score_before: number;
  avg_score_after: number;
  score_delta: number;
  hard_errors_before: number;
  hard_errors_after: number;
  lerobot_edit_command: string;
}

export interface DeepScanStatus {
  status: 'running' | 'completed' | 'error';
  completed: number;
  total: number;
  elapsed_ms: number | null;
}

export interface FieldMapping {
  state_key: string;
  action_key: string;
  state_keys?: string[];
  action_keys?: string[];
  camera_keys: string[];
  clock_mode?: 'auto' | 'camera' | 'state';
  timestamp_key?: string | null;
  fps: number;
}

export interface ProbeCandidate {
  key: string;
  shape?: number[];
  dtype?: string;
  schema?: string;
  length: number;
  dim?: number;
  compressed?: boolean;
  width?: number;
  height?: number;
}

export interface FormatProbe {
  format_kind: 'hdf5' | 'mcap' | 'rlds' | 'rosbag';
  layout: string;
  preset: string;
  path?: string;
  episode_count: number;
  confident: boolean;
  numeric_candidates: ProbeCandidate[];
  image_candidates: ProbeCandidate[];
  suggested_mapping: FieldMapping;
  saved_mapping?: FieldMapping;
}

export interface RecipeHandoffStatus {
  has_sidecar: boolean;
  sidecar_path?: string | null;
  source: 'local' | 'sidecar_auto' | 'conflict_pending' | 'synced' | 'imported';
  sidecar_updated_at?: string | null;
  local_updated_at?: string | null;
  conflict?: {
    sidecar_updated_at?: string | null;
    local_updated_at?: string | null;
    sidecar_recipe: StudioRecipe;
  } | null;
}

export interface SaveSidecarResponse {
  saved: boolean;
  readonly_fallback: boolean;
  sidecar_path: string | null;
  updated_at?: string;
  message: string;
  recipe: StudioRecipe;
  recipe_handoff: RecipeHandoffStatus;
}

export interface StudioSessionSnapshot {
  status?: 'ready';
  session_id: string;
  label: string;
  source_kind: 'local' | 'hf_repo' | 'demo';
  root_path: string;
  repo_or_path: string;
  format_version: string;
  media_kind?: 'video' | 'frames';
  mapping?: FieldMapping | null;
  robot: string;
  fps: number;
  cameras: string[];
  feature_names: string[];
  stage1_ms: number;
  deep_scan: DeepScanStatus;
  episodes: StudioEpisodeSummary[];
  recipe: StudioRecipe;
  recipe_handoff?: RecipeHandoffStatus;
  summary: BeforeAfterSummary;
}

export type OpenDatasetResponse =
  | StudioSessionSnapshot
  | {
      status: 'needs_mapping';
      path: string;
      probe: FormatProbe;
    };

export interface OpenProgressResponse {
  active: boolean;
  stage: string;
  completed: number;
  total: number;
  detail: string;
}

export interface ExportProgressResponse {
  active: boolean;
  stage: string;
  completed: number;
  total: number;
  completed_frames: number;
  total_frames: number;
  fps: number;
  eta_seconds: number;
  detail: string;
  accel_label?: string;
  accel_label_en?: string;
}

export interface StudioHealthResponse {
  ok: boolean;
  version: string;
  rule_version: string;
  studio: string;
  os_family?: 'windows' | 'macos' | 'linux';
  host_scope?: 'loopback' | 'remote';
  browse_enabled?: boolean;
  initial_open: { kind: 'local' | 'hf_repo' | 'demo'; target: string } | null;
  default_export_root: string;
}

export interface FsBrowseEntry {
  name: string;
  path: string;
  kind: 'dir' | 'file';
  badge?: 'lerobot' | 'hdf5' | 'mcap' | 'rlds' | 'rosbag' | null;
  size_mb?: number | null;
}

export interface FsBrowseResponse {
  current_path: string;
  parent_path: string | null;
  current_badge?: 'lerobot' | 'hdf5' | 'mcap' | 'rlds' | 'rosbag' | null;
  os_family: 'windows' | 'macos' | 'linux';
  platform: string;
  roots: Array<{ label: string; path: string }>;
  entries: FsBrowseEntry[];
  truncated: boolean;
}

export type DatasetFormatKey = 'lerobot' | 'mcap' | 'hdf5' | 'rosbag' | 'rlds';

export interface FsDiscoverItem {
  path: string;
  rel_path: string;
  name: string;
  format: DatasetFormatKey;
  version: string;
  episode_count: number | null;
}

export interface FsDiscoverResponse {
  root_path: string;
  total: number;
  truncated: boolean;
  counts_by_format: Record<string, number>;
  items: FsDiscoverItem[];
}

export interface RecentDatasetEntry {
  kind: 'local' | 'hf_repo';
  target: string;
  label: string;
  format_version: string;
  episode_count: number;
  opened_at: string;
  exists?: boolean;
}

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

export interface CustomChannelBound {
  channel: string;
  min: number | null;
  max: number | null;
  target: 'both' | 'state' | 'action';
}

export interface CustomTeamRules {
  enabled: boolean;
  min_duration_s: number | null;
  max_duration_s: number | null;
  min_frames: number | null;
  max_frames: number | null;
  required_cameras: string[];
  channel_bounds: CustomChannelBound[];
}

export interface DesktopShortcutResponse {
  ok: boolean;
  os_family: 'windows' | 'macos' | 'linux';
  shortcut_path: string;
  launcher_path: string;
  desktop_dir: string;
}

export interface StudioSettings {
  accel_mode: AccelModeOption;
  video_preset: 'ultrafast' | 'veryfast' | 'fast';
  video_crf: number;
  default_export_dir: string;
  effective_export_root?: string;
  inspect_profile: 'balanced' | 'strict' | 'relaxed';
  robot_profile?: string;
  default_min_frames: number;
  idle_trim_sensitivity: 'normal' | 'sensitive' | 'conservative';
  hf_endpoint: string;
  hf_token_set: boolean;
  hf_token_masked: string;
  default_ui_mode: 'simple' | 'pro';
  auto_save_html_report: boolean;
  auto_open_export_folder: boolean;
  vlm_enabled?: boolean;
  vlm_base_url?: string;
  vlm_model?: string;
  vlm_api_key_set?: boolean;
  vlm_api_key_masked?: string;
  custom_rules?: CustomTeamRules;
  active_custom_rules_count?: number;
}

export interface HardwareProfile {
  os_family: 'windows' | 'macos' | 'linux';
  platform: string;
  cpu_count: number;
  available_mem_gb: number | null;
  gpu_available: boolean;
  gpu_codec: string | null;
  gpu_reason_zh: string;
  gpu_reason_en: string;
  multiprocess_eligible: boolean;
  multiprocess_reason_zh: string;
  multiprocess_reason_en: string;
}

export interface CacheUsageSummary {
  cache_root: string;
  total_mb: number;
  items: Array<{ name: string; size_mb: number; exists: boolean }>;
}

export interface StudioSettingsResponse {
  settings: StudioSettings;
  hardware: HardwareProfile;
  cache: CacheUsageSummary;
}

export interface ExportAccelerationInfo {
  accel_mode: AccelModeOption;
  backend: string;
  hw_accelerated: boolean;
  hw_partial_fallback?: boolean;
  process_workers: number;
  codecs?: Record<string, string>;
  cpu_count?: number;
  available_mem_gb?: number | null;
  fallback_reason?: string | null;
  label_zh: string;
  label_en: string;
}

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

export interface ExportResponse {
  output_dir: string;
  export_format?: ExportFormatOption;
  transforms?: TransformSpec;
  hf_upload_command?: string;
  mode: 'logical' | 'physical';
  subtask_mode?: 'split_episodes' | 'dense_task_index';
  acceleration?: ExportAccelerationInfo;
  elapsed_ms: number;
  episodes_exported: number;
  frames_exported: number;
  tasks_exported?: number;
  splits?: Record<string, string>;
  skipped_short?: string[];
  stats_warnings?: StatsWarning[];
  timestamp_verification?: TimestampVerification;
  video_link_modes: string[];
  cross_device_copy?: boolean;
  summary: BeforeAfterSummary;
}

export interface MergeSourceSummary {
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

export interface DatasetInsightAlert {
  kind: 'duplicate_trajectories' | 'task_imbalance' | 'constant_channels' | 'outlier_squeezed' | string;
  severity: 'warning' | 'error';
  title: string;
  detail: string;
  episodes: number[];
}

export interface TaskBalanceItem {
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

export interface DuplicateCluster {
  cluster_id: number;
  kind: 'exact_duplicate' | 'near_duplicate';
  episodes: number[];
  similarity_pct: number;
  mean_rms_dist: number;
}

export interface OutcomeFlaggedEpisode {
  episode_index: number;
  task: string;
  confidence: number;
  reasons: string[];
  summary_zh: string;
  summary_en: string;
}

export interface OutcomeTriageSummary {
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

export interface ActionConflictsSummary {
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

export interface DiversitySelectionSummary {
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

export interface BatchQueueItem {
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

export interface CatalogLineageEdge {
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

export interface VlmTestResponse {
  ok: boolean;
  model: string;
  base_url: string;
  latency_ms: number;
  reply: string;
}

export interface VlmTriageResponse {
  episode_index: number;
  sampled_frames: number[];
  mode: 'vlm' | 'offline_heuristic';
  verdict: 'success' | 'failure' | 'uncertain';
  confidence: number;
  reason_zh: string;
  reason_en: string;
  model: string;
  fallback_reason?: string | null;
}

export interface VlmAutoSegmentResponse {
  episode_index: number;
  sampled_frames: number[];
  mode: 'vlm' | 'offline_heuristic';
  model: string;
  segments: SubtaskSegment[];
  fallback_reason?: string | null;
}

export interface VlmSearchHit {
  episode_index: number;
  frame_index: number;
  relevance: number;
  score: number;
  grade: 'good' | 'warn' | 'error';
  decision?: DecisionState;
  task: string;
  reason_zh: string;
  reason_en: string;
}

export interface VlmSearchResponse {
  query: string;
  total_matches: number;
  results: VlmSearchHit[];
}
