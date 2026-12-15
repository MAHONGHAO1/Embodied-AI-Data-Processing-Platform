import type {
  StudioEpisodeSummary,
  StudioRecipe,
  StudioSessionSnapshot,
  SubtaskSegment,
} from './types';
import { translateBackendText } from './i18n_messages';
import { getPlainRuleLabel, type RuleBoardItem } from './qualityRules';

export { generateHtmlQualityReport } from './htmlReport';
export { getPlainRuleLabel, type RuleBoardItem };
export {
  computeDimensionScores,
  computeRuleBoard,
  computeScoreHistogram,
  type DimensionScoreItem,
  type ScoreHistogramBucket,
} from './qualityBoard';

export type WizardStep = 1 | 2 | 3 | 4;
export type StudioUiMode = 'simple' | 'pro';

export function effectiveKeptCutAndTrim(
  nFrames: number,
  trim: [number, number] | undefined,
  rawSegs: SubtaskSegment[] | undefined,
): { cut: number; effTrim: [number, number] | null } {
  if (nFrames <= 0) return { cut: 0, effTrim: null };
  let tBounds: [number, number] | null = null;
  if (trim && trim.length === 2) {
    const tIn = Math.max(0, Math.min(nFrames - 1, Math.trunc(trim[0])));
    const tOut = Math.max(tIn, Math.min(nFrames - 1, Math.trunc(trim[1])));
    tBounds = [tIn, tOut];
  }
  if (rawSegs && rawSegs.length > 0) {
    const spans: Array<[number, number]> = [];
    for (const seg of rawSegs) {
      let s = Math.max(0, Math.min(nFrames - 1, Math.trunc(seg.start ?? 0)));
      let e = Math.max(s, Math.min(nFrames - 1, Math.trunc(seg.end ?? nFrames - 1)));
      if (tBounds) {
        s = Math.max(s, tBounds[0]);
        e = Math.min(e, tBounds[1]);
      }
      if (s <= e) spans.push([s, e]);
    }
    if (spans.length > 0) {
      spans.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      const dedup: Array<[number, number]> = [];
      for (const [rawS, e] of spans) {
        let s = rawS;
        if (dedup.length > 0 && s <= dedup[dedup.length - 1][1]) {
          s = dedup[dedup.length - 1][1] + 1;
          if (s > e) continue;
        }
        dedup.push([s, e]);
      }
      if (dedup.length > 0) {
        const keptLen = dedup.reduce((acc, [s, e]) => acc + (e - s + 1), 0);
        return {
          cut: Math.max(0, nFrames - keptLen),
          effTrim: [dedup[0][0], dedup[dedup.length - 1][1]],
        };
      }
    }
  }
  if (tBounds) {
    const keptLen = tBounds[1] - tBounds[0] + 1;
    return { cut: Math.max(0, nFrames - keptLen), effTrim: tBounds };
  }
  return { cut: 0, effTrim: null };
}

export function formatSessionLabel(session: Pick<StudioSessionSnapshot, 'label' | 'source_kind' | 'episodes'>, lang: 'zh' | 'en' = 'zh'): string {
  if (lang === 'en') {
    if (session.source_kind === 'demo') {
      return `SO-101 Real Robot Demo (${session.episodes.length} eps)`;
    }
    return translateBackendText(session.label, 'en');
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
  lagUnappliedCount: number;
  hardwareLagCount: number;
  hardwareLagFrames: number;
  hardwareLagSeconds: number;
  smoothUnappliedCount: number;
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

export function isEpisodeTailMismatchResolvedWithBounds(
  ep: StudioEpisodeSummary,
  trim: [number, number] | null | undefined,
): boolean {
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

export function isEpisodeTailMismatchResolved(ep: StudioEpisodeSummary, recipe?: StudioRecipe): boolean {
  const key = String(ep.episode_index);
  const { effTrim } = effectiveKeptCutAndTrim(ep.row_count || 0, recipe?.trims?.[key], recipe?.segments?.[key]);
  return isEpisodeTailMismatchResolvedWithBounds(ep, effTrim);
}

export function getEffectiveEpisodeStatus(
  ep: StudioEpisodeSummary,
  recipe?: StudioRecipe,
): { score: number; grade: 'error' | 'warn' | 'good'; spikesResolved: boolean; tailResolved: boolean } {
  const key = String(ep.episode_index);
  const nFrames = ep.row_count || 0;
  const m = ep.metrics;
  const { cut, effTrim } = effectiveKeptCutAndTrim(nFrames, recipe?.trims?.[key], recipe?.segments?.[key]);
  const spikesResolved = isEpisodeSpikesResolved(ep, recipe);
  const tailResolved = isEpisodeTailMismatchResolvedWithBounds(ep, effTrim);
  const lagAligned = (recipe?.lag_shifts?.[key] ?? 0) !== 0;
  const smoothCfg = recipe?.smooth_configs?.[key];
  const smoothed = Boolean(smoothCfg) && smoothCfg?.resolved !== false;
  let score = ep.score;

  if (cut > 0 && nFrames > 0 && m?.head_tail_idle_flagged) {
    const penalty = Math.min(22, Math.max(6, (m.idle_ratio ?? 0) * 45));
    const sugIn = m.suggested_trim_in;
    const sugOut = m.suggested_trim_out;
    const frac =
      sugIn != null && sugOut != null
        ? Math.min(1, cut / Math.max(1, nFrames - (sugOut - sugIn + 1)))
        : 1;
    score = Math.min(100, score + Math.round(penalty * frac));
  }
  if (lagAligned && m?.lag_flagged) {
    const lagPen = Math.round(Math.min(16, 8 + Math.abs(m.lag_frames ?? 0) * 2));
    score = Math.min(100, score + lagPen);
  }
  if (smoothed && m?.high_action_jerk_flagged) {
    const jerkPen = Math.round(Math.min(25, Math.max(10, (m.jerk_index ?? 0) * 6)));
    score = Math.min(100, score + jerkPen);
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
      (i) =>
        i.severity === 'warning' &&
        !(cut > 0 && i.rule === 'head_tail_idle') &&
        !(lagAligned && i.rule === 'state_action_lag') &&
        !(smoothed && i.rule === 'high_action_jerk'),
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

export function computeDatasetOverviewStats(
  session: StudioSessionSnapshot,
  lang: 'zh' | 'en' = 'zh',
): DatasetOverviewStats {
  const decisions = session.recipe.decisions || {};
  const trims = session.recipe.trims || {};
  const taskOverrides = session.recipe.task_overrides || {};
  const segments = session.recipe.segments || {};
  const spikeRepairs = session.recipe.spike_repairs || {};
  const lagShifts = session.recipe.lag_shifts || {};
  const smoothConfigs = session.recipe.smooth_configs || {};
  const fps = Math.max(1, session.fps || 30);

  let healthyCount = 0;
  let trimCandidateCount = 0;
  let trimSavingsFrames = 0;
  let badCandidateCount = 0;
  let badUndroppedCount = 0;
  let trimUnappliedCount = 0;
  let spikeRepairCandidateCount = 0;
  let spikeRepairUnappliedCount = 0;
  let lagUnappliedCount = 0;
  let hardwareLagCount = 0;
  const hwLagsList: number[] = [];
  let smoothUnappliedCount = 0;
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
    if (!isDropped && !lagShifts[key]) {
      if (ep.metrics?.lag_flagged) {
        lagUnappliedCount += 1;
      } else if (ep.metrics?.lag_is_hardware_characteristic && (ep.metrics?.suggested_lag_shift ?? 0) !== 0) {
        hardwareLagCount += 1;
        hwLagsList.push(Math.abs(ep.metrics.suggested_lag_shift ?? 0));
      }
    }
    if (!isDropped && ep.metrics?.high_action_jerk_flagged && !smoothConfigs[key]) {
      smoothUnappliedCount += 1;
    }

    const minSf = getEpisodeMinStreamFrames(ep);
    if (!isDropped && minSf !== null) {
      const { effTrim } = effectiveKeptCutAndTrim(ep.row_count || 0, trims[key], segments[key]);
      const curOut = effTrim ? effTrim[1] : Math.max(0, ep.row_count - 1);
      if (curOut >= minSf) tailMismatchUnalignedCount += 1;
    }

    if (trimCand) {
      const inF = ep.metrics.suggested_trim_in ?? 0;
      const outF = ep.metrics.suggested_trim_out ?? Math.max(0, ep.row_count - 1);
      if (!bad) {
        trimCandidateCount += 1;
        trimSavingsFrames += Math.max(0, ep.row_count - (outF - inF + 1));
      }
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
      if (iss.severity === 'info') continue;
      if (seenInEp.has(iss.rule)) continue;
      seenInEp.add(iss.rule);
      const label = getPlainRuleLabel(iss.rule, translateBackendText(iss.label, lang), lang);
      const prev = ruleCounts.get(iss.rule);
      if (prev) prev.count += 1;
      else ruleCounts.set(iss.rule, { label, count: 1, severity: iss.severity });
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

  hwLagsList.sort((a, b) => a - b);
  const hardwareLagFrames = hwLagsList.length > 0 ? hwLagsList[Math.floor(hwLagsList.length / 2)] : 0;
  const hardwareLagSeconds = Number((hardwareLagFrames / fps).toFixed(2));

  const issueBreakdown = Array.from(ruleCounts.entries())
    .map(([rule, info]) => ({ rule, ...info }))
    .sort((a, b) => (a.severity === 'error' ? -1 : 1) - (b.severity === 'error' ? -1 : 1) || b.count - a.count);

  let systemicHardError: SystemicHardErrorAlert | null = null;
  const totalEps = session.episodes.length;
  if (totalEps >= 2) {
    const topHard = Array.from(activeHardRuleCounts.entries())
      .map(([rule, info]) => ({ rule, ...info }))
      .sort((a, b) => b.count - a.count)[0];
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
    Object.keys(spikeRepairs).length > 0 ||
    Object.keys(lagShifts).length > 0 ||
    Object.keys(smoothConfigs).length > 0;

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
    lagUnappliedCount,
    hardwareLagCount,
    hardwareLagFrames,
    hardwareLagSeconds,
    smoothUnappliedCount,
    tailMismatchUnalignedCount,
    systemicHardError,
    totalDurationS,
    uniqueTasksCount: tasks.size,
    cameraCount: session.cameras.length,
    hasAnyEdits,
    issueBreakdown,
  };
}
