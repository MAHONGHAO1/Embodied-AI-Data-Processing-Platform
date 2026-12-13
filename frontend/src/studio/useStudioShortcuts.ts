import { useEffect, useRef } from 'react';
import type { StudioUiMode, WizardStep } from './quality';
import type { DecisionState } from './types';

interface UseStudioShortcutsOptions {
  enabled: boolean;
  uiMode: StudioUiMode;
  wizardStep: WizardStep;
  reviewSubView: 'overview' | 'video';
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

export function useStudioShortcuts(options: UseStudioShortcutsOptions) {
  const latestRef = useRef(options);
  latestRef.current = options;

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const cur = latestRef.current;
      if (!cur.enabled) return;
      if (
        typeof document !== 'undefined' &&
        document.querySelector(
          '[data-radix-popper-content-wrapper], [role="dialog"], [role="alertdialog"], [role="menu"]',
        )
      ) {
        return;
      }
      const targetEl = e.target as HTMLElement | null;
      const tag = targetEl?.tagName;
      if (tag === 'TEXTAREA' || tag === 'SELECT' || targetEl?.isContentEditable) return;
      if (tag === 'INPUT') {
        const inputType = (targetEl as HTMLInputElement).type?.toLowerCase();
        // Only allow playback/triage shortcuts when focus rests on a range slider (never hijack checkbox/radio/text)
        if (inputType !== 'range') return;
      }
      if (e.key === ' ' && (tag === 'BUTTON' || tag === 'A' || Boolean(targetEl?.closest('button')))) {
        return;
      }

      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        cur.onUndo();
        return;
      }
      // Never hijack browser/OS modifier shortcuts like Ctrl+Shift+Z, Ctrl+C, Ctrl+X, Ctrl+A, Ctrl+S, Alt+...
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      // In Simple Mode, only allow Space play/pause on video views so users never hit surprise shortcuts
      if (cur.uiMode === 'simple') {
        if (e.key === ' ' && ((cur.wizardStep === 2 && cur.reviewSubView === 'video') || cur.wizardStep === 3)) {
          e.preventDefault();
          cur.onTogglePlay();
        }
        return;
      }

      switch (e.key) {
        case 'ArrowUp':
        case 'w':
        case 'W':
          e.preventDefault();
          cur.onStepEpisode(-1);
          break;
        case 'ArrowDown':
        case 's':
        case 'S':
          e.preventDefault();
          cur.onStepEpisode(1);
          break;
        case ' ':
          e.preventDefault();
          cur.onTogglePlay();
          break;
        case 'ArrowLeft':
          e.preventDefault();
          cur.onStepFrame(-1);
          break;
        case 'ArrowRight':
          e.preventDefault();
          cur.onStepFrame(1);
          break;
        case '1':
          cur.onPlaybackRate(1);
          break;
        case '2':
          cur.onPlaybackRate(2);
          break;
        case '4':
          cur.onPlaybackRate(4);
          break;
        case '5':
          cur.onPlaybackRate(5);
          break;
        case '[':
          e.preventDefault();
          cur.onSetTrimIn();
          break;
        case ']':
          e.preventDefault();
          cur.onSetTrimOut();
          break;
        case 'a':
        case 'A':
          e.preventDefault();
          cur.onAdoptSuggestedTrim();
          break;
        case 'c':
        case 'C':
          e.preventDefault();
          cur.onSplitSubtask();
          break;
        case 'k':
        case 'K':
          e.preventDefault();
          cur.onSetDecision('keep', true);
          break;
        case 'x':
        case 'X':
          e.preventDefault();
          cur.onSetDecision('drop', true);
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}
