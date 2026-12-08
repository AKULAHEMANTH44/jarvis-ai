import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Play,
  Pause,
  StopCircle,
  RotateCcw,
  ShieldAlert,
  CheckCircle2,
  XCircle,
  Wrench,
  Bot,
  Clock,
  Sparkles,
  AlertTriangle
} from 'lucide-react';
import {
  localBrainClient,
  UnifiedAgentInfo,
  UnifiedPendingApproval,
  UnifiedTaskHistoryItem,
  UnifiedTaskPlan,
  UnifiedTimelineEvent,
  UnifiedToolSpec
} from '../../services/localBrainClient';

interface UnifiedAssistantTabProps {
  mode: 'planner' | 'registry';
  sessionId: string;
  backendReachable: boolean;
  modelReady: boolean;
}

const RISK_STYLE: Record<string, string> = {
  low: 'border-emerald-400/40 text-emerald-300 bg-emerald-500/10',
  moderate: 'border-amber-400/40 text-amber-300 bg-amber-500/10',
  high: 'border-rose-400/50 text-rose-300 bg-rose-500/15'
};

const STATUS_STYLE: Record<string, string> = {
  completed: 'text-emerald-300 border-emerald-400/40 bg-emerald-500/10',
  running: 'text-cyan-200 border-cyan-400/50 bg-cyan-500/15',
  awaiting_approval: 'text-amber-200 border-amber-400/50 bg-amber-500/15',
  awaiting_clarification: 'text-amber-200 border-amber-400/40 bg-amber-500/10',
  paused: 'text-indigo-200 border-indigo-400/40 bg-indigo-500/10',
  partially_completed: 'text-amber-300 border-amber-400/40 bg-amber-500/10',
  failed: 'text-rose-300 border-rose-400/50 bg-rose-500/15',
  cancelled: 'text-zinc-300 border-zinc-500/40 bg-zinc-700/30',
  rolled_back: 'text-cyan-300 border-cyan-500/40 bg-cyan-500/10',
  not_available: 'text-zinc-300 border-zinc-500/40 bg-zinc-700/30',
  planned: 'text-cyan-200 border-cyan-500/30 bg-cyan-500/10',
  pending: 'text-cyan-400/80 border-cyan-500/20 bg-black/40'
};

export const UnifiedAssistantTab: React.FC<UnifiedAssistantTabProps> = ({
  mode,
  sessionId,
  backendReachable,
  modelReady
}) => {
  const [requestText, setRequestText] = useState('');
  const [destination, setDestination] = useState('');
  const [plan, setPlan] = useState<UnifiedTaskPlan | null>(null);
  const [liveTimeline, setLiveTimeline] = useState<UnifiedTimelineEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [tools, setTools] = useState<UnifiedToolSpec[]>([]);
  const [agents, setAgents] = useState<UnifiedAgentInfo[]>([]);
  const [activity, setActivity] = useState<Array<Record<string, unknown>>>([]);
  const [onlyAvailable, setOnlyAvailable] = useState(false);
  const [history, setHistory] = useState<UnifiedTaskHistoryItem[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const loadCatalog = useCallback(async () => {
    if (!backendReachable) return;
    const [toolList, agentBundle, hist] = await Promise.all([
      localBrainClient.listUnifiedTools(onlyAvailable),
      localBrainClient.listUnifiedAgents(),
      localBrainClient.listUnifiedHistory(12)
    ]);
    setTools(toolList);
    setAgents(agentBundle.agents);
    setActivity(agentBundle.recent_activity);
    setHistory(hist);
  }, [backendReachable, onlyAvailable]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const handlePlan = async () => {
    const clean = requestText.trim();
    if (!clean || busy) return;
    setBusy(true);
    setErrorMsg(null);
    const res = await localBrainClient.createUnifiedPlan({
      request: clean,
      session_id: sessionId,
      destination: destination.trim() || undefined,
      use_llm: modelReady
    });
    setBusy(false);
    if (!res.ok || !res.plan) {
      setErrorMsg(res.error || 'Unable to generate task plan.');
      return;
    }
    setPlan(res.plan);
    setLiveTimeline(res.plan.timeline || []);
  };

  const handleExecute = async (approvalTokens?: Record<string, string>) => {
    if (!plan || busy) return;
    setBusy(true);
    setErrorMsg(null);
    const controller = new AbortController();
    abortRef.current = controller;

    const res = await localBrainClient.streamUnifiedPlanExecution(plan.plan_id, {
      approvalTokens,
      signal: controller.signal,
      onProgress: (ev) => {
        setLiveTimeline((prev) => [...prev, ev]);
      }
    });
    abortRef.current = null;
    setBusy(false);

    if (res.plan) {
      setPlan(res.plan);
      setLiveTimeline(res.plan.timeline || []);
    } else if (!res.ok && res.error) {
      setErrorMsg(res.error);
    }
    void loadCatalog();
  };

  const handleApprove = async (item: UnifiedPendingApproval) => {
    if (!plan || busy) return;
    const res = await localBrainClient.approveUnifiedRequest(item.request_id);
    if (!res.ok || !res.token) {
      setErrorMsg('Failed to issue approval token.');
      return;
    }
    const key = item.step_id || item.tool_id || 'default';
    await handleExecute({ [key]: res.token });
  };

  const handleDeny = async (item: UnifiedPendingApproval) => {
    if (!plan || busy) return;
    await localBrainClient.denyUnifiedRequest(item.request_id, 'Denied in Command Center');
    const refreshed = await localBrainClient.cancelUnifiedPlan(plan.plan_id);
    if (refreshed) {
      setPlan(refreshed);
      setLiveTimeline(refreshed.timeline || []);
    }
    void loadCatalog();
  };

  const handlePause = async () => {
    if (!plan) return;
    const updated = await localBrainClient.pauseUnifiedPlan(plan.plan_id);
    if (updated) {
      setPlan(updated);
      setLiveTimeline(updated.timeline || []);
    }
  };

  const handleResume = async () => {
    if (!plan) return;
    setBusy(true);
    const updated = await localBrainClient.resumeUnifiedPlan(plan.plan_id);
    setBusy(false);
    if (updated) {
      setPlan(updated);
      setLiveTimeline(updated.timeline || []);
    }
    void loadCatalog();
  };

  const handleCancel = async () => {
    abortRef.current?.abort();
    if (!plan) return;
    const updated = await localBrainClient.cancelUnifiedPlan(plan.plan_id);
    if (updated) {
      setPlan(updated);
      setLiveTimeline(updated.timeline || []);
    }
  };

  const handleRollback = async () => {
    if (!plan || busy) return;
    setBusy(true);
    const res = await localBrainClient.rollbackUnifiedPlan(plan.plan_id);
    setBusy(false);
    if (!res.ok) {
      setErrorMsg((res.errors || []).join('; ') || 'Rollback encountered errors.');
    } else {
      setPlan((prev) => (prev ? { ...prev, status: 'rolled_back', stage: 'Completed' } : prev));
    }
  };

  const handleReplan = async () => {
    if (!plan || busy) return;
    setBusy(true);
    setErrorMsg(null);
    const res = await localBrainClient.replanUnifiedPlan(plan.plan_id);
    setBusy(false);
    if (!res.ok || !res.plan) {
      setErrorMsg(res.error || 'No safe automatic recovery strategy available.');
      return;
    }
    setPlan(res.plan);
    setLiveTimeline(res.plan.timeline || []);
  };

  const handleOpenHistoryPlan = async (planId: string) => {
    const loaded = await localBrainClient.getUnifiedPlan(planId);
    if (loaded) {
      setPlan(loaded);
      setLiveTimeline(loaded.timeline || []);
      setShowHistory(false);
    }
  };

  if (mode === 'registry') {
    return (
      <div className="space-y-4">
        {/* Agent Activity Summary */}
        <div className="p-3.5 rounded-xl bg-black/40 border border-cyan-500/20 space-y-2.5">
          <div className="flex items-center justify-between">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300 flex items-center gap-1.5">
              <Bot className="w-3.5 h-3.5" /> AGENT COORDINATION ({agents.length})
            </h3>
            <span className="text-[10px] text-cyan-400/70">{activity.length} recent delegated events</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {agents.map((ag) => (
              <div key={ag.role} className="p-2.5 rounded-lg bg-[#04101f]/80 border border-cyan-500/20 space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-white text-[11px]">{ag.name}</span>
                  <span className="text-[9px] px-1.5 py-0.5 rounded border border-cyan-500/30 text-cyan-300">
                    {ag.activity_counts.completed}/{ag.activity_counts.total} ok
                  </span>
                </div>
                <p className="text-[10px] text-cyan-200/75 leading-snug">{ag.responsibility}</p>
                <div className="text-[9px] text-cyan-400/70">
                  Backing: {ag.backing_component} · Tools ready: {ag.currently_available_tools.length}/{ag.allowed_tools.length}
                </div>
                {ag.limitations && (
                  <div className="text-[9px] text-amber-300/80">{ag.limitations}</div>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Unified Tool Registry */}
        <div className="p-3.5 rounded-xl bg-black/40 border border-cyan-500/20 space-y-2.5">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300 flex items-center gap-1.5">
              <Wrench className="w-3.5 h-3.5" /> UNIFIED TOOL REGISTRY ({tools.length})
            </h3>
            <label className="flex items-center gap-1.5 text-[10px] text-cyan-300 cursor-pointer">
              <input
                type="checkbox"
                checked={onlyAvailable}
                onChange={(e) => setOnlyAvailable(e.target.checked)}
                className="accent-cyan-400"
              />
              Show available only
            </label>
          </div>
          <div className="overflow-x-auto max-h-[300px] overflow-y-auto">
            <table className="w-full text-left border-collapse text-[10px]">
              <thead>
                <tr className="border-b border-cyan-500/25 text-cyan-400">
                  <th className="py-1.5 pr-2">Tool ID</th>
                  <th className="py-1.5 pr-2">Agent</th>
                  <th className="py-1.5 pr-2">Risk</th>
                  <th className="py-1.5 pr-2">Approval</th>
                  <th className="py-1.5 pr-2">Timeout</th>
                  <th className="py-1.5">Status</th>
                </tr>
              </thead>
              <tbody>
                {tools.map((t) => (
                  <tr key={t.tool_id} className="border-b border-cyan-500/10 hover:bg-cyan-500/5">
                    <td className="py-1.5 pr-2 text-white font-semibold">{t.tool_id}</td>
                    <td className="py-1.5 pr-2 text-cyan-300">{t.agent_role}</td>
                    <td className="py-1.5 pr-2">
                      <span className={`px-1.5 py-0.5 rounded border uppercase text-[9px] ${RISK_STYLE[t.risk_level] || ''}`}>
                        {t.risk_level}
                      </span>
                    </td>
                    <td className="py-1.5 pr-2 text-cyan-200">{t.requires_approval ? 'Required' : 'Auto (scoped)'}</td>
                    <td className="py-1.5 pr-2 text-cyan-200">{t.timeout_sec}s</td>
                    <td className="py-1.5">
                      <span
                        className={
                          t.availability_status === 'available'
                            ? 'text-emerald-300'
                            : 'text-amber-300'
                        }
                        title={t.availability_reason}
                      >
                        {t.availability_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  // Unified Task Planner & Live Execution Timeline mode
  return (
    <div className="space-y-3">
      {!modelReady && (
        <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-400/35 text-amber-200 text-[10px] flex items-start gap-2">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5 text-amber-300" />
          <span>
            No local GGUF model loaded: <strong>LLM-based planning is unavailable</strong>. Safe deterministic offline templates remain available and are clearly labeled as <code>deterministic_offline</code>.
          </span>
        </div>
      )}

      <div className="space-y-2">
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            type="text"
            value={requestText}
            onChange={(e) => setRequestText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                void handlePlan();
              }
            }}
            placeholder="e.g., Create a Python student management application with README and tests"
            className="flex-1 bg-black/60 border border-cyan-500/30 rounded-lg px-3 py-2 text-cyan-50 placeholder:text-cyan-500/40"
          />
          <button
            type="button"
            disabled={!backendReachable || !requestText.trim() || busy}
            onClick={() => void handlePlan()}
            className="px-3.5 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold disabled:opacity-40 flex items-center justify-center gap-1.5"
          >
            <Sparkles className="w-3.5 h-3.5" /> Plan Task
          </button>
        </div>
        <div className="flex gap-2">
          <input
            type="text"
            value={destination}
            onChange={(e) => setDestination(e.target.value)}
            placeholder="Optional approved folder (e.g., Documents, Desktop, or an approved path)"
            className="flex-1 bg-black/45 border border-cyan-500/20 rounded-lg px-3 py-1.5 text-[11px] text-cyan-100 placeholder:text-cyan-500/40"
          />
          <button
            type="button"
            onClick={() => setShowHistory((v) => !v)}
            disabled={history.length === 0}
            className="px-2.5 py-1.5 rounded-lg border border-cyan-500/30 text-[10px] text-cyan-200 hover:bg-cyan-500/10 disabled:opacity-40"
          >
            History ({history.length})
          </button>
        </div>
        {showHistory && history.length > 0 && (
          <div className="p-2.5 rounded-lg bg-black/60 border border-cyan-500/25 space-y-1 max-h-[150px] overflow-y-auto text-[10px]">
            {history.map((h) => (
              <button
                key={h.plan_id}
                type="button"
                onClick={() => void handleOpenHistoryPlan(h.plan_id)}
                className="w-full text-left flex items-center justify-between gap-2 px-2 py-1 rounded hover:bg-cyan-500/10"
              >
                <span className="text-cyan-100 truncate">{h.user_request}</span>
                <span className={`px-1.5 py-0.5 rounded border text-[9px] uppercase shrink-0 ${STATUS_STYLE[h.status] || ''}`}>
                  {h.status} · {h.progress_percent}%
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      {errorMsg && (
        <div className="p-2.5 rounded-lg bg-rose-500/15 border border-rose-400/45 text-rose-200 text-[11px]">
          {errorMsg}
        </div>
      )}

      {plan && (
        <div className="space-y-3 p-3.5 rounded-xl bg-black/45 border border-cyan-500/25">
          {/* Plan header & controls */}
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-cyan-500/20">
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <span className="font-bold text-white">{plan.plan_id}</span>
                <span className={`px-2 py-0.5 rounded border text-[9px] uppercase ${STATUS_STYLE[plan.status] || ''}`}>
                  {plan.status}
                </span>
                <span className="px-2 py-0.5 rounded border border-cyan-500/30 text-[9px] text-cyan-300">
                  stage: {plan.stage}
                </span>
                <span className="text-[9px] text-cyan-400/75">source: {plan.source}</span>
              </div>
              <p className="text-[11px] text-cyan-200/80 mt-1">{plan.summary}</p>
            </div>
            <div className="flex items-center gap-1.5 flex-wrap">
              {(plan.status === 'planned' || plan.status === 'partially_completed') && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleExecute()}
                  className="px-2.5 py-1 rounded bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-[10px] flex items-center gap-1"
                >
                  <Play className="w-3 h-3" /> Execute
                </button>
              )}
              {busy && (
                <button
                  type="button"
                  onClick={() => void handlePause()}
                  className="px-2.5 py-1 rounded border border-indigo-400/50 text-indigo-200 text-[10px] flex items-center gap-1"
                >
                  <Pause className="w-3 h-3" /> Pause
                </button>
              )}
              {plan.status === 'paused' && (
                <button
                  type="button"
                  onClick={() => void handleResume()}
                  className="px-2.5 py-1 rounded bg-indigo-500 text-white font-bold text-[10px] flex items-center gap-1"
                >
                  <Play className="w-3 h-3" /> Resume
                </button>
              )}
              {(busy || plan.status === 'planned' || plan.status === 'awaiting_approval' || plan.status === 'paused') && (
                <button
                  type="button"
                  onClick={() => void handleCancel()}
                  className="px-2.5 py-1 rounded border border-rose-400/50 text-rose-300 text-[10px] flex items-center gap-1"
                >
                  <StopCircle className="w-3 h-3" /> Cancel
                </button>
              )}
              {(plan.status === 'partially_completed' || plan.status === 'failed') &&
                plan.steps.some((s) => s.status === 'failed' && s.reflection?.safe_to_replan) && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleReplan()}
                    className="px-2.5 py-1 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 font-bold text-[10px]"
                  >
                    Replan &amp; Recover
                  </button>
                )}
              {plan.steps.some((s) => s.rollback_id && s.status === 'completed') && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleRollback()}
                  className="px-2.5 py-1 rounded border border-cyan-400/50 text-cyan-200 text-[10px] flex items-center gap-1"
                >
                  <RotateCcw className="w-3 h-3" /> Rollback
                </button>
              )}
            </div>
          </div>

          {/* Clarification prompt */}
          {plan.clarification_question && (
            <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-400/40 text-amber-100 text-[11px]">
              <strong>Clarification needed:</strong> {plan.clarification_question}
            </div>
          )}

          {/* Pending Approvals */}
          {plan.pending_approvals.length > 0 && (
            <div className="space-y-2">
              {plan.pending_approvals.map((req) => (
                <div
                  key={req.request_id}
                  className="p-3 rounded-lg bg-amber-500/15 border border-amber-400/50 flex flex-wrap items-center justify-between gap-2"
                >
                  <div className="space-y-0.5 text-[11px]">
                    <div className="font-bold text-amber-200 flex items-center gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5" /> Approval Required: {req.step_title || req.action}
                    </div>
                    <div className="text-[10px] text-amber-100/80">
                      Action: <code>{req.action}</code> · Target: <code>{req.target}</code>
                    </div>
                    <div className="text-[10px] text-amber-100/70">{req.reason}</div>
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      onClick={() => void handleApprove(req)}
                      className="px-2.5 py-1 rounded bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-[10px]"
                    >
                      Approve &amp; Run
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDeny(req)}
                      className="px-2.5 py-1 rounded border border-rose-400/60 text-rose-200 text-[10px]"
                    >
                      Deny
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Progress bar */}
          <div className="w-full h-1.5 rounded-full bg-cyan-950 overflow-hidden">
            <div
              className="h-full bg-cyan-400 transition-all duration-300"
              style={{ width: `${Math.max(0, Math.min(100, plan.progress_percent))}%` }}
            />
          </div>

          {/* Proposed Steps & Verification Evidence */}
          {plan.steps.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[10px] text-cyan-400 uppercase tracking-wider">
                Steps ({plan.verification_summary.completed_steps}/{plan.verification_summary.total_steps} completed · {plan.verification_summary.verified_steps} verified)
              </div>
              {plan.steps.map((s) => (
                <div key={s.step_id} className="p-2.5 rounded-lg bg-[#04101f]/80 border border-cyan-500/20 space-y-1">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5">
                      {s.status === 'completed' ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                      ) : s.status === 'failed' ? (
                        <XCircle className="w-3.5 h-3.5 text-rose-400" />
                      ) : (
                        <Clock className="w-3.5 h-3.5 text-cyan-400" />
                      )}
                      <span className="font-semibold text-white text-[11px]">{s.title}</span>
                      <span className="text-[9px] text-cyan-400">({s.agent_role} → {s.tool_id})</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] uppercase ${RISK_STYLE[s.risk_level] || ''}`}>
                        {s.risk_level}
                      </span>
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] uppercase ${STATUS_STYLE[s.status] || ''}`}>
                        {s.status}
                      </span>
                    </div>
                  </div>
                  {(s.depends_on.length > 0 || s.parallel_safe || (s.retries_used ?? 0) > 0) && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[9px] text-cyan-400/80">
                      {s.depends_on.length > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-cyan-950/70 border border-cyan-500/20">
                          {s.depends_on.join(' + ')} → {s.step_id}
                        </span>
                      )}
                      {s.parallel_safe && (
                        <span className="px-1.5 py-0.5 rounded bg-emerald-950/60 border border-emerald-500/25 text-emerald-300">
                          parallel read-only
                        </span>
                      )}
                      {(s.retries_used ?? 0) > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-amber-950/60 border border-amber-500/25 text-amber-300">
                          retries: {s.retries_used}/{s.max_retries ?? 0}
                        </span>
                      )}
                    </div>
                  )}
                  {s.skipped_duplicate && (
                    <div className="text-[9px] text-cyan-300">Skipped duplicate execution (already completed in session).</div>
                  )}
                  {s.verification && (
                    <div className={`text-[10px] ${s.verification.verified ? 'text-emerald-300' : 'text-rose-300'}`}>
                      Verification: {s.verification.summary}
                    </div>
                  )}
                  {s.reflection?.suggested_recovery_action && s.status === 'failed' && (
                    <div className="text-[10px] text-amber-200">
                      Recovery: {s.reflection.suggested_recovery_action}
                    </div>
                  )}
                  {s.error && <div className="text-[10px] text-rose-300">Error: {s.error}</div>}
                </div>
              ))}
            </div>
          )}

          {/* Final Verification Report & Resource Estimate */}
          {plan.final_verification_report && (
            <div className="p-2.5 rounded-lg bg-cyan-950/40 border border-cyan-500/25 text-[10px] space-y-1">
              <div className="font-bold text-cyan-200 uppercase tracking-wider">
                Final Verification Report ({plan.final_verification_report.outcome})
              </div>
              <div className="text-cyan-100">{plan.final_verification_report.summary}</div>
              {plan.final_verification_report.replan_count > 0 && (
                <div className="text-amber-300">
                  Recovered via {plan.final_verification_report.replan_count} safe replan(s).
                </div>
              )}
              {plan.final_verification_report.limitations.length > 0 && (
                <div className="text-amber-200/80">
                  Notes: {plan.final_verification_report.limitations.join(' · ')}
                </div>
              )}
            </div>
          )}

          {plan.resource_estimate?.host_available_ram_mb != null && (
            <div className="text-[9px] text-cyan-400/70 flex flex-wrap gap-3">
              <span>Free RAM: {(plan.resource_estimate.host_available_ram_mb / 1024).toFixed(1)} GB</span>
              <span>Max parallel read workers: {plan.resource_estimate.max_parallel_workers ?? 1}</span>
              {plan.recovered_from_checkpoint && <span className="text-indigo-300">Recovered from checkpoint</span>}
            </div>
          )}

          {/* Live Tool Execution Timeline (no private chain-of-thought) */}
          {liveTimeline.length > 0 && (
            <div className="space-y-1 pt-2 border-t border-cyan-500/15">
              <div className="text-[10px] text-cyan-400 uppercase tracking-wider">Execution Timeline</div>
              <div className="max-h-[140px] overflow-y-auto space-y-1 text-[10px]">
                {liveTimeline.map((ev, idx) => (
                  <div key={`${ev.timestamp}-${idx}`} className="flex gap-2 text-cyan-100/85">
                    <span className="text-cyan-400 shrink-0">[{ev.stage}]</span>
                    <span>{ev.message}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
