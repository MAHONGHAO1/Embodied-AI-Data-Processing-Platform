import { useCallback, useState, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { studioApi } from './api';
import {
  getEpisodeMinStreamFrames,
  isEpisodeBadCandidate,
  isEpisodeSpikeRepairable,
  isEpisodeTrimCandidate,
} from './quality';
import type {
  DecisionState,
  SmoothConfig,
  SpikeRepairEntry,
  StudioRecipe,
  StudioSessionSnapshot,
} from './types';
import type { UndoEntry } from './useCurationSession';

interface UseCurationBatchActionsOptions {
  session: StudioSessionSnapshot | null;
  setSession: Dispatch<SetStateAction<StudioSessionSnapshot | null>>;
  setUndoStack: Dispatch<SetStateAction<UndoEntry[]>>;
  patchQueueRef: MutableRefObject<Promise<void>>;
  opSeqRef: MutableRefObject<number>;
  applyCurationPatch: (patch: UndoEntry, recordUndo?: boolean) => Promise<boolean>;
  qc: QueryClient;
  showToast: (msg: string) => void;
  tr: (zh: string, en: string) => string;
}

export function useCurationBatchActions({
  session,
  setSession,
  setUndoStack,
  patchQueueRef,
  opSeqRef,
  applyCurationPatch,
  qc,
  showToast,
  tr,
}: UseCurationBatchActionsOptions) {
  const [busyBatch, setBusyBatch] = useState<boolean>(false);

  const handleBatchRelabel = useCallback(
    async (payload: { task_text?: string; find_text?: string; replace_text?: string }) => {
      if (!session) return;
      const targetSessionId = session.session_id;
      opSeqRef.current += 1;
      await patchQueueRef.current.catch(() => {});
      const res = await studioApi.batchAction(targetSessionId, {
        action: 'relabel_tasks',
        ...payload,
      });
      setSession((prev) =>
        prev && prev.session_id === targetSessionId
          ? { ...prev, recipe: res.recipe, summary: res.summary }
          : prev,
      );
      setUndoStack([]);
      showToast(tr(`已批量修改 ${res.affected} 条轨迹的任务指令`, `Updated task labels across ${res.affected} episodes`));
    },
    [session, opSeqRef, patchQueueRef, setSession, setUndoStack, showToast, tr],
  );

  const handleAlignTailMismatches = useCallback(async (): Promise<number> => {
    if (!session) return 0;
    const existingDecisions = session.recipe.decisions || {};
    const existingTrims = session.recipe.trims || {};
    const trimsPatch: Record<string, [number, number] | null> = {};
    for (const ep of session.episodes) {
      const key = String(ep.episode_index);
      if (existingDecisions[key] === 'drop') continue;
      const minSf = getEpisodeMinStreamFrames(ep);
      if (minSf === null || ep.row_count <= 1) continue;
      const curBounds = existingTrims[key];
      const curIn = curBounds ? Math.max(0, Math.min(ep.row_count - 1, curBounds[0])) : 0;
      const curOut = curBounds ? Math.max(curIn, Math.min(ep.row_count - 1, curBounds[1])) : ep.row_count - 1;
      const targetOut = minSf - 1;
      if (curOut > targetOut && curIn <= targetOut) {
        trimsPatch[key] = [curIn, targetOut];
      }
    }
    const count = Object.keys(trimsPatch).length;
    if (count === 0) {
      showToast(tr('所有保留轨迹尾部帧数已对齐', 'All kept episodes are already tail-aligned'));
      return 0;
    }
    setBusyBatch(true);
    try {
      const ok = await applyCurationPatch({ trims: trimsPatch }, true);
      if (!ok) return 0;
      showToast(
        tr(
          `已按最短相机流安全截齐 ${count} 条轨迹的尾部帧（支持撤销）`,
          `Aligned trailing frames across ${count} episode(s) (undoable)`,
        ),
      );
      return count;
    } finally {
      setBusyBatch(false);
    }
  }, [session, applyCurationPatch, showToast, tr]);

  const handleAutoClean = useCallback(
    async ({
      dropBad,
      trimIdle,
      repairSpikes = false,
      alignLag = false,
      smoothJerk = false,
    }: {
      dropBad: boolean;
      trimIdle: boolean;
      repairSpikes?: boolean;
      alignLag?: boolean;
      smoothJerk?: boolean;
    }) => {
      if (!session) return;
      const decisionsPatch: Record<string, DecisionState> = {};
      const trimsPatch: Record<string, [number, number] | null> = {};
      const repairsPatch: Record<string, SpikeRepairEntry[] | null> = {};
      const lagPatch: Record<string, number | null> = {};
      const smoothPatch: Record<string, SmoothConfig | null> = {};
      const existingDecisions = session.recipe.decisions || {};
      const existingTrims = session.recipe.trims || {};
      const existingRepairs = session.recipe.spike_repairs || {};
      const existingLags = session.recipe.lag_shifts || {};
      const existingSmooth = session.recipe.smooth_configs || {};

      let droppedAdded = 0;
      let trimmedAdded = 0;
      let repairedAdded = 0;
      let lagAdded = 0;
      let smoothAdded = 0;

      for (const ep of session.episodes) {
        const key = String(ep.episode_index);
        if (existingDecisions[key] === 'drop') continue;

        let nextEpRepairs = existingRepairs[key];
        let appliedRepairHere = false;
        if (
          repairSpikes &&
          !(nextEpRepairs?.length) &&
          isEpisodeSpikeRepairable(ep) &&
          ep.metrics.repairable_spikes?.length
        ) {
          nextEpRepairs = ep.metrics.repairable_spikes.map((r) => ({
            column: r.column,
            frame: r.frame,
            dims: [...r.dims],
          }));
          appliedRepairHere = true;
        }

        const projectedRecipe: StudioRecipe = nextEpRepairs?.length
          ? {
              ...session.recipe,
              spike_repairs: { ...existingRepairs, [key]: nextEpRepairs },
            }
          : session.recipe;

        const willDrop = dropBad && isEpisodeBadCandidate(ep, projectedRecipe);
        if (willDrop) {
          decisionsPatch[key] = 'drop';
          droppedAdded += 1;
          continue;
        }

        if (appliedRepairHere && nextEpRepairs) {
          repairsPatch[key] = nextEpRepairs;
          repairedAdded += 1;
        }
        if (
          alignLag &&
          !existingLags[key] &&
          (ep.metrics.lag_flagged || ep.metrics.lag_is_hardware_characteristic) &&
          ep.metrics.suggested_lag_shift
        ) {
          lagPatch[key] = ep.metrics.suggested_lag_shift;
          lagAdded += 1;
        }
        if (smoothJerk && !existingSmooth[key] && ep.metrics.high_action_jerk_flagged) {
          smoothPatch[key] = ep.metrics.recommended_smooth_config ?? {
            method: 'savgol',
            window: 5,
            polyorder: 2,
            columns: ['action'],
          };
          smoothAdded += 1;
        }
        if (
          trimIdle &&
          !existingTrims[key] &&
          isEpisodeTrimCandidate(ep) &&
          ep.metrics.suggested_trim_in !== null &&
          ep.metrics.suggested_trim_out !== null
        ) {
          const minSf = getEpisodeMinStreamFrames(ep);
          const safeOut =
            minSf !== null ? Math.min(ep.metrics.suggested_trim_out, minSf - 1) : ep.metrics.suggested_trim_out;
          const safeIn = Math.min(ep.metrics.suggested_trim_in, safeOut);
          trimsPatch[key] = [Math.max(0, safeIn), Math.max(0, safeOut)];
          trimmedAdded += 1;
        }
      }

      if (droppedAdded === 0 && trimmedAdded === 0 && repairedAdded === 0 && lagAdded === 0 && smoothAdded === 0) {
        showToast(tr('已经全部修好，无需重复清理', 'Already clean — nothing left to fix'));
        return;
      }

      setBusyBatch(true);
      try {
        const patch: {
          decisions?: Record<string, DecisionState>;
          trims?: Record<string, [number, number] | null>;
          spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
          lag_shifts?: Record<string, number | null>;
          smooth_configs?: Record<string, SmoothConfig | null>;
        } = {};
        if (droppedAdded > 0) patch.decisions = decisionsPatch;
        if (trimmedAdded > 0) patch.trims = trimsPatch;
        if (repairedAdded > 0) patch.spike_repairs = repairsPatch;
        if (lagAdded > 0) patch.lag_shifts = lagPatch;
        if (smoothAdded > 0) patch.smooth_configs = smoothPatch;
        const ok = await applyCurationPatch(patch, true);
        if (!ok) return;
        const partsZh: string[] = [];
        const partsEn: string[] = [];
        if (repairedAdded > 0) {
          partsZh.push(`几何修复 ${repairedAdded} 条飞点`);
          partsEn.push(`repaired spikes in ${repairedAdded} eps`);
        }
        if (lagAdded > 0) {
          partsZh.push(`对齐 ${lagAdded} 条控制滞后`);
          partsEn.push(`aligned lag in ${lagAdded} eps`);
        }
        if (smoothAdded > 0) {
          partsZh.push(`几何平滑 ${smoothAdded} 条抖动`);
          partsEn.push(`smoothed ${smoothAdded} eps`);
        }
        if (trimmedAdded > 0) {
          partsZh.push(`剪掉 ${trimmedAdded} 条头尾发呆`);
          partsEn.push(`trimmed idle ends in ${trimmedAdded} eps`);
        }
        if (droppedAdded > 0) {
          partsZh.push(`剔除 ${droppedAdded} 条坏数据`);
          partsEn.push(`dropped ${droppedAdded} bad eps`);
        }
        showToast(tr(`一键修好完成：${partsZh.join('，')}`, `Auto-clean done: ${partsEn.join(', ')}`));
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleDropDuplicates = useCallback(
    async (episodeIndices: number[]) => {
      if (!session || episodeIndices.length === 0) return;
      const existingDecisions = session.recipe.decisions || {};
      const decisionsPatch: Record<string, DecisionState> = {};
      for (const idx of episodeIndices) {
        const key = String(idx);
        if (existingDecisions[key] !== 'drop') {
          decisionsPatch[key] = 'drop';
        }
      }
      const added = Object.keys(decisionsPatch).length;
      if (added === 0) {
        showToast(tr('重复轨迹已全部剔除', 'Duplicate trajectories already dropped'));
        return;
      }
      setBusyBatch(true);
      try {
        const ok = await applyCurationPatch({ decisions: decisionsPatch }, true);
        if (!ok) return;
        showToast(tr(`已保留每组首条并剔除 ${added} 条重复轨迹（支持撤销）`, `Kept first per group and dropped ${added} duplicate episodes (undoable)`));
      } finally {
        setBusyBatch(false);
      }
    },
    [session, applyCurationPatch, showToast, tr],
  );

  const handleBatchAction = useCallback(
    async (
      action: 'drop_below_score' | 'drop_hard_errors' | 'adopt_all_trims' | 'reset_all',
      score_threshold = 70,
    ) => {
      if (!session) return;
      const targetSessionId = session.session_id;
      if (action === 'drop_below_score' || action === 'drop_hard_errors') {
        const existingDec = session.recipe.decisions || {};
        const candidates = session.episodes.filter((ep) => {
          if (existingDec[String(ep.episode_index)] === 'drop') return false;
          return action === 'drop_hard_errors'
            ? isEpisodeBadCandidate(ep, session.recipe) && ep.grade === 'error'
            : isEpisodeBadCandidate(ep, session.recipe) && ep.score < score_threshold;
        });
        const ratio = session.episodes.length > 0 ? candidates.length / session.episodes.length : 0;
        if (
          candidates.length > 0 &&
          ratio >= 0.2 &&
          typeof window !== 'undefined' &&
          typeof window.confirm === 'function' &&
          !window.confirm(
            tr(
              `确认整条剔除 ${candidates.length}/${session.episodes.length} 条轨迹（占比 ${Math.round(ratio * 100)}%）？若异常比例过高建议先检查字段映射。`,
              `Drop ${candidates.length}/${session.episodes.length} episodes (${Math.round(ratio * 100)}%)? If the ratio is high, check field mapping first.`,
            ),
          )
        ) {
          return;
        }
      }
      setBusyBatch(true);
      try {
        opSeqRef.current += 1;
        await patchQueueRef.current.catch(() => {});
        const res = await studioApi.batchAction(targetSessionId, { action, score_threshold });
        setSession((prev) =>
          prev && prev.session_id === targetSessionId
            ? { ...prev, recipe: res.recipe, summary: res.summary }
            : prev,
        );
        if (action === 'reset_all') {
          void qc.invalidateQueries({ queryKey: ['studio-ep', targetSessionId] });
        }
        setUndoStack([]);
        const msgMap = {
          drop_below_score: tr(`已批量剔除 ${res.affected} 条低于 ${score_threshold} 分的轨迹`, `Dropped ${res.affected} episodes scoring below ${score_threshold}`),
          drop_hard_errors: tr(`已批量剔除 ${res.affected} 条硬故障轨迹`, `Dropped ${res.affected} hard-error episodes`),
          adopt_all_trims: tr(`已对 ${res.affected} 条轨迹一键应用首尾死区裁剪`, `Applied idle trims across ${res.affected} episodes`),
          reset_all: tr('已重置全部筛选与裁剪标记', 'Reset all curation decisions and trims'),
        };
        showToast(msgMap[action]);
      } catch (err) {
        showToast(
          err instanceof Error
            ? tr(`批量操作失败：${err.message}`, `Batch action failed: ${err.message}`)
            : tr('批量操作失败', 'Batch action failed'),
        );
      } finally {
        setBusyBatch(false);
      }
    },
    [session, opSeqRef, patchQueueRef, setSession, setUndoStack, showToast, qc, tr],
  );

  return {
    busyBatch,
    handleBatchRelabel,
    handleAlignTailMismatches,
    handleAutoClean,
    handleDropDuplicates,
    handleBatchAction,
  };
}
