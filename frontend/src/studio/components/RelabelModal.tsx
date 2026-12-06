import { useEffect, useState } from 'react';
import { Loader2, Tags } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../../components/ui/dialog';
import { Input } from '../../components/ui/input';

interface RelabelModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  keptCount: number;
  onApply: (payload: {
    task_text?: string;
    find_text?: string;
    replace_text?: string;
  }) => Promise<void>;
}

export function RelabelModal({ open, onOpenChange, keptCount, onApply }: RelabelModalProps) {
  const [mode, setMode] = useState<'set' | 'replace'>('set');
  const [taskText, setTaskText] = useState('');
  const [findText, setFindText] = useState('');
  const [replaceText, setReplaceText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (open) {
      setError('');
      setTaskText('');
      setFindText('');
      setReplaceText('');
    }
  }, [open]);

  const handleSubmit = async () => {
    setError('');
    if (mode === 'set' && !taskText.trim()) {
      setError('请输入新的统一任务指令');
      return;
    }
    if (mode === 'replace' && !findText) {
      setError('请输入要查找替换的文本');
      return;
    }
    setBusy(true);
    try {
      await onApply(
        mode === 'set'
          ? { task_text: taskText.trim() }
          : { find_text: findText, replace_text: replaceText },
      );
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : '批量改指令失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Tags className="h-4 w-4 text-sky-400" />
            <span>批量修改任务语言指令（{keptCount} 条未剔除轨迹）</span>
          </DialogTitle>
          <DialogDescription>
            无损记录在 recipe.json，导出 LeRobot v3.0 时自动重建 meta/tasks.parquet 与 task_index，原目录 100% 只读。
          </DialogDescription>
        </DialogHeader>

        <div className="mb-3 grid grid-cols-2 gap-2">
          <Button variant={mode === 'set' ? 'default' : 'secondary'} size="sm" onClick={() => setMode('set')}>
            统一设为新指令
          </Button>
          <Button variant={mode === 'replace' ? 'default' : 'secondary'} size="sm" onClick={() => setMode('replace')}>
            查找并替换错别字
          </Button>
        </div>

        {mode === 'set' ? (
          <div className="mb-4 space-y-1.5">
            <label className="text-xs text-[var(--fg-secondary)]">新的任务指令（应用到所有未剔除轨迹）</label>
            <Input
              value={taskText}
              onChange={(e) => setTaskText(e.target.value)}
              placeholder="例如：pick up the red mug and place it on the tray"
            />
          </div>
        ) : (
          <div className="mb-4 space-y-2.5">
            <div className="space-y-1">
              <label className="text-xs text-[var(--fg-secondary)]">查找旧词</label>
              <Input value={findText} onChange={(e) => setFindText(e.target.value)} placeholder="例如：Robot Demonstration" />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-[var(--fg-secondary)]">替换为</label>
              <Input value={replaceText} onChange={(e) => setReplaceText(e.target.value)} placeholder="例如：pick cube into bin" />
            </div>
          </div>
        )}

        {error && (
          <div className="mb-3 rounded-md border border-[var(--danger)]/35 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button variant="default" size="sm" disabled={busy} onClick={() => void handleSubmit()}>
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <span>应用批量改指令</span>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
