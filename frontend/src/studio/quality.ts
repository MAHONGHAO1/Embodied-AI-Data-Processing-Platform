import type {
  StudioEpisodeSummary,
  StudioRecipe,
  StudioSessionSnapshot,
} from './types';

export { generateHtmlQualityReport } from './htmlReport';

export type WizardStep = 1 | 2 | 3 | 4;
export type StudioUiMode = 'simple' | 'pro';

/**
 * Plain-Chinese labels for all 17 backend inspection rules.
 * Preserves 100% factual alignment with backend rules while avoiding jargon in Simple Mode.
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
};

const SYNC_VISION_RULES = new Set([
  'video_decode',
  'video_frame_count',
  'video_timestamp_mapping',
  'camera_blackout_or_freeze',
  'timestamp_monotonic',
  'timestamp_interval',
  'frame_index',
]);

const ACTION_QUALITY_RULES = new Set([
  'head_tail_idle',
  'high_action_jerk',
  'gripper_chatter',
  'signal_non_static',
  'signal_step_spike',
]);

const FORMAT_INTEGRITY_RULES = new Set([
  'required_fields',
  'row_count',
  'episode_identity',
  'vector_shape',
  'numeric_finite',
]);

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
};

export function getPlainRuleLabel(rule: string, fallback?: string, lang: 'zh' | 'en' = 'zh'): string {
  if (lang === 'en') return PLAIN_RULE_LABELS_EN[rule] ?? fallback ?? rule;
  return PLAIN_RULE_LABELS[rule] ?? fallback ?? rule;
}

export interface DimensionScoreItem {
  key: 'sync_vision' | 'action_quality' | 'format_integrity';
  title: string;
  subtitle: string;
  before: number;
  after: number;
  affectedBefore: number;
  affectedAfter: number;
}

function scoreSingleEpisodeDimension(
  ep: StudioEpisodeSummary,
  ruleSet: Set<string>,
  trimmed: boolean,
  spikesResolved = false,
  tailResolved = false,
): { score: number; affected: boolean } {
  let score = 100;
  let affected = false;
  for (const iss of ep.issues) {
    if (!ruleSet.has(iss.rule)) continue;
    if (trimmed && iss.rule === 'head_tail_idle') continue;
    if (spikesResolved && iss.rule === 'signal_step_spike') continue;
    if (tailResolved && iss.rule === 'video_frame_count') continue;
    affected = true;
    if (iss.severity === 'error') {
      score -= 45;
    } else if (iss.rule === 'camera_blackout_or_freeze') {
      score -= 35;
    } else if (iss.rule === 'head_tail_idle') {
      score -= Math.min(28, Math.max(10, Math.round((ep.metrics?.idle_ratio ?? 0) * 50)));
    } else {
      score -= 22;
    }
  }
  return { score: Math.max(0, Math.min(100, score)), affected };
}

export function computeDimensionScores(
  episodes: StudioEpisodeSummary[],
  recipe: StudioRecipe,
  lang: 'zh' | 'en' = 'zh',
): DimensionScoreItem[] {
  const defs: Array<{
    key: DimensionScoreItem['key'];
    title: string;
    subtitle: string;
    rules: Set<string>;
  }> = [
    {
      key: 'sync_vision',
      title: lang === 'en' ? 'Vision & Timing Sync' : '画面与时间同步',
      subtitle:
        lang === 'en'
          ? 'Camera blackout/freeze, frame alignment, PTS & timestamp continuity'
          : '相机黑屏/卡死、音画帧数对齐、时间戳连续性',
      rules: SYNC_VISION_RULES,
    },
    {
      key: 'action_quality',
      title: lang === 'en' ? 'Action Quality' : '动作有效度',
      subtitle:
        lang === 'en'
          ? 'Head/tail idle, frozen teleop, jerk tremor, gripper chatter, spikes'
          : '头尾发呆、整条不动、手抖抖动、夹爪犹豫、数值飞点',
      rules: ACTION_QUALITY_RULES,
    },
    {
      key: 'format_integrity',
      title: lang === 'en' ? 'Schema Integrity' : '格式完整度',
      subtitle:
        lang === 'en'
          ? 'Required columns, vector dimensions, finite values, ready for training'
          : '必要字段齐全、维度统一、无损坏坏值、可直接喂训练',
      rules: FORMAT_INTEGRITY_RULES,
    },
  ];

  const decisions = recipe.decisions || {};
  const trims = recipe.trims || {};
  const kept = episodes.filter((ep) => decisions[String(ep.episode_index)] !== 'drop');

  return defs.map((def) => {
    if (episodes.length === 0) {
      return {
        key: def.key,
        title: def.title,
        subtitle: def.subtitle,
        before: 100,
        after: 100,
        affectedBefore: 0,
        affectedAfter: 0,
      };
    }

    let sumBefore = 0;
    let affectedBefore = 0;
    for (const ep of episodes) {
      const r = scoreSingleEpisodeDimension(ep, def.rules, false);
      sumBefore += r.score;
      if (r.affected) affectedBefore += 1;
    }

    let sumAfter = 0;
    let affectedAfter = 0;
    if (kept.length > 0) {
      for (const ep of kept) {
        const isTrimmed = Boolean(trims[String(ep.episode_index)]);
        const spikesFixed = isEpisodeSpikesResolved(ep, recipe);
        const tailFixed = isEpisodeTailMismatchResolved(ep, recipe);
        const r = scoreSingleEpisodeDimension(ep, def.rules, isTrimmed, spikesFixed, tailFixed);
        sumAfter += r.score;
        if (r.affected) affectedAfter += 1;
      }
    }

    return {
      key: def.key,
      title: def.title,
      subtitle: def.subtitle,
      before: Math.round(sumBefore / episodes.length),
      after: kept.length > 0 ? Math.round(sumAfter / kept.length) : 0,
      affectedBefore,
      affectedAfter,
    };
  });
}

export function formatSessionLabel(session: Pick<StudioSessionSnapshot, 'label' | 'source_kind' | 'episodes'>, lang: 'zh' | 'en' = 'zh'): string {
  if (lang === 'en' && session.source_kind === 'demo') {
    return `SO-101 Real Robot Demo (${session.episodes.length} eps)`;
  }
  return session.label;
}

export function formatDurationCN(totalSeconds: number, lang: 'zh' | 'en' = 'zh'): string {
  const s = Math.max(0, Math.round(totalSeconds));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    const m = mins % 60;
    return lang === 'en' ? `${hrs}h ${m}m` : `${hrs} 小时 ${m} 分`;
  }
  if (mins > 0) {
    return lang === 'en' ? `${mins}m ${rem}s` : `${mins} 分 ${rem} 秒`;
  }
  return lang === 'en' ? `${rem}s` : `${rem} 秒`;
}

export interface SystemicHardErrorAlert {
  rule: string;
  label: string;
  count: number;
  total: number;
  ratio: number;
}

export interface DatasetOverviewStats {
  totalEpisodes: number;
  keptEpisodes: number;
  healthyCount: number;
  trimCandidateCount: number;
  trimSavingsSeconds: number;
  badCandidateCount: number;
  badUndroppedCount: number;
  trimUnappliedCount: number;
  spikeRepairCandidateCount: number;
  spikeRepairUnappliedCount: number;
  tailMismatchUnalignedCount: number;
  systemicHardError: SystemicHardErrorAlert | null;
  totalDurationS: number;
  uniqueTasksCount: number;
  cameraCount: number;
  hasAnyEdits: boolean;
  issueBreakdown: Array<{ rule: string; label: string; count: number; severity: 'error' | 'warning' }>;
}

export function isEpisodeSpikesResolved(ep: StudioEpisodeSummary, recipe?: StudioRecipe): boolean {
  const reps = recipe?.spike_repairs?.[String(ep.episode_index)];
  if (!reps || reps.length === 0) return false;
  const targets = ep.metrics?.spike_targets;
  if (targets && targets.length > 0) {
    const repairedKeys = new Set<string>();
    for (const r of reps) {
      for (const d of r.dims || []) {
        repairedKeys.add(`${r.column}:${r.frame}:${d}`);
      }
    }
    for (const t of targets) {
      for (const d of t.dims || []) {
        if (!repairedKeys.has(`${t.column}:${t.frame}:${d}`)) return false;
      }
    }
    return true;
  }
  const spikeFrames = ep.metrics?.spike_frames || [];
  if (spikeFrames.length === 0) return false;
  const repairedSet = new Set(reps.map((r) => r.frame));
  return spikeFrames.every((f) => repairedSet.has(f));
}

export function getEpisodeMinStreamFrames(ep: StudioEpisodeSummary): number | null {
  const nFrames = ep.row_count || 0;
  if (nFrames <= 1) return null;
  const minSf = ep.metrics?.min_stream_frames;
  if (typeof minSf === 'number' && minSf >= 1 && minSf < nFrames) {
    return Math.floor(minSf);
  }
  const cands: number[] = [];
  for (const iss of ep.issues) {
    if (iss.rule !== 'video_frame_count') continue;
    const raw = iss.evidence?.image_frames ?? iss.evidence?.video_frames;
    if (typeof raw === 'number' && raw >= 1 && raw < nFrames) {
      cands.push(Math.floor(raw));
    }
  }
  return cands.length > 0 ? Math.min(...cands) : null;
}

export function isEpisodeTailMismatchResolved(ep: StudioEpisodeSummary, recipe?: StudioRecipe): boolean {
  const trim = recipe?.trims?.[String(ep.episode_index)];
  if (!trim || trim.length !== 2) return false;
  const minSf = getEpisodeMinStreamFrames(ep);
  if (minSf === null) return false;
  const nFrames = Math.max(1, ep.row_count);
  const tOut = Math.max(0, Math.min(nFrames - 1, trim[1]));
  if (tOut >= minSf) return false;
  for (const iss of ep.issues) {
    if (iss.rule !== 'video_frame_count') continue;
    const raw = iss.evidence?.image_frames ?? iss.evidence?.video_frames;
    if (typeof raw === 'number' && raw > nFrames) return false;
  }
  return true;
}

export function getEffectiveEpisodeStatus(
  ep: StudioEpisodeSummary,
  recipe?: StudioRecipe,
): { score: number; grade: 'error' | 'warn' | 'good'; spikesResolved: boolean; tailResolved: boolean } {
  const key = String(ep.episode_index);
  const isTrimmed = Boolean(recipe?.trims?.[key]);
  const spikesResolved = isEpisodeSpikesResolved(ep, recipe);
  const tailResolved = isEpisodeTailMismatchResolved(ep, recipe);
  let score = ep.score;

  if (isTrimmed && ep.metrics?.head_tail_idle_flagged) {
    const penalty = Math.min(22, Math.max(6, (ep.metrics.idle_ratio ?? 0) * 45));
    score = Math.min(100, Math.round(score + penalty));
  }
  const hardRules = new Set(ep.issues.filter((i) => i.severity === 'error').map((i) => i.rule));
  const remainingHard = new Set(hardRules);
  if (spikesResolved && remainingHard.has('signal_step_spike')) {
    score = Math.min(100, score + (remainingHard.size === 1 ? 35 : 15));
    remainingHard.delete('signal_step_spike');
  }
  if (tailResolved && remainingHard.has('video_frame_count')) {
    score = Math.min(100, score + (remainingHard.size === 1 ? 35 : 15));
    remainingHard.delete('video_frame_count');
  }
  let grade: 'error' | 'warn' | 'good' = 'good';
  if (remainingHard.size > 0) {
    grade = 'error';
  } else {
    const hasWarn = ep.issues.some(
      (i) => i.severity === 'warning' && !(isTrimmed && i.rule === 'head_tail_idle'),
    );
    grade = hasWarn || score < 80 ? 'warn' : 'good';
  }
  return { score, grade, spikesResolved, tailResolved };
}

export function isEpisodeBadCandidate(ep: StudioEpisodeSummary, recipe?: StudioRecipe): boolean {
  const { score, grade } = getEffectiveEpisodeStatus(ep, recipe);
  return grade === 'error' || score < 70 || ep.issues.some((i) => i.rule === 'camera_blackout_or_freeze');
}

export function isEpisodeTrimCandidate(ep: StudioEpisodeSummary): boolean {
  return ep.metrics?.suggested_trim_in !== null && ep.metrics?.suggested_trim_out !== null;
}

export function isEpisodeSpikeRepairable(ep: StudioEpisodeSummary): boolean {
  return (ep.metrics?.repairable_spikes?.length ?? 0) > 0;
}

export function computeDatasetOverviewStats(session: StudioSessionSnapshot): DatasetOverviewStats {
  const decisions = session.recipe.decisions || {};
  const trims = session.recipe.trims || {};
  const taskOverrides = session.recipe.task_overrides || {};
  const segments = session.recipe.segments || {};
  const spikeRepairs = session.recipe.spike_repairs || {};
  const fps = Math.max(1, session.fps || 30);

  let healthyCount = 0;
  let trimCandidateCount = 0;
  let trimSavingsFrames = 0;
  let badCandidateCount = 0;
  let badUndroppedCount = 0;
  let trimUnappliedCount = 0;
  let spikeRepairCandidateCount = 0;
  let spikeRepairUnappliedCount = 0;
  let tailMismatchUnalignedCount = 0;
  let totalDurationS = 0;
  const tasks = new Set<string>();
  const ruleCounts = new Map<string, { label: string; count: number; severity: 'error' | 'warning' }>();
  const activeHardRuleCounts = new Map<string, { label: string; count: number }>();

  for (const ep of session.episodes) {
    const key = String(ep.episode_index);
    const dec = decisions[key] ?? 'unreviewed';
    const isDropped = dec === 'drop';
    const isTrimmed = Boolean(trims[key]);
    const isRepaired = (spikeRepairs[key]?.length ?? 0) > 0;
    totalDurationS += ep.duration_s || 0;
    const effectiveTask = (taskOverrides[key] ?? ep.task ?? '').trim();
    if (effectiveTask) tasks.add(effectiveTask);

    const eff = getEffectiveEpisodeStatus(ep, session.recipe);
    const bad = isEpisodeBadCandidate(ep, session.recipe);
    const trimCand = isEpisodeTrimCandidate(ep);
    const spikeCand = isEpisodeSpikeRepairable(ep);

    if (spikeCand) {
      spikeRepairCandidateCount += 1;
      if (!isDropped && !isRepaired) spikeRepairUnappliedCount += 1;
    }

    const minSf = getEpisodeMinStreamFrames(ep);
    if (!isDropped && minSf !== null) {
      const curOut = trims[key] ? trims[key][1] : Math.max(0, ep.row_count - 1);
      if (curOut >= minSf) tailMismatchUnalignedCount += 1;
    }

    if (trimCand) {
      const inF = ep.metrics.suggested_trim_in ?? 0;
      const outF = ep.metrics.suggested_trim_out ?? Math.max(0, ep.row_count - 1);
      if (!bad) {
        trimCandidateCount += 1;
        trimSavingsFrames += Math.max(0, ep.row_count - (outF - inF + 1));
      }
      // Track unapplied trims independently so episodes with both a repairable spike & idle ends are not skipped
      if (!isDropped && !isTrimmed) trimUnappliedCount += 1;
    }

    if (bad) {
      badCandidateCount += 1;
      if (!isDropped) badUndroppedCount += 1;
    } else if (!trimCand && eff.grade === 'good') {
      healthyCount += 1;
    }

    const seenInEp = new Set<string>();
    for (const iss of ep.issues) {
      if (seenInEp.has(iss.rule)) continue;
      seenInEp.add(iss.rule);
      const label = getPlainRuleLabel(iss.rule, iss.label);
      const prev = ruleCounts.get(iss.rule);
      if (prev) {
        prev.count += 1;
      } else {
        ruleCounts.set(iss.rule, { label, count: 1, severity: iss.severity });
      }
      if (
        iss.severity === 'error' &&
        !isDropped &&
        !(iss.rule === 'signal_step_spike' && eff.spikesResolved) &&
        !(iss.rule === 'video_frame_count' && eff.tailResolved)
      ) {
        const cur = activeHardRuleCounts.get(iss.rule);
        if (cur) cur.count += 1;
        else activeHardRuleCounts.set(iss.rule, { label, count: 1 });
      }
    }
  }

  const issueBreakdown = Array.from(ruleCounts.entries())
    .map(([rule, info]) => ({ rule, ...info }))
    .sort((a, b) => (a.severity === 'error' ? -1 : 1) - (b.severity === 'error' ? -1 : 1) || b.count - a.count);

  let systemicHardError: SystemicHardErrorAlert | null = null;
  const totalEps = session.episodes.length;
  if (totalEps >= 2) {
    const sortedActiveHard = Array.from(activeHardRuleCounts.entries())
      .map(([rule, info]) => ({ rule, ...info }))
      .sort((a, b) => b.count - a.count);
    const topHard = sortedActiveHard[0];
    if (topHard && topHard.count / totalEps > 0.5) {
      systemicHardError = {
        rule: topHard.rule,
        label: topHard.label,
        count: topHard.count,
        total: totalEps,
        ratio: topHard.count / totalEps,
      };
    }
  }

  const hasAnyEdits =
    Object.keys(decisions).length > 0 ||
    Object.keys(trims).length > 0 ||
    Object.keys(taskOverrides).length > 0 ||
    Object.keys(segments).length > 0 ||
    Object.keys(spikeRepairs).length > 0;

  return {
    totalEpisodes: totalEps,
    keptEpisodes: session.summary.episodes_after,
    healthyCount,
    trimCandidateCount,
    trimSavingsSeconds: trimSavingsFrames / fps,
    badCandidateCount,
    badUndroppedCount,
    trimUnappliedCount,
    spikeRepairCandidateCount,
    spikeRepairUnappliedCount,
    tailMismatchUnalignedCount,
    systemicHardError,
    totalDurationS,
    uniqueTasksCount: tasks.size,
    cameraCount: session.cameras.length,
    hasAnyEdits,
    issueBreakdown,
  };
}

export interface ScoreHistogramBucket {
  label: string;
  before: number;
  after: number;
  tone: 'bad' | 'warn' | 'good';
}

export function computeScoreHistogram(
  episodes: StudioEpisodeSummary[],
  recipe: StudioRecipe,
): ScoreHistogramBucket[] {
  const buckets: ScoreHistogramBucket[] = [
    { label: '<60', before: 0, after: 0, tone: 'bad' },
    { label: '60-69', before: 0, after: 0, tone: 'bad' },
    { label: '70-79', before: 0, after: 0, tone: 'warn' },
    { label: '80-89', before: 0, after: 0, tone: 'good' },
    { label: '90-100', before: 0, after: 0, tone: 'good' },
  ];
  const bucketIdx = (score: number) =>
    score < 60 ? 0 : score < 70 ? 1 : score < 80 ? 2 : score < 90 ? 3 : 4;

  const decisions = recipe.decisions || {};
  const trims = recipe.trims || {};

  for (const ep of episodes) {
    buckets[bucketIdx(ep.score)].before += 1;
    const key = String(ep.episode_index);
    if (decisions[key] === 'drop') continue;
    // Reflect score boost when head_tail_idle or isolated spikes are resolved
    let effScore = ep.score;
    if (trims[key] && ep.metrics?.head_tail_idle_flagged) {
      const penalty = Math.min(22, Math.max(6, (ep.metrics.idle_ratio ?? 0) * 45));
      effScore = Math.min(100, Math.round(effScore + penalty));
    }
    if (isEpisodeSpikesResolved(ep, recipe)) {
      const hardRules = new Set(ep.issues.filter((i) => i.severity === 'error').map((i) => i.rule));
      if (hardRules.has('signal_step_spike')) {
        effScore = Math.min(100, effScore + (hardRules.size === 1 ? 35 : 15));
      }
    }
    if (isEpisodeTailMismatchResolved(ep, recipe)) {
      const hardRules = new Set(ep.issues.filter((i) => i.severity === 'error').map((i) => i.rule));
      if (hardRules.has('video_frame_count')) {
        effScore = Math.min(100, effScore + (hardRules.size === 1 ? 35 : 15));
      }
    }
    buckets[bucketIdx(effScore)].after += 1;
  }
  return buckets;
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

const RULE_BOARD_DEFS: Array<{
  rule: string;
  shortLabel: string;
  shortLabelEn: string;
  category: 'sync' | 'action' | 'format';
  severity: 'error' | 'warning';
}> = [
  // Sync & Vision (7)
  { rule: 'video_decode', shortLabel: '视频解码', shortLabelEn: 'Video Decode', category: 'sync', severity: 'error' },
  { rule: 'video_frame_count', shortLabel: '音画帧对齐', shortLabelEn: 'Frame Count', category: 'sync', severity: 'error' },
  { rule: 'video_timestamp_mapping', shortLabel: '音画PTS对齐', shortLabelEn: 'PTS Mapping', category: 'sync', severity: 'error' },
  { rule: 'camera_blackout_or_freeze', shortLabel: '黑屏/冻帧', shortLabelEn: 'Blackout/Freeze', category: 'sync', severity: 'warning' },
  { rule: 'timestamp_monotonic', shortLabel: '时间单调性', shortLabelEn: 'TS Monotonic', category: 'sync', severity: 'error' },
  { rule: 'timestamp_interval', shortLabel: '采样间隔', shortLabelEn: 'TS Interval', category: 'sync', severity: 'error' },
  { rule: 'frame_index', shortLabel: '帧号连续', shortLabelEn: 'Frame Index', category: 'sync', severity: 'error' },
  // Action Quality (5)
  { rule: 'head_tail_idle', shortLabel: '头尾发呆', shortLabelEn: 'Head/Tail Idle', category: 'action', severity: 'warning' },
  { rule: 'high_action_jerk', shortLabel: '动作抖动', shortLabelEn: 'Action Jerk', category: 'action', severity: 'warning' },
  { rule: 'gripper_chatter', shortLabel: '夹爪犹豫', shortLabelEn: 'Gripper Chatter', category: 'action', severity: 'warning' },
  { rule: 'signal_non_static', shortLabel: '死锁静止', shortLabelEn: 'Non-Static', category: 'action', severity: 'error' },
  { rule: 'signal_step_spike', shortLabel: '单帧飞点', shortLabelEn: 'Step Spike', category: 'action', severity: 'error' },
  // Format Integrity (5)
  { rule: 'required_fields', shortLabel: '必需字段', shortLabelEn: 'Req. Fields', category: 'format', severity: 'error' },
  { rule: 'row_count', shortLabel: '行数匹配', shortLabelEn: 'Row Count', category: 'format', severity: 'error' },
  { rule: 'episode_identity', shortLabel: '编号一致', shortLabelEn: 'Episode ID', category: 'format', severity: 'error' },
  { rule: 'vector_shape', shortLabel: '维度统一', shortLabelEn: 'Vector Shape', category: 'format', severity: 'error' },
  { rule: 'numeric_finite', shortLabel: '无NaN坏值', shortLabelEn: 'Finite Values', category: 'format', severity: 'error' },
];

export function computeRuleBoard(
  episodes: StudioEpisodeSummary[],
  recipe: StudioRecipe,
  lang: 'zh' | 'en' = 'zh',
): RuleBoardItem[] {
  const decisions = recipe.decisions || {};
  const trims = recipe.trims || {};

  return RULE_BOARD_DEFS.map((def) => {
    let hitBefore = 0;
    let hitAfter = 0;
    let firstEpisodeIndex: number | null = null;

    for (const ep of episodes) {
      const hasRule = ep.issues.some((i) => i.rule === def.rule);
      if (!hasRule) continue;
      hitBefore += 1;
      if (firstEpisodeIndex === null) firstEpisodeIndex = ep.episode_index;

      const key = String(ep.episode_index);
      if (decisions[key] === 'drop') continue;
      if (def.rule === 'head_tail_idle' && trims[key]) continue;
      if (def.rule === 'signal_step_spike' && isEpisodeSpikesResolved(ep, recipe)) continue;
      if (def.rule === 'video_frame_count' && isEpisodeTailMismatchResolved(ep, recipe)) continue;
      hitAfter += 1;
    }

    return {
      rule: def.rule,
      shortLabel: lang === 'en' ? def.shortLabelEn : def.shortLabel,
      category: def.category,
      severity: def.severity,
      hitBefore,
      hitAfter,
      firstEpisodeIndex,
    };
  });
}
