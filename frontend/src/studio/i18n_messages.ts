import type { StudioLang } from './i18n';
import { getPlainRuleLabel } from './qualityRules';
import type { StudioIssue } from './types';

const CJK_RE = /[\u4e00-\u9fff]/;

const INLINE_TAG_MAP: Array<[RegExp, string]> = [
  [/关节单帧毛刺|单帧信号毛刺与突变|单帧信号毛刺|单帧毛刺|单帧飞点/g, 'Single-frame spike'],
  [/相机黑屏或画面卡死|黑屏与冻帧|黑屏或冻帧/g, 'Camera blackout / freeze'],
  [/相机黑屏|黑屏/g, 'Camera blackout'],
  [/画面卡死|冻帧/g, 'Frozen camera frame'],
  [/首尾超长静止死区|首尾静止死区|首尾发呆死区|首尾发呆|头尾发呆/g, 'Head/tail idle dead-zone'],
  [/遥操作高频手抖|动作高频抖动|高频手抖|高频抖动|动作抖动/g, 'High-frequency action jerk'],
  [/夹爪反复抽搐|夹爪反复犹豫|夹爪抽搐|夹爪犹豫/g, 'Gripper hesitation chatter'],
  [/死锁不动|机械臂全程没动|全程静止/g, 'Frozen / static teleop'],
  [/状态-动作控制滞后|控制滞后/g, 'State-action control lag'],
  [/马达跟随延迟|跟随延迟/g, 'Follower servo delay'],
  [/跟踪卡停|机械臂卡停/g, 'Command tracking stall'],
  [/关节限位饱和或超速|关节限位饱和|限位饱和/g, 'Joint limit saturation'],
  [/角速度超限|速度超限|超速/g, 'Velocity limit exceeded'],
  [/画面运动模糊或失焦|运动模糊|模糊失焦|画面模糊/g, 'Motion blur / defocus'],
  [/画面严重过曝或欠曝|过曝或欠曝|严重过曝|严重欠曝|过曝|欠曝/g, 'Over/under-exposure'],
  [/镜头遮挡或光照骤变|镜头遮挡|光照骤变|遮挡或闪爆/g, 'Camera occlusion / flash'],
  [/视频与表格帧数不一致|帧数不一致|帧数不匹配|尾部截断/g, 'Frame count mismatch'],
  [/时间戳倒退或乱序|时间戳倒退|时间戳乱序|非单调/g, 'Non-monotonic timestamps'],
  [/采集画面明显卡顿掉帧|采样间隔抖动|跳帧|掉帧/g, 'Sampling interval drop / jitter'],
];

function translateTagInner(raw: string): string {
  let s = raw.trim();
  for (const [re, rep] of INLINE_TAG_MAP) {
    s = s.replace(re, rep);
  }
  s = s.replace(/[，、]/g, ', ').replace(/；/g, '; ');
  return s;
}

const TEXT_PATTERNS: Array<[RegExp, (...args: string[]) => string]> = [
  [/^#\s*当前未标记整条剔除的轨迹.*$/, () => '# No whole-episode drops marked yet'],
  [
    /^([\w.[\]]+)\s*在第\s*(\d+)\s*帧(?:发生)?(?:单帧)?(?:信号)?(?:毛刺|突变|飞点)(?:[（(]([^）)]+)[）)])?.*$/,
    (_m, col, frame, extra) => `${col} spiked at frame ${frame}${extra && !CJK_RE.test(extra) ? ` (${extra})` : ''}`,
  ],
  [
    /检测到\s*(\d+)\s*(?:处|个|帧)\s*(?:孤立)?(?:单帧)?(?:信号)?(?:毛刺|突变|飞点)(?:.*?第\s*(\d+)\s*帧)?.*$/,
    (_m, count, frame) => `Detected ${count} single-frame signal spike(s)${frame ? ` (first at frame ${frame})` : ''}`,
  ],
  [
    /首尾(?:静止)?(?:死区|发呆).*?([\d.]+)%.*?建议裁剪(?:范围|至)?\s*\[(\d+)\s*[,–-]\s*(\d+)\].*$/,
    (_m, pct, a, b) => `Head/tail idle dead-zone covers ${pct}%; suggested trim [${a}, ${b}]`,
  ],
  [
    /^建议裁剪(?:范围|至)?\s*\[(\d+)\s*[,–-]\s*(\d+)\].*$/,
    (_m, a, b) => `Suggested trim range [${a}, ${b}]`,
  ],
  [
    /开头静止\s*(\d+)\s*帧.*?结尾静止\s*(\d+)\s*帧(?:.*?\[(\d+)\s*[,–-]\s*(\d+)\])?.*$/,
    (_m, h, tl, a, b) =>
      `Head idle ${h}f, tail idle ${tl}f${a && b ? `; suggested trim [${a}, ${b}]` : ''}`,
  ],
  [
    /.*Jerk\s*(?:指数)?\s*[=:：]?\s*([\d.]+).*?(?:反转率|方向反转)\s*[=:：]?\s*([\d.]+)%?.*$/i,
    (_m, jerk, rev) => `High-frequency action jitter (jerk index ${jerk}, reversal rate ${rev}%)`,
  ],
  [
    /.*夹爪.*?(?:开合|反转|切换|抽搐|犹豫)\s*(\d+)\s*次.*$/,
    (_m, cnt) => `Gripper hesitation chatter detected (${cnt} reversals)`,
  ],
  [
    /.*(?:固有|正常体质).*?~?(-?\d+)\s*帧(?:[（(]~?([\d.]+)\s*ms[）)])?.*(?:延迟|滞后).*$/,
    (_m, frames, ms) =>
      `Inherent ~${Math.abs(Number(frames))}-frame${ms ? ` (~${ms} ms)` : ''} follower servo delay (hardware characteristic, no score penalty)`,
  ],
  [
    /.*(?:状态滞后(?:于)?动作|控制滞后|动作领先状态)\s*~?(-?\d+)\s*帧(?:[（(]~?([\d.]+)\s*ms[）)])?.*$/,
    (_m, frames, ms) => `State lags action by ${Math.abs(Number(frames))} frame(s)${ms ? ` (~${ms} ms)` : ''}`,
  ],
  [
    /^([\w./-]+)\s*[:：]\s*(?:图像流|视频(?:流)?)\s*(\d+)\s*帧\s*(?:[<>!=]+|与)\s*(?:表格|数据表)\s*(\d+)\s*(?:行|帧).*$/,
    (_m, cam, vf, tf) => `${cam}: camera stream has ${vf} frames vs ${tf} tabular rows`,
  ],
  [
    /.*(?:视频|图像流)\s*(?:帧数)?\s*[（(]?(\d+)[）)]?\s*帧?.*?(?:表格|数据表|行数)\s*[（(]?(\d+)[）)]?\s*(?:行|帧)?.*$/,
    (_m, vf, tf) => `Video stream frame count (${vf}) does not match tabular rows (${tf})`,
  ],
  [
    /.*黑屏.*?(\d+)\s*(?:个)?(?:抽检)?帧.*$/,
    (_m, cnt) => `Camera blackout detected across ${cnt} sampled frame(s)`,
  ],
  [
    /.*(?:画面卡死|连续静止|冻帧).*?(\d+)\s*(?:段|帧).*$/,
    (_m, cnt) => `Frozen camera frames detected (${cnt} run(s))`,
  ],
  [
    /.*时长\s*([\d.]+)\s*s?\s*(?:短于|小于|<)\s*(?:最短|下限)[^\d]*([\d.]+)\s*s?.*$/,
    (_m, actual, minV) => `Episode duration ${actual}s is below custom minimum ${minV}s`,
  ],
  [
    /.*时长\s*([\d.]+)\s*s?\s*(?:超过|长于|大于|>)\s*(?:最长|上限)[^\d]*([\d.]+)\s*s?.*$/,
    (_m, actual, maxV) => `Episode duration ${actual}s exceeds custom maximum ${maxV}s`,
  ],
  [
    /.*帧数\s*(\d+)\s*(?:少于|小于|<)\s*(?:最少|下限)[^\d]*(\d+).*$/,
    (_m, actual, minV) => `Frame count ${actual} is below custom minimum ${minV}`,
  ],
  [
    /.*帧数\s*(\d+)\s*(?:超过|多于|大于|>)\s*(?:最多|上限)[^\d]*(\d+).*$/,
    (_m, actual, maxV) => `Frame count ${actual} exceeds custom maximum ${maxV}`,
  ],
  [
    /.*缺少(?:必含|必需)?(?:摄像头|相机)\s*[:：]\s*(.+)$/,
    (_m, cams) => `Missing required camera(s): ${cams.trim()}`,
  ],
  [
    /^检测到跨源集视频\s*time_base.*$/,
    () => 'Detected heterogeneous video time_base/codec across sources; safe sharded mode avoids timestamp drift.',
  ],
  [
    /.*(?:零方差|常数通道|标准差为\s*0).*[:：]?\s*([\w.,\s[\]-]*).*$/,
    (_m, ch) => `Zero-variance constant channel(s) detected${ch.trim() ? `: ${ch.trim()}` : ''}`,
  ],
  [
    /^已将进度保存.*(?:\.robodata_recipe\.json|数据目录).*$/,
    () => 'Saved progress sidecar (.robodata_recipe.json) next to dataset folder',
  ],
  [
    /.*只读.*(?:回退|转为).*下载.*$/,
    () => 'Source folder is read-only; downloaded progress JSON file instead',
  ],
  [/^\(未命名任务\)$/, () => '(Unnamed task)'],
  [/^其他\s*(\d+)\s*个任务$/, (_m, cnt) => `Other ${cnt} task(s)`],
  [/.*导出目标目录不能与原始数据集相同.*$/, () => 'Export target folder cannot be the same as or inside the source dataset'],
  [/.*导出目录非空.*$/, () => 'Export target directory is not empty; please choose a clean output folder'],
  [/.*所有轨迹均已被剔除或短于最短帧数阈值.*$/, () => 'All episodes were dropped or shorter than the minimum frame threshold'],
  [/^(?:目标)?(?:路径|目录|文件)不存在[:：]?\s*(.*)$/, (_m, p) => `Path does not exist${p ? `: ${p}` : ''}`],
  [/.*桌面生命周期接口.*$/, () => 'Desktop lifecycle endpoints are restricted to local loopback origin'],
  [/.*(?:远程|非本机).*(?:目录浏览|浏览已禁用|已关闭|禁止).*$/, () => 'Server filesystem access and disk export are disabled on remote hosts (pass --allow-remote-browse on trusted LANs)'],
  [/.*会话(?:不存在|已过期|已失效).*$/, () => 'Session not found or expired; please reopen the dataset'],
  [/.*未识别到受?支持的数据集.*$/, () => 'No supported robotics dataset format found at this path'],
];

export function translateBackendText(text: string, lang: StudioLang): string {
  if (lang !== 'en' || !text || !CJK_RE.test(text)) return text;

  let out = text.replace(
    /[\[【（(]\s*(故障|提示|异常|警告)\s*[:：]\s*([^\]】）)]+)[\]】）)]/g,
    (_full, kind: string, inner: string) => {
      const prefix = kind === '提示' ? 'Hint' : kind === '警告' ? 'Warning' : 'Fault';
      return `[${prefix}: ${translateTagInner(inner)}]`;
    },
  );
  if (!CJK_RE.test(out)) return out;

  for (const [re, builder] of TEXT_PATTERNS) {
    if (re.test(out)) {
      const candidate = out.replace(re, builder);
      if (!CJK_RE.test(candidate)) return candidate;
    }
  }

  // Exact plain-rule Chinese label fallback
  const trimmed = out.trim();
  const tagTranslated = translateTagInner(trimmed);
  if (!CJK_RE.test(tagTranslated)) return tagTranslated;

  return out;
}

function numOr(val: unknown): number | null {
  return typeof val === 'number' && Number.isFinite(val) ? val : null;
}

function strOr(val: unknown): string | null {
  return typeof val === 'string' && val.trim() ? val.trim() : null;
}

export function translateIssueMessage(issue: StudioIssue, lang: StudioLang): string {
  if (lang !== 'en' || !issue.message || !CJK_RE.test(issue.message)) {
    return issue.message;
  }

  const direct = translateBackendText(issue.message, 'en');
  if (!CJK_RE.test(direct)) return direct;

  const ev = issue.evidence || {};
  const fSuffix = issue.frame_index != null ? ` at frame ${issue.frame_index}` : '';
  const cam = strOr(ev.camera) ?? strOr(ev.stream);
  const camPrefix = cam ? `${cam}: ` : '';

  switch (issue.rule) {
    case 'required_fields': {
      const missing = Array.isArray(ev.missing) ? ev.missing.join(', ') : strOr(ev.column);
      return missing ? `Missing required data columns: ${missing}` : 'Missing required LeRobot schema columns';
    }
    case 'row_count': {
      const a = numOr(ev.actual_rows) ?? numOr(ev.row_count);
      const e = numOr(ev.expected_rows) ?? numOr(ev.meta_length);
      return a != null && e != null
        ? `Tabular row count (${a}) does not match metadata (${e})`
        : 'Tabular row count mismatches episode metadata';
    }
    case 'episode_identity':
      return `Episode index column mismatches expected episode ID${fSuffix}`;
    case 'frame_index':
      return `Non-contiguous or duplicate frame_index sequence${fSuffix}`;
    case 'timestamp_monotonic':
      return `Non-monotonic or backward timestamp step detected${fSuffix}`;
    case 'timestamp_interval': {
      const dt = numOr(ev.max_dt_ms) ?? (numOr(ev.max_dt) != null ? Number((numOr(ev.max_dt)! * 1000).toFixed(1)) : null);
      return `Sampling interval drift or dropped frames${dt != null ? ` (peak Δt ${dt} ms)` : ''}${fSuffix}`;
    }
    case 'vector_shape':
      return `Inconsistent joint state/action vector dimensions${fSuffix}`;
    case 'numeric_finite': {
      const col = strOr(ev.column);
      return `Non-finite NaN / Inf values detected${col ? ` in ${col}` : ''}${fSuffix}`;
    }
    case 'signal_non_static':
      return 'Joint signals remained static across the entire episode (frozen teleop)';
    case 'signal_step_spike': {
      const col = strOr(ev.column) || 'Signal';
      const dims = Array.isArray(ev.dims) && ev.dims.length > 0 ? `[${ev.dims.join(',')}]` : '';
      return `${col}${dims} exhibited a single-frame step spike${fSuffix}`;
    }
    case 'video_decode':
      return `${camPrefix}Video stream missing or failed to decode`;
    case 'video_frame_count': {
      const vf = numOr(ev.image_frames) ?? numOr(ev.video_frames) ?? numOr(ev.actual_frames);
      const tf = numOr(ev.table_rows) ?? numOr(ev.expected_frames);
      return vf != null && tf != null
        ? `${camPrefix}Stream has ${vf} frames vs ${tf} tabular rows`
        : `${camPrefix}Video frame count does not match tabular rows`;
    }
    case 'video_timestamp_mapping': {
      const drift = numOr(ev.max_drift_s) ?? numOr(ev.drift_s);
      return `${camPrefix}Video PTS timestamp mapping drift${drift != null ? ` (${drift.toFixed(3)}s)` : ''}`;
    }
    case 'head_tail_idle': {
      const ratio = numOr(ev.idle_ratio);
      const tIn = numOr(ev.suggested_trim_in);
      const tOut = numOr(ev.suggested_trim_out);
      const parts = [
        ratio != null ? `Idle dead-zone ${(ratio * 100).toFixed(1)}%` : 'Head/tail idle dead-zone detected',
        tIn != null && tOut != null ? `suggested trim [${tIn}, ${tOut}]` : '',
      ].filter(Boolean);
      return parts.join('; ');
    }
    case 'high_action_jerk': {
      const j = numOr(ev.jerk_index);
      return `High-frequency teleop action jitter detected${j != null ? ` (jerk ${j.toFixed(2)})` : ''}${fSuffix}`;
    }
    case 'gripper_chatter': {
      const rev = numOr(ev.gripper_reversals) ?? numOr(ev.reversals);
      return `Repeated gripper hesitation / toggling${rev != null ? ` (${rev} reversals)` : ''}${fSuffix}`;
    }
    case 'camera_blackout_or_freeze':
      return `${camPrefix}Camera blackout or frozen frame sequence detected${fSuffix}`;
    case 'state_action_lag': {
      const lag = numOr(ev.lag_frames);
      if (issue.severity === 'info') {
        return `Inherent follower servo delay${lag != null ? ` (~${Math.abs(lag)}f)` : ''} (normal hardware characteristic, no score penalty)`;
      }
      return `State-action control tracking lag${lag != null ? ` (${Math.abs(lag)} frames)` : ''}`;
    }
    case 'action_tracking_stall':
      return `Active action commands issued while joint state stalled${fSuffix}`;
    case 'joint_limit_saturation':
      return `Joint position limit saturation or velocity envelope exceeded${fSuffix}`;
    case 'visual_blur':
      return `${camPrefix}Motion blur or camera defocus detected${fSuffix}`;
    case 'visual_exposure':
      return `${camPrefix}Severe over-exposure or under-exposure detected${fSuffix}`;
    case 'visual_occlusion_or_flash':
      return `${camPrefix}Camera lens occlusion or sudden lighting flash detected${fSuffix}`;
    case 'custom_team_rule': {
      const ch = strOr(ev.channel);
      return ch
        ? `Custom team rule bound violated on channel "${ch}"${fSuffix}`
        : `Episode violated active custom team QC rules${fSuffix}`;
    }
    default:
      return `${getPlainRuleLabel(issue.rule, undefined, 'en')}${fSuffix}`;
  }
}
