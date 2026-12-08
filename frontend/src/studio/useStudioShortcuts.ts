import { useEffect } from 'react';
import type { StudioUiMode, WizardStep } from './quality';
import type { DecisionState } from './types';

interface UseStudioShortcutsOptions {
  enabled: boolean;
  uiMode: StudioUiMode;
  wizardStep: WizardStep;
  reviewSubView: 'overview' | 'video';
  maxFrame: number;
  onStepEpisode: (delta: -1 | 1) => void;
  onTogglePlay: () => void;
  onStepFrame: (delta: -1 | 1) => void;
  onPlaybackRate: (rate: number) => void;
  onUndo: () => void;
  onSetTrimIn: () => void;
  onSetTrimOut: () => void;
  onAdoptSuggestedTrim: () => void;
  onSplitSubtask: () => void;
  onSetDecision: (decision: DecisionState, autoAdvance: boolean) => void;
}

export function useStudioShortcuts({
  enabled,
  uiMode,
  wizardStep,
  reviewSubView,
  maxFrame,
  onStepEpisode,
  onTogglePlay,
  onStepFrame,
  onPlaybackRate,
  onUndo,
  onSetTrimIn,
  onSetTrimOut,
  onAdoptSuggestedTrim,
  onSplitSubtask,
  onSetDecision,
}: UseStudioShortcutsOptions) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!enabled) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        onUndo();
        return;
      }
      // Never hijack browser/OS modifier shortcuts like Ctrl+C, Ctrl+X, Ctrl+A, Ctrl+S, Alt+...
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      // In Simple Mode, only allow Space play/pause on video views so users never hit surprise shortcuts
      if (uiMode === 'simple') {
        if (e.key === ' ' && ((wizardStep === 2 && reviewSubView === 'video') || wizardStep === 3)) {
          e.preventDefault();
          onTogglePlay();
        }
        return;
      }

      switch (e.key) {
        case 'ArrowUp':
        case 'w':
        case 'W':
          e.preventDefault();
          onStepEpisode(-1);
          break;
        case 'ArrowDown':
        case 's':
        case 'S':
          e.preventDefault();
          onStepEpisode(1);
          break;
        case ' ':
          e.preventDefault();
          onTogglePlay();
          break;
        case 'ArrowLeft':
          e.preventDefault();
          onStepFrame(-1);
          break;
        case 'ArrowRight':
          e.preventDefault();
          onStepFrame(1);
          break;
        case '1':
          onPlaybackRate(1);
          break;
        case '2':
          onPlaybackRate(2);
          break;
        case '4':
          onPlaybackRate(4);
          break;
        case '5':
          onPlaybackRate(5);
          break;
        case '[':
          e.preventDefault();
          onSetTrimIn();
          break;
        case ']':
          e.preventDefault();
          onSetTrimOut();
          break;
        case 'a':
        case 'A':
          e.preventDefault();
          onAdoptSuggestedTrim();
          break;
        case 'c':
        case 'C':
          e.preventDefault();
          onSplitSubtask();
          break;
        case 'k':
        case 'K':
          e.preventDefault();
          onSetDecision('keep', true);
          break;
        case 'x':
        case 'X':
          e.preventDefault();
          onSetDecision('drop', true);
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    enabled,
    uiMode,
    wizardStep,
    reviewSubView,
    maxFrame,
    onStepEpisode,
    onTogglePlay,
    onStepFrame,
    onPlaybackRate,
    onUndo,
    onSetTrimIn,
    onSetTrimOut,
    onAdoptSuggestedTrim,
    onSplitSubtask,
    onSetDecision,
  ]);
}
