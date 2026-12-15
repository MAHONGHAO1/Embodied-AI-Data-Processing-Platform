import type {
  DatasetInsights,
  StudioEpisodeSummary,
  StudioRecipe,
} from './types';
import {
  effectiveKeptCutAndTrim,
  getEffectiveEpisodeStatus,
  isEpisodeSpikesResolved,
  isEpisodeTailMismatchResolvedWithBounds,
} from './quality';
import {
  ACTION_QUALITY_RULES,
  FORMAT_INTEGRITY_RULES,
  RULE_BOARD_DEFS,
  SYNC_VISION_RULES,
  type RuleBoardItem,
} from './qualityRules';

export interface DimensionScoreItem {
  key: 'format_integrity' | 'action_quality' | 'sync_vision' | 'dataset_diversity';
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
  lagResolved = false,
  smoothed = false,
): { score: number; affected: boolean } {
  let score = 100;
  let affected = false;
  for (const iss of ep.issues) {
    if (iss.severity === 'info') continue;
    if (!ruleSet.has(iss.rule)) continue;
    if (trimmed && iss.rule === 'head_tail_idle') continue;
    if (spikesResolved && iss.rule === 'signal_step_spike') continue;
    if (tailResolved && iss.rule === 'video_frame_count') continue;
    if (lagResolved && iss.rule === 'state_action_lag') continue;
    if (smoothed && iss.rule === 'high_action_jerk') continue;
    affected = true;
    if (iss.severity === 'error') {
      score -= 45;
    } else if (iss.rule === 'camera_blackout_or_freeze') {
      score -= 35;
    } else if (iss.rule === 'head_tail_idle') {
      score -= Math.min(28, Math.max(10, Math.round((ep.metrics?.idle_ratio ?? 0) * 50)));
    } else {
      score -= 18;
    }
  }
  return { score: Math.max(0, Math.min(100, score)), affected };
}

export function computeDimensionScores(
  episodes: StudioEpisodeSummary[],
  recipe: StudioRecipe,
  lang: 'zh' | 'en' = 'zh',
  insights?: DatasetInsights | null,
): DimensionScoreItem[] {
  const defs: Array<{
    key: 'format_integrity' | 'action_quality' | 'sync_vision';
    title: string;
    subtitle: string;
    rules: Set<string>;
  }> = [
    {
      key: 'format_integrity',
      title: lang === 'en' ? 'Schema & Timing Integrity' : '格式与时序完整度',
      subtitle:
        lang === 'en'
          ? 'Required columns, vector dimensions, finite values, monotonic timestamps'
          : '字段完整、维度一致、无 NaN、时间戳单调连续',
      rules: FORMAT_INTEGRITY_RULES,
    },
    {
      key: 'action_quality',
      title: lang === 'en' ? 'Physics, Control & Smoothness' : '物理控制与平滑度',
      subtitle:
        lang === 'en'
          ? 'State-action lag, stall, joint limit saturation, SPARC/jerk, gripper chatter, spikes'
          : '控制滞后、卡停、限位饱和、SPARC/抖动、夹爪犹豫、飞点',
      rules: ACTION_QUALITY_RULES,
    },
    {
      key: 'sync_vision',
      title: lang === 'en' ? 'Visual Perception Usability' : '视觉感知可用性',
      subtitle:
        lang === 'en'
          ? 'Camera blackout/freeze, blur/defocus, exposure, occlusion/flash, frame alignment'
          : '黑屏冻帧、模糊失焦、过曝欠曝、镜头遮挡、音画帧对齐',
      rules: SYNC_VISION_RULES,
    },
  ];

  const decisions = recipe.decisions || {};
  const trims = recipe.trims || {};
  const segments = recipe.segments || {};
  const lagShifts = recipe.lag_shifts || {};
  const smoothConfigs = recipe.smooth_configs || {};
  const kept = episodes.filter((ep) => decisions[String(ep.episode_index)] !== 'drop');

  const epDims: DimensionScoreItem[] = defs.map((def) => {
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
        const k = String(ep.episode_index);
        const { cut, effTrim } = effectiveKeptCutAndTrim(ep.row_count || 0, trims[k], segments[k]);
        const isTrimmed = cut > 0;
        const spikesFixed = isEpisodeSpikesResolved(ep, recipe);
        const tailFixed = isEpisodeTailMismatchResolvedWithBounds(ep, effTrim);
        const lagFixed = Boolean(lagShifts[k]);
        const isSmoothed = Boolean(smoothConfigs[k]) && smoothConfigs[k]?.resolved !== false;
        const r = scoreSingleEpisodeDimension(ep, def.rules, isTrimmed, spikesFixed, tailFixed, lagFixed, isSmoothed);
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

  const divScore = insights ? Math.max(0, Math.min(100, Math.round(insights.diversity_score))) : 100;
  const divAffected = insights
    ? (insights.duplicate_clusters?.duplicate_episode_count ?? 0) +
      (insights.action_conflicts?.conflict_episode_count ?? 0)
    : 0;
  epDims.push({
    key: 'dataset_diversity',
    title: lang === 'en' ? 'Dataset Diversity & Consistency' : '训练集多样性与一致性',
    subtitle:
      lang === 'en'
        ? 'Near-duplicate clusters, state-action conflicts, workspace coverage & task balance'
        : '轨迹去重、状态-动作多模态冲突、工作空间覆盖与任务均衡',
    before: divScore,
    after: divScore,
    affectedBefore: divAffected,
    affectedAfter: divAffected,
  });

  return epDims;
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
  for (const ep of episodes) {
    buckets[bucketIdx(ep.score)].before += 1;
    if (decisions[String(ep.episode_index)] === 'drop') continue;
    const { score: effScore } = getEffectiveEpisodeStatus(ep, recipe);
    buckets[bucketIdx(effScore)].after += 1;
  }
  return buckets;
}

export function computeRuleBoard(
  episodes: StudioEpisodeSummary[],
  recipe: StudioRecipe,
  lang: 'zh' | 'en' = 'zh',
): RuleBoardItem[] {
  const decisions = recipe.decisions || {};
  const trims = recipe.trims || {};
  const segments = recipe.segments || {};

  return RULE_BOARD_DEFS.filter(
    (def) => def.rule !== 'custom_team_rule' || episodes.some((e) => e.issues.some((i) => i.rule === 'custom_team_rule')),
  ).map((def) => {
    let hitBefore = 0;
    let hitAfter = 0;
    let firstEpisodeIndex: number | null = null;

    for (const ep of episodes) {
      const hasRule = ep.issues.some((i) => i.rule === def.rule && i.severity !== 'info');
      if (!hasRule) continue;
      hitBefore += 1;
      if (firstEpisodeIndex === null) firstEpisodeIndex = ep.episode_index;

      const key = String(ep.episode_index);
      if (decisions[key] === 'drop') continue;
      const { cut, effTrim } = effectiveKeptCutAndTrim(ep.row_count || 0, trims[key], segments[key]);
      if (def.rule === 'head_tail_idle' && cut > 0) continue;
      if (def.rule === 'signal_step_spike' && isEpisodeSpikesResolved(ep, recipe)) continue;
      if (def.rule === 'video_frame_count' && isEpisodeTailMismatchResolvedWithBounds(ep, effTrim)) continue;
      if (def.rule === 'state_action_lag' && recipe.lag_shifts?.[key]) continue;
      if (def.rule === 'high_action_jerk' && recipe.smooth_configs?.[key] && recipe.smooth_configs[key]?.resolved !== false) continue;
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
