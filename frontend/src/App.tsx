import { useEffect, useRef, useState } from 'react';
import { Activity, Check, ChevronRight, CircleAlert, RefreshCw } from 'lucide-react';
import { api, isConflict, listenRun } from './api';
import { InspectorPanel } from './components/InspectorPanel';
import { clearDraft, draftKey, getDraft, loadSession, saveSession } from './session';
import type { DraftValues } from './session';
import type { Batch, CameraInspection, EpisodeDetail, JobRecord, RouteKey, RunRecord } from './types';
import { currentArtifactCount, errorMessage, readLocation, routeLabels, setLocation } from './utils/workbench';
import type { ConflictIntent } from './utils/workbench';
import { DeliveryView } from './views/DeliveryView';
import { EpisodesView } from './views/EpisodesView';
import { OverviewView } from './views/OverviewView';
import type { SourceKindOption } from './views/OverviewView';
import { RunsView } from './views/RunsView';

function App() {
  const initial = readLocation();
  // 只初始化一次：避免回放时每帧都读 localStorage。
  const [initialSession] = useState(loadSession);
  const restoredRoute = window.location.search ? initial.route : (initialSession.route ?? initial.route);
  const restoredBatch = initial.batch || initialSession.batchId || '';
  const restoredEpisode = initial.episode ?? initialSession.episodeIndex ?? 0;
  const restoredRunId = initial.run || initialSession.selectedRunId;
  const [route, setRoute] = useState<RouteKey>(restoredRoute);
  const [activeBatchId, setActiveBatchId] = useState(restoredBatch);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [batchErrors, setBatchErrors] = useState<Array<{ batch_id: string; message: string }>>([]);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [selectedRun, setSelectedRun] = useState<RunRecord | null>(null);
  const [runEvents, setRunEvents] = useState<Array<Record<string, unknown>>>([]);
  const [episodeIndex, setEpisodeIndex] = useState(restoredEpisode);
  const [episode, setEpisode] = useState<EpisodeDetail | null>(null);
  const [cameraInfo, setCameraInfo] = useState<Record<string, CameraInspection>>({});
  const [currentFrame, setCurrentFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});
  const activeBatchIdRef = useRef(restoredBatch);
  const refreshSeq = useRef(0);
  const frameRestored = useRef(false);
  const runRestored = useRef(false);
  const contextRef = useRef({ route: restoredRoute, batchId: restoredBatch, episodeIndex: restoredEpisode, currentFrame: 0, selectedRunId: restoredRunId });
  const draftRef = useRef<{ batchId: string; episodeIndex: number; values: DraftValues } | null>(null);
  activeBatchIdRef.current = activeBatchId;
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  // 后端 409 表示「服务端认为这次写是破坏性的」：保留可一键「确认并重试」的出口，
  // 而不是让用户对着一个只能关闭的红条反复点同一个按钮。
  const [conflict, setConflict] = useState<{ message: string; intent: ConflictIntent } | null>(null);

  const showError = (message: string) => { setError(message); setNotice(''); };
  const showNotice = (message: string) => { setNotice(message); setError(''); };
  const [sourceKind, setSourceKind] = useState<SourceKindOption>('aloha');
  const [sourcePath, setSourcePath] = useState('');
  const [batchLabel, setBatchLabel] = useState('ALOHA Coffee · Episode 0–4');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [verifyPath, setVerifyPath] = useState('');
  const [disposition, setDisposition] = useState('keep');
  const [dispositionReason, setDispositionReason] = useState('');
  const [annotationTask, setAnnotationTask] = useState('');
  const [annotationOutcome, setAnnotationOutcome] = useState('uncertain');
  const [annotationTags, setAnnotationTags] = useState('');
  const [annotationNotes, setAnnotationNotes] = useState('');
  const [reviewReason, setReviewReason] = useState('');
  const [focusedCamera, setFocusedCamera] = useState<string | null>(null);
  const [inspectorHidden, setInspectorHidden] = useState(false);

  // 渲染纯性：ref 只在 commit 之后更新；切到别的视图不清空草稿。
  useEffect(() => {
    contextRef.current = {
      route,
      batchId: activeBatchId,
      episodeIndex,
      currentFrame,
      selectedRunId: selectedRun?.run_id,
    };
    const formValues: DraftValues = {
      task: annotationTask, outcome: annotationOutcome, tags: annotationTags, notes: annotationNotes,
      disposition, dispositionReason, reviewReason, contentVersion: batch?.content_version ?? 0,
    };
    const serverValues: DraftValues | null = (episode && batch) ? {
      task: episode.annotation.task || '', outcome: episode.annotation.outcome || 'unlabeled',
      tags: (episode.annotation.tags || []).join('、'), notes: episode.annotation.notes || '',
      disposition: episode.disposition, dispositionReason: '', reviewReason: '',
      contentVersion: batch.content_version,
    } : null;
    // 只有「用户真的改过表单」才记录草稿；写成功后表单与服务器一致，草稿自动失效。
    const draftChanged = Boolean(serverValues && (Object.keys(formValues) as Array<keyof DraftValues>)
      .some((key) => formValues[key] !== serverValues[key]));
    draftRef.current = (batch && episode && serverValues && draftChanged)
      ? { batchId: batch.batch_id, episodeIndex, values: formValues }
      : null;
  });

  const flushSession = () => {
    const context = contextRef.current;
    const draft = draftRef.current;
    saveSession({
      route: context.route, batchId: context.batchId, episodeIndex: context.episodeIndex,
      currentFrame: context.currentFrame, selectedRunId: context.selectedRunId,
      ...(draft ? { drafts: { [draftKey(draft.batchId, draft.episodeIndex)]: draft.values } } : {}),
    });
  };

  const versionRef = useRef<{ id: string; version: number } | null>(null);

  const refresh = async () => {
    const seq = ++refreshSeq.current;
    try {
      const [batchResult, runResult, jobResult] = await Promise.all([
        api.batches(), api.runs(), api.jobs().catch(() => ({ jobs: [] as JobRecord[] })),
      ]);
      if (seq !== refreshSeq.current) return; // 慢响应不得覆盖更新的批次上下文
      const currentId = activeBatchIdRef.current;
      const hasBatch = Boolean(currentId && batchResult.batches.some((item) => item.batch_id === currentId));
      // 详情是唯一真相来源；所有提交必须等这两个请求都完成且序列号仍最新，
      // 避免「列表已更新、详情还是旧值」的中间态被用户当成状态回退。
      const detail = hasBatch ? await api.batch(currentId) : null;
      if (seq !== refreshSeq.current) return;
      const previous = versionRef.current;
      if (previous && previous.id === currentId && detail && previous.version !== detail.content_version) {
        clearDraft(currentId, contextRef.current.episodeIndex);
        // 归因保持中性：可能是后台处理、另一个标签页，也可能是用户自己的写操作。
        setNotice(`批次内容版本已更新（${previous.version} → ${detail.content_version}）；审核状态与已登记产物可能已失效，本地草稿已清除，请重新确认。`);
      }
      setBatches(batchResult.batches);
      setBatchErrors(batchResult.errors);
      setRuns(runResult.runs);
      setJobs(jobResult.jobs || []);
      setSelectedRun((current) => current
        ? (runResult.runs.find((item) => item.run_id === current.run_id) ?? current) : current);
      setLoading(false);
      setLoadFailed(false);
      if (!detail) { setBatch(null); versionRef.current = null; return; }
      versionRef.current = { id: currentId, version: detail.content_version };
      setBatch(detail);
    } catch {
      if (seq !== refreshSeq.current) return;
      setLoading(false);
      // 连接失败用独立常驻横幅表达，不写进会被后续操作清掉的 error。
      setLoadFailed(true);
    }
  };

  useEffect(() => { void refresh(); }, [activeBatchId]);

  useEffect(() => {
    if (route !== 'runs') return;
    let cancelled = false;
    const loadJobs = async () => {
      try {
        const result = await api.jobs();
        if (!cancelled) setJobs(result.jobs || []);
      } catch {
        // 队列轮询失败不打断运行诊断；下一次 refresh / 轮询会再试。
      }
    };
    void loadJobs();
    const timer = window.setInterval(() => { void loadJobs(); }, 5000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [route]);

  useEffect(() => {
    const onPop = () => {
      const next = readLocation();
      setRoute(next.route);
      setActiveBatchId(next.batch);
      if (next.episode !== null) setEpisodeIndex(next.episode);
      if (!next.run) setSelectedRun(null);
      // 前进/后退属于「用户主动换上下文」，允许重新触发一次性恢复。
      runRestored.current = false;
      frameRestored.current = false;
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') { flushSession(); return; }
      // 长时间离开后回到页面：重新拉取服务器真相，避免用过期 revision 提交。
      // 不清 error：刚失败的操作不能因为切一次后台就被抹掉。
      void refresh();
    };
    const onUnload = () => flushSession();
    window.addEventListener('popstate', onPop);
    window.addEventListener('beforeunload', onUnload);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('popstate', onPop);
      window.removeEventListener('beforeunload', onUnload);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => flushSession(), 600);
    return () => window.clearTimeout(timer);
  }, [route, activeBatchId, episodeIndex, currentFrame, selectedRun?.run_id,
    disposition, dispositionReason, annotationTask, annotationOutcome,
    annotationTags, annotationNotes, reviewReason, episode]);

  // URL 始终携带完整上下文，刷新 / 分享 / 前进后退都能恢复，不依赖内存状态。
  useEffect(() => {
    const params = new URLSearchParams();
    params.set('view', route);
    if (activeBatchId) params.set('batch', activeBatchId);
    if (episodeIndex > 0) params.set('ep', String(episodeIndex));
    if (selectedRun?.run_id) params.set('run', selectedRun.run_id);
    window.history.replaceState(null, '', `${window.location.pathname}?${params.toString()}`);
  }, [route, activeBatchId, episodeIndex, selectedRun?.run_id]);

  // 成功提示自动过期，避免下一次失败时仍显示上一条过期成功消息。
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(''), 8000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    if (runRestored.current || !restoredRunId || !runs.length) return;
    // URL 里的 run 优先于本地会话；找不到时保留标记，等列表下一次刷新再试。
    const found = runs.find((item) => item.run_id === restoredRunId);
    if (!found) return;
    runRestored.current = true;
    setSelectedRun(found);
  }, [runs, restoredRunId]);

  useEffect(() => {
    if (frameRestored.current || !episode || route !== 'episodes') return;
    frameRestored.current = true;
    const saved = initialSession.currentFrame;
    const savedEpisode = initial.episode ?? initialSession.episodeIndex;
    if (typeof saved === 'number' && Number.isFinite(saved) && saved > 0
        && savedEpisode === episodeIndex) {
      setCurrentFrame(Math.min(saved, Math.max(0, episode.row_count - 1)));
    }
  }, [episode, route, initialSession, episodeIndex, initial.episode]);

  useEffect(() => {
    let alive = true;
    if (!batch || route !== 'episodes') {
      setEpisode(null); setCameraInfo({}); videoRefs.current = {}; return;
    }
    setEpisode(null);
    videoRefs.current = {};
    const draft = getDraft(batch.batch_id, episodeIndex, batch.content_version);
    api.episode(batch.batch_id, episodeIndex).then(async (value) => {
      if (!alive) return;
      setEpisode(value);
      // 本地草稿只覆盖表单文本；审核状态、质检结论始终以服务器返回为准。
      setDisposition(draft?.disposition ?? value.disposition);
      setAnnotationTask(draft?.task ?? value.annotation.task ?? '');
      setAnnotationOutcome(draft?.outcome ?? value.annotation.outcome ?? 'unlabeled');
      setAnnotationTags(draft?.tags ?? (value.annotation.tags || []).join('、'));
      setAnnotationNotes(draft?.notes ?? value.annotation.notes ?? '');
      setDispositionReason(draft?.dispositionReason ?? '');
      setReviewReason(draft?.reviewReason ?? '');
      const inspections = await Promise.all(value.cameras.map((camera) =>
        api.camera(batch.batch_id, episodeIndex, camera.name).then((result) => [camera.name, result] as const).catch(() => null)));
      if (alive) setCameraInfo(Object.fromEntries(inspections.filter((item): item is readonly [string, CameraInspection] => item !== null)));
    }).catch((err) => { if (alive) setError(errorMessage(err)); });
    return () => { alive = false; };
  }, [batch?.batch_id, route, episodeIndex]);

  useEffect(() => {
    if (!selectedRun) return;
    return listenRun(selectedRun.run_id, ({ state, events }) => {
      setSelectedRun(state);
      setRunEvents(events);
      if (!['queued', 'running'].includes(state.status)) void refresh();
    }, setError);
  }, [selectedRun?.run_id]);

  useEffect(() => {
    if (!episode) return;
    const fps = episode.fps || 30;
    const elapsed = currentFrame / fps;
    for (const camera of episode.cameras) {
      const video = videoRefs.current[camera.name];
      if (!video || !Number.isFinite(elapsed)) continue;
      const target = Math.max(0, camera.from_timestamp + elapsed);
      if (Math.abs(video.currentTime - target) > 0.16) video.currentTime = target;
      if (playing && video.paused) void video.play().catch(() => setPlaying(false));
      if (!playing && !video.paused) video.pause();
    }
  }, [currentFrame, episode, playing]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && (['INPUT', 'SELECT', 'TEXTAREA'].includes(target.tagName) || target.isContentEditable)) return;
      if (event.key === 'Escape') { setFocusedCamera(null); return; }
      if (route !== 'episodes' || !episode) return;
      if (event.key === ' ') { event.preventDefault(); setPlaying((value) => !value); }
      else if (event.key === 'ArrowLeft') { setPlaying(false); setCurrentFrame((value) => Math.max(0, value - 1)); }
      else if (event.key === 'ArrowRight') { setPlaying(false); setCurrentFrame((value) => Math.min(episode.row_count - 1, value + 1)); }
      else if (/^[1-4]$/.test(event.key)) {
        const camera = episode.cameras[Number(event.key) - 1];
        if (camera) setFocusedCamera((current) => current === camera.name ? null : camera.name);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [route, episode]);

  const go = (next: RouteKey) => {
    setRoute(next);
    setFocusedCamera(null);
    setLocation(next, activeBatchId, episodeIndex, selectedRun?.run_id);
    setError('');
  };

  const pickBatch = (id: string) => {
    setActiveBatchId(id);
    setLocation(route, id, episodeIndex, selectedRun?.run_id);
    const found = batches.find((item) => item.batch_id === id);
    if (found) setBatch(found);
  };

  // 所有写操作串行化：杜绝并发 finally 提前解锁、重复提交、旧 revision 覆盖新状态。
  // intent 用于 409：把服务端门禁的拒绝变成「确认并重试」的可操作出口。
  const exclusive = async (action: () => Promise<void>, intent?: ConflictIntent) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    setConflict(null);
    try { await action(); }
    catch (err) {
      showError(errorMessage(err));
      if (intent && isConflict(err)) setConflict({ message: errorMessage(err), intent });
    }
    finally { inFlight.current = false; setBusy(false); }
  };

  // 409 兜底：先取服务器真相（最新 revision / content_version），再带显式确认标记重发一次，
  // 避免「本地判据陈旧 → 反复 409 → 无法恢复」的死循环。
  const confirmAndRetry = async () => {
    if (!conflict || inFlight.current) return;
    const { intent } = conflict;
    setConflict(null);
    inFlight.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      let latest: Batch | null = null;
      if (intent.kind !== 'recover') {
        const id = activeBatchIdRef.current;
        latest = id ? await api.batch(id) : null;
        if (latest) updateBatch(latest);
      }
      if (intent.kind === 'quality') {
        if (!latest) throw new Error('批次已不存在，请刷新后重新选择。');
        await api.startRun({ operation: 'quality', batch_id: latest.batch_id,
          revision: latest.revision, invalidate_reviews: true });
        showNotice('已确认并重发质检：审核状态与已登记产物将失效，需重新确认、转换与打包。');
      } else if (intent.kind === 'recover') {
        const result = await api.recoverRun(intent.runId, true);
        showNotice(`恢复登记结果：${String(result.message || result.status || '已核对')}`);
      } else {
        if (!latest) throw new Error('批次已不存在，请刷新后重新选择。');
        const next = await api.updateDisposition(latest, intent.episode, intent.disposition, intent.reason, true);
        applyServerBatch(next);
        showNotice('筛选决定已保存，旧审核状态与已登记产物已失效，需重新确认。');
      }
      await refresh();
    } catch (err) {
      showError(errorMessage(err));
    } finally { inFlight.current = false; setBusy(false); }
  };

  const start = (body: Record<string, unknown>, intent?: ConflictIntent) => exclusive(async () => {
    const result = await api.startRun(body);
    const run = await api.run(result.run_id);
    setSelectedRun(run);
    setRunEvents([]);
    go('runs');
    showNotice('处理已排队，运行证据会在此页更新。');
  }, intent);

  useEffect(() => {
    if (sourceKind !== 'hdf5' && uploadFile) setUploadFile(null);
  }, [sourceKind, uploadFile]);

  const importBatch = () => exclusive(async () => {
    let result: { run_id: string };
    if (sourceKind === 'hdf5' && uploadFile) {
      const form = new FormData();
      form.set('file', uploadFile);
      form.set('label', batchLabel);
      const response = await fetch('/api/imports/upload', { method: 'POST', body: form });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || '上传失败');
      result = payload;
      setUploadFile(null);
    } else {
      result = await api.startRun({ operation: 'import', source_kind: sourceKind, path: sourcePath || undefined, label: batchLabel });
    }
    const run = await api.run(result.run_id);
    setSelectedRun(run);
    setRoute('runs');
    setLocation('runs', activeBatchId, episodeIndex, run.run_id);
    showNotice('导入任务已排队；原始数据将保持只读。');
  });

  const updateBatch = (next: Batch) => {
    // 写成功后必须同步版本基准：否则下一次 refresh 会把用户自己的显式操作
    // 误报成「后台处理改了批次」，并连带清掉草稿。
    if (next.batch_id === activeBatchIdRef.current) {
      versionRef.current = { id: next.batch_id, version: next.content_version };
    }
    setBatch(next);
    setBatches((items) => items.map((item) => item.batch_id === next.batch_id ? next : item));
  };

  /** 显式业务写操作在已有当前产物时会让产物失效，先讲清后果再执行。 */
  const confirmArtifactInvalidation = (action: string, target: Batch | null = batch) => {
    const count = currentArtifactCount(target);
    if (!count || typeof window.confirm !== 'function') return true;
    return window.confirm(
      `本批次有 ${count} 项当前转换产物或交付包。\n\n${action}会让批次内容版本递增，这些产物与交付包将变为非当前版本，需要重新转换与打包。\n\n确定继续吗？`);
  };

  /** 写成功后统一说明内容版本变化对已登记产物的影响。 */
  const versionNotice = (before: Batch, after: Batch) => {
    if (after.content_version === before.content_version) return '';
    return currentArtifactCount(before) > 0
      ? `；批次内容版本 ${before.content_version} → ${after.content_version}，已登记转换产物与交付包变为非当前版本，需重新转换与打包。`
      : `；批次内容版本 ${before.content_version} → ${after.content_version}。`;
  };

  // 写成功后：清掉本地草稿，并把表单同步成服务器归一化结果。
  // 表单与服务器一致后 draftRef 自动为 null，不会被防抖保存重新写回。
  const applyServerBatch = (next: Batch) => {
    updateBatch(next);
    clearDraft(next.batch_id, episodeIndex);
    const record = next.episodes.find((item) => item.episode_index === episodeIndex);
    if (!record) return;
    setDisposition(record.disposition);
    setAnnotationTask(record.annotation?.task ?? '');
    setAnnotationOutcome(record.annotation?.outcome ?? 'unlabeled');
    setAnnotationTags((record.annotation?.tags ?? []).join('、'));
    setAnnotationNotes(record.annotation?.notes ?? '');
    setDispositionReason('');
    setReviewReason('');
  };

  const restoreFromServer = () => {
    if (!batch || !episode) return;
    clearDraft(batch.batch_id, episodeIndex);
    setDisposition(episode.disposition);
    setAnnotationTask(episode.annotation.task || '');
    setAnnotationOutcome(episode.annotation.outcome || 'unlabeled');
    setAnnotationTags((episode.annotation.tags || []).join('、'));
    setAnnotationNotes(episode.annotation.notes || '');
    setDispositionReason('');
    setReviewReason('');
    showNotice('已清除本地草稿，表单恢复为服务器内容。');
  };

  const startQuality = () => {
    if (!batch || inFlight.current) return;
    const protectedCount = batch.episodes.filter((item) =>
      item.review?.status === 'submitted' || item.review?.status === 'approved').length;
    if (protectedCount > 0 && !window.confirm(
      `该批次有 ${protectedCount} 个任务已提交或已通过审核。\n\n重跑批次质检会让这些审核失效、候选集需要重新确认，已有转换产物与交付包也会变为非当前版本。\n\n确定继续吗？`)) return;
    void start({ operation: 'quality', batch_id: batch.batch_id, revision: batch.revision,
      ...(protectedCount > 0 ? { invalidate_reviews: true } : {}) }, { kind: 'quality' });
  };

  const jobAction = (job: JobRecord, action: 'cancel' | 'retry') => exclusive(async () => {
    if (action === 'cancel') {
      await api.cancelJob(job.id);
      showNotice('已请求取消任务；运行中的阶段会在安全检查点停止，已写出的运行目录保留。');
    } else {
      await api.retryJob(job.id);
      showNotice('任务已重新入队，等待 worker 领取。');
    }
    const result = await api.jobs();
    setJobs(result.jobs || []);
    await refresh();
  });

  const recoverRun = () => {
    if (!selectedRun) return;
    // 质检登记会重置审核与产物，不能让「恢复」看起来像一个无害的重试按钮。
    const registration = selectedRun.business_registration;
    const isQuality = registration?.registration_operation === 'quality'
      || (registration?.registration_operation === undefined && selectedRun.request?.operation === 'quality');
    if (isQuality && !window.confirm(
      '该运行待恢复的是批次质检登记。\n\n恢复会重置全部任务的审核状态、退回筛选确认阶段，已验证转换产物与交付包也会变为非当前版本，需重新质检、转换与打包。\n\n确定继续吗？')) return;
    void exclusive(async () => {
      const result = await api.recoverRun(selectedRun.run_id, isQuality);
      showNotice(`恢复登记结果：${String(result.message || result.status || '已核对')}`);
      await refresh();
    }, { kind: 'recover', runId: selectedRun.run_id });
  };

  const requireEpisode = () => {
    if (!batch || !episode) { showError('请先打开数据浏览，等待当前任务加载完成后再操作。'); return false; }
    return true;
  };

  const saveDisposition = () => exclusive(async () => {
    if (!requireEpisode() || !batch) return;
    const protectedCount = batch.episodes.filter((item) =>
      item.review?.status === 'submitted' || item.review?.status === 'approved').length;
    const currentArtifacts = currentArtifactCount(batch);
    const destructive = protectedCount > 0 || currentArtifacts > 0;
    if (destructive && !window.confirm(
      `该批次有 ${protectedCount} 个任务已提交或已通过审核、${currentArtifacts} 项当前产物或交付包。\n\n修改筛选决定会把全部保留任务的审核退回草稿、清洗确认失效，已验证转换产物与交付包也会变为非当前版本，需重新确认、转换与打包。\n\n确定继续吗？`)) return;
    const next = await api.updateDisposition(batch, episodeIndex, disposition, dispositionReason, destructive);
    applyServerBatch(next);
    showNotice('筛选决定已保存，旧审核状态与已登记产物已失效，需重新确认。');
  }, { kind: 'disposition', episode: episodeIndex, disposition, reason: dispositionReason });

  const saveAnnotation = () => exclusive(async () => {
    if (!requireEpisode() || !batch) return;
    if (!confirmArtifactInvalidation('保存标注')) return;
    const next = await api.saveAnnotation(batch, episodeIndex, {
      task: annotationTask, outcome: annotationOutcome,
      tags: annotationTags.split(/[、,，]/).map((item) => item.trim()).filter(Boolean), notes: annotationNotes,
    });
    applyServerBatch(next);
    showNotice(`标注已保存为草稿${versionNotice(batch, next)}`);
  });

  const submitAnnotation = () => exclusive(async () => {
    if (!requireEpisode() || !batch) return;
    const next = await api.submitAnnotation(batch, episodeIndex);
    applyServerBatch(next);
    showNotice(`标注已提交审核${versionNotice(batch, next)}`);
  });

  const reviewAnnotation = (approve: boolean) => exclusive(async () => {
    if (!requireEpisode() || !batch) return;
    if (!confirmArtifactInvalidation(approve ? '通过审核' : '退回标注')) return;
    const next = await api.reviewAnnotation(batch, episodeIndex, approve, reviewReason);
    applyServerBatch(next);
    showNotice(`${approve ? '审核已通过' : '标注已退回'}${versionNotice(batch, next)}`);
  });

  const confirmCleaning = () => exclusive(async () => {
    if (!batch) return;
    if (!confirmArtifactInvalidation('确认筛选结果')) return;
    const next = await api.confirmCleaning(batch);
    updateBatch(next);
    showNotice(`当前筛选结果已确认${versionNotice(batch, next)}`);
  });

  const activeRuns = runs.filter((run) => run.status === 'queued' || run.status === 'running').length;
  const issueCount = batch?.episodes.reduce((total, item) => total + (item.quality?.issue_count || 0), 0) || 0;
  const keptCount = batch?.episodes.filter((item) => item.disposition === 'keep').length || 0;
  const timelineReady = route === 'episodes' && Boolean(episode);
  const lastFrame = Math.max(0, (episode?.row_count || 1) - 1);
  const sampleFrames = episode ? episode.samples.map((item) => Number(item.frame_index ?? 0)) : [];
  const cursorFrame = sampleFrames.length
    ? sampleFrames.reduce((best, value) => Math.abs(value - currentFrame) < Math.abs(best - currentFrame) ? value : best, sampleFrames[0])
    : 0;

  return (
    <div className={inspectorHidden ? 'workbench-shell no-inspector' : 'workbench-shell'}>
      <header className="topbar">
        <a className="brand" href="/?view=overview" onClick={(event) => { event.preventDefault(); go('overview'); }} aria-label="RoboData 总览">
          <span className="brand-mark"><Activity size={17} strokeWidth={2.2} /></span>
          <span><strong>RoboData</strong><small>具身数据工作台</small></span>
        </a>
        <span className="shell-chip version-chip">v0.19.1 · React 工作台</span>
        <span className="shell-crumb">工作台 <ChevronRight size={13} /> {routeLabels[route]}</span>
        {batch && <span className="shell-chip">{batch.label}</span>}
        {batch && <span className={issueCount > 0 ? 'shell-chip warn' : 'shell-chip ok'}>{issueCount} 个质检问题</span>}
        <div className="topbar-actions">
          <button className="shell-toggle" onClick={() => setInspectorHidden(!inspectorHidden)}>{inspectorHidden ? '展开检视' : '收起检视'}</button>
          <span className="local-state"><span className="state-mark" />仅本机运行</span>
          <button className="icon-button" aria-label="刷新数据" onClick={() => void refresh()}><RefreshCw size={17} /></button>
        </div>
      </header>

      <aside className="sidenav">
        <div className="nav-group">工作区</div>
        <nav className="primary-nav" aria-label="主导航">
          {(Object.keys(routeLabels) as RouteKey[]).map((key) => (
            <button className={route === key ? 'nav-link selected' : 'nav-link'} key={key} onClick={() => go(key)}>{routeLabels[key]}</button>
          ))}
        </nav>
        <div className="nav-group">当前批次</div>
        <div className="nav-meta">{batch ? <>{batch.label}<br />版本 {batch.content_version} · {batch.episodes.length} 个任务<br />{batch.total_rows?.toLocaleString() || '—'} 帧记录</> : '尚未选择批次'}</div>
        <div className="nav-foot">固定布局 · 局部滚动<br />空格播放 · ← → 逐帧<br />1–4 切相机 · Esc 退出<br />仅本机运行，不提供公网服务</div>
      </aside>

      <main className="page-wrap">
        <div className="page-heading">
          <div>
            <p className="breadcrumb">工作台 <ChevronRight size={14} /> {routeLabels[route]}</p>
            <h1>{route === 'episodes' ? '查看原始任务与数据证据' : route === 'runs' ? '后台处理记录' : route === 'delivery' ? '交付状态与验证证据' : '机器人数据处理工作台'}</h1>
            <p className="page-subtitle">{route === 'overview' ? '从固定来源导入，到完成质检和可追溯交付。' : route === 'episodes' ? '相机时间映射来自文件检查，不代表硬件同步。' : route === 'runs' ? '运行关闭页面后继续；业务登记以验证结果为准。' : '只有通过官方加载、输出质检和独立验包的产物才可交付。'}</p>
          </div>
          <div className="heading-actions">
            {activeBatchId && <label className="batch-select-label">当前批次
              <select value={activeBatchId} onChange={(event) => pickBatch(event.target.value)} aria-label="选择批次">
                {batches.map((item) => <option value={item.batch_id} key={item.batch_id}>{item.label}</option>)}
              </select>
            </label>}
            <button className="button secondary" onClick={() => void refresh()}><RefreshCw size={16} />刷新</button>
          </div>
        </div>

        {loadFailed && <div className="notice error-notice" role="alert">
          <CircleAlert size={17} />本机后端未响应（127.0.0.1:8765）：请确认工作台服务已启动，页面当前展示的是上一次成功读取的内容。
          <button className="button secondary" onClick={() => void refresh()}>重试连接</button>
        </div>}
        {(error || notice) && <div className="notice-stack">
          {error && <div className="notice error-notice" role="alert">
            <CircleAlert size={17} />{error}
            {conflict && <button className="button secondary" onClick={() => void confirmAndRetry()} disabled={busy}>
              确认并重试
            </button>}
            <button className="notice-close" onClick={() => { setError(''); setConflict(null); }} aria-label="关闭错误提示">×</button>
          </div>}
          {notice && <div className="notice success-notice" role="status">
            <Check size={17} />{notice}<button className="notice-close" onClick={() => setNotice('')} aria-label="关闭提示">×</button>
          </div>}
        </div>}

        {route === 'overview' && (
          <OverviewView
            batches={batches} batchErrors={batchErrors} batch={batch} runs={runs}
            activeBatchId={activeBatchId} activeRuns={activeRuns} keptCount={keptCount} issueCount={issueCount}
            loading={loading} busy={busy} sourceKind={sourceKind} sourcePath={sourcePath}
            batchLabel={batchLabel} uploadFile={uploadFile}
            setSourceKind={setSourceKind} setSourcePath={setSourcePath} setBatchLabel={setBatchLabel}
            setUploadFile={setUploadFile} pickBatch={pickBatch} go={go} importBatch={() => void importBatch()}
          />
        )}

        {route === 'episodes' && (
          <EpisodesView
            batch={batch} episode={episode} episodeIndex={episodeIndex} cursorFrame={cursorFrame}
            focusedCamera={focusedCamera} cameraInfo={cameraInfo} videoRefs={videoRefs} busy={busy}
            disposition={disposition} dispositionReason={dispositionReason} annotationTask={annotationTask}
            annotationOutcome={annotationOutcome} annotationTags={annotationTags}
            annotationNotes={annotationNotes} reviewReason={reviewReason}
            setEpisodeIndex={setEpisodeIndex} setCurrentFrame={setCurrentFrame} setPlaying={setPlaying}
            setFocusedCamera={setFocusedCamera} setDisposition={setDisposition}
            setDispositionReason={setDispositionReason} setAnnotationTask={setAnnotationTask}
            setAnnotationOutcome={setAnnotationOutcome} setAnnotationTags={setAnnotationTags}
            setAnnotationNotes={setAnnotationNotes} setReviewReason={setReviewReason}
            saveDisposition={() => void saveDisposition()} saveAnnotation={() => void saveAnnotation()}
            submitAnnotation={() => void submitAnnotation()} reviewAnnotation={(approve) => void reviewAnnotation(approve)}
            restoreFromServer={restoreFromServer} startQuality={startQuality} confirmCleaning={() => void confirmCleaning()}
          />
        )}

        {route === 'runs' && (
          <RunsView
            jobs={jobs} runs={runs} selectedRun={selectedRun} runEvents={runEvents} busy={busy}
            selectRun={(run) => { setSelectedRun(run); setRunEvents([]); }}
            jobAction={(job, action) => void jobAction(job, action)} recoverRun={recoverRun}
          />
        )}

        {route === 'delivery' && (
          <DeliveryView
            batch={batch} busy={busy} verifyPath={verifyPath} setVerifyPath={setVerifyPath}
            start={(body, intent) => void start(body, intent)} startQuality={startQuality}
          />
        )}

        <footer className="page-footer"><span>RoboData Workbench · 本地处理与证据追踪</span><span>原始输入只读 · 失败结果不会登记为可交付</span></footer>
      </main>

      <InspectorPanel
        batch={batch} episode={episode} episodeIndex={episodeIndex} currentFrame={currentFrame}
        playing={playing} cameraInfo={cameraInfo} issueCount={issueCount} keptCount={keptCount}
      />

      <footer className="timeline">
        <button className="tl-btn primary" disabled={!timelineReady} onClick={() => setPlaying(!playing)}>{playing ? '❚❚ 暂停' : '▶ 播放'}</button>
        <button className="tl-btn" disabled={!timelineReady} onClick={() => { setPlaying(false); setCurrentFrame((value) => Math.max(0, value - 1)); }}>◀ 逐帧</button>
        <button className="tl-btn" disabled={!timelineReady} onClick={() => { setPlaying(false); setCurrentFrame((value) => Math.min(lastFrame, value + 1)); }}>逐帧 ▶</button>
        <div className="tl-mid">
          <div className="tl-meta">
            <span>{episode ? `Episode ${episodeIndex} · 帧 0–${lastFrame.toLocaleString()} · ${episode.fps} FPS` : '打开数据浏览并选择一个批次后可回放'}</span>
            <span>空格播放 · ← → 逐帧 · 1–4 切相机 · Esc 退出放大</span>
          </div>
          <input type="range" min={0} max={lastFrame} step={1} value={timelineReady ? currentFrame : 0} disabled={!timelineReady} aria-label="时间轴帧位置" onChange={(event) => { setPlaying(false); setCurrentFrame(Number(event.target.value)); }} />
          <div className="tl-bookmarks">
            {timelineReady && episode ? [0, 0.25, 0.5, 0.75, 1].map((point) => {
              const frame = Math.round(point * lastFrame);
              return <button type="button" className={currentFrame === frame ? 'on' : ''} key={point} aria-label={`跳到 ${Math.round(point * 100)}% 位置，帧 ${frame}`} onClick={() => { setPlaying(false); setCurrentFrame(frame); }}>{Math.round(point * 100)}%</button>;
            }) : <span className="tl-idle">时间轴待命</span>}
          </div>
        </div>
        <div className="tl-out">{episode ? `t = ${(currentFrame / (episode.fps || 1)).toFixed(2)} s · 帧 ${currentFrame} / ${lastFrame}` : '未加载 episode'}</div>
      </footer>
    </div>
  );
}

export default App;
