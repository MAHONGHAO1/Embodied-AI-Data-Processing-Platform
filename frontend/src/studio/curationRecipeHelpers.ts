import type {
  DecisionState,
  SmoothConfig,
  SpikeRepairEntry,
  StudioRecipe,
  SubtaskSegment,
} from './types';
import type { UndoEntry } from './useCurationSession';

export interface CurationPatchPayload {
  decisions?: Record<string, DecisionState>;
  trims?: Record<string, [number, number] | null>;
  task_overrides?: Record<string, string | null>;
  segments?: Record<string, SubtaskSegment[] | null>;
  spike_repairs?: Record<string, SpikeRepairEntry[] | null>;
  lag_shifts?: Record<string, number | null>;
  smooth_configs?: Record<string, SmoothConfig | null>;
}

export function stripUndoEntryId(entry: UndoEntry): CurationPatchPayload {
  const { id: _id, ...rest } = entry;
  return rest;
}

export function buildInverseUndoEntry(
  patch: CurationPatchPayload,
  currentRecipe: StudioRecipe,
  opId: number,
): UndoEntry {
  const inverse: UndoEntry = { id: opId };
  if (patch.decisions) {
    inverse.decisions = {};
    for (const k of Object.keys(patch.decisions)) {
      inverse.decisions[k] = currentRecipe.decisions?.[k] ?? 'unreviewed';
    }
  }
  if (patch.trims) {
    inverse.trims = {};
    for (const k of Object.keys(patch.trims)) {
      inverse.trims[k] = currentRecipe.trims?.[k] ?? null;
    }
  }
  if (patch.task_overrides) {
    inverse.task_overrides = {};
    for (const k of Object.keys(patch.task_overrides)) {
      inverse.task_overrides[k] = currentRecipe.task_overrides?.[k] ?? null;
    }
  }
  if (patch.segments) {
    inverse.segments = {};
    for (const k of Object.keys(patch.segments)) {
      inverse.segments[k] = currentRecipe.segments?.[k] ?? null;
    }
  }
  if (patch.spike_repairs) {
    inverse.spike_repairs = {};
    for (const k of Object.keys(patch.spike_repairs)) {
      inverse.spike_repairs[k] = currentRecipe.spike_repairs?.[k] ?? null;
    }
  }
  if (patch.lag_shifts) {
    inverse.lag_shifts = {};
    for (const k of Object.keys(patch.lag_shifts)) {
      inverse.lag_shifts[k] = currentRecipe.lag_shifts?.[k] ?? null;
    }
  }
  if (patch.smooth_configs) {
    inverse.smooth_configs = {};
    for (const k of Object.keys(patch.smooth_configs)) {
      inverse.smooth_configs[k] = currentRecipe.smooth_configs?.[k] ?? null;
    }
  }
  return inverse;
}

export function mergeOptimisticRecipePatch(
  prevRecipe: StudioRecipe,
  patch: CurationPatchPayload,
): StudioRecipe {
  const nextDecisions = { ...(prevRecipe.decisions || {}) };
  const nextTrims = { ...(prevRecipe.trims || {}) };
  const nextTasks = { ...(prevRecipe.task_overrides || {}) };
  const nextSegs = { ...(prevRecipe.segments || {}) };
  const nextRepairs = { ...(prevRecipe.spike_repairs || {}) };
  const nextLags = { ...(prevRecipe.lag_shifts || {}) };
  const nextSmooth = { ...(prevRecipe.smooth_configs || {}) };

  if (patch.decisions) {
    for (const [k, v] of Object.entries(patch.decisions)) {
      if (v === 'unreviewed') delete nextDecisions[k];
      else nextDecisions[k] = v;
    }
  }
  if (patch.trims) {
    for (const [k, v] of Object.entries(patch.trims)) {
      if (v === null) delete nextTrims[k];
      else nextTrims[k] = v;
    }
  }
  if (patch.task_overrides) {
    for (const [k, v] of Object.entries(patch.task_overrides)) {
      if (!v) delete nextTasks[k];
      else nextTasks[k] = v;
    }
  }
  if (patch.segments) {
    for (const [k, v] of Object.entries(patch.segments)) {
      if (!v || v.length === 0) delete nextSegs[k];
      else nextSegs[k] = v;
    }
  }
  if (patch.spike_repairs) {
    for (const [k, v] of Object.entries(patch.spike_repairs)) {
      if (!v || v.length === 0) delete nextRepairs[k];
      else nextRepairs[k] = v;
    }
  }
  if (patch.lag_shifts) {
    for (const [k, v] of Object.entries(patch.lag_shifts)) {
      if (!v) delete nextLags[k];
      else nextLags[k] = v;
    }
  }
  if (patch.smooth_configs) {
    for (const [k, v] of Object.entries(patch.smooth_configs)) {
      if (!v) delete nextSmooth[k];
      else nextSmooth[k] = v;
    }
  }

  return {
    ...prevRecipe,
    decisions: nextDecisions,
    trims: nextTrims,
    task_overrides: nextTasks,
    segments: nextSegs,
    spike_repairs: nextRepairs,
    lag_shifts: nextLags,
    smooth_configs: nextSmooth,
  };
}
