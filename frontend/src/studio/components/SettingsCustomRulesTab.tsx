import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Download, Plus, ShieldCheck, Trash2, Upload } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { useI18n } from '../i18n';
import type { CustomChannelBound, CustomTeamRules, StudioSettings } from '../types';
import { triggerJsonDownload } from './RecipeHandoffPopover';

export const EMPTY_CUSTOM_RULES: CustomTeamRules = {
  enabled: false,
  min_duration_s: null,
  max_duration_s: null,
  min_frames: null,
  max_frames: null,
  required_cameras: [],
  channel_bounds: [],
};

export function computeActiveCustomRulesCount(settings: StudioSettings | null): number {
  if (!settings) return 0;
  if (typeof settings.active_custom_rules_count === 'number') return settings.active_custom_rules_count;
  const r = settings.custom_rules;
  if (!r?.enabled) return 0;
  const validBounds = (r.channel_bounds || []).filter(
    (b) => b.channel.trim().length > 0 && (b.min != null || b.max != null),
  );
  return (
    Number(r.min_duration_s != null || r.max_duration_s != null) +
    Number(r.min_frames != null || r.max_frames != null) +
    Number((r.required_cameras?.length ?? 0) > 0) +
    validBounds.length
  );
}

export function sanitizeCustomRulesForSave(rules: CustomTeamRules | undefined): CustomTeamRules | undefined {
  if (!rules) return undefined;
  const cleanedBounds = (rules.channel_bounds || [])
    .filter((b) => !(b.channel.trim() === '' && b.min == null && b.max == null))
    .map((b) => ({ ...b, channel: b.channel.trim() }));
  return {
    ...rules,
    channel_bounds: cleanedBounds,
  };
}

const COMPLETE_DECIMAL_RE = /^-?(?:\d+(?:\.\d+)?|\.\d+)$/;

function parseOptFloat(raw: string, minAllowed = -1e6): number | null {
  const s = raw.trim();
  if (!s || !COMPLETE_DECIMAL_RE.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) && n >= minAllowed ? n : null;
}

function parseOptInt(raw: string, minAllowed = 1): number | null {
  const s = raw.trim();
  if (!s) return null;
  const n = Math.round(Number(s));
  return Number.isFinite(n) && n >= minAllowed ? n : null;
}

function sanitizeImportedBounds(raw: unknown): CustomChannelBound[] {
  if (!Array.isArray(raw)) return [];
  const out: CustomChannelBound[] = [];
  for (const item of raw.slice(0, 32)) {
    if (!item || typeof item !== 'object') continue;
    const rec = item as Record<string, unknown>;
    const channel = String(rec.channel ?? '').trim().slice(0, 80);
    if (!channel) continue;
    const min = typeof rec.min === 'number' && Number.isFinite(rec.min) ? rec.min : null;
    const max = typeof rec.max === 'number' && Number.isFinite(rec.max) ? rec.max : null;
    if (min === null && max === null) continue;
    const rawTarget = String(rec.target ?? 'both').toLowerCase();
    const target: 'both' | 'state' | 'action' =
      rawTarget === 'state' || rawTarget === 'action' ? rawTarget : 'both';
    out.push({ channel, min, max, target });
  }
  return out;
}

export function validateCustomRulesDraft(
  rules: CustomTeamRules | undefined,
  t: (zh: string, en: string) => string,
): string | null {
  if (!rules) return null;
  if (rules.min_duration_s != null && rules.max_duration_s != null && rules.min_duration_s > rules.max_duration_s) {
    return t('自定义规矩：最短秒数不能大于最长秒数', 'Custom Rules: min duration cannot exceed max duration');
  }
  if (rules.min_frames != null && rules.max_frames != null && rules.min_frames > rules.max_frames) {
    return t('自定义规矩：最少帧数不能大于最多帧数', 'Custom Rules: min frames cannot exceed max frames');
  }
  for (const b of rules.channel_bounds || []) {
    const ch = b.channel.trim();
    if (!ch && b.min == null && b.max == null) continue;
    if (!ch) {
      return t('自定义规矩：关节限制必须填写关节名或序号', 'Custom Rules: joint limit row requires a channel name or index');
    }
    if (b.min == null && b.max == null) {
      return t(
        `自定义规矩：关节 ${ch} 至少需要填写下限或上限之一`,
        `Custom Rules: channel "${ch}" must specify at least a min or max bound`,
      );
    }
    if (b.min != null && b.max != null && b.min > b.max) {
      return t(
        `自定义规矩：关节 ${ch} 的下限 (${b.min}) 不能大于上限 (${b.max})`,
        `Custom Rules: channel ${ch} min (${b.min}) cannot exceed max (${b.max})`,
      );
    }
  }
  return null;
}

interface SettingsCustomRulesTabProps {
  draft: StudioSettings;
  setDraft: React.Dispatch<React.SetStateAction<StudioSettings | null>>;
  featureNames?: string[];
  onInputValidationChange?: (err: string | null) => void;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
}

export function SettingsCustomRulesTab({
  draft,
  setDraft,
  featureNames = [],
  onInputValidationChange,
  onNotice,
  onError,
}: SettingsCustomRulesTabProps) {
  const { t } = useI18n();
  const importRef = useRef<HTMLInputElement | null>(null);
  const rules: CustomTeamRules = draft.custom_rules ?? EMPTY_CUSTOM_RULES;
  const [camerasText, setCamerasText] = useState<string>(() => (rules.required_cameras || []).join(', '));
  const [minDurText, setMinDurText] = useState<string>(() => (rules.min_duration_s != null ? String(rules.min_duration_s) : ''));
  const [maxDurText, setMaxDurText] = useState<string>(() => (rules.max_duration_s != null ? String(rules.max_duration_s) : ''));
  const [boundDrafts, setBoundDrafts] = useState<Array<{ min: string; max: string }>>(() =>
    (rules.channel_bounds || []).map((b) => ({
      min: b.min != null ? String(b.min) : '',
      max: b.max != null ? String(b.max) : '',
    })),
  );
  const editingCamerasRef = useRef(false);
  const editingDurRef = useRef(false);
  const editingBoundRef = useRef(false);

  useEffect(() => {
    if (!editingCamerasRef.current) {
      setCamerasText((rules.required_cameras || []).join(', '));
    }
  }, [rules.required_cameras]);

  useEffect(() => {
    if (!editingDurRef.current) {
      setMinDurText(rules.min_duration_s != null ? String(rules.min_duration_s) : '');
      setMaxDurText(rules.max_duration_s != null ? String(rules.max_duration_s) : '');
    }
  }, [rules.min_duration_s, rules.max_duration_s]);

  useEffect(() => {
    if (!editingBoundRef.current) {
      setBoundDrafts(
        (rules.channel_bounds || []).map((b) => ({
          min: b.min != null ? String(b.min) : '',
          max: b.max != null ? String(b.max) : '',
        })),
      );
    }
  }, [rules.channel_bounds]);

  const updateRules = (patch: Partial<CustomTeamRules>, autoEnable = false) => {
    setDraft((prev) => {
      if (!prev) return prev;
      const cur = prev.custom_rules ?? EMPTY_CUSTOM_RULES;
      return {
        ...prev,
        custom_rules: { ...cur, ...patch, ...(autoEnable ? { enabled: true } : {}) },
      };
    });
  };

  const updateBound = (idx: number, patch: Partial<CustomChannelBound>) => {
    const next = [...(rules.channel_bounds || [])];
    next[idx] = { ...next[idx], ...patch };
    updateRules({ channel_bounds: next });
  };

  const addBound = () => {
    const defaultChan = featureNames[0] || '0';
    setBoundDrafts((prev) => [...prev, { min: '-90', max: '90' }]);
    updateRules(
      {
        channel_bounds: [
          ...(rules.channel_bounds || []),
          { channel: defaultChan, min: -90, max: 90, target: 'both' },
        ],
      },
      true,
    );
  };

  const removeBound = (idx: number) => {
    setBoundDrafts((prev) => prev.filter((_, i) => i !== idx));
    updateRules({
      channel_bounds: (rules.channel_bounds || []).filter((_, i) => i !== idx),
    });
  };

  const handleImportRules = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const obj = parsed?.custom_rules && typeof parsed.custom_rules === 'object' ? parsed.custom_rules : parsed;
      if (!obj || typeof obj !== 'object') throw new Error('Invalid JSON');
      const cleanCams = Array.isArray(obj.required_cameras)
        ? obj.required_cameras
            .filter((x: unknown): x is string => typeof x === 'string' && x.trim().length > 0)
            .map((s: string) => s.trim().slice(0, 80))
            .slice(0, 16)
        : [];
      const nextRules: CustomTeamRules = {
        enabled: Boolean(obj.enabled ?? true),
        min_duration_s: typeof obj.min_duration_s === 'number' && Number.isFinite(obj.min_duration_s) && obj.min_duration_s >= 0 ? obj.min_duration_s : null,
        max_duration_s: typeof obj.max_duration_s === 'number' && Number.isFinite(obj.max_duration_s) && obj.max_duration_s > 0 ? obj.max_duration_s : null,
        min_frames: typeof obj.min_frames === 'number' && Number.isFinite(obj.min_frames) && obj.min_frames >= 1 ? Math.round(obj.min_frames) : null,
        max_frames: typeof obj.max_frames === 'number' && Number.isFinite(obj.max_frames) && obj.max_frames >= 1 ? Math.round(obj.max_frames) : null,
        required_cameras: cleanCams,
        channel_bounds: sanitizeImportedBounds(obj.channel_bounds),
      };
      setCamerasText(cleanCams.join(', '));
      updateRules(nextRules);
      onNotice(t('已载入自定义规矩文件，点击右下角「保存设置」即可立即对当前数据生效', 'Loaded custom rules JSON. Click Save Settings to apply.'));
    } catch {
      onError(t('规矩文件格式有误，请选择正确的 .json 配置文件', 'Invalid custom rules JSON file'));
    }
  };

  const rawInputError = (() => {
    if (minDurText.trim() && parseOptFloat(minDurText, 0) === null) {
      return t('自定义规矩：最短秒数格式无效（须为 ≥0 的数字）', 'Custom Rules: min duration must be a valid number >= 0');
    }
    if (maxDurText.trim() && parseOptFloat(maxDurText, 0.05) === null) {
      return t('自定义规矩：最长秒数格式无效（须为 ≥0.05 的数字）', 'Custom Rules: max duration must be a valid number >= 0.05');
    }
    for (const d of boundDrafts) {
      if ((d.min.trim() && parseOptFloat(d.min) === null) || (d.max.trim() && parseOptFloat(d.max) === null)) {
        return t('自定义规矩：关节上下限必须是有效数字', 'Custom Rules: joint min/max bounds must be valid numbers');
      }
    }
    return null;
  })();

  useEffect(() => {
    onInputValidationChange?.(rawInputError);
  }, [rawInputError, onInputValidationChange]);

  useEffect(() => () => {
    onInputValidationChange?.(null);
  }, [onInputValidationChange]);

  const validationError = rawInputError || validateCustomRulesDraft(rules, t);

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-500/35 bg-indigo-500/10 p-3.5">
        <div className="space-y-0.5">
          <div className="flex items-center gap-1.5 font-semibold text-[var(--fg-primary)]">
            <ShieldCheck className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
            <span>{t('启用自家检查规矩（零代码填数字 · 100% 防木马安全配置）', 'Enable Custom Team Rules (Zero-Code Safe JSON)')}</span>
          </div>
          <p className="text-[11px] text-[var(--fg-muted)]">
            {t(
              '不用写一行代码，直接填时长、帧数、必有摄像头或关节角度上下限；保存后立即对当前打开的数据集重新打分。',
              'Set duration, frame count, required cameras, or joint limits. Re-scores active sessions immediately on save.',
            )}
          </p>
        </div>
        <label className="inline-flex items-center gap-2 font-semibold text-[var(--fg-primary)] cursor-pointer">
          <input
            type="checkbox"
            data-testid="custom-rules-enabled-checkbox"
            checked={Boolean(rules.enabled)}
            onChange={(e) => updateRules({ enabled: e.target.checked })}
            className="h-4 w-4 accent-indigo-600"
          />
          <span>{rules.enabled ? t('已开启', 'Enabled') : t('未开启', 'Disabled')}</span>
        </label>
      </div>

      {validationError && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200"
        >
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          <span>{validationError}</span>
        </div>
      )}

      {/* 1. Duration & Frame Bounds */}
      <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="font-semibold text-[var(--fg-primary)]">{t('1. 单条时长与总帧数范围（留空表示不限制）', '1. Episode Duration & Frame Count Bounds (blank = no limit)')}</div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
          <div>
            <label className="block mb-1 text-[11px] text-[var(--fg-muted)]">{t('最短秒数 (s)', 'Min Duration (s)')}</label>
            <Input
              type="text"
              inputMode="decimal"
              data-testid="custom-rule-min-duration"
              placeholder={t('例如 3', 'e.g. 3')}
              value={minDurText}
              onFocus={() => { editingDurRef.current = true; }}
              onBlur={() => {
                editingDurRef.current = false;
                if (!minDurText.trim() || parseOptFloat(minDurText, 0) !== null) {
                  setMinDurText(rules.min_duration_s != null ? String(rules.min_duration_s) : '');
                }
              }}
              onChange={(e) => {
                const raw = e.target.value;
                setMinDurText(raw);
                if (!raw.trim()) {
                  updateRules({ min_duration_s: null });
                } else {
                  const v = parseOptFloat(raw, 0);
                  if (v !== null) updateRules({ min_duration_s: v }, true);
                }
              }}
              className="h-8 text-xs"
            />
          </div>
          <div>
            <label className="block mb-1 text-[11px] text-[var(--fg-muted)]">{t('最长秒数 (s)', 'Max Duration (s)')}</label>
            <Input
              type="text"
              inputMode="decimal"
              data-testid="custom-rule-max-duration"
              placeholder={t('例如 30', 'e.g. 30')}
              value={maxDurText}
              onFocus={() => { editingDurRef.current = true; }}
              onBlur={() => {
                editingDurRef.current = false;
                if (!maxDurText.trim() || parseOptFloat(maxDurText, 0.05) !== null) {
                  setMaxDurText(rules.max_duration_s != null ? String(rules.max_duration_s) : '');
                }
              }}
              onChange={(e) => {
                const raw = e.target.value;
                setMaxDurText(raw);
                if (!raw.trim()) {
                  updateRules({ max_duration_s: null });
                } else {
                  const v = parseOptFloat(raw, 0.05);
                  if (v !== null) updateRules({ max_duration_s: v }, true);
                }
              }}
              className="h-8 text-xs"
            />
          </div>
          <div>
            <label className="block mb-1 text-[11px] text-[var(--fg-muted)]">{t('最少帧数', 'Min Frames')}</label>
            <Input
              type="number"
              min="1"
              step="1"
              placeholder={t('例如 60', 'e.g. 60')}
              value={rules.min_frames ?? ''}
              onChange={(e) => {
                const v = parseOptInt(e.target.value, 1);
                updateRules({ min_frames: v }, v !== null);
              }}
              className="h-8 text-xs"
            />
          </div>
          <div>
            <label className="block mb-1 text-[11px] text-[var(--fg-muted)]">{t('最多帧数', 'Max Frames')}</label>
            <Input
              type="number"
              min="1"
              step="1"
              placeholder={t('例如 1200', 'e.g. 1200')}
              value={rules.max_frames ?? ''}
              onChange={(e) => {
                const v = parseOptInt(e.target.value, 1);
                updateRules({ max_frames: v }, v !== null);
              }}
              className="h-8 text-xs"
            />
          </div>
        </div>
      </div>

      {/* 2. Required Cameras */}
      <div className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="font-semibold text-[var(--fg-primary)]">{t('2. 必含摄像头名单（用逗号隔开，留空不限制）', '2. Required Camera Names (comma-separated)')}</div>
        <Input
          type="text"
          data-testid="custom-rule-required-cameras"
          placeholder={t('例如：top, wrist（少录任何一个摄像头就会自动报警）', 'e.g. top, wrist')}
          value={camerasText}
          onFocus={() => {
            editingCamerasRef.current = true;
          }}
          onBlur={() => {
            editingCamerasRef.current = false;
            setCamerasText((rules.required_cameras || []).join(', '));
          }}
          onChange={(e) => {
            const rawText = e.target.value;
            setCamerasText(rawText);
            const list = rawText
              .split(/[，,]/)
              .map((s) => s.trim())
              .filter(Boolean);
            updateRules({ required_cameras: list }, list.length > 0);
          }}
          className="h-8 text-xs"
        />
      </div>

      {/* 3. Joint / Channel Numeric Bounds */}
      <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="flex items-center justify-between">
          <div className="font-semibold text-[var(--fg-primary)]">{t('3. 指定关节 / 通道数值上下限', '3. Per-Joint / Channel Numeric Limits')}</div>
          <Button type="button" variant="outline" size="xs" data-testid="custom-rule-add-bound" onClick={addBound} className="gap-1">
            <Plus className="h-3.5 w-3.5" />
            <span>{t('添加一条关节限制', 'Add Joint Limit')}</span>
          </Button>
        </div>

        {(rules.channel_bounds || []).length === 0 ? (
          <div className="text-[11px] text-[var(--fg-muted)]">
            {t('暂未添加关节限制。点击右上角「添加一条关节限制」可规定某个关节允许的角度/位置范围。', 'No joint limits added yet.')}
          </div>
        ) : (
          <div className="space-y-2">
            {(rules.channel_bounds || []).map((b, idx) => (
              <div key={idx} className="grid grid-cols-12 items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2">
                <div className="col-span-4">
                  <Input
                    type="text"
                    list="studio-custom-rule-channels"
                    placeholder={t('关节名或序号(如 0)', 'Name or index (0)')}
                    value={b.channel}
                    onChange={(e) => updateBound(idx, { channel: e.target.value })}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="col-span-2">
                  <Input
                    type="text"
                    inputMode="decimal"
                    placeholder={t('下限', 'Min')}
                    value={boundDrafts[idx]?.min ?? (b.min != null ? String(b.min) : '')}
                    onFocus={() => { editingBoundRef.current = true; }}
                    onBlur={() => {
                      editingBoundRef.current = false;
                      const raw = boundDrafts[idx]?.min ?? '';
                      if (!raw.trim() || parseOptFloat(raw) !== null) {
                        setBoundDrafts((prev) => prev.map((d, i) => (i === idx ? { ...d, min: b.min != null ? String(b.min) : '' } : d)));
                      }
                    }}
                    onChange={(e) => {
                      const raw = e.target.value;
                      setBoundDrafts((prev) =>
                        prev.map((d, i) => (i === idx ? { ...d, min: raw } : d)),
                      );
                      if (!raw.trim()) {
                        updateBound(idx, { min: null });
                      } else {
                        const parsed = parseOptFloat(raw);
                        if (parsed !== null) updateBound(idx, { min: parsed });
                      }
                    }}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="col-span-2">
                  <Input
                    type="text"
                    inputMode="decimal"
                    placeholder={t('上限', 'Max')}
                    value={boundDrafts[idx]?.max ?? (b.max != null ? String(b.max) : '')}
                    onFocus={() => { editingBoundRef.current = true; }}
                    onBlur={() => {
                      editingBoundRef.current = false;
                      const raw = boundDrafts[idx]?.max ?? '';
                      if (!raw.trim() || parseOptFloat(raw) !== null) {
                        setBoundDrafts((prev) => prev.map((d, i) => (i === idx ? { ...d, max: b.max != null ? String(b.max) : '' } : d)));
                      }
                    }}
                    onChange={(e) => {
                      const raw = e.target.value;
                      setBoundDrafts((prev) =>
                        prev.map((d, i) => (i === idx ? { ...d, max: raw } : d)),
                      );
                      if (!raw.trim()) {
                        updateBound(idx, { max: null });
                      } else {
                        const parsed = parseOptFloat(raw);
                        if (parsed !== null) updateBound(idx, { max: parsed });
                      }
                    }}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="col-span-3">
                  <select
                    value={b.target}
                    onChange={(e) => updateBound(idx, { target: e.target.value as 'both' | 'state' | 'action' })}
                    className="h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-1.5 text-xs text-[var(--fg-primary)]"
                  >
                    <option value="both">{t('查状态+动作', 'State + Action')}</option>
                    <option value="state">{t('仅查状态', 'State Only')}</option>
                    <option value="action">{t('仅查动作', 'Action Only')}</option>
                  </select>
                </div>
                <div className="col-span-1 flex justify-end">
                  <button
                    type="button"
                    onClick={() => removeBound(idx)}
                    className="rounded p-1 text-[var(--fg-muted)] hover:text-[var(--danger)] cursor-pointer"
                    title={t('删除此条', 'Remove')}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
            <datalist id="studio-custom-rule-channels">
              {featureNames.map((fn, i) => (
                <option key={`${i}-${fn}`} value={fn}>
                  {`#${i} ${fn}`}
                </option>
              ))}
            </datalist>
          </div>
        )}
      </div>

      {/* 4. Share Rules File */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
        <div className="text-[11px] text-[var(--fg-muted)]">
          {t('配好后可导出成小文件发进群里，全组导入即统一验收尺子。', 'Export rules as a safe JSON file to share identical QC standards across your team.')}
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="xs"
            data-testid="export-custom-rules-btn"
            onClick={() => {
              triggerJsonDownload('robodata_custom_rules.json', {
                custom_rules: sanitizeCustomRulesForSave(rules) ?? rules,
              });
              onNotice(t('已开始下载自定义规矩文件 (.json)', 'Started downloading custom rules file (.json)'));
            }}
            className="gap-1"
          >
            <Download className="h-3.5 w-3.5" />
            <span>{t('导出规矩文件', 'Export Rules')}</span>
          </Button>
          <Button
            type="button"
            variant="outline"
            size="xs"
            data-testid="import-custom-rules-btn"
            onClick={() => importRef.current?.click()}
            className="gap-1"
          >
            <Upload className="h-3.5 w-3.5" />
            <span>{t('导入规矩文件', 'Import Rules')}</span>
          </Button>
          <input ref={importRef} type="file" accept=".json,application/json" className="hidden" onChange={(e) => void handleImportRules(e)} />
        </div>
      </div>
    </div>
  );
}
