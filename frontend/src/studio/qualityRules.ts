/**
 * Plain-Chinese and English labels & rule-board metadata for all 23+ backend inspection rules.
 */
const PLAIN_RULE_LABELS: Record<string, string> = {
  required_fields: '缺少必要数据列',
  row_count: '帧数记录对不上',
  episode_identity: '轨迹编号错乱',
  frame_index: '画面序号跳帧或重复',
  timestamp_monotonic: '时间戳倒退或乱序',
  timestamp_interval: '采集画面明显卡顿掉帧',
  vector_shape: '关节数据维度不一致',
  numeric_finite: '数据里混入了坏数值',
  signal_non_static: '机械臂全程没动',
  signal_step_spike: '单帧数据突然乱飞',
  video_decode: '视频文件损坏或打不开',
  video_frame_count: '视频画面和机械臂帧数对不上',
  video_timestamp_mapping: '视频与动作时间戳错位',
  head_tail_idle: '开头或结尾发呆空等',
  high_action_jerk: '机械臂动作持续抖动',
  gripper_chatter: '夹爪反复犹豫开关',
  camera_blackout_or_freeze: '相机黑屏或画面卡死',
  state_action_lag: '状态-动作控制滞后',
  action_tracking_stall: '发指令但机械臂卡停',
  joint_limit_saturation: '关节限位饱和或超速',
  visual_blur: '画面运动模糊或失焦',
  visual_exposure: '画面严重过曝或欠曝',
  visual_occlusion_or_flash: '镜头遮挡或光照骤变',
  custom_team_rule: '不符合自定义检查规矩',
};

const PLAIN_RULE_LABELS_EN: Record<string, string> = {
  required_fields: 'Missing required columns',
  row_count: 'Row count mismatch',
  episode_identity: 'Episode ID mismatch',
  frame_index: 'Frame index gap/duplicate',
  timestamp_monotonic: 'Non-monotonic timestamps',
  timestamp_interval: 'Sampling interval drift',
  vector_shape: 'Joint vector shape mismatch',
  numeric_finite: 'NaN / Inf values',
  signal_non_static: 'Frozen / dead teleop',
  signal_step_spike: 'Single-frame signal spike',
  video_decode: 'Corrupt or unreadable video',
  video_frame_count: 'Video/tabular frame mismatch',
  video_timestamp_mapping: 'Video PTS drift',
  head_tail_idle: 'Head/tail idle dead-zone',
  high_action_jerk: 'High action jitter (jerk)',
  gripper_chatter: 'Gripper hesitation chatter',
  camera_blackout_or_freeze: 'Camera blackout or freeze',
  state_action_lag: 'State-action control lag',
  action_tracking_stall: 'Command tracking stall',
  joint_limit_saturation: 'Joint limit saturation / overspeed',
  visual_blur: 'Motion blur or defocus',
  visual_exposure: 'Severe over/under-exposure',
  visual_occlusion_or_flash: 'Camera occlusion or lighting flash',
  custom_team_rule: 'Custom team rule violation',
};

export const SYNC_VISION_RULES = new Set([
  'video_decode',
  'video_frame_count',
  'video_timestamp_mapping',
  'camera_blackout_or_freeze',
  'visual_blur',
  'visual_exposure',
  'visual_occlusion_or_flash',
]);

export const ACTION_QUALITY_RULES = new Set([
  'head_tail_idle',
  'high_action_jerk',
  'gripper_chatter',
  'signal_non_static',
  'signal_step_spike',
  'state_action_lag',
  'action_tracking_stall',
  'joint_limit_saturation',
]);

export const FORMAT_INTEGRITY_RULES = new Set([
  'required_fields',
  'row_count',
  'episode_identity',
  'vector_shape',
  'numeric_finite',
  'timestamp_monotonic',
  'timestamp_interval',
  'frame_index',
  'custom_team_rule',
]);

export function getPlainRuleLabel(rule: string, fallback?: string, lang: 'zh' | 'en' = 'zh'): string {
  if (lang === 'en') return PLAIN_RULE_LABELS_EN[rule] ?? fallback ?? rule;
  return PLAIN_RULE_LABELS[rule] ?? fallback ?? rule;
}

export interface RuleBoardItem {
  rule: string;
  shortLabel: string;
  category: 'sync' | 'action' | 'format';
  severity: 'error' | 'warning';
  hitBefore: number;
  hitAfter: number;
  firstEpisodeIndex: number | null;
}

export const RULE_BOARD_DEFS: Array<{
  rule: string;
  shortLabel: string;
  shortLabelEn: string;
  category: 'sync' | 'action' | 'format';
  severity: 'error' | 'warning';
}> = [
  // Sync & Vision (10)
  { rule: 'video_decode', shortLabel: '视频解码', shortLabelEn: 'Video Decode', category: 'sync', severity: 'error' },
  { rule: 'video_frame_count', shortLabel: '音画帧对齐', shortLabelEn: 'Frame Count', category: 'sync', severity: 'error' },
  { rule: 'video_timestamp_mapping', shortLabel: '音画PTS对齐', shortLabelEn: 'PTS Mapping', category: 'sync', severity: 'error' },
  { rule: 'camera_blackout_or_freeze', shortLabel: '黑屏/冻帧', shortLabelEn: 'Blackout/Freeze', category: 'sync', severity: 'warning' },
  { rule: 'visual_blur', shortLabel: '模糊/失焦', shortLabelEn: 'Blur/Defocus', category: 'sync', severity: 'warning' },
  { rule: 'visual_exposure', shortLabel: '过曝/欠曝', shortLabelEn: 'Exposure', category: 'sync', severity: 'warning' },
  { rule: 'visual_occlusion_or_flash', shortLabel: '遮挡/闪爆', shortLabelEn: 'Occlusion/Flash', category: 'sync', severity: 'warning' },
  { rule: 'timestamp_monotonic', shortLabel: '时间单调性', shortLabelEn: 'TS Monotonic', category: 'sync', severity: 'error' },
  { rule: 'timestamp_interval', shortLabel: '采样间隔', shortLabelEn: 'TS Interval', category: 'sync', severity: 'error' },
  { rule: 'frame_index', shortLabel: '帧号连续', shortLabelEn: 'Frame Index', category: 'sync', severity: 'error' },
  // Physics & Action Quality (8)
  { rule: 'state_action_lag', shortLabel: '控制滞后', shortLabelEn: 'Control Lag', category: 'action', severity: 'warning' },
  { rule: 'action_tracking_stall', shortLabel: '跟踪卡停', shortLabelEn: 'Tracking Stall', category: 'action', severity: 'warning' },
  { rule: 'joint_limit_saturation', shortLabel: '限位饱和', shortLabelEn: 'Limit Sat.', category: 'action', severity: 'warning' },
  { rule: 'head_tail_idle', shortLabel: '头尾发呆', shortLabelEn: 'Head/Tail Idle', category: 'action', severity: 'warning' },
  { rule: 'high_action_jerk', shortLabel: '动作抖动', shortLabelEn: 'Action Jerk', category: 'action', severity: 'warning' },
  { rule: 'gripper_chatter', shortLabel: '夹爪犹豫', shortLabelEn: 'Gripper Chatter', category: 'action', severity: 'warning' },
  { rule: 'signal_non_static', shortLabel: '死锁静止', shortLabelEn: 'Non-Static', category: 'action', severity: 'error' },
  { rule: 'signal_step_spike', shortLabel: '单帧飞点', shortLabelEn: 'Step Spike', category: 'action', severity: 'error' },
  // Format Integrity + Optional Custom Team Rules (6)
  { rule: 'required_fields', shortLabel: '必需字段', shortLabelEn: 'Req. Fields', category: 'format', severity: 'error' },
  { rule: 'row_count', shortLabel: '行数匹配', shortLabelEn: 'Row Count', category: 'format', severity: 'error' },
  { rule: 'episode_identity', shortLabel: '编号一致', shortLabelEn: 'Episode ID', category: 'format', severity: 'error' },
  { rule: 'vector_shape', shortLabel: '维度统一', shortLabelEn: 'Vector Shape', category: 'format', severity: 'error' },
  { rule: 'numeric_finite', shortLabel: '无NaN坏值', shortLabelEn: 'Finite Values', category: 'format', severity: 'error' },
  { rule: 'custom_team_rule', shortLabel: '自定义厂规', shortLabelEn: 'Custom Rules', category: 'format', severity: 'warning' },
];
