import type {
  DatasetInsights,
  ExportResponse,
  StudioEpisodeSummary,
  StudioRecipe,
  StudioSessionSnapshot,
} from './types';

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

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Generates a self-contained, printable warm-white HTML quality certificate report
 * that engineers/students can open directly in any browser or save as PDF.
 */
export function generateHtmlQualityReport(
  session: StudioSessionSnapshot,
  exportResult?: ExportResponse | null,
  insights?: DatasetInsights | null,
  lang: 'zh' | 'en' = 'zh',
): string {
  const isEn = lang === 'en';
  const tx = (zh: string, en: string) => (isEn ? en : zh);
  const s = session.summary;
  const stats = computeDatasetOverviewStats(session);
  const dims = computeDimensionScores(session.episodes, session.recipe, lang);
  const nowStr = new Date().toLocaleString(isEn ? 'en-US' : 'zh-CN', { hour12: false });
  const scoreColor =
    s.avg_score_after >= 85 ? '#16a34a' : s.avg_score_after >= 70 ? '#d97706' : '#dc2626';

  const dimRows = dims
    .map(
      (d) => `
      <div class="dim-row">
        <div class="dim-head">
          <div>
            <div class="dim-title">${escapeHtml(d.title)}</div>
            <div class="dim-sub">${escapeHtml(d.subtitle)}</div>
          </div>
          <div class="dim-score">${d.before} → <strong>${d.after}</strong>${tx(' 分', '')}</div>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${d.after}%;background:${d.after >= 85 ? '#16a34a' : d.after >= 70 ? '#d97706' : '#dc2626'}"></div>
        </div>
      </div>`,
    )
    .join('');

  const issueRows =
    stats.issueBreakdown.length > 0
      ? stats.issueBreakdown
          .map(
            (item) =>
              `<span class="pill ${item.severity === 'error' ? 'pill-red' : 'pill-amber'}">${escapeHtml(getPlainRuleLabel(item.rule, item.label, lang))}${tx(`：${item.count} 条`, `: ${item.count} eps`)}</span>`,
          )
          .join('')
      : `<span class="pill pill-green">${tx('原数据集未检出任何异常项', 'No anomalies detected in source dataset')}</span>`;

  const annotatedCount = (s.relabeled_episodes ?? 0) + (s.segmented_episodes ?? 0);

  return `<!DOCTYPE html>
<html lang="${isEn ? 'en' : 'zh-CN'}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${tx('RoboData 数据体检与清洗报告', 'RoboData Dataset Quality & Curation Report')} — ${escapeHtml(session.label)}</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; padding: 32px 20px; background: #f7f6f2; color: #111827; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; line-height: 1.6; }
    .sheet { max-width: 820px; margin: 0 auto; background: #ffffff; border: 1px solid rgba(15,23,42,0.10); border-radius: 16px; padding: 36px; box-shadow: 0 8px 28px rgba(15,23,42,0.05); }
    .header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; border-bottom: 1px solid rgba(15,23,42,0.08); padding-bottom: 20px; }
    .brand { font-size: 13px; font-weight: 600; color: #0284c7; letter-spacing: 0.04em; text-transform: uppercase; }
    h1 { margin: 6px 0 4px; font-size: 24px; color: #111827; }
    .meta { font-size: 13px; color: #64748b; }
    .score-box { text-align: right; flex-shrink: 0; }
    .score-num { font-size: 40px; font-weight: 800; line-height: 1; color: ${scoreColor}; }
    .score-sub { font-size: 12px; color: #64748b; margin-top: 4px; }
    .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 22px 0; }
    .card { background: #f8fafc; border: 1px solid rgba(15,23,42,0.08); border-radius: 12px; padding: 14px; }
    .card-k { font-size: 12px; color: #64748b; }
    .card-v { font-size: 20px; font-weight: 700; margin-top: 4px; color: #111827; }
    .section-title { font-size: 15px; font-weight: 700; margin: 26px 0 12px; color: #111827; }
    .dim-row { margin-bottom: 14px; }
    .dim-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
    .dim-title { font-size: 14px; font-weight: 600; }
    .dim-sub { font-size: 12px; color: #64748b; }
    .dim-score { font-size: 13px; color: #475569; }
    .bar-track { height: 8px; border-radius: 99px; background: #e2e8f0; overflow: hidden; }
    .bar-fill { height: 100%; border-radius: 99px; }
    .pipeline { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
    .step { border: 1px solid rgba(15,23,42,0.08); border-radius: 10px; padding: 12px; background: #ffffff; }
    .tag { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 99px; margin-bottom: 6px; }
    .tag-auto { background: rgba(37,99,235,0.1); color: #2563eb; }
    .tag-human { background: rgba(234,88,12,0.1); color: #ea580c; }
    .step-t { font-size: 13px; font-weight: 700; }
    .step-d { font-size: 12px; color: #475569; margin-top: 4px; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; }
    .pill { font-size: 12px; padding: 4px 10px; border-radius: 99px; font-weight: 500; }
    .pill-red { background: rgba(220,38,38,0.1); color: #dc2626; }
    .pill-amber { background: rgba(217,119,6,0.12); color: #b45309; }
    .pill-green { background: rgba(22,163,74,0.1); color: #15803d; }
    .export-box { margin-top: 22px; background: rgba(22,163,74,0.07); border: 1px solid rgba(22,163,74,0.22); border-radius: 12px; padding: 16px; font-size: 13px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; word-break: break-all; color: #0f172a; }
    .footer { margin-top: 26px; padding-top: 14px; border-top: 1px solid rgba(15,23,42,0.08); font-size: 12px; color: #64748b; display: flex; justify-content: space-between; }
    @media print { body { background: #fff; padding: 0; } .sheet { box-shadow: none; border: none; padding: 12px; } }
    @media (max-width: 640px) { .grid-4, .pipeline { grid-template-columns: repeat(2, 1fr); } }
  </style>
</head>
<body>
  <div class="sheet">
    <div class="header">
      <div>
        <div class="brand">${tx('RoboData Studio · 具身数据体检报告', 'RoboData Studio · Embodied Dataset Quality Report')}</div>
        <h1>${escapeHtml(session.label)}</h1>
        <div class="meta">${tx(
          `生成时间：${escapeHtml(nowStr)} · 格式：${escapeHtml(session.format_version)} · 相机：${stats.cameraCount} 路 · 任务：${stats.uniqueTasksCount} 种 · 总时长：${escapeHtml(formatDurationCN(stats.totalDurationS, lang))}`,
          `Generated: ${escapeHtml(nowStr)} · Format: ${escapeHtml(session.format_version)} · Cameras: ${stats.cameraCount} · Tasks: ${stats.uniqueTasksCount} · Duration: ${escapeHtml(formatDurationCN(stats.totalDurationS, lang))}`,
        )}</div>
      </div>
      <div class="score-box">
        <div class="score-num">${s.avg_score_after}</div>
        <div class="score-sub">${tx(`清洗后综合健康分（原 ${s.avg_score_before} 分）`, `Curated Health Score (was ${s.avg_score_before})`)}</div>
      </div>
    </div>

    <div class="grid-4">
      <div class="card">
        <div class="card-k">${tx('有效轨迹数', 'Kept Episodes')}</div>
        <div class="card-v">${s.episodes_before} → ${exportResult ? exportResult.episodes_exported : s.episodes_after}${tx(' 条', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('已剔除坏数据', 'Dropped Episodes')}</div>
        <div class="card-v">${s.dropped_count}${tx(' 条', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('已剪掉发呆废帧', 'Trimmed Idle Frames')}</div>
        <div class="card-v">${s.trimmed_frames}${tx(' 帧', 'f')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('硬故障残留', 'Remaining Hard Errors')}</div>
        <div class="card-v">${s.hard_errors_before} → ${s.hard_errors_after}${tx(' 条', '')}</div>
      </div>
    </div>

    <div class="section-title">${tx('三大质检维度得分（基于 17 项自动化规则实测，对齐行业质检核心指标）', 'Core Quality Dimensions (17 Automated Teleoperation Checks)')}</div>
    ${dimRows}

    <div class="section-title">${tx('原数据检出问题分布', 'Detected Source Anomalies')}</div>
    <div class="pills">${issueRows}</div>

    ${
      insights
        ? `<div class="section-title">${tx('数据集分布洞察（第 4 层：任务均衡、动作覆盖与重复轨迹检测）', 'Dataset Distribution Insights (Task Balance, Coverage & Near-Duplicates)')}</div>
    <div class="grid-4">
      <div class="card">
        <div class="card-k">${tx('分布健康度', 'Diversity Score')}</div>
        <div class="card-v">${insights.diversity_score}${tx(' 分', '')}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('任务均衡', 'Task Balance')}</div>
        <div class="card-v">${tx(`${insights.task_balance.unique_tasks} 种（比值 ${insights.task_balance.imbalance_ratio}×）`, `${insights.task_balance.unique_tasks} (${insights.task_balance.imbalance_ratio}×)`)}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('异常通道', 'Channel Alerts')}</div>
        <div class="card-v">${tx(`零方差 ${insights.channel_coverage.constant_channels} · 长尾 ${insights.channel_coverage.squeezed_channels}`, `Zero-var ${insights.channel_coverage.constant_channels} · Outlier ${insights.channel_coverage.squeezed_channels}`)}</div>
      </div>
      <div class="card">
        <div class="card-k">${tx('疑似重复轨迹', 'Near-Duplicates')}</div>
        <div class="card-v">${insights.duplicate_clusters.duplicate_episode_count}${tx(' 条', '')}</div>
      </div>
    </div>`
        : ''
    }

    <div class="section-title">${tx('后处理四步流水线执行记录', '4-Step Curation Pipeline Summary')}</div>
    <div class="pipeline">
      <div class="step">
        <span class="tag tag-auto">${tx('机器自动', 'Auto')}</span>
        <div class="step-t">${tx('① 导入与对齐', '① Import & Align')}</div>
        <div class="step-d">${tx(`✓ 已完成格式识别与 ${stats.totalEpisodes} 条轨迹对齐扫描`, `✓ Schema detected across ${stats.totalEpisodes} episodes`)}</div>
      </div>
      <div class="step">
        <span class="tag tag-auto">${tx('自动 + 人工', 'Auto + Human')}</span>
        <div class="step-t">${tx('② 体检与洗片', '② Inspect & Clean')}</div>
        <div class="step-d">${tx(`✓ 剔除 ${s.dropped_count} 条坏片，裁剪 ${s.trimmed_episodes} 条头尾发呆`, `✓ Dropped ${s.dropped_count}, trimmed ${s.trimmed_episodes} episodes`)}</div>
      </div>
      <div class="step">
        <span class="tag tag-human">${tx('人工介入', 'Human')}</span>
        <div class="step-t">${tx('③ 标注与切段', '③ Relabel & Split')}</div>
        <div class="step-d">${annotatedCount > 0 ? tx(`✓ 已修改/切段 ${annotatedCount} 条轨迹`, `✓ Relabeled/split ${annotatedCount} episodes`) : tx('○ 已跳过（保留原始任务标注）', '○ Skipped (kept original task labels)')}</div>
      </div>
      <div class="step">
        <span class="tag tag-auto">${tx('机器自动', 'Auto')}</span>
        <div class="step-t">${tx('④ 终检与导出', '④ Verify & Export')}</div>
        <div class="step-d">${exportResult ? tx(`✓ 已导出标准 LeRobot v3（${exportResult.episodes_exported} 条）`, `✓ Exported LeRobot v3 (${exportResult.episodes_exported} eps)`) : tx('● 已完成预检', '● Preflight passed')}</div>
      </div>
    </div>

    ${
      exportResult
        ? `<div class="export-box">
            <div><strong>${tx('导出结果已验证通过', 'Export Verified')}</strong>${tx('（原目录 100% 只读未改动，已重算完整统计参数）', ' (100% read-only source; meta/stats.json recomputed)')}</div>
            <div class="mono" style="margin-top:6px;">${tx('输出位置：', 'Output: ')}${escapeHtml(exportResult.output_dir)}</div>
            <div style="margin-top:4px;color:#475569;">${tx(`导出条数：${exportResult.episodes_exported} 条 · 导出帧数：${exportResult.frames_exported} 帧 · 耗时：${exportResult.elapsed_ms} ms`, `Episodes: ${exportResult.episodes_exported} · Frames: ${exportResult.frames_exported} · Time: ${exportResult.elapsed_ms} ms`)}</div>
          </div>`
        : ''
    }

    <div class="footer">
      <span>${tx('由 RoboData Studio 自动生成（可在浏览器按 Ctrl+P / ⌘+P 另存为 PDF）', 'Generated by RoboData Studio (Press Ctrl+P / ⌘+P to save as PDF)')}</span>
      <span>${tx('原始路径：', 'Source: ')}${escapeHtml(session.root_path)}</span>
    </div>
  </div>
</body>
</html>`;
}
