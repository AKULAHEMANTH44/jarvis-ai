/**
 * Localhost client for the JARVIS Phase 10 Python Local AI Brain (FastAPI + llama.cpp).
 *
 * Strictly communicates with loopback (127.0.0.1 / localhost) and NEVER falls
 * back silently to external cloud AI APIs.
 */

export type OfflineBrainMode =
  | 'LOCAL_MODEL_READY'
  | 'LOCAL_MODEL_NOT_INSTALLED'
  | 'LOCAL_MODEL_LOADING'
  | 'LOCAL_MODEL_UNAVAILABLE'
  | 'LOCAL_MODEL_ERROR';

export interface LocalModelEntry {
  id: string;
  name: string;
  relative_path: string;
  size_mb: number;
  quantization: string | null;
  gguf_valid: boolean;
  gguf_error: string | null;
  estimated_ram_mb: number;
}

export interface LocalBrainMetrics {
  request_id?: string;
  first_token_latency_ms: number | null;
  duration_ms: number;
  token_chunks?: number;
  tokens_per_second: number | null;
  cancelled?: boolean;
  timed_out?: boolean;
}

export interface LocalBrainStatus {
  mode: OfflineBrainMode;
  detail: string;
  offline_first: boolean;
  cloud_fallback_allowed: boolean;
  loaded_model: {
    model_id: string;
    runtime_name: string;
    n_ctx: number;
    n_threads: number;
    size_mb?: number | null;
    quantization?: string | null;
    load_duration_ms?: number;
  } | null;
  discovered_models_count: number;
  valid_models_count: number;
  memory?: {
    total_mb: number;
    available_mb: number;
    used_mb: number;
    percent_used: number;
    process_rss_mb: number | null;
  };
  streaming?: {
    max_concurrent: number;
    active_requests: number;
    total_requests: number;
    rejected_concurrent: number;
    last_metrics: LocalBrainMetrics | null;
  };
  available_tools_count?: number;
  total_tools_count?: number;
  agents_count?: number;
  memory_entries_count?: number;
  projects_count?: number;
  pending_conflicts_count?: number;
  unfinished_tasks_count?: number;
  embedding_mode?: string;
  last_error?: string | null;
}

export interface UnifiedToolSpec {
  tool_id: string;
  name: string;
  description: string;
  agent_role: string;
  required_permissions: string[];
  risk_level: 'low' | 'moderate' | 'high';
  requires_approval: boolean;
  timeout_sec: number;
  cancellation_behavior: string;
  verification_method: string;
  supported_platforms: string[];
  parallel_safe: boolean;
  availability_status: 'available' | 'unavailable' | 'degraded';
  availability_reason: string;
}

export interface UnifiedAgentInfo {
  role: string;
  name: string;
  responsibility: string;
  backing_component: string;
  allowed_tools: string[];
  currently_available_tools: string[];
  max_steps: number;
  verification_responsibility: string;
  can_use_local_llm: boolean;
  limitations: string;
  activity_counts: {
    total: number;
    completed: number;
    failed: number;
    awaiting_approval: number;
  };
}

export interface UnifiedPlanStep {
  step_id: string;
  title: string;
  agent_role: string;
  tool_id: string;
  args: Record<string, unknown>;
  depends_on: string[];
  priority: number;
  parallel_safe: boolean;
  risk_level: 'low' | 'moderate' | 'high';
  requires_approval: boolean;
  status: string;
  error?: string | null;
  rollback_id?: string | null;
  skipped_duplicate?: boolean;
  retries_used?: number;
  max_retries?: number;
  expected_output?: string;
  verification_criteria?: string;
  reflection?: {
    actual_outcome: string;
    safe_to_retry: boolean;
    safe_to_replan: boolean;
    suggested_recovery_action?: string | null;
    explanation: string;
    limitations?: string[];
  } | null;
  verification?: {
    verified: boolean;
    summary: string;
    checks?: Array<{ name: string; passed: boolean; target: string; message: string }>;
  } | null;
}

export interface UnifiedTimelineEvent {
  timestamp: number;
  stage: string;
  message: string;
  step_id?: string;
  tool_id?: string;
}

export interface UnifiedPendingApproval {
  request_id: string;
  action: string;
  target: string;
  reason: string;
  step_id?: string;
  tool_id?: string;
  step_title?: string;
  risk_level?: string;
}

export interface FinalVerificationReport {
  plan_id: string;
  outcome: string;
  verified: boolean;
  counts: {
    total: number;
    completed: number;
    verified_with_checks: number;
    failed: number;
    skipped: number;
    cancelled: number;
    awaiting_approval: number;
  };
  replan_count: number;
  created_artifacts: string[];
  limitations: string[];
  summary: string;
}

export interface UnifiedTaskHistoryItem {
  plan_id: string;
  session_id: string;
  user_request: string;
  status: string;
  stage: string;
  progress_percent: number;
  source: string;
  updated_at: number;
}

export interface UnifiedTaskPlan {
  plan_id: string;
  session_id: string;
  user_request: string;
  source: 'local_llm' | 'deterministic_offline' | 'explicit_steps';
  llm_planning_available: boolean;
  status: string;
  stage: string;
  progress_percent: number;
  steps: UnifiedPlanStep[];
  pending_approvals: UnifiedPendingApproval[];
  timeline: UnifiedTimelineEvent[];
  created_artifacts: string[];
  verification_summary: {
    total_steps: number;
    completed_steps: number;
    verified_steps: number;
    failed_steps: number;
    awaiting_approval_steps: number;
  };
  errors: string[];
  recovery_options: string[];
  clarification_question?: string | null;
  summary: string;
  resource_estimate?: {
    host_available_ram_mb?: number;
    host_total_ram_mb?: number;
    parallel_allowed?: boolean;
    max_parallel_workers?: number;
    estimated_peak_tool_ram_mb?: number;
  };
  potential_failure_points?: string[];
  alternative_plans?: string[];
  replan_count?: number;
  recovered_from_checkpoint?: boolean;
  final_verification_report?: FinalVerificationReport | null;
  intent?: {
    objective: string;
    required_outputs: string[];
    required_agents: string[];
    actions_requiring_approval: string[];
    is_multi_part: boolean;
    is_follow_up_correction?: boolean;
  } | null;
}

export const DEFAULT_LOCAL_BRAIN_URL = 'http://127.0.0.1:8000';

export function isAllowedLoopbackUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (
      (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost' || parsed.hostname === '::1')
    );
  } catch {
    return false;
  }
}

export class LocalBrainClient {
  private baseUrl: string;

  constructor(baseUrl: string = DEFAULT_LOCAL_BRAIN_URL) {
    this.baseUrl = isAllowedLoopbackUrl(baseUrl) ? baseUrl.replace(/\/+$/, '') : DEFAULT_LOCAL_BRAIN_URL;
  }

  public getBaseUrl(): string {
    return this.baseUrl;
  }

  public setBaseUrl(url: string): boolean {
    if (!isAllowedLoopbackUrl(url)) return false;
    this.baseUrl = url.replace(/\/+$/, '');
    return true;
  }

  public async getStatus(): Promise<LocalBrainStatus | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/brain/status`);
      if (!res.ok) return null;
      return (await res.json()) as LocalBrainStatus;
    } catch {
      return null;
    }
  }

  public async listModels(nCtx?: number): Promise<{
    models: LocalModelEntry[];
    loaded_model_id: string | null;
    models_dir: string;
    offline_mode: OfflineBrainMode;
  } | null> {
    try {
      const q = nCtx ? `?n_ctx=${encodeURIComponent(String(nCtx))}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/brain/models${q}`);
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  public async loadModel(params: {
    model_id: string;
    n_ctx?: number;
    n_threads?: number;
    n_batch?: number;
    force?: boolean;
  }): Promise<{ ok: boolean; error?: string; loaded_model?: LocalBrainStatus['loaded_model'] }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/brain/models/load`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params)
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || `HTTP ${res.status}` };
      }
      return { ok: true, loaded_model: data.loaded_model };
    } catch {
      return { ok: false, error: `Python AI backend is unreachable at ${this.baseUrl}.` };
    }
  }

  public async unloadModel(): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/brain/models/unload`, { method: 'POST' });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async cancelGeneration(requestId?: string): Promise<boolean> {
    try {
      const q = requestId ? `?request_id=${encodeURIComponent(requestId)}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/brain/chat/cancel${q}`, { method: 'POST' });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async streamChat(options: {
    message: string;
    sessionId?: string;
    systemPrompt?: string;
    maxTokens?: number;
    temperature?: number;
    signal?: AbortSignal;
    onMeta?: (meta: { request_id: string; session_id: string; model_id: string }) => void;
    onToken?: (delta: string, accumulated: string) => void;
  }): Promise<{
    ok: boolean;
    text: string;
    sessionId?: string;
    modelId?: string;
    requestId?: string;
    metrics?: LocalBrainMetrics;
    aborted?: boolean;
    error?: string;
  }> {
    let activeRequestId: string | undefined;
    const onAbort = () => {
      void this.cancelGeneration(activeRequestId);
    };
    options.signal?.addEventListener('abort', onAbort, { once: true });

    try {
      const res = await fetch(`${this.baseUrl}/api/ai/brain/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({
          message: options.message,
          session_id: options.sessionId || null,
          system_prompt: options.systemPrompt || null,
          max_tokens: options.maxTokens ?? 512,
          temperature: options.temperature ?? 0.4
        }),
        signal: options.signal
      });

      if (!res.ok || !res.body) {
        let errMsg = `Local AI backend returned HTTP ${res.status}.`;
        try {
          const errJson = await res.json();
          if (errJson?.error?.message) errMsg = errJson.error.message;
        } catch {
          // ignore non-JSON body
        }
        return { ok: false, text: '', error: errMsg };
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let accumulated = '';
      let currentEvent = '';
      let sessionId = options.sessionId;
      let modelId: string | undefined;
      let metrics: LocalBrainMetrics | undefined;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) {
            currentEvent = '';
            continue;
          }
          if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
            continue;
          }
          if (!line.startsWith('data:')) continue;
          const payloadStr = line.slice(5).trim();
          let payload: Record<string, unknown>;
          try {
            payload = JSON.parse(payloadStr);
          } catch {
            continue;
          }

          if (currentEvent === 'meta') {
            activeRequestId = typeof payload.request_id === 'string' ? payload.request_id : undefined;
            sessionId = typeof payload.session_id === 'string' ? payload.session_id : sessionId;
            modelId = typeof payload.model_id === 'string' ? payload.model_id : undefined;
            if (options.onMeta && activeRequestId && sessionId && modelId) {
              options.onMeta({ request_id: activeRequestId, session_id: sessionId, model_id: modelId });
            }
          } else if (currentEvent === 'token') {
            const delta = typeof payload.delta === 'string' ? payload.delta : '';
            if (delta) {
              accumulated += delta;
              options.onToken?.(delta, accumulated);
            }
          } else if (currentEvent === 'done') {
            metrics = payload.metrics as LocalBrainMetrics | undefined;
            if (typeof payload.reply === 'string' && !accumulated) {
              accumulated = payload.reply;
            }
          } else if (currentEvent === 'error') {
            const msg = typeof payload.message === 'string' ? payload.message : 'Local inference error.';
            return { ok: false, text: accumulated, sessionId, modelId, requestId: activeRequestId, error: msg };
          }
        }
      }

      return { ok: true, text: accumulated, sessionId, modelId, requestId: activeRequestId, metrics };
    } catch (err) {
      if (options.signal?.aborted) {
        return { ok: false, text: '', aborted: true, error: 'Generation cancelled by user.' };
      }
      const msg = err instanceof Error ? err.message : 'Unable to reach local Python AI backend.';
      return { ok: false, text: '', error: `Local AI backend unavailable (${msg}). No cloud fallback used.` };
    } finally {
      options.signal?.removeEventListener('abort', onAbort);
    }
  }

  // ---- Phase 11 Unified Intelligence & Tool Integration ----

  public async listUnifiedTools(onlyAvailable = false): Promise<UnifiedToolSpec[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/tools?only_available=${onlyAvailable ? 'true' : 'false'}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.tools || []) as UnifiedToolSpec[];
    } catch {
      return [];
    }
  }

  public async listUnifiedAgents(): Promise<{ agents: UnifiedAgentInfo[]; recent_activity: Array<Record<string, unknown>> }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/agents`);
      if (!res.ok) return { agents: [], recent_activity: [] };
      const data = await res.json();
      return {
        agents: (data.agents || []) as UnifiedAgentInfo[],
        recent_activity: (data.recent_activity || []) as Array<Record<string, unknown>>
      };
    } catch {
      return { agents: [], recent_activity: [] };
    }
  }

  public async createUnifiedPlan(params: {
    request: string;
    session_id?: string;
    destination?: string;
    use_llm?: boolean;
  }): Promise<{ ok: boolean; plan?: UnifiedTaskPlan; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plan`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params)
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || `HTTP ${res.status}` };
      }
      return { ok: true, plan: data.plan as UnifiedTaskPlan };
    } catch {
      return { ok: false, error: `Python backend unreachable at ${this.baseUrl}.` };
    }
  }

  public async executeUnifiedPlan(
    planId: string,
    approvalTokens?: Record<string, string>
  ): Promise<{ ok: boolean; plan?: UnifiedTaskPlan; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_tokens: approvalTokens || null })
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || `HTTP ${res.status}` };
      }
      return { ok: true, plan: data.plan as UnifiedTaskPlan };
    } catch {
      return { ok: false, error: `Failed to execute plan ${planId}.` };
    }
  }

  public async streamUnifiedPlanExecution(
    planId: string,
    options: {
      approvalTokens?: Record<string, string>;
      signal?: AbortSignal;
      onProgress?: (event: UnifiedTimelineEvent) => void;
    } = {}
  ): Promise<{ ok: boolean; plan?: UnifiedTaskPlan; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/execute/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ approval_tokens: options.approvalTokens || null }),
        signal: options.signal
      });
      if (!res.ok || !res.body) {
        return { ok: false, error: `HTTP ${res.status}` };
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let currentEvent = '';
      let finalPlan: UnifiedTaskPlan | undefined;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) {
            currentEvent = '';
            continue;
          }
          if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
            continue;
          }
          if (!line.startsWith('data:')) continue;
          try {
            const payload = JSON.parse(line.slice(5).trim());
            if (currentEvent === 'progress') {
              options.onProgress?.(payload as UnifiedTimelineEvent);
            } else if (currentEvent === 'done' && payload.plan) {
              finalPlan = payload.plan as UnifiedTaskPlan;
            } else if (currentEvent === 'error') {
              return { ok: false, error: payload.message || 'Plan execution failed.' };
            }
          } catch {
            // ignore malformed SSE chunk
          }
        }
      }
      return { ok: true, plan: finalPlan };
    } catch (err) {
      if (options.signal?.aborted) {
        void this.cancelUnifiedPlan(planId);
        return { ok: false, error: 'Plan execution cancelled.' };
      }
      return { ok: false, error: err instanceof Error ? err.message : 'Streaming failed.' };
    }
  }

  public async pauseUnifiedPlan(planId: string): Promise<UnifiedTaskPlan | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/pause`, { method: 'POST' });
      const data = await res.json();
      return res.ok && data.ok ? (data.plan as UnifiedTaskPlan) : null;
    } catch {
      return null;
    }
  }

  public async resumeUnifiedPlan(planId: string, approvalTokens?: Record<string, string>): Promise<UnifiedTaskPlan | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_tokens: approvalTokens || null })
      });
      const data = await res.json();
      return res.ok && data.ok ? (data.plan as UnifiedTaskPlan) : null;
    } catch {
      return null;
    }
  }

  public async cancelUnifiedPlan(planId: string): Promise<UnifiedTaskPlan | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/cancel`, { method: 'POST' });
      const data = await res.json();
      return res.ok && data.ok ? (data.plan as UnifiedTaskPlan) : null;
    } catch {
      return null;
    }
  }

  public async rollbackUnifiedPlan(planId: string): Promise<{ ok: boolean; rolled_back?: unknown[]; errors?: string[] }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/rollback`, { method: 'POST' });
      return await res.json();
    } catch {
      return { ok: false, errors: ['Rollback request failed.'] };
    }
  }

  public async approveUnifiedRequest(requestId: string): Promise<{ ok: boolean; token?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/approvals/${encodeURIComponent(requestId)}/approve`, {
        method: 'POST'
      });
      const data = await res.json();
      return { ok: res.ok && data.ok, token: data?.approval?.approval_token };
    } catch {
      return { ok: false };
    }
  }

  public async denyUnifiedRequest(requestId: string, reason = 'Denied by user'): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/approvals/${encodeURIComponent(requestId)}/deny`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason })
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async replanUnifiedPlan(planId: string): Promise<{ ok: boolean; plan?: UnifiedTaskPlan; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}/replan`, {
        method: 'POST'
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || `HTTP ${res.status}` };
      }
      return { ok: true, plan: data.plan as UnifiedTaskPlan };
    } catch {
      return { ok: false, error: 'Failed to replan failed step.' };
    }
  }

  public async getUnifiedPlan(planId: string): Promise<UnifiedTaskPlan | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/plans/${encodeURIComponent(planId)}`);
      const data = await res.json();
      return res.ok && data.ok ? (data.plan as UnifiedTaskPlan) : null;
    } catch {
      return null;
    }
  }

  public async listUnifiedHistory(limit = 20): Promise<UnifiedTaskHistoryItem[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/unified/history?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.history || []) as UnifiedTaskHistoryItem[];
    } catch {
      return [];
    }
  }

  // ---- Phase 13 Memory Center API ----

  public async getMemoryOverview(): Promise<MemoryOverviewResponse | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/overview`);
      if (!res.ok) return null;
      return (await res.json()) as MemoryOverviewResponse;
    } catch {
      return null;
    }
  }

  public async listMemoryEntries(params?: {
    category?: string;
    projectId?: string;
    status?: string;
    includeGlobal?: boolean;
  }): Promise<MemoryRecord[]> {
    try {
      const qs = new URLSearchParams();
      if (params?.category) qs.set('category', params.category);
      if (params?.projectId) qs.set('project_id', params.projectId);
      if (params?.status) qs.set('status', params.status);
      if (params?.includeGlobal) qs.set('include_global', 'true');
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories${suffix}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.memories || []) as MemoryRecord[];
    } catch {
      return [];
    }
  }

  public async createMemoryEntry(payload: {
    category: string;
    key: string;
    value: string;
    project_id?: string | null;
    importance?: number;
    tags?: string[];
    user_approved: boolean;
    confirm_overwrite?: boolean;
  }): Promise<{ ok: boolean; memory?: MemoryRecord; conflict?: MemoryConflictRecord; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (res.status === 409) {
        return {
          ok: false,
          conflict: data?.detail?.conflict as MemoryConflictRecord | undefined,
          error: data?.detail?.message || 'Conflicting memory detected.'
        };
      }
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || data?.detail?.message || `HTTP ${res.status}` };
      }
      return { ok: true, memory: data.memory as MemoryRecord };
    } catch {
      return { ok: false, error: 'Unable to reach Python Local AI backend.' };
    }
  }

  public async searchMemories(payload: {
    query: string;
    project_id?: string | null;
    include_global_preferences?: boolean;
    limit?: number;
    token_budget?: number;
  }): Promise<MemorySearchResponse | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) return null;
      return (await res.json()) as MemorySearchResponse;
    } catch {
      return null;
    }
  }

  public async correctMemoryEntry(
    memoryId: string,
    payload: { value?: string; category?: string; importance?: number; status?: string; user_approved: boolean }
  ): Promise<{ ok: boolean; memory?: MemoryRecord; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories/${encodeURIComponent(memoryId)}/correct`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || data?.detail?.message || `HTTP ${res.status}` };
      }
      return { ok: true, memory: data.memory as MemoryRecord };
    } catch {
      return { ok: false, error: 'Failed to update memory.' };
    }
  }

  public async deleteMemoryEntry(memoryId: string): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories/${encodeURIComponent(memoryId)}`, {
        method: 'DELETE'
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async archiveMemoryEntry(memoryId: string): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories/${encodeURIComponent(memoryId)}/archive`, {
        method: 'POST'
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async restoreMemoryEntry(memoryId: string): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/memories/${encodeURIComponent(memoryId)}/restore`, {
        method: 'POST'
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async exportMemories(projectId?: string): Promise<Record<string, unknown> | null> {
    try {
      const q = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/export${q}`);
      if (!res.ok) return null;
      const data = await res.json();
      return (data.export || null) as Record<string, unknown> | null;
    } catch {
      return null;
    }
  }

  public async resolveMemoryConflict(
    conflictId: string,
    resolution: 'keep_existing' | 'accept_proposed' | 'merge',
    mergedValue?: string
  ): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/conflicts/${encodeURIComponent(conflictId)}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ resolution, merged_value: mergedValue, user_approved: true })
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async runMemoryLifecycle(staleDays = 90): Promise<Record<string, unknown> | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/lifecycle/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stale_days: staleDays, mark_outdated: true })
      });
      if (!res.ok) return null;
      const data = await res.json();
      return (data.maintenance || null) as Record<string, unknown> | null;
    } catch {
      return null;
    }
  }

  public async listProjects(): Promise<ProjectMemorySpace[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/projects`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.projects || []) as ProjectMemorySpace[];
    } catch {
      return [];
    }
  }

  public async saveProject(payload: {
    project_id: string;
    name: string;
    objective?: string;
    architecture?: string;
    tech_stack?: string[];
    status?: string;
    user_approved: boolean;
  }): Promise<{ ok: boolean; project?: ProjectMemorySpace; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/projects`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.error?.message || data?.detail?.message || `HTTP ${res.status}` };
      }
      return { ok: true, project: data.project as ProjectMemorySpace };
    } catch {
      return { ok: false, error: 'Failed to save project space.' };
    }
  }

  public async deleteProject(projectId: string, deleteMemories = false): Promise<boolean> {
    try {
      const res = await fetch(
        `${this.baseUrl}/api/ai/memory-center/projects/${encodeURIComponent(projectId)}?delete_memories=${deleteMemories ? 'true' : 'false'}`,
        { method: 'DELETE' }
      );
      return res.ok;
    } catch {
      return false;
    }
  }

  public async listConversationSummaries(limit = 30): Promise<ConversationSummaryRecord[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/summaries?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.summaries || []) as ConversationSummaryRecord[];
    } catch {
      return [];
    }
  }

  public async listRetrievalHistory(limit = 40): Promise<RetrievalHistoryRecord[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/retrievals?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.retrievals || []) as RetrievalHistoryRecord[];
    } catch {
      return [];
    }
  }

  public async listUnfinishedTasks(limit = 20): Promise<TaskRestorationBrief[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/memory-center/continuity?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.unfinished_tasks || []) as TaskRestorationBrief[];
    } catch {
      return [];
    }
  }

  // ---- Phase 14: Local Multimodal Intelligence ----

  public async getMultimodalStatus(): Promise<MultimodalStatusResponse | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/status`, {
        signal: AbortSignal.timeout(4000)
      });
      if (!res.ok) return null;
      return (await res.json()) as MultimodalStatusResponse;
    } catch {
      return null;
    }
  }

  public async listMultimodalModels(refresh = false): Promise<MultimodalModelsSummary | null> {
    try {
      const res = await fetch(
        `${this.baseUrl}/api/ai/multimodal/models?refresh=${refresh ? 'true' : 'false'}`
      );
      if (!res.ok) return null;
      return (await res.json()) as MultimodalModelsSummary;
    } catch {
      return null;
    }
  }

  public async runMultimodalHealthCheck(modelId: string): Promise<MultimodalModelRecord | null> {
    try {
      const res = await fetch(
        `${this.baseUrl}/api/ai/multimodal/models/${encodeURIComponent(modelId)}/health-check`,
        { method: 'POST' }
      );
      const data = await res.json();
      return res.ok && data.ok ? (data.model as MultimodalModelRecord) : null;
    } catch {
      return null;
    }
  }

  public async setMultimodalPermission(
    permission: MultimodalPermissionKey,
    granted: boolean
  ): Promise<MultimodalPermissionsState | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/permissions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ permission, granted })
      });
      const data = await res.json();
      return res.ok && data.ok ? (data as MultimodalPermissionsState) : null;
    } catch {
      return null;
    }
  }

  public async analyzeVision(payload: {
    image_base64: string;
    source?: 'upload' | 'screenshot' | 'camera_frame';
    mode?: 'auto' | 'metadata' | 'ocr' | 'detect' | 'vqa';
    question?: string;
    max_resolution?: number;
    respect_frame_sampling?: boolean;
  }): Promise<VisionAnalyzeResponse> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/vision/analyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) {
        return {
          ok: false,
          analyzed: false,
          error_code: data?.detail?.code || `HTTP_${res.status}`,
          error: data?.detail?.message || data?.error || `HTTP ${res.status}`,
          local_only: true,
          cloud_fallback_used: false
        };
      }
      return data as VisionAnalyzeResponse;
    } catch (err) {
      return {
        ok: false,
        analyzed: false,
        error_code: 'BACKEND_UNREACHABLE',
        error: err instanceof Error ? err.message : 'Local backend unreachable.',
        local_only: true,
        cloud_fallback_used: false
      };
    }
  }

  public async reasonMultimodal(payload: {
    question: string;
    session_id?: string;
    project_id?: string | null;
    image_base64?: string;
    image_source?: 'upload' | 'screenshot' | 'camera_frame';
    vision_mode?: 'auto' | 'metadata' | 'ocr' | 'detect' | 'vqa';
    max_resolution?: number;
    speak_response?: boolean;
  }): Promise<MultimodalReasonResponse> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/reason`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) {
        return {
          ok: false,
          error_code: data?.detail?.code || `HTTP_${res.status}`,
          error: data?.detail?.message || data?.error || `HTTP ${res.status}`,
          provider_mode: 'LOCAL_ONLY',
          local_only: true,
          cloud_fallback_used: false,
          generated_by_local_model: false
        };
      }
      return data as MultimodalReasonResponse;
    } catch (err) {
      return {
        ok: false,
        error_code: 'BACKEND_UNREACHABLE',
        error: err instanceof Error ? err.message : 'Local backend unreachable.',
        provider_mode: 'LOCAL_ONLY',
        local_only: true,
        cloud_fallback_used: false,
        generated_by_local_model: false
      };
    }
  }

  public async interruptVoice(reason = 'Interrupted by user'): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/voice/interrupt`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason })
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async cancelMultimodal(modality?: 'vision' | 'voice'): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/cancel`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ modality: modality || null })
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  public async cleanupMultimodalMedia(sessionId?: string): Promise<{ removed_temp_files: number; cleared_session_visuals: number } | null> {
    try {
      const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/multimodal/cleanup${qs}`, { method: 'POST' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  // ---- Phase 15: Universal Device Ecosystem & Cross-Device Intelligence ----

  public async createPairingChallenge(platform: string, deviceName: string): Promise<{ ok: boolean; challenge_id?: string; pairing_code?: string; expires_at?: number; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/pairing/challenge`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ platform, device_name: deviceName })
      });
      const data = await res.json();
      return res.ok && data.ok ? data : { ok: false, error: data?.detail?.message || 'Failed to create challenge.' };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Network error.' };
    }
  }

  public async verifyPairing(payload: {
    challenge_id: string;
    pairing_code: string;
    device_id: string;
    name: string;
    platform: string;
    os_version?: string;
    capabilities?: string[];
  }): Promise<{ ok: boolean; device?: EcosystemDeviceRecord; session_token?: string; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/pairing/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      return res.ok && data.ok ? data : { ok: false, error: data?.detail?.message || 'Pairing verification failed.' };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Network error.' };
    }
  }

  public async getEcosystemDevices(): Promise<EcosystemDeviceRecord[]> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/devices`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.devices || []) as EcosystemDeviceRecord[];
    } catch {
      return [];
    }
  }

  public async revokeEcosystemDevice(deviceId: string): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/devices/${encodeURIComponent(deviceId)}/revoke`, {
        method: 'POST'
      });
      const data = await res.json();
      return res.ok && data.ok;
    } catch {
      return false;
    }
  }

  public async listEcosystemtasks(deviceId?: string): Promise<EcosystemTaskRecord[]> {
    try {
      const qs = deviceId ? `?device_id=${encodeURIComponent(deviceId)}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/tasks${qs}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.tasks || []) as EcosystemTaskRecord[];
    } catch {
      return [];
    }
  }

  public async listEcosystemTasks(deviceId?: string): Promise<EcosystemTaskRecord[]> {
    return this.listEcosystemtasks(deviceId);
  }

  public async createEcosystemTask(payload: {
    title: string;
    originating_device_id: string;
    execution_device_id: string;
    payload?: Record<string, unknown>;
    approval_token?: string;
  }): Promise<EcosystemTaskRecord | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/tasks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      return res.ok && data.ok ? (data.task as EcosystemTaskRecord) : null;
    } catch {
      return null;
    }
  }

  public async listEcosystemSync(scope?: string, scopeId?: string): Promise<EcosystemSyncRecord[]> {
    try {
      const params = new URLSearchParams();
      if (scope) params.set('scope', scope);
      if (scopeId) params.set('scope_id', scopeId);
      const query = params.toString() ? `?${params.toString()}` : '';
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/sync${query}`);
      if (!res.ok) return [];
      const data = await res.json();
      return (data.records || []) as EcosystemSyncRecord[];
    } catch {
      return [];
    }
  }

  public async putEcosystemSync(payload: {
    key: string;
    scope: string;
    scope_id: string;
    data: Record<string, unknown>;
    device_id?: string;
    expected_version?: number;
  }): Promise<{ ok: boolean; record?: EcosystemSyncRecord; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/sync`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      return res.ok && data.ok ? data : { ok: false, error: data?.detail?.message || 'Sync put failed.' };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Network error.' };
    }
  }

  public async getEcosystemAudit(limit = 30): Promise<Array<{ timestamp: number; action: string; device_id: string; details: string }>> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/ecosystem/audit?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return [];
      const data = await res.json();
      return data.audit_trail || [];
    } catch {
      return [];
    }
  }

  public async recordEcosystemHeartbeat(
    deviceId: string,
    companionHeaders?: { token: string; timestamp: number; nonce: string }
  ): Promise<boolean> {
    try {
      const headers: Record<string, string> = {};
      if (companionHeaders) {
        headers['X-Device-Id'] = deviceId;
        headers['X-Device-Token'] = companionHeaders.token;
        headers['X-Device-Timestamp'] = String(companionHeaders.timestamp);
        headers['X-Device-Nonce'] = companionHeaders.nonce;
      }
      const res = await fetch(
        `${this.baseUrl}/api/ai/ecosystem/devices/${encodeURIComponent(deviceId)}/heartbeat`,
        { method: 'POST', headers }
      );
      return res.ok;
    } catch {
      return false;
    }
  }

  public async getEcosystemDeviceCapabilities(deviceId: string): Promise<{
    ok: boolean;
    capabilities?: string[];
    status?: string;
  } | null> {
    try {
      const res = await fetch(
        `${this.baseUrl}/api/ai/ecosystem/devices/${encodeURIComponent(deviceId)}/capabilities`
      );
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  // ---- Phase 16: System Diagnostics, Backup, Recovery & Cleanup ----

  public async getSystemDiagnostics(): Promise<Record<string, unknown> | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/diagnostics`);
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  public async getSecretFreeConfigBackup(): Promise<Record<string, unknown> | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/config-backup`);
      if (!res.ok) return null;
      const data = await res.json();
      return (data.config || null) as Record<string, unknown> | null;
    } catch {
      return null;
    }
  }

  public async exportSystemBackup(options: {
    include_memories?: boolean;
    include_checkpoints?: boolean;
    include_config?: boolean;
    project_id?: string;
  } = {}): Promise<{ ok: boolean; saved_path?: string | null; bundle?: Record<string, unknown>; error?: string }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/backup/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          include_memories: options.include_memories ?? true,
          include_checkpoints: options.include_checkpoints ?? true,
          include_config: options.include_config ?? true,
          project_id: options.project_id || null
        })
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        return { ok: false, error: data?.detail?.message || `HTTP ${res.status}` };
      }
      return data;
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Python AI backend unreachable.' };
    }
  }

  public async restoreSystemBackup(payload: {
    bundle: Record<string, unknown>;
    dry_run?: boolean;
    confirm_overwrite?: boolean;
    user_approved?: boolean;
  }): Promise<{
    ok: boolean;
    dry_run?: boolean;
    conflicts_detected?: boolean;
    requires_overwrite_confirmation?: boolean;
    conflicts?: Array<Record<string, unknown>>;
    would_create_memories?: number;
    would_overwrite_memories?: number;
    would_create_projects?: number;
    restored_memories?: number;
    restored_projects?: number;
    restored_checkpoints?: number;
    message?: string;
    error?: string;
  }> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/backup/restore`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          bundle: payload.bundle,
          dry_run: payload.dry_run ?? true,
          confirm_overwrite: payload.confirm_overwrite ?? false,
          user_approved: payload.user_approved ?? true
        })
      });
      const data = await res.json();
      if (res.status === 409) {
        return { ok: false, ...(data?.detail || data) };
      }
      if (!res.ok) {
        return { ok: false, error: data?.detail?.message || `HTTP ${res.status}` };
      }
      return data;
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Python AI backend unreachable.' };
    }
  }

  public async getRecoveryBriefs(limit = 30): Promise<Record<string, unknown> | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/recovery?limit=${encodeURIComponent(String(limit))}`);
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  public async runSystemCleanup(): Promise<Record<string, unknown> | null> {
    try {
      const res = await fetch(`${this.baseUrl}/api/ai/system/cleanup`, { method: 'POST' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }
}

export interface MemoryRecord {
  id: string;
  category: string;
  key: string;
  value: string;
  source: string;
  project_id: string | null;
  importance: number;
  confidence: number;
  tags: string[];
  status: string;
  has_embedding: boolean;
  expires_at: number | null;
  last_accessed_at: number | null;
  access_count: number;
  created_at: number;
  updated_at: number;
  relevance_score?: number;
}

export interface MemoryConflictRecord {
  conflict_id: string;
  existing_memory_id: string;
  project_id: string | null;
  category: string;
  key: string;
  existing_value: string;
  proposed_value: string;
  status: string;
  created_at: number;
}

export interface ProjectMemorySpace {
  project_id: string;
  name: string;
  objective: string;
  architecture: string;
  tech_stack: string[];
  status: string;
  decisions: string[];
  known_bugs: string[];
  pending_work: string[];
  verified_milestones: string[];
  workspace_path: string;
  memory_count?: number;
  updated_at: number;
}

export interface ConversationSummaryRecord {
  summary_id: string;
  session_id: string;
  project_id: string | null;
  summary_text: string;
  turn_count: number;
  key_topics: string[];
  created_at: number;
}

export interface RetrievalHistoryRecord {
  retrieval_id: string;
  query: string;
  project_id: string | null;
  strategy: string;
  returned_ids: string[];
  returned_count: number;
  token_budget: number;
  tokens_used: number;
  created_at: number;
}

export interface TaskRestorationBrief {
  plan_id: string;
  session_id: string;
  user_request: string;
  status: string;
  stage: string;
  progress_percent: number;
  total_steps: number;
  completed_count: number;
  remaining_count: number;
  completed_steps: Array<{ step_id: string; title: string; status: string }>;
  remaining_steps: Array<{ step_id: string; title: string; status: string; risk_level: string; requires_approval: boolean }>;
  sensitive_remaining_steps: Array<{ step_id: string; title: string; risk_level: string }>;
  requires_confirmation_before_resume: boolean;
  can_resume: boolean;
  explanation: string;
}

export interface MemoryOverviewResponse {
  ok: boolean;
  health: {
    healthy: boolean;
    local_only: boolean;
    db_mode: string;
    journal_mode: string;
    db_size_bytes: number;
    total_memories: number;
    active_memories: number;
    embedded_active_memories: number;
    status_counts: Record<string, number>;
    category_counts: Record<string, number>;
    projects_count: number;
    pending_conflicts_count: number;
    conversation_summaries_count: number;
    retrieval_events_count: number;
  };
  embedding: {
    available: boolean;
    mode: string;
    model_name: string | null;
    local_only: boolean;
    external_api_used: boolean;
  };
  pending_conflicts: MemoryConflictRecord[];
  unfinished_tasks: TaskRestorationBrief[];
}

export interface MemorySearchResponse {
  ok: boolean;
  query: string;
  project_id: string | null;
  strategy: string;
  embedding_mode: string;
  memories: MemoryRecord[];
  context_block: string;
  token_budget: number;
  tokens_used: number;
}

export type MultimodalPermissionKey = 'microphone' | 'camera' | 'screenshot' | 'wake_word';

export interface MultimodalPermissionsState {
  permissions: Record<MultimodalPermissionKey, boolean>;
  recording_indicators: { microphone: boolean; camera: boolean };
  background_recording_allowed: boolean;
  temp_media_files: number;
  updated_at: number;
}

export interface MultimodalModelRecord {
  model_id: string;
  name: string;
  model_type: 'stt' | 'tts' | 'ocr' | 'vision_vlm' | 'object_detection' | 'wake_word';
  runtime: string;
  installed: boolean;
  hardware_compatibility: string;
  loading_status: string;
  availability: string;
  inference_health_status: 'untested' | 'passed' | 'failed' | 'unavailable';
  ready: boolean;
  last_health_check_at: number | null;
  last_health_error: string | null;
  model_path: string | null;
  notes: string;
}

export interface MultimodalModelsSummary {
  total_models: number;
  installed_count: number;
  verified_ready_count: number;
  auto_download_enabled: boolean;
  cloud_fallback_used: boolean;
  models: MultimodalModelRecord[];
}

export interface MultimodalStatusResponse {
  ok: boolean;
  provider_mode: 'LOCAL_ONLY';
  local_only: boolean;
  cloud_fallback_used: boolean;
  auto_download_enabled: boolean;
  voice: {
    state: string;
    last_error: string | null;
    wake_word: string;
    wake_word_enabled: boolean;
    microphone_permission: boolean;
    stt_backend_attached: boolean;
    tts_backend_attached: boolean;
  };
  vision: {
    status: string;
    last_error: string | null;
    ocr_available: boolean;
    detector_available: boolean;
    vlm_available: boolean;
    camera_permission: boolean;
    screenshot_permission: boolean;
  };
  privacy: MultimodalPermissionsState;
  resources: {
    hardware_profile: string;
    default_max_image_dim: number;
    min_frame_interval_ms: number;
    target_camera_sample_hz: number;
    min_free_ram_mb: number;
    available_ram_mb: number;
    limits: {
      max_concurrent_vision: number;
      max_concurrent_voice: number;
      max_pending_vision: number;
      max_pending_voice: number;
    };
    active: {
      vision: number;
      voice: number;
      pending_vision: number;
      pending_voice: number;
    };
    counters: {
      dropped_frames: number;
      rejected_queue: number;
      cancelled_jobs: number;
    };
    benchmark_note: string;
  };
  models_summary: MultimodalModelsSummary;
}

export interface VisionAnalyzeResponse {
  ok: boolean;
  analyzed: boolean;
  skipped_frame_sampling?: boolean;
  source?: string;
  mode?: string;
  capability_level?: string;
  visual_understanding_available?: boolean;
  limitation_note?: string | null;
  metadata?: {
    format: string;
    mime_type: string;
    width: number;
    height: number;
    size_bytes: number;
    aspect_ratio: number;
    sha256: string;
    target_max_resolution?: number;
    downscale_recommended?: boolean;
  };
  ocr?: { available: boolean; runtime: string | null; text: string; error: string | null };
  detection?: { available: boolean; objects: unknown[]; scenes: string[]; error: string | null };
  vlm?: { available: boolean; runtime: string | null; model_id: string | null; answer: string | null; error: string | null };
  privacy?: {
    sensitive_content_detected: boolean;
    sensitive_reasons: string[];
    allow_auto_memory_save: boolean;
    temp_cleaned: boolean;
  };
  error_code?: string;
  error?: string;
  generated_by_local_model?: boolean;
  local_only: boolean;
  cloud_fallback_used: boolean;
  duration_ms?: number;
}

export interface MultimodalReasonResponse {
  ok: boolean;
  session_id?: string;
  stage?: string;
  question?: string;
  reply?: string;
  model_id?: string;
  runtime?: string;
  visual_capability_level?: string;
  uncertainty_notes?: string[];
  vision?: VisionAnalyzeResponse | null;
  error_code?: string;
  error?: string;
  provider_mode: 'LOCAL_ONLY';
  local_only: boolean;
  cloud_fallback_used: boolean;
  generated_by_local_model: boolean;
}

export interface EcosystemDeviceRecord {
  device_id: string;
  name: string;
  platform: string;
  os_version: string;
  status: string;
  paired_at: number;
  last_health_check_at: number;
  revoked: boolean;
  capabilities: string[];
  metadata: Record<string, unknown>;
}

export interface EcosystemTaskRecord {
  task_id: string;
  title: string;
  originating_device_id: string;
  execution_device_id: string;
  status: string;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  approval_token: string | null;
  created_at: number;
  updated_at: number;
  version: number;
}

export interface EcosystemSyncRecord {
  key: string;
  scope: string;
  scope_id: string;
  data: Record<string, unknown>;
  version: number;
  updated_at: number;
  device_id: string;
}

export const localBrainClient = new LocalBrainClient();
