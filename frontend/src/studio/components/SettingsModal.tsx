import { useEffect, useState } from 'react';
import { CheckCircle2, Loader2, ShieldCheck, SlidersHorizontal, Sparkles, Zap } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { RobotProfileItem, StudioSettings, StudioSettingsResponse } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';
import { SettingsAdvancedTab } from './SettingsAdvancedTab';
import {
  SettingsCustomRulesTab,
  sanitizeCustomRulesForSave,
  validateCustomRulesDraft,
} from './SettingsCustomRulesTab';
import { SettingsGeneralTab } from './SettingsGeneralTab';

export type SettingsTab = 'general' | 'custom_rules' | 'advanced';

interface SettingsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  theme: 'dark' | 'light';
  browseEnabled?: boolean;
  initialTab?: SettingsTab;
  featureNames?: string[];
  onToggleTheme: () => void;
  onSettingsSaved: (resp: StudioSettingsResponse, opts?: { silent?: boolean }) => void;
}

export function SettingsModal({
  open,
  onOpenChange,
  theme,
  browseEnabled = true,
  initialTab = 'general',
  featureNames = [],
  onToggleTheme,
  onSettingsSaved,
}: SettingsModalProps) {
  const { t } = useI18n();
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [data, setData] = useState<StudioSettingsResponse | null>(null);
  const [robotProfiles, setRobotProfiles] = useState<RobotProfileItem[]>([]);
  const [draft, setDraft] = useState<StudioSettings | null>(null);
  const [hfTokenInput, setHfTokenInput] = useState('');
  const [vlmKeyInput, setVlmKeyInput] = useState('');
  const [testingVlm, setTestingVlm] = useState(false);
  const [creatingShortcut, setCreatingShortcut] = useState(false);
  const [shortcutFeedback, setShortcutFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const [customRulesInputError, setCustomRulesInputError] = useState<string | null>(null);
  const [minFramesInput, setMinFramesInput] = useState('16');
  const [browseOpen, setBrowseOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    let alive = true;
    setLoading(true);
    setError('');
    setNotice('');
    setShortcutFeedback(null);
    setCustomRulesInputError(null);
    setHfTokenInput('');
    setVlmKeyInput('');
    Promise.all([studioApi.getSettings(), studioApi.robotProfiles().catch(() => ({ profiles: [] }))])
      .then(([res, rp]) => {
        if (!alive) return;
        setData(res);
        setRobotProfiles(rp.profiles || []);
        setDraft(res.settings);
        setMinFramesInput(String(res.settings.default_min_frames ?? 16));
      })
      .catch((err) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : t('加载设置失败', 'Failed to load settings'));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open]);

  const isLocalOrPrivateLanHost = (rawHost: string): boolean => {
    const host = rawHost.toLowerCase();
    if (!host) return false;
    if (host === 'localhost' || host === '[::1]' || host === '::1') return true;
    const ipv4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
    if (ipv4) {
      const octets = ipv4.slice(1).map(Number);
      if (octets.some((n) => n < 0 || n > 255)) return false;
      const [a, b] = octets;
      return (
        a === 127 ||
        a === 10 ||
        (a === 192 && b === 168) ||
        (a === 172 && b >= 16 && b <= 31)
      );
    }
    if (
      host.endsWith('.local') ||
      host.endsWith('.lan') ||
      host.endsWith('.internal') ||
      host.endsWith('.home.arpa')
    ) {
      return true;
    }
    // Single-hostname lab/intranet server (e.g. http://ollama-server:11434/v1)
    return /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/i.test(host);
  };

  const validateUrlField = (raw: string, allowLocalHttp: boolean, label: string): string | null => {
    const s = raw.trim();
    if (!s) return null;
    try {
      const parsed = new URL(s);
      if (parsed.protocol === 'https:' && parsed.hostname) return null;
      if (allowLocalHttp && parsed.protocol === 'http:' && isLocalOrPrivateLanHost(parsed.hostname)) {
        return null;
      }
    } catch {
      // fall through to localized error below
    }
    return allowLocalHttp
      ? t(
          `${label} 必须使用 https://（或本机/局域网内网 http://，如 localhost / 192.168.x.x / 10.x.x.x / 172.16-31.x.x / .local）`,
          `${label} must use https:// (or local/LAN http:// such as localhost, 192.168.x.x, 10.x.x.x, 172.16-31.x.x, or .local)`,
        )
      : t(`${label} 必须以 https:// 开头`, `${label} must start with https://`);
  };

  const applyPartialPatch = async (patch: Record<string, unknown>, successMsg: string): Promise<boolean> => {
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const updated = await studioApi.patchSettings(patch);
      setData(updated);
      setDraft((prev) =>
        prev
          ? {
              ...prev,
              hf_token_set: updated.settings.hf_token_set,
              hf_token_masked: updated.settings.hf_token_masked,
              vlm_api_key_set: updated.settings.vlm_api_key_set,
              vlm_api_key_masked: updated.settings.vlm_api_key_masked,
            }
          : updated.settings,
      );
      onSettingsSaved(updated);
      setNotice(successMsg);
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : t('保存失败', 'Failed to save settings'));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const handleSave = async (): Promise<boolean> => {
    if (!draft) return false;
    const parsedMinFrames = Number(minFramesInput);
    if (!minFramesInput.trim() || !Number.isInteger(parsedMinFrames) || parsedMinFrames < 1 || parsedMinFrames > 1000) {
      setError(t('默认最短帧保护必须是 1 到 1000 之间的整数', 'Default min frames must be an integer between 1 and 1000'));
      return false;
    }
    const hfErr = validateUrlField(draft.hf_endpoint || '', false, 'HF_ENDPOINT');
    if (hfErr) {
      setError(hfErr);
      return false;
    }
    const vlmErr = validateUrlField(draft.vlm_base_url || '', true, 'VLM Base URL');
    if (vlmErr) {
      setError(vlmErr);
      return false;
    }
    if (customRulesInputError) {
      setError(customRulesInputError);
      return false;
    }
    const cleanedCustomRules = sanitizeCustomRulesForSave(draft.custom_rules);
    const rulesErr = validateCustomRulesDraft(cleanedCustomRules, t);
    if (rulesErr) {
      setError(rulesErr);
      return false;
    }
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const base = data?.settings;
      const payload: Record<string, unknown> = {
        accel_mode: draft.accel_mode,
        video_preset: draft.video_preset,
        video_crf: draft.video_crf,
        inspect_profile: draft.inspect_profile,
        robot_profile: draft.robot_profile || 'auto',
        default_min_frames: parsedMinFrames,
        idle_trim_sensitivity: draft.idle_trim_sensitivity,
        default_ui_mode: draft.default_ui_mode,
        auto_save_html_report: draft.auto_save_html_report,
        auto_open_export_folder: draft.auto_open_export_folder,
        ...(cleanedCustomRules ? { custom_rules: cleanedCustomRules } : {}),
        ...(browseEnabled || draft.default_export_dir !== (base?.default_export_dir ?? '')
          ? { default_export_dir: draft.default_export_dir }
          : {}),
        ...(browseEnabled || draft.hf_endpoint.trim() !== (base?.hf_endpoint ?? '').trim()
          ? { hf_endpoint: draft.hf_endpoint.trim() }
          : {}),
        ...(browseEnabled || Boolean(draft.vlm_enabled) !== Boolean(base?.vlm_enabled)
          ? { vlm_enabled: Boolean(draft.vlm_enabled) }
          : {}),
        ...(browseEnabled || (draft.vlm_base_url || '').trim() !== (base?.vlm_base_url ?? '').trim()
          ? { vlm_base_url: (draft.vlm_base_url || '').trim() }
          : {}),
        ...(browseEnabled || (draft.vlm_model || '').trim() !== (base?.vlm_model ?? '').trim()
          ? { vlm_model: (draft.vlm_model || '').trim() }
          : {}),
        ...(hfTokenInput.trim() ? { hf_token: hfTokenInput.trim() } : {}),
        ...(vlmKeyInput.trim() ? { vlm_api_key: vlmKeyInput.trim() } : {}),
      };
      const updated = await studioApi.patchSettings(payload);
      setData(updated);
      setDraft(updated.settings);
      setMinFramesInput(String(updated.settings.default_min_frames ?? 16));
      setHfTokenInput('');
      setVlmKeyInput('');
      onSettingsSaved(updated);
      setNotice(t('设置已保存并生效', 'Settings saved'));
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : t('保存失败', 'Failed to save settings'));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const handleClearCache = async () => {
    setClearing(true);
    setError('');
    setNotice('');
    try {
      const res = await studioApi.clearCache();
      setData((prev) => (prev ? { ...prev, cache: res.cache } : prev));
      setNotice(
        t(
          `已清理临时缓存，释放 ${res.freed_mb} MB（已导出数据集与筛选配方不受影响）`,
          `Cleared cache (${res.freed_mb} MB freed; exports & recipes preserved)`,
        ),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : t('清理失败', 'Cache clear failed'));
    } finally {
      setClearing(false);
    }
  };

  const handleCreateDesktopShortcut = async () => {
    if (creatingShortcut) return;
    setCreatingShortcut(true);
    setShortcutFeedback(null);
    try {
      const res = await studioApi.createDesktopShortcut();
      setShortcutFeedback({
        ok: true,
        text: t(`已在电脑桌面生成启动图标：${res.shortcut_path}`, `Desktop launcher created at ${res.shortcut_path}`),
      });
    } catch (err) {
      setShortcutFeedback({
        ok: false,
        text: err instanceof Error ? err.message : t('生成桌面图标失败', 'Failed to create desktop shortcut'),
      });
    } finally {
      setCreatingShortcut(false);
    }
  };

  const handleTestVlm = async () => {
    if (!draft) return;
    const baseUrl = (draft.vlm_base_url || '').trim();
    const model = (draft.vlm_model || '').trim();
    if (!baseUrl || !model) {
      setError(t('请先填写 VLM 接口地址和模型名称', 'Enter VLM Base URL and model name first'));
      return;
    }
    const vlmErr = validateUrlField(baseUrl, true, 'VLM Base URL');
    if (vlmErr) {
      setError(vlmErr);
      return;
    }
    setTestingVlm(true);
    setError('');
    setNotice('');
    try {
      const vlmPatch: Record<string, unknown> = {
        vlm_enabled: Boolean(draft.vlm_enabled),
        vlm_base_url: baseUrl,
        vlm_model: model,
        ...(vlmKeyInput.trim() ? { vlm_api_key: vlmKeyInput.trim() } : {}),
      };
      const updated = await studioApi.patchSettings(vlmPatch);
      setData(updated);
      setDraft((prev) =>
        prev
          ? {
              ...prev,
              vlm_enabled: updated.settings.vlm_enabled,
              vlm_base_url: updated.settings.vlm_base_url,
              vlm_model: updated.settings.vlm_model,
              vlm_api_key_set: updated.settings.vlm_api_key_set,
              vlm_api_key_masked: updated.settings.vlm_api_key_masked,
            }
          : updated.settings,
      );
      setVlmKeyInput('');
      onSettingsSaved(updated, { silent: true });
      const res = await studioApi.testVlm();
      setNotice(t(`VLM 连通成功！模型 ${res.model} · 延迟 ${res.latency_ms} ms`, `VLM connected (${res.model} · ${res.latency_ms} ms)`));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('VLM 连通测试失败', 'VLM connection test failed'));
    } finally {
      setTestingVlm(false);
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-3xl max-h-[88vh] overflow-hidden flex flex-col p-0">
          <DialogHeader className="border-b border-[var(--border-subtle)] px-5 py-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2 pr-6">
              <DialogTitle className="flex items-center gap-2 text-base">
                <Zap className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
                <span>{t('RoboData Studio 全局设置', 'RoboData Studio Settings')}</span>
              </DialogTitle>
              <DialogDescription className="sr-only">
                {t('配置硬件加速引擎、默认导出目录、自定义质检规矩与外部 VLM 模型', 'Configure hardware acceleration, default export root, custom QC rules, and VLM integration')}
              </DialogDescription>
              <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5">
                <button
                  type="button"
                  data-testid="settings-tab-general"
                  onClick={() => setTab('general')}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors cursor-pointer',
                    tab === 'general'
                      ? 'bg-indigo-600 text-white dark:bg-indigo-500'
                      : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                  )}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>{t('常用设置', 'General')}</span>
                </button>
                <button
                  type="button"
                  data-testid="settings-tab-custom-rules"
                  onClick={() => setTab('custom_rules')}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors cursor-pointer',
                    tab === 'custom_rules'
                      ? 'bg-indigo-600 text-white dark:bg-indigo-500'
                      : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                  )}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{t('自定义规矩', 'Custom Rules')}</span>
                </button>
                <button
                  type="button"
                  data-testid="settings-tab-advanced"
                  onClick={() => setTab('advanced')}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors cursor-pointer',
                    tab === 'advanced'
                      ? 'bg-indigo-600 text-white dark:bg-indigo-500'
                      : 'text-[var(--fg-secondary)] hover:text-[var(--fg-primary)]',
                  )}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" />
                  <span>{t('高级与集成', 'Advanced & Integrations')}</span>
                </button>
              </div>
            </div>
          </DialogHeader>

          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            {loading ? (
              <div className="flex items-center justify-center py-16 text-xs text-[var(--fg-muted)] gap-2">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>{t('正在探测本机硬件与设置…', 'Probing local hardware & settings…')}</span>
              </div>
            ) : !draft ? (
              <div
                role="alert"
                className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3.5 py-3 text-xs text-[var(--danger)]"
              >
                {error || t('加载设置失败，请检查后端服务状态后重试', 'Failed to load settings. Check backend status and retry.')}
              </div>
            ) : (
              <>
                {tab === 'general' ? (
                  <SettingsGeneralTab
                    draft={draft}
                    setDraft={setDraft}
                    hw={data?.hardware}
                    robotProfiles={robotProfiles}
                    minFramesInput={minFramesInput}
                    setMinFramesInput={setMinFramesInput}
                    browseEnabled={browseEnabled}
                    onOpenBrowse={() => setBrowseOpen(true)}
                    theme={theme}
                    onToggleTheme={onToggleTheme}
                    creatingShortcut={creatingShortcut}
                    shortcutFeedback={shortcutFeedback}
                    onCreateDesktopShortcut={handleCreateDesktopShortcut}
                  />
                ) : tab === 'custom_rules' ? (
                  <SettingsCustomRulesTab
                    draft={draft}
                    setDraft={setDraft}
                    featureNames={featureNames}
                    onInputValidationChange={setCustomRulesInputError}
                    onNotice={(m) => {
                      setError('');
                      setNotice(m);
                    }}
                    onError={(m) => {
                      setNotice('');
                      setError(m);
                    }}
                  />
                ) : (
                  <SettingsAdvancedTab
                    draft={draft}
                    setDraft={setDraft}
                    cache={data?.cache}
                    hfTokenInput={hfTokenInput}
                    setHfTokenInput={setHfTokenInput}
                    vlmKeyInput={vlmKeyInput}
                    setVlmKeyInput={setVlmKeyInput}
                    saving={saving}
                    clearing={clearing}
                    testingVlm={testingVlm}
                    onApplyPartialPatch={applyPartialPatch}
                    onClearCache={handleClearCache}
                    onTestVlm={handleTestVlm}
                  />
                )}

                {error && (
                  <div className="rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
                    {error}
                  </div>
                )}
                {notice && (
                  <div className="rounded-md border border-emerald-500/35 bg-[var(--ok-soft)] px-3 py-2 text-xs text-[var(--ok)]">
                    {notice}
                  </div>
                )}
              </>
            )}
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-[var(--border-subtle)] px-5 py-3 bg-[var(--bg-panel)]">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              {t('关闭', 'Close')}
            </Button>
            <Button type="button" variant="default" size="sm" disabled={saving || testingVlm || clearing || !draft} onClick={() => void handleSave()}>
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
              <span>{t('保存设置', 'Save Settings')}</span>
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <DirectoryBrowserModal
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        mode="output_dir"
        initialPath={draft?.default_export_dir || draft?.effective_export_root || ''}
        title={t('选择默认导出根目录', 'Select Default Export Root')}
        onSelect={(selected) => setDraft((prev) => (prev ? { ...prev, default_export_dir: selected } : prev))}
      />
    </>
  );
}
