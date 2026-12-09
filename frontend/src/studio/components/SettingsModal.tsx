import { useEffect, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  Cpu,
  FolderSearch,
  Globe,
  HardDrive,
  Loader2,
  Palette,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Zap,
} from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { studioApi } from '../api';
import { useI18n } from '../i18n';
import type { AccelModeOption, StudioSettings, StudioSettingsResponse } from '../types';
import { DirectoryBrowserModal } from './DirectoryBrowserModal';

type SettingsTab = 'hardware' | 'export' | 'inspect' | 'source' | 'vlm' | 'appearance';

interface SettingsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  theme: 'dark' | 'light';
  browseEnabled?: boolean;
  onToggleTheme: () => void;
  onSettingsSaved: (resp: StudioSettingsResponse) => void;
}

export function SettingsModal({
  open,
  onOpenChange,
  theme,
  browseEnabled = true,
  onToggleTheme,
  onSettingsSaved,
}: SettingsModalProps) {
  const { lang, toggleLang, t } = useI18n();
  const [tab, setTab] = useState<SettingsTab>('hardware');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [data, setData] = useState<StudioSettingsResponse | null>(null);
  const [draft, setDraft] = useState<StudioSettings | null>(null);
  const [hfTokenInput, setHfTokenInput] = useState('');
  const [vlmKeyInput, setVlmKeyInput] = useState('');
  const [testingVlm, setTestingVlm] = useState(false);
  const [minFramesInput, setMinFramesInput] = useState('16');
  const [browseOpen, setBrowseOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setLoading(true);
    setError('');
    setNotice('');
    setHfTokenInput('');
    setVlmKeyInput('');
    studioApi
      .getSettings()
      .then((res) => {
        if (!alive) return;
        setData(res);
        setDraft(res.settings);
        setMinFramesInput(String(res.settings.default_min_frames ?? 16));
      })
      .catch((err) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : 'Failed to load settings');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open]);

  const validateUrlField = (raw: string, allowLocalHttp: boolean, label: string): string | null => {
    const s = raw.trim();
    if (!s) return null;
    if (s.startsWith('https://')) return null;
    if (allowLocalHttp && /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(\/|$)/i.test(s)) return null;
    return allowLocalHttp
      ? t(`${label} 必须使用 https://（或本机 http://127.0.0.1 / http://localhost）`, `${label} must use https:// (or local http://127.0.0.1 / localhost)`)
      : t(`${label} 必须以 https:// 开头`, `${label} must start with https://`);
  };

  const applyPartialPatch = async (patch: Record<string, unknown>, successMsg: string): Promise<boolean> => {
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const updated = await studioApi.patchSettings(patch);
      setData(updated);
      setDraft((prev) => (prev ? { ...prev, ...updated.settings } : updated.settings));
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
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const payload: Record<string, unknown> = {
        accel_mode: draft.accel_mode,
        video_preset: draft.video_preset,
        video_crf: draft.video_crf,
        default_export_dir: draft.default_export_dir,
        inspect_profile: draft.inspect_profile,
        default_min_frames: parsedMinFrames,
        idle_trim_sensitivity: draft.idle_trim_sensitivity,
        hf_endpoint: draft.hf_endpoint.trim(),
        default_ui_mode: draft.default_ui_mode,
        auto_save_html_report: draft.auto_save_html_report,
        auto_open_export_folder: draft.auto_open_export_folder,
        vlm_enabled: Boolean(draft.vlm_enabled),
        vlm_base_url: (draft.vlm_base_url || '').trim(),
        vlm_model: (draft.vlm_model || '').trim(),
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
      setNotice(t(`已清理临时缓存，释放 ${res.freed_mb} MB（已导出数据集与筛选配方不受影响）`, `Cleared cache (${res.freed_mb} MB freed; exports & recipes preserved)`));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('清理失败', 'Cache clear failed'));
    } finally {
      setClearing(false);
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
      setDraft((prev) => (prev ? { ...prev, vlm_enabled: updated.settings.vlm_enabled, vlm_base_url: updated.settings.vlm_base_url, vlm_model: updated.settings.vlm_model, vlm_api_key_set: updated.settings.vlm_api_key_set, vlm_api_key_masked: updated.settings.vlm_api_key_masked } : updated.settings));
      setVlmKeyInput('');
      onSettingsSaved(updated);
      const res = await studioApi.testVlm();
      setNotice(t(`VLM 连通成功！模型 ${res.model} · 延迟 ${res.latency_ms} ms`, `VLM connected (${res.model} · ${res.latency_ms} ms)`));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('VLM 连通测试失败', 'VLM connection test failed'));
    } finally {
      setTestingVlm(false);
    }
  };

  const tabs: Array<{ id: SettingsTab; label: string; icon: typeof Cpu }> = [
    { id: 'hardware', label: t('硬件与加速', 'Hardware & Accel'), icon: Cpu },
    { id: 'export', label: t('导出与存储', 'Export & Storage'), icon: HardDrive },
    { id: 'inspect', label: t('质检默认', 'Inspection'), icon: SlidersHorizontal },
    { id: 'source', label: t('数据源与镜像', 'Hub & Mirror'), icon: Globe },
    { id: 'vlm', label: t('VLM AI 助手', 'VLM Assistant'), icon: Bot },
    { id: 'appearance', label: t('外观与联动', 'Appearance'), icon: Palette },
  ];

  const hw = data?.hardware;
  const accelOptions: Array<{
    id: AccelModeOption;
    title: string;
    desc: string;
    disabled?: boolean;
  }> = [
    {
      id: 'auto',
      title: t('自动自适应（推荐）', 'Auto Adaptive (Recommended)'),
      desc: t('按本机核数、内存、显卡与数据量自动择优，异常无缝回退', 'Auto-picks GPU/multiprocess/threads with safe fallback'),
    },
    {
      id: 'gpu',
      title: t('优先 GPU 硬件编码', 'Prefer GPU Hardware Encode'),
      desc: hw?.gpu_available
        ? t(`优先使用 ${hw.gpu_codec} 硬件加速，撞会话上限时单路自动回退 CPU`, `Prefer ${hw.gpu_codec}; single-stream fallback on limit`)
        : t(hw?.gpu_reason_zh || '当前未检测到可用 NVIDIA NVENC / Apple VideoToolbox', hw?.gpu_reason_en || 'No usable GPU encoder detected'),
      disabled: Boolean(hw && !hw.gpu_available),
    },
    {
      id: 'cpu_mp',
      title: t('强制 CPU 多进程并行', 'Force CPU Multiprocess'),
      desc: t('跳过 GPU，对 ≥2 路压缩 HDF5 相机强制启用多进程绕开 GIL', 'Bypass GPU and run per-camera spawn processes for >=2 cameras'),
    },
    {
      id: 'cpu_compat',
      title: t('纯 CPU 兼容模式', 'CPU Compat Mode'),
      desc: t('单进程多线程 libx264，最低内存占用与最高老设备兼容性', 'Single-process multithread libx264 for lowest RAM & max stability'),
    },
  ];

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-w-3xl max-h-[88vh] overflow-hidden flex flex-col p-0">
          <DialogHeader className="border-b border-[var(--border-subtle)] px-5 py-3.5">
            <DialogTitle className="flex items-center gap-2 text-base">
              <Zap className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
              <span>{t('RoboData Studio 全局设置', 'RoboData Studio Settings')}</span>
            </DialogTitle>
          </DialogHeader>

          <div className="flex flex-1 min-h-[400px] overflow-hidden flex-col sm:flex-row">
            <nav className="flex sm:flex-col gap-1 border-b sm:border-b-0 sm:border-r border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 p-2.5 sm:w-48 overflow-x-auto shrink-0">
              {tabs.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={cn(
                      'flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium whitespace-nowrap cursor-pointer transition-colors',
                      active
                        ? 'bg-indigo-600 text-white dark:bg-indigo-500'
                        : 'text-[var(--fg-secondary)] hover:bg-[var(--bg-panel)] hover:text-[var(--fg-primary)]',
                    )}
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              {loading || !draft ? (
                <div className="flex items-center justify-center py-16 text-xs text-[var(--fg-muted)] gap-2">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>{t('正在探测本机硬件与设置…', 'Probing local hardware & settings…')}</span>
                </div>
              ) : (
                <>
                  {tab === 'hardware' && (
                    <div className="space-y-4">
                      {hw && (
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-2">
                          <div className="flex items-center justify-between text-xs font-semibold text-[var(--fg-primary)]">
                            <span>{t('本机硬件自检', 'Local Hardware Self-Check')}</span>
                            <span className="font-mono text-[10px] text-[var(--fg-muted)]">{hw.os_family.toUpperCase()}</span>
                          </div>
                          <div className="grid grid-cols-3 gap-2 text-xs">
                            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
                              <div className="text-[10px] text-[var(--fg-muted)]">CPU</div>
                              <div className="font-mono font-bold text-[var(--fg-primary)]">{hw.cpu_count} {t('核', 'cores')}</div>
                            </div>
                            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
                              <div className="text-[10px] text-[var(--fg-muted)]">{t('可用内存', 'Free RAM')}</div>
                              <div className="font-mono font-bold text-[var(--fg-primary)]">
                                {hw.available_mem_gb != null ? `${hw.available_mem_gb} GB` : 'N/A'}
                              </div>
                            </div>
                            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2">
                              <div className="text-[10px] text-[var(--fg-muted)]">{t('GPU 硬编', 'GPU Encode')}</div>
                              <div className={cn('font-mono font-bold', hw.gpu_available ? 'text-emerald-600 dark:text-emerald-400' : 'text-[var(--fg-muted)]')}>
                                {hw.gpu_available ? hw.gpu_codec : t('不可用', 'Unavailable')}
                              </div>
                            </div>
                          </div>
                          <div className="text-[11px] text-[var(--fg-secondary)]">
                            {lang === 'en' ? hw.gpu_reason_en : hw.gpu_reason_zh}
                          </div>
                          <div className="text-[11px] text-[var(--fg-muted)]">
                            {lang === 'en' ? hw.multiprocess_reason_en : hw.multiprocess_reason_zh}
                          </div>
                        </div>
                      )}

                      <div className="space-y-2">
                        <div className="text-xs font-semibold text-[var(--fg-primary)]">
                          {t('默认导出加速引擎（导出页可单次临时覆盖）', 'Default Export Acceleration Engine')}
                        </div>
                        <div className="grid grid-cols-1 gap-2">
                          {accelOptions.map((opt) => {
                            const selected = draft.accel_mode === opt.id || (opt.id === 'cpu_compat' && draft.accel_mode === 'compat');
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                disabled={opt.disabled}
                                onClick={() => setDraft({ ...draft, accel_mode: opt.id })}
                                className={cn(
                                  'rounded-lg border p-3 text-left transition-colors',
                                  opt.disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer',
                                  selected
                                    ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-500/15'
                                    : 'border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--border-strong)]',
                                )}
                              >
                                <div className="flex items-center justify-between">
                                  <span className="text-xs font-semibold text-[var(--fg-primary)]">{opt.title}</span>
                                  {selected && <CheckCircle2 className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />}
                                </div>
                                <div className="mt-1 text-[11px] text-[var(--fg-secondary)]">{opt.desc}</div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  )}

                  {tab === 'export' && (
                    <div className="space-y-4 text-xs">
                      <div className="space-y-1.5">
                        <label className="font-semibold text-[var(--fg-primary)]">{t('默认导出根目录', 'Default Export Root')}</label>
                        <div className="flex items-center gap-2">
                          <Input
                            value={draft.default_export_dir}
                            onChange={(e) => setDraft({ ...draft, default_export_dir: e.target.value })}
                            placeholder={draft.effective_export_root || t('留空使用工作区默认目录', 'Leave empty for default exports folder')}
                            className="h-9 text-xs"
                          />
                          <Button type="button" variant="outline" size="sm" disabled={!browseEnabled} onClick={() => setBrowseOpen(true)}>
                            <FolderSearch className="h-3.5 w-3.5" />
                            <span>{t('浏览…', 'Browse…')}</span>
                          </Button>
                        </div>
                        <p className="text-[11px] text-[var(--fg-muted)]">
                          {t('建议设为与原始数据同一磁盘（如 E:\\exports），可避免 C 盘爆满并开启零拷贝硬链接。', 'Pick the same drive as raw data to enable zero-copy hardlinks and keep C: free.')}
                        </p>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div className="space-y-1.5">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('视频编码速度/体积档位', 'H.264 Speed/Size Preset')}</label>
                          <div className="grid grid-cols-3 gap-1.5">
                            {(['ultrafast', 'veryfast', 'fast'] as const).map((p) => (
                              <button
                                key={p}
                                type="button"
                                onClick={() => setDraft({ ...draft, video_preset: p })}
                                className={cn(
                                  'rounded-md border py-1.5 font-mono text-[11px] cursor-pointer',
                                  draft.video_preset === p
                                    ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/20 dark:text-indigo-200 font-semibold'
                                    : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                                )}
                              >
                                {p}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="space-y-1.5">
                          <label className="font-semibold text-[var(--fg-primary)]">
                            {t(`画质 CRF（${draft.video_crf}，越小越清晰）`, `Quality CRF (${draft.video_crf}, lower=sharper)`)}
                          </label>
                          <input
                            type="range"
                            min={18}
                            max={28}
                            value={draft.video_crf}
                            onChange={(e) => setDraft({ ...draft, video_crf: Number(e.target.value) })}
                            className="w-full accent-indigo-600"
                          />
                        </div>
                      </div>

                      {data?.cache && (
                        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-2.5">
                          <div className="flex items-center justify-between">
                            <div>
                              <div className="font-semibold text-[var(--fg-primary)]">
                                {t(`临时索引与运行缓存（共 ${data.cache.total_mb} MB）`, `Ephemeral Cache (${data.cache.total_mb} MB)`)}
                              </div>
                              <div className="font-mono text-[10px] text-[var(--fg-muted)]">{data.cache.cache_root}</div>
                            </div>
                            <Button type="button" variant="outline" size="xs" disabled={clearing} onClick={() => void handleClearCache()}>
                              {clearing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}
                              <span>{t('一键清理', 'Clear Cache')}</span>
                            </Button>
                          </div>
                          <div className="text-[11px] text-emerald-700 dark:text-emerald-400 flex items-center gap-1">
                            <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
                            <span>{t('仅清理临时索引与演示缓存，绝不删除 exports/ 导出成果与全局设置。', 'Only clears temporary indexes; exports/ and settings are never touched.')}</span>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {tab === 'inspect' && (
                    <div className="space-y-4 text-xs">
                      <div className="space-y-1.5">
                        <label className="font-semibold text-[var(--fg-primary)]">{t('质检严苛度预设', 'Inspection Strictness Profile')}</label>
                        <div className="grid grid-cols-3 gap-2">
                          {([
                            { id: 'strict', zh: '严格训练', en: 'Strict' },
                            { id: 'balanced', zh: '均衡（默认）', en: 'Balanced' },
                            { id: 'relaxed', zh: '遥操宽松', en: 'Relaxed' },
                          ] as const).map((item) => (
                            <button
                              key={item.id}
                              type="button"
                              onClick={() => setDraft({ ...draft, inspect_profile: item.id })}
                              className={cn(
                                'rounded-lg border px-3 py-2 font-medium cursor-pointer',
                                draft.inspect_profile === item.id
                                  ? 'border-indigo-500 bg-indigo-50/70 text-indigo-800 dark:bg-indigo-500/20 dark:text-indigo-200'
                                  : 'border-[var(--border-subtle)] bg-[var(--bg-panel)]',
                              )}
                            >
                              {lang === 'en' ? item.en : item.zh}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3">
                        <div className="space-y-1.5">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('默认最短帧保护 (min_frames)', 'Default Min Frames')}</label>
                          <Input
                            type="number"
                            min={1}
                            max={1000}
                            value={minFramesInput}
                            onChange={(e) => {
                              setMinFramesInput(e.target.value);
                              const parsed = Number(e.target.value);
                              if (Number.isFinite(parsed) && parsed >= 1 && parsed <= 1000) {
                                setDraft({ ...draft, default_min_frames: Math.round(parsed) });
                              }
                            }}
                            className="h-9 text-xs"
                          />
                        </div>
                        <div className="space-y-1.5">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('头尾发呆裁剪灵敏度', 'Idle Trim Sensitivity')}</label>
                          <select
                            value={draft.idle_trim_sensitivity}
                            onChange={(e) => setDraft({ ...draft, idle_trim_sensitivity: e.target.value as StudioSettings['idle_trim_sensitivity'] })}
                            className="h-9 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 text-xs text-[var(--fg-primary)]"
                          >
                            <option value="normal">{t('标准（默认）', 'Normal')}</option>
                            <option value="sensitive">{t('灵敏（多裁发呆）', 'Sensitive')}</option>
                            <option value="conservative">{t('保守（少裁边缘）', 'Conservative')}</option>
                          </select>
                        </div>
                      </div>
                      <p className="text-[11px] text-[var(--fg-muted)]">
                        {t('提示：修改「质检严苛度」或「发呆裁剪灵敏度」后，将在下次打开数据集时按新阈值重新评分。', 'Note: Strictness profile and idle sensitivity take effect the next time a dataset is opened.')}
                      </p>
                    </div>
                  )}

                  {tab === 'source' && (
                    <div className="space-y-4 text-xs">
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('HuggingFace 镜像地址 (HF_ENDPOINT)', 'HuggingFace Mirror (HF_ENDPOINT)')}</label>
                          <div className="flex gap-1.5">
                            <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, hf_endpoint: 'https://hf-mirror.com' })}>
                              hf-mirror.com
                            </Button>
                            <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, hf_endpoint: '' })}>
                              {t('恢复官方', 'Official')}
                            </Button>
                          </div>
                        </div>
                        <Input
                          value={draft.hf_endpoint}
                          onChange={(e) => setDraft({ ...draft, hf_endpoint: e.target.value })}
                          placeholder="https://huggingface.co"
                          className="h-9 text-xs"
                        />
                      </div>

                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('HuggingFace 私有仓库令牌 (HF_TOKEN)', 'HuggingFace Token (HF_TOKEN)')}</label>
                          {draft.hf_token_set && (
                            <Button type="button" variant="ghost" size="xs" disabled={saving} onClick={() => void applyPartialPatch({ clear_hf_token: true }, t('已清除本地 HF 令牌', 'Cleared saved HF token'))}>
                              {t('清除已存令牌', 'Clear Token')}
                            </Button>
                          )}
                        </div>
                        <Input
                          type="password"
                          value={hfTokenInput}
                          onChange={(e) => setHfTokenInput(e.target.value)}
                          placeholder={
                            draft.hf_token_set
                              ? t(`已配置：${draft.hf_token_masked}（留空保持不变）`, `Configured: ${draft.hf_token_masked} (leave blank to keep)`)
                              : 'hf_xxxxxxxxxxxxxxxxxxxx'
                          }
                          className="h-9 text-xs"
                        />
                        <p className="text-[11px] text-[var(--fg-muted)]">
                          {t('仅保存在本机用户配置目录，永不写入导出报告或上传至任何第三方服务器。', 'Stored locally only; never written into reports or logs.')}
                        </p>
                      </div>
                    </div>
                  )}

                  {tab === 'vlm' && (
                    <div className="space-y-4 text-xs">
                      <label className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 cursor-pointer">
                        <div>
                          <div className="font-semibold text-[var(--fg-primary)]">{t('启用外部 / 本地 VLM 视觉大模型', 'Enable Pluggable VLM Assistant')}</div>
                          <div className="text-[11px] text-[var(--fg-muted)]">
                            {t('兼容 OpenAI Chat Completions 协议（本地 Ollama / vLLM / Qwen-VL / Gemini）；未启用时自动使用离线运动学启发式降级。', 'OpenAI-compatible REST (Ollama, vLLM, Qwen-VL, Gemini). Falls back cleanly to offline heuristics when disabled.')}
                          </div>
                        </div>
                        <input
                          type="checkbox"
                          checked={Boolean(draft.vlm_enabled)}
                          onChange={(e) => setDraft({ ...draft, vlm_enabled: e.target.checked })}
                          className="accent-indigo-600 ml-3"
                        />
                      </label>

                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('OpenAI 兼容接口地址 (Base URL)', 'OpenAI-Compatible Base URL')}</label>
                          <div className="flex gap-1">
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'http://127.0.0.1:11434/v1', vlm_model: 'qwen2.5vl' })}
                            >
                              Ollama 本地
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', vlm_model: 'qwen-vl-max' })}
                            >
                              Qwen-VL
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', vlm_model: 'gemini-2.5-flash' })}
                            >
                              Gemini
                            </Button>
                          </div>
                        </div>
                        <Input
                          value={draft.vlm_base_url || ''}
                          onChange={(e) => setDraft({ ...draft, vlm_base_url: e.target.value })}
                          placeholder="http://127.0.0.1:11434/v1 或 https://api.openai.com/v1"
                          className="h-9 text-xs"
                        />
                      </div>

                      <div className="grid grid-cols-2 gap-3">
                        <div className="space-y-1.5">
                          <label className="font-semibold text-[var(--fg-primary)]">{t('模型名称 (Model)', 'Model Name')}</label>
                          <Input
                            value={draft.vlm_model || ''}
                            onChange={(e) => setDraft({ ...draft, vlm_model: e.target.value })}
                            placeholder="qwen2.5vl / gemini-2.5-flash"
                            className="h-9 text-xs"
                          />
                        </div>
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between">
                            <label className="font-semibold text-[var(--fg-primary)]">{t('API 密钥（本地可留空）', 'API Key (optional for local)')}</label>
                            {draft.vlm_api_key_set && (
                              <Button type="button" variant="ghost" size="xs" disabled={saving} onClick={() => void applyPartialPatch({ clear_vlm_api_key: true }, t('已清除本地 VLM 密钥', 'Cleared saved VLM API key'))}>
                                {t('清除', 'Clear')}
                              </Button>
                            )}
                          </div>
                          <Input
                            type="password"
                            value={vlmKeyInput}
                            onChange={(e) => setVlmKeyInput(e.target.value)}
                            placeholder={
                              draft.vlm_api_key_set
                                ? t(`已配置：${draft.vlm_api_key_masked}`, `Configured: ${draft.vlm_api_key_masked}`)
                                : 'sk-...'
                            }
                            className="h-9 text-xs"
                          />
                        </div>
                      </div>

                      <div className="flex justify-end">
                        <Button type="button" variant="outline" size="xs" disabled={saving || testingVlm || !draft.vlm_base_url?.trim() || !draft.vlm_model?.trim()} onClick={() => void handleTestVlm()}>
                          {testingVlm ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
                          <span>{t('保存并测试 VLM 连通性', 'Save & Test Connection')}</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {tab === 'appearance' && (
                    <div className="space-y-4 text-xs">
                      <div className="grid grid-cols-2 gap-3">
                        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 flex items-center justify-between">
                          <span className="font-medium text-[var(--fg-primary)]">{t('界面语言', 'Language')}</span>
                          <Button type="button" variant="outline" size="xs" onClick={toggleLang}>
                            {lang === 'zh' ? '中文 → EN' : 'EN → 中文'}
                          </Button>
                        </div>
                        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 flex items-center justify-between">
                          <span className="font-medium text-[var(--fg-primary)]">{t('界面主题', 'Theme')}</span>
                          <Button type="button" variant="outline" size="xs" onClick={onToggleTheme}>
                            {theme === 'dark' ? t('深色 → 浅色', 'Dark → Light') : t('浅色 → 深色', 'Light → Dark')}
                          </Button>
                        </div>
                      </div>

                      <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 flex items-center justify-between gap-3">
                        <span className="font-medium text-[var(--fg-primary)]">{t('启动默认工作区模式', 'Default Startup Workspace Mode')}</span>
                        <div className="flex gap-1.5">
                          <Button
                            type="button"
                            variant={draft.default_ui_mode === 'simple' ? 'default' : 'outline'}
                            size="xs"
                            onClick={() => setDraft({ ...draft, default_ui_mode: 'simple' })}
                          >
                            {t('引导模式', 'Guided')}
                          </Button>
                          <Button
                            type="button"
                            variant={draft.default_ui_mode === 'pro' ? 'default' : 'outline'}
                            size="xs"
                            onClick={() => setDraft({ ...draft, default_ui_mode: 'pro' })}
                          >
                            {t('专家模式', 'Pro')}
                          </Button>
                        </div>
                      </div>

                      <div className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                        <label className="flex items-center justify-between cursor-pointer">
                          <span className="font-medium text-[var(--fg-primary)]">
                            {t('导出时自动保存 QUALITY_REPORT.html 到输出目录', 'Auto-save QUALITY_REPORT.html into export directory')}
                          </span>
                          <input
                            type="checkbox"
                            checked={draft.auto_save_html_report}
                            onChange={(e) => setDraft({ ...draft, auto_save_html_report: e.target.checked })}
                            className="accent-indigo-600"
                          />
                        </label>
                        <label className="flex items-center justify-between cursor-pointer">
                          <span className="font-medium text-[var(--fg-primary)]">
                            {t('导出完成后自动在文件管理器中打开输出目录', 'Auto-open output folder in Explorer/Finder after export')}
                          </span>
                          <input
                            type="checkbox"
                            checked={draft.auto_open_export_folder}
                            onChange={(e) => setDraft({ ...draft, auto_open_export_folder: e.target.checked })}
                            className="accent-indigo-600"
                          />
                        </label>
                      </div>

                      <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-1">
                        <div className="font-semibold text-[var(--fg-primary)]">{t('专家模式常用快捷键速查', 'Pro Mode Keyboard Shortcuts')}</div>
                        <div className="grid grid-cols-2 gap-1 font-mono text-[11px] text-[var(--fg-secondary)]">
                          <span>Space · {t('播放 / 暂停', 'Play / Pause')}</span>
                          <span>← / → · {t('逐帧微调', 'Step frame')}</span>
                          <span>[ / ] · {t('设裁剪起点 / 终点', 'Set trim In / Out')}</span>
                          <span>X / K · {t('剔除 / 保留轨迹', 'Drop / Keep episode')}</span>
                          <span>↑ / ↓ (W / S) · {t('切换上下轨迹', 'Prev / Next episode')}</span>
                          <span>Ctrl+Z · {t('撤销上一步', 'Undo')}</span>
                        </div>
                      </div>
                    </div>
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
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-[var(--border-subtle)] px-5 py-3 bg-[var(--bg-panel)]">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              {t('关闭', 'Close')}
            </Button>
            <Button type="button" variant="default" size="sm" disabled={saving || !draft} onClick={() => void handleSave()}>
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
