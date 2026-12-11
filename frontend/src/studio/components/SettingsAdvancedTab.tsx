import { Loader2, ShieldCheck, Trash2, Zap } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { useI18n } from '../i18n';
import type { CacheUsageSummary, StudioSettings } from '../types';

interface SettingsAdvancedTabProps {
  draft: StudioSettings;
  setDraft: (next: StudioSettings) => void;
  cache?: CacheUsageSummary;
  hfTokenInput: string;
  setHfTokenInput: (v: string) => void;
  vlmKeyInput: string;
  setVlmKeyInput: (v: string) => void;
  saving: boolean;
  clearing: boolean;
  testingVlm: boolean;
  onApplyPartialPatch: (patch: Record<string, unknown>, successMsg: string) => Promise<boolean>;
  onClearCache: () => Promise<void>;
  onTestVlm: () => Promise<void>;
}

export function SettingsAdvancedTab({
  draft,
  setDraft,
  cache,
  hfTokenInput,
  setHfTokenInput,
  vlmKeyInput,
  setVlmKeyInput,
  saving,
  clearing,
  testingVlm,
  onApplyPartialPatch,
  onClearCache,
  onTestVlm,
}: SettingsAdvancedTabProps) {
  const { lang, t } = useI18n();

  return (
    <div className="space-y-5 text-xs">
      {/* Inspection & Video Codec */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-3.5">
        <div className="font-semibold text-[var(--fg-primary)]">{t('质检阈值与视频编码参数', 'Inspection & Video Encoding')}</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <label className="font-medium text-[var(--fg-secondary)]">{t('质检严苛度预设', 'Inspection Strictness Profile')}</label>
            <div className="grid grid-cols-3 gap-1.5">
              {([
                { id: 'strict', zh: '严格训练', en: 'Strict' },
                { id: 'balanced', zh: '均衡', en: 'Balanced' },
                { id: 'relaxed', zh: '遥操宽松', en: 'Relaxed' },
              ] as const).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setDraft({ ...draft, inspect_profile: item.id })}
                  className={cn(
                    'rounded-md border py-1.5 font-medium cursor-pointer text-[11px]',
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

          <div className="space-y-1.5">
            <label className="font-medium text-[var(--fg-secondary)]">{t('头尾发呆裁剪灵敏度', 'Idle Trim Sensitivity')}</label>
            <select
              value={draft.idle_trim_sensitivity}
              onChange={(e) => setDraft({ ...draft, idle_trim_sensitivity: e.target.value as StudioSettings['idle_trim_sensitivity'] })}
              className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 text-xs text-[var(--fg-primary)]"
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

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 border-t border-[var(--border-subtle)]">
          <div className="space-y-1.5">
            <label className="font-medium text-[var(--fg-secondary)]">{t('视频编码速度/体积档位', 'H.264 Speed/Size Preset')}</label>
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
            <label className="font-medium text-[var(--fg-secondary)]">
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
      </div>

      {/* VLM AI Assistant */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-3">
        <label className="flex items-center justify-between cursor-pointer">
          <div>
            <div className="font-semibold text-[var(--fg-primary)]">{t('启用外部 / 本地 VLM 视觉大模型', 'Enable Pluggable VLM Assistant')}</div>
            <div className="text-[11px] text-[var(--fg-muted)]">
              {t('兼容 OpenAI 协议（Ollama / vLLM / Qwen-VL / Gemini）；关闭时自动使用离线运动学降级。', 'OpenAI-compatible REST (Ollama, vLLM, Qwen-VL, Gemini). Falls back to offline heuristics when disabled.')}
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
            <label className="font-medium text-[var(--fg-secondary)]">{t('OpenAI 兼容接口地址 (Base URL)', 'OpenAI-Compatible Base URL')}</label>
            <div className="flex gap-1">
              <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'http://127.0.0.1:11434/v1', vlm_model: 'qwen2.5vl' })}>
                {t('Ollama 本地', 'Local Ollama')}
              </Button>
              <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', vlm_model: 'qwen-vl-max' })}>
                Qwen-VL
              </Button>
              <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, vlm_enabled: true, vlm_base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', vlm_model: 'gemini-2.5-flash' })}>
                Gemini
              </Button>
            </div>
          </div>
          <Input
            value={draft.vlm_base_url || ''}
            onChange={(e) => setDraft({ ...draft, vlm_base_url: e.target.value })}
            placeholder={t('http://127.0.0.1:11434/v1 或 https://api.openai.com/v1', 'http://127.0.0.1:11434/v1 or https://api.openai.com/v1')}
            className="h-9 text-xs"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <label className="font-medium text-[var(--fg-secondary)]">{t('模型名称 (Model)', 'Model Name')}</label>
            <Input
              value={draft.vlm_model || ''}
              onChange={(e) => setDraft({ ...draft, vlm_model: e.target.value })}
              placeholder="qwen2.5vl / gemini-2.5-flash"
              className="h-9 text-xs"
            />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="font-medium text-[var(--fg-secondary)]">{t('API 密钥（本地可留空）', 'API Key (optional for local)')}</label>
              {draft.vlm_api_key_set && (
                <Button type="button" variant="ghost" size="xs" disabled={saving} onClick={() => void onApplyPartialPatch({ clear_vlm_api_key: true }, t('已清除本地 VLM 密钥', 'Cleared saved VLM API key'))}>
                  {t('清除', 'Clear')}
                </Button>
              )}
            </div>
            <Input
              type="password"
              value={vlmKeyInput}
              onChange={(e) => setVlmKeyInput(e.target.value)}
              placeholder={draft.vlm_api_key_set ? t(`已配置：${draft.vlm_api_key_masked}`, `Configured: ${draft.vlm_api_key_masked}`) : 'sk-...'}
              className="h-9 text-xs"
            />
          </div>
        </div>

        <div className="flex justify-end">
          <Button type="button" variant="outline" size="xs" disabled={saving || testingVlm || !draft.vlm_base_url?.trim() || !draft.vlm_model?.trim()} onClick={() => void onTestVlm()}>
            {testingVlm ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
            <span>{t('保存并测试 VLM 连通性', 'Save & Test Connection')}</span>
          </Button>
        </div>
      </div>

      {/* HuggingFace Hub & Cache */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-3">
        <div className="font-semibold text-[var(--fg-primary)]">{t('HuggingFace 镜像与凭证', 'HuggingFace Hub & Credentials')}</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="font-medium text-[var(--fg-secondary)]">HF_ENDPOINT</label>
              <div className="flex gap-1">
                <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, hf_endpoint: 'https://hf-mirror.com' })}>
                  hf-mirror.com
                </Button>
                <Button type="button" variant="ghost" size="xs" onClick={() => setDraft({ ...draft, hf_endpoint: '' })}>
                  {t('官方', 'Official')}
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
              <label className="font-medium text-[var(--fg-secondary)]">HF_TOKEN</label>
              {draft.hf_token_set && (
                <Button type="button" variant="ghost" size="xs" disabled={saving} onClick={() => void onApplyPartialPatch({ clear_hf_token: true }, t('已清除本地 HF 令牌', 'Cleared saved HF token'))}>
                  {t('清除已存令牌', 'Clear Token')}
                </Button>
              )}
            </div>
            <Input
              type="password"
              value={hfTokenInput}
              onChange={(e) => setHfTokenInput(e.target.value)}
              placeholder={draft.hf_token_set ? t(`已配置：${draft.hf_token_masked}`, `Configured: ${draft.hf_token_masked}`) : 'hf_xxxxxxxxxxxxxxxxxxxx'}
              className="h-9 text-xs"
            />
          </div>
        </div>
      </div>

      {cache && (
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-2">
          <div className="flex items-center justify-between">
            <div>
              <div className="font-semibold text-[var(--fg-primary)]">
                {t(`临时索引与运行缓存（共 ${cache.total_mb} MB）`, `Ephemeral Cache (${cache.total_mb} MB)`)}
              </div>
              <div className="font-mono text-[10px] text-[var(--fg-muted)]">{cache.cache_root}</div>
            </div>
            <Button type="button" variant="outline" size="xs" disabled={clearing} onClick={() => void onClearCache()}>
              {clearing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}
              <span>{t('一键清理', 'Clear Cache')}</span>
            </Button>
          </div>
          <div className="text-[11px] text-emerald-700 dark:text-emerald-400 flex items-center gap-1">
            <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
            <span>{t('仅清理临时索引与演示缓存，绝不删除 exports/ 导出成果、筛选配方与全局设置。', 'Only clears temporary indexes; exports/, recipes, and settings are never touched.')}</span>
          </div>
        </div>
      )}
    </div>
  );
}
