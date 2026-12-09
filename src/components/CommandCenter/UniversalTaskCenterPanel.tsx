import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  XCircle,
  Play,
  RotateCcw,
  RefreshCw,
  ShieldAlert,
  Laptop,
  Smartphone,
  FileText,
  FolderPlus,
  Code2,
  AlertTriangle,
  StopCircle,
  Loader2,
  X
} from 'lucide-react';
import { localBrainClient } from '../../services/localBrainClient';

const DEFAULT_AI_BACKEND_URL = localBrainClient.getBaseUrl();

const LIFECYCLE_STAGES = [
  'UNDERSTAND',
  'RETRIEVE_CONTEXT',
  'REASON',
  'PLAN',
  'IDENTIFY_DEVICE',
  'CHECK_CAPABILITIES',
  'REQUEST_PERMISSION',
  'EXECUTE',
  'VERIFY',
  'REPORT'
];

interface DeviceInfo {
  device_id: string;
  name: string;
  platform: string;
  status: string;
  is_local: boolean;
  os_version?: string;
  limitations?: string[];
  known_folders?: Record<string, string>;
}

interface TaskStep {
  step_id: string;
  title: string;
  agent: string;
  operation: string;
  status: string;
  requires_approval: boolean;
  error?: string | null;
  rollback_id?: string | null;
}

interface PendingApproval {
  step_id: string;
  request_id: string;
  action: string;
  target: string;
  reason: string;
  status: string;
}

interface VerificationCheck {
  name: string;
  passed: boolean;
  target: string;
  message: string;
}

interface TaskRecord {
  task_id: string;
  user_request: string;
  path_mode: string;
  target_device_id: string;
  target_platform: string;
  destination: string | null;
  current_stage: string;
  completed_stages: string[];
  status: string;
  progress_percent: number;
  steps: TaskStep[];
  pending_approvals: PendingApproval[];
  created_files: string[];
  verification: {
    verified: boolean;
    summary: string;
    checks: VerificationCheck[];
  } | null;
  summary: string;
  errors: string[];
  recovery_options: string[];
}

interface UniversalTaskCenterPanelProps {
  onClose?: () => void;
}

const EXAMPLE_PROMPTS = [
  'Create a folder called College Projects on my Desktop and inside it create Python, Java and Web Development folders.',
  'Create a 5-page PDF project report about artificial intelligence.',
  'Create a student management system using Python.',
  'List installed applications'
];

export const UniversalTaskCenterPanel: React.FC<UniversalTaskCenterPanelProps> = ({ onClose }) => {
  const [backendUrl] = useState<string>(DEFAULT_AI_BACKEND_URL);
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  const [devices, setDevices] = useState<DeviceInfo[]>([]);
  const [approvedRoots, setApprovedRoots] = useState<string[]>([]);
  const [docEngines, setDocEngines] = useState<Record<string, string>>({});
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  const [promptInput, setPromptInput] = useState<string>('');
  const [targetDeviceId, setTargetDeviceId] = useState<string>('local-host');
  const [destinationInput, setDestinationInput] = useState<string>('');
  const [pairingInfo, setPairingInfo] = useState<{ platform: string; pairing_code: string; note: string } | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const refreshState = useCallback(async () => {
    setLoading(true);
    try {
      const [devRes, taskRes] = await Promise.all([
        fetch(`${backendUrl}/api/ai/devices`),
        fetch(`${backendUrl}/api/ai/tasks`)
      ]);
      if (!devRes.ok || !taskRes.ok) {
        throw new Error(`Backend responded with HTTP ${devRes.status}/${taskRes.status}`);
      }
      const devData = await devRes.json();
      const taskData = await taskRes.json();
      setDevices(devData.devices || []);
      setApprovedRoots(devData.approved_roots || []);
      setDocEngines(devData.document_engines || {});
      const list: TaskRecord[] = taskData.tasks || [];
      setTasks(list);
      if (list.length > 0 && !selectedTaskId) {
        setSelectedTaskId(list[0].task_id);
      }
      setBackendOnline(true);
      setConnectionError(null);
    } catch {
      setBackendOnline(false);
      setConnectionError(
        `Python AI Backend is not reachable at ${backendUrl}. Start it locally with: uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000`
      );
    } finally {
      setLoading(false);
    }
  }, [backendUrl, selectedTaskId]);

  useEffect(() => {
    refreshState();
  }, [refreshState]);

  const handlePlanTask = async (autoExecute: boolean) => {
    if (!promptInput.trim()) return;
    setBusyAction(autoExecute ? 'run' : 'plan');
    try {
      const res = await fetch(`${backendUrl}/api/ai/tasks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          request: promptInput.trim(),
          target_device_id: targetDeviceId,
          destination: destinationInput.trim() || null,
          auto_execute: autoExecute
        })
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        setConnectionError(data?.error?.message || 'Failed to plan task.');
        return;
      }
      const created: TaskRecord = data.task;
      setTasks((prev) => [created, ...prev.filter((t) => t.task_id !== created.task_id)]);
      setSelectedTaskId(created.task_id);
      setPromptInput('');
      setConnectionError(null);
    } catch {
      setConnectionError('Unable to reach local Python AI backend.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleExecuteTask = async (taskId: string, approvalTokens?: Record<string, string>) => {
    setBusyAction(`exec:${taskId}`);
    try {
      const res = await fetch(`${backendUrl}/api/ai/tasks/${encodeURIComponent(taskId)}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_tokens: approvalTokens || null })
      });
      const data = await res.json();
      if (data.task) {
        setTasks((prev) => prev.map((t) => (t.task_id === taskId ? data.task : t)));
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproveAndResume = async (taskId: string, approval: PendingApproval) => {
    setBusyAction(`apr:${approval.request_id}`);
    try {
      const res = await fetch(
        `${backendUrl}/api/ai/permissions/requests/${encodeURIComponent(approval.request_id)}/approve`,
        { method: 'POST' }
      );
      const data = await res.json();
      const token = data?.request?.approval_token;
      if (token) {
        await handleExecuteTask(taskId, { [approval.step_id]: token });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleDenyApproval = async (approval: PendingApproval) => {
    setBusyAction(`deny:${approval.request_id}`);
    try {
      await fetch(
        `${backendUrl}/api/ai/permissions/requests/${encodeURIComponent(approval.request_id)}/deny`,
        { method: 'POST' }
      );
      await refreshState();
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelTask = async (taskId: string) => {
    setBusyAction(`cancel:${taskId}`);
    try {
      const res = await fetch(`${backendUrl}/api/ai/tasks/${encodeURIComponent(taskId)}/cancel`, {
        method: 'POST'
      });
      const data = await res.json();
      if (data.task) {
        setTasks((prev) => prev.map((t) => (t.task_id === taskId ? data.task : t)));
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleRollbackTask = async (taskId: string) => {
    setBusyAction(`rb:${taskId}`);
    try {
      await fetch(`${backendUrl}/api/ai/tasks/${encodeURIComponent(taskId)}/rollback`, {
        method: 'POST'
      });
      await refreshState();
    } finally {
      setBusyAction(null);
    }
  };

  const handleStartPairing = async (platform: 'android' | 'ios' | 'ipados') => {
    setBusyAction(`pair:${platform}`);
    try {
      const res = await fetch(`${backendUrl}/api/ai/devices/pairing`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ platform, device_label: `My ${platform.toUpperCase()}` })
      });
      const data = await res.json();
      if (data.ok) {
        setPairingInfo({
          platform: data.platform,
          pairing_code: data.pairing_code,
          note: data.note
        });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const activeTask = tasks.find((t) => t.task_id === selectedTaskId) || tasks[0] || null;

  return (
    <section
      aria-label="Universal Task Center"
      className="space-y-4 text-cyan-50 font-mono text-xs"
    >
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl bg-[#04101f]/90 border border-cyan-500/30">
        <div>
          <h2 className="font-orbitron text-sm md:text-base font-bold tracking-[0.16em] text-white">
            UNIVERSAL TASK CENTER
          </h2>
          <p className="text-[11px] text-cyan-300/75 mt-0.5">
            Local-first personal device operator — plan, authorize, execute, verify &amp; roll back real work across approved folders and paired devices.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`px-2.5 py-1 rounded border text-[10px] tracking-wider ${
              backendOnline
                ? 'bg-emerald-500/15 border-emerald-400/50 text-emerald-300'
                : 'bg-amber-500/15 border-amber-400/50 text-amber-300'
            }`}
          >
            {backendOnline ? 'PYTHON AI ONLINE (127.0.0.1:8000)' : 'BACKEND OFFLINE'}
          </span>
          <button
            type="button"
            onClick={refreshState}
            disabled={loading}
            className="p-2 rounded-lg border border-cyan-500/30 hover:bg-cyan-500/15 text-cyan-200"
            title="Refresh Devices & Tasks"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-lg border border-cyan-500/30 hover:bg-cyan-500/15 text-cyan-200"
              title="Back to Command Center"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {connectionError && (
        <div className="flex items-start gap-2.5 p-3 rounded-lg bg-amber-500/10 border border-amber-400/40 text-amber-200 text-[11px]">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
          <div>{connectionError}</div>
        </div>
      )}

      {/* Natural-Language Task Composer */}
      <div className="p-4 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-3">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          <label className="block">
            <span className="text-[10px] uppercase tracking-wider text-cyan-400/80">Target Device</span>
            <select
              value={targetDeviceId}
              onChange={(e) => setTargetDeviceId(e.target.value)}
              className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded-lg px-2.5 py-2 text-cyan-100 focus:outline-none focus:border-cyan-400"
            >
              {devices.length === 0 ? (
                <option value="local-host">local-host (connect backend to detect)</option>
              ) : (
                devices.map((d) => (
                  <option key={d.device_id} value={d.device_id}>
                    {d.name} [{d.platform} — {d.status}]
                  </option>
                ))
              )}
            </select>
          </label>
          <label className="block md:col-span-2">
            <span className="text-[10px] uppercase tracking-wider text-cyan-400/80">
              Destination Folder (optional — defaults to approved workspace root)
            </span>
            <input
              type="text"
              value={destinationInput}
              onChange={(e) => setDestinationInput(e.target.value)}
              placeholder={approvedRoots[0] || 'C:\\Users\\You\\Desktop'}
              className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded-lg px-2.5 py-2 text-cyan-100 placeholder:text-cyan-500/40 focus:outline-none focus:border-cyan-400"
            />
          </label>
        </div>

        <label className="block">
          <span className="text-[10px] uppercase tracking-wider text-cyan-400/80">Describe Task</span>
          <textarea
            rows={2}
            value={promptInput}
            onChange={(e) => setPromptInput(e.target.value)}
            placeholder="e.g. Create a folder called College Projects on my Desktop and inside it create Python, Java and Web Development folders."
            className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded-lg p-2.5 text-cyan-50 placeholder:text-cyan-500/40 focus:outline-none focus:border-cyan-400"
          />
        </label>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5">
            {EXAMPLE_PROMPTS.map((ex, i) => (
              <button
                key={i}
                type="button"
                onClick={() => setPromptInput(ex)}
                className="px-2 py-1 rounded bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/20 text-[10px] text-cyan-200 flex items-center gap-1"
              >
                {i === 0 ? <FolderPlus className="w-3 h-3" /> : i === 1 ? <FileText className="w-3 h-3" /> : <Code2 className="w-3 h-3" />}
                {ex.slice(0, 32)}…
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!backendOnline || !promptInput.trim() || busyAction !== null}
              onClick={() => handlePlanTask(false)}
              className="px-3 py-1.5 rounded-lg border border-cyan-400/50 bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-100 disabled:opacity-40"
            >
              Preview Plan
            </button>
            <button
              type="button"
              disabled={!backendOnline || !promptInput.trim() || busyAction !== null}
              onClick={() => handlePlanTask(true)}
              className="px-3 py-1.5 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold disabled:opacity-40 flex items-center gap-1.5"
            >
              {busyAction === 'run' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              Plan &amp; Execute
            </button>
          </div>
        </div>
      </div>

      {/* Main Split: Devices & Task History (Left) | Active Task Inspector (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-4 space-y-3">
          {/* Devices & Mobile Pairing */}
          <div className="p-3.5 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-2.5">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300 flex items-center gap-1.5">
              <Laptop className="w-3.5 h-3.5" /> CONNECTED DEVICES
            </h3>
            {devices.length === 0 ? (
              <p className="text-[11px] text-cyan-400/60">No devices loaded yet (backend offline).</p>
            ) : (
              <div className="space-y-2">
                {devices.map((d) => (
                  <div key={d.device_id} className="p-2 rounded-lg bg-black/40 border border-cyan-500/20">
                    <div className="flex items-center justify-between">
                      <span className="text-white font-semibold truncate">{d.name}</span>
                      <span
                        className={`text-[9px] uppercase px-1.5 py-0.5 rounded ${
                          d.status === 'online'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : 'bg-slate-600/40 text-slate-300'
                        }`}
                      >
                        {d.status}
                      </span>
                    </div>
                    <div className="text-[10px] text-cyan-400/70 mt-0.5">{d.platform.toUpperCase()}</div>
                  </div>
                ))}
              </div>
            )}

            <div className="pt-2 border-t border-cyan-500/15 space-y-1.5">
              <div className="text-[10px] text-cyan-400/80 flex items-center gap-1">
                <Smartphone className="w-3 h-3" /> Pair Native Companion App
              </div>
              <div className="flex gap-1.5">
                {(['android', 'ios', 'ipados'] as const).map((plat) => (
                  <button
                    key={plat}
                    type="button"
                    disabled={!backendOnline || busyAction !== null}
                    onClick={() => handleStartPairing(plat)}
                    className="flex-1 px-2 py-1 rounded border border-cyan-500/30 hover:bg-cyan-500/15 text-[10px] uppercase disabled:opacity-40"
                  >
                    {plat}
                  </button>
                ))}
              </div>
              {pairingInfo && (
                <div className="p-2 rounded bg-cyan-500/10 border border-cyan-400/40 text-[10px]">
                  <div>
                    <span className="text-cyan-300 uppercase">{pairingInfo.platform} Code:</span>{' '}
                    <span className="text-white font-bold tracking-widest">{pairingInfo.pairing_code}</span>
                  </div>
                  <p className="text-cyan-200/75 mt-0.5">{pairingInfo.note}</p>
                </div>
              )}
            </div>

            {Object.keys(docEngines).length > 0 && (
              <div className="pt-2 border-t border-cyan-500/15 text-[10px] text-cyan-400/70">
                Doc Engines:{' '}
                {Object.entries(docEngines)
                  .slice(0, 4)
                  .map(([k, v]) => `${k.toUpperCase()}=${v}`)
                  .join(', ')}
              </div>
            )}
          </div>

          {/* Task History List */}
          <div className="p-3.5 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-2">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300">
              RECENT TASKS ({tasks.length})
            </h3>
            {tasks.length === 0 ? (
              <p className="text-[11px] text-cyan-400/60">No tasks created in this session.</p>
            ) : (
              <div className="space-y-1.5 max-h-72 overflow-y-auto pr-1">
                {tasks.map((t) => (
                  <button
                    key={t.task_id}
                    type="button"
                    onClick={() => setSelectedTaskId(t.task_id)}
                    className={`w-full text-left p-2 rounded-lg border transition-colors ${
                      activeTask?.task_id === t.task_id
                        ? 'bg-cyan-500/20 border-cyan-400 text-white'
                        : 'bg-black/40 border-cyan-500/15 text-cyan-200/80 hover:border-cyan-400/40'
                    }`}
                  >
                    <div className="truncate font-semibold">{t.user_request}</div>
                    <div className="flex items-center justify-between text-[10px] text-cyan-400/75 mt-0.5">
                      <span>{t.status.toUpperCase()}</span>
                      <span>{t.progress_percent}%</span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Active Task Inspector */}
        <div className="lg:col-span-8 p-4 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-4">
          {!activeTask ? (
            <div className="py-16 text-center text-cyan-400/60">
              Describe a task above to preview its 10-stage execution plan, required permissions, and real verification checks.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-[10px] text-cyan-400/80 uppercase tracking-wider">
                    {activeTask.task_id} · {activeTask.path_mode.toUpperCase()} PATH · {activeTask.target_device_id} ({activeTask.target_platform})
                  </div>
                  <h3 className="text-sm font-bold text-white mt-0.5 break-words">{activeTask.user_request}</h3>
                  {activeTask.destination && (
                    <div className="text-[10px] text-cyan-300/75 mt-0.5 break-all">
                      Destination: {activeTask.destination}
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  {activeTask.status === 'planned' && (
                    <button
                      type="button"
                      onClick={() => handleExecuteTask(activeTask.task_id)}
                      className="px-2.5 py-1.5 rounded bg-cyan-500 text-slate-950 font-bold flex items-center gap-1"
                    >
                      <Play className="w-3 h-3" /> Execute
                    </button>
                  )}
                  {(activeTask.status === 'planned' || activeTask.status === 'awaiting_approval' || activeTask.status === 'running') && (
                    <button
                      type="button"
                      onClick={() => handleCancelTask(activeTask.task_id)}
                      className="px-2.5 py-1.5 rounded border border-rose-400/50 text-rose-300 hover:bg-rose-500/15 flex items-center gap-1"
                    >
                      <StopCircle className="w-3 h-3" /> Cancel
                    </button>
                  )}
                  {activeTask.steps.some((s) => s.rollback_id) && activeTask.status !== 'rolled_back' && (
                    <button
                      type="button"
                      onClick={() => handleRollbackTask(activeTask.task_id)}
                      className="px-2.5 py-1.5 rounded border border-amber-400/50 text-amber-300 hover:bg-amber-500/15 flex items-center gap-1"
                    >
                      <RotateCcw className="w-3 h-3" /> Rollback
                    </button>
                  )}
                </div>
              </div>

              {/* 10-Stage Lifecycle Progress */}
              <div className="space-y-1.5">
                <div className="flex justify-between text-[10px] text-cyan-300">
                  <span>STAGE: {activeTask.current_stage}</span>
                  <span>{activeTask.progress_percent}%</span>
                </div>
                <div className="h-1.5 rounded-full bg-black/60 overflow-hidden">
                  <div
                    className="h-full bg-cyan-400 transition-all duration-300"
                    style={{ width: `${activeTask.progress_percent}%` }}
                  />
                </div>
                <div className="flex flex-wrap gap-1 pt-1">
                  {LIFECYCLE_STAGES.map((st) => {
                    const done = activeTask.completed_stages.includes(st);
                    const cur = activeTask.current_stage === st;
                    return (
                      <span
                        key={st}
                        className={`px-1.5 py-0.5 rounded text-[9px] border ${
                          done
                            ? 'bg-emerald-500/15 border-emerald-400/40 text-emerald-300'
                            : cur
                            ? 'bg-cyan-500/25 border-cyan-400 text-white font-bold'
                            : 'bg-black/30 border-cyan-500/10 text-cyan-500/40'
                        }`}
                      >
                        {st}
                      </span>
                    );
                  })}
                </div>
              </div>

              {/* Pending Approval Requests */}
              {activeTask.pending_approvals.length > 0 && (
                <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-400/50 space-y-2">
                  <div className="font-bold text-amber-300 flex items-center gap-1.5">
                    <ShieldAlert className="w-4 h-4" /> PERMISSION APPROVAL REQUIRED
                  </div>
                  {activeTask.pending_approvals.map((apr) => (
                    <div key={apr.request_id} className="flex flex-wrap items-center justify-between gap-2 p-2 rounded bg-black/40">
                      <div>
                        <div className="text-white">{apr.reason}</div>
                        <div className="text-[10px] text-amber-200/75">
                          Action: {apr.action} · Target: {apr.target}
                        </div>
                      </div>
                      <div className="flex gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleApproveAndResume(activeTask.task_id, apr)}
                          className="px-2.5 py-1 rounded bg-emerald-500 text-slate-950 font-bold"
                        >
                          Approve &amp; Resume
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDenyApproval(apr)}
                          className="px-2.5 py-1 rounded border border-rose-400/50 text-rose-300"
                        >
                          Deny
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Proposed Plan Steps */}
              <div className="space-y-1.5">
                <div className="text-[10px] uppercase tracking-wider text-cyan-400/80">Execution Plan Steps</div>
                {activeTask.steps.map((step) => (
                  <div key={step.step_id} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20 flex items-start justify-between gap-2">
                    <div>
                      <div className="text-white font-semibold">{step.title}</div>
                      <div className="text-[10px] text-cyan-400/75">
                        {step.agent} · {step.operation}
                        {step.requires_approval ? ' · Approval gated' : ''}
                      </div>
                      {step.error && <div className="text-[10px] text-rose-300 mt-1">{step.error}</div>}
                    </div>
                    <span className="text-[10px] uppercase px-2 py-0.5 rounded bg-cyan-500/15 text-cyan-200 shrink-0">
                      {step.status}
                    </span>
                  </div>
                ))}
              </div>

              {/* Created Output Locations */}
              {activeTask.created_files.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] uppercase tracking-wider text-cyan-400/80">
                    Created Output Locations ({activeTask.created_files.length})
                  </div>
                  <ul className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/15 space-y-1 max-h-36 overflow-y-auto text-[11px] text-emerald-200 break-all">
                    {activeTask.created_files.map((fp) => (
                      <li key={fp}>{fp}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Verification Report */}
              {activeTask.verification && (
                <div className="p-3 rounded-lg bg-black/40 border border-cyan-500/25 space-y-1.5">
                  <div className="flex items-center gap-1.5 font-bold">
                    {activeTask.verification.verified ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                    ) : (
                      <XCircle className="w-4 h-4 text-rose-400" />
                    )}
                    <span className={activeTask.verification.verified ? 'text-emerald-300' : 'text-rose-300'}>
                      {activeTask.verification.summary}
                    </span>
                  </div>
                  <div className="space-y-1 max-h-36 overflow-y-auto">
                    {activeTask.verification.checks.map((c, idx) => (
                      <div key={idx} className="text-[10px] text-cyan-200/80 flex items-center gap-1.5">
                        <span className={c.passed ? 'text-emerald-400' : 'text-rose-400'}>
                          {c.passed ? 'PASS' : 'FAIL'}
                        </span>
                        <span className="text-cyan-400">{c.name}:</span>
                        <span className="truncate">{c.message}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Errors & Recovery */}
              {activeTask.errors.length > 0 && (
                <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-400/40 space-y-1 text-rose-200">
                  <div className="font-bold text-rose-300">Errors</div>
                  {activeTask.errors.map((err, i) => (
                    <div key={i} className="text-[11px]">{err}</div>
                  ))}
                  {activeTask.recovery_options.length > 0 && (
                    <div className="pt-1 text-[10px] text-amber-200">
                      Recovery: {activeTask.recovery_options.join(' · ')}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
};
