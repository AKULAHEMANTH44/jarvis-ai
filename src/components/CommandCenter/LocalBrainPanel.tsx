import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Cpu,
  RefreshCw,
  Send,
  StopCircle,
  Loader2,
  HardDrive,
  AlertTriangle,
  WifiOff,
  CheckCircle2,
  X
} from 'lucide-react';
import {
  localBrainClient,
  LocalBrainMetrics,
  LocalBrainStatus,
  LocalModelEntry,
  OfflineBrainMode
} from '../../services/localBrainClient';
import { UnifiedAssistantTab } from './UnifiedAssistantTab';
import { MemoryCenterTab } from './MemoryCenterTab';
import { MultimodalTab } from './MultimodalTab';
import { DevicesCenterTab } from './DevicesCenterTab';

interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  metrics?: LocalBrainMetrics;
  error?: boolean;
}

interface LocalBrainPanelProps {
  onClose?: () => void;
}

const MODE_STYLE: Record<OfflineBrainMode, string> = {
  LOCAL_MODEL_READY: 'bg-emerald-500/15 border-emerald-400/50 text-emerald-300',
  LOCAL_MODEL_LOADING: 'bg-cyan-500/15 border-cyan-400/50 text-cyan-200',
  LOCAL_MODEL_NOT_INSTALLED: 'bg-amber-500/15 border-amber-400/50 text-amber-300',
  LOCAL_MODEL_UNAVAILABLE: 'bg-zinc-700/40 border-zinc-500/50 text-zinc-200',
  LOCAL_MODEL_ERROR: 'bg-rose-500/15 border-rose-400/50 text-rose-300'
};

export const LocalBrainPanel: React.FC<LocalBrainPanelProps> = ({ onClose }) => {
  const [status, setStatus] = useState<LocalBrainStatus | null>(null);
  const [models, setModels] = useState<LocalModelEntry[]>([]);
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [modelsDir, setModelsDir] = useState<string>('ai_backend/models');
  const [backendReachable, setBackendReachable] = useState<boolean>(false);
  const [loadingStatus, setLoadingStatus] = useState<boolean>(false);
  const [loadingModel, setLoadingModel] = useState<boolean>(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  // Model configuration tuned for Intel Core i7-1185G7 / 16 GB RAM
  const [nCtx, setNCtx] = useState<number>(4096);
  const [nThreads, setNThreads] = useState<number>(4);
  const [temperature, setTemperature] = useState<number>(0.4);
  const [maxTokens, setMaxTokens] = useState<number>(512);

  // Streaming conversation state
  const [sessionId, setSessionId] = useState<string>(() => `brain-${Date.now().toString(36)}`);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [prompt, setPrompt] = useState<string>('');
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [lastMetrics, setLastMetrics] = useState<LocalBrainMetrics | null>(null);
  const [activeTab, setActiveTab] = useState<'chat' | 'planner' | 'registry' | 'memory' | 'multimodal' | 'devices'>('chat');
  const abortRef = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    setLoadingStatus(true);
    try {
      const [st, mdl] = await Promise.all([
        localBrainClient.getStatus(),
        localBrainClient.listModels(nCtx)
      ]);
      if (!st) {
        setBackendReachable(false);
        setStatus(null);
        setStatusError(
          `Python Local AI Backend is offline at ${localBrainClient.getBaseUrl()}. Start with: uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000`
        );
        return;
      }
      setBackendReachable(true);
      setStatus(st);
      setStatusError(null);
      if (st.streaming?.last_metrics) {
        setLastMetrics(st.streaming.last_metrics);
      }
      if (mdl) {
        setModels(mdl.models || []);
        setModelsDir(mdl.models_dir || 'ai_backend/models');
        if (!selectedModel && mdl.models && mdl.models.length > 0) {
          const valid = mdl.models.find((m) => m.gguf_valid) || mdl.models[0];
          setSelectedModel(valid.id);
        }
      }
    } finally {
      setLoadingStatus(false);
    }
  }, [nCtx, selectedModel]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleLoadModel = async () => {
    if (!selectedModel) return;
    setLoadingModel(true);
    setStatusError(null);
    const res = await localBrainClient.loadModel({
      model_id: selectedModel,
      n_ctx: nCtx,
      n_threads: nThreads
    });
    if (!res.ok) {
      setStatusError(res.error || 'Failed to load local GGUF model.');
    }
    await refresh();
    setLoadingModel(false);
  };

  const handleUnloadModel = async () => {
    setLoadingModel(true);
    await localBrainClient.unloadModel();
    await refresh();
    setLoadingModel(false);
  };

  const handleSend = async () => {
    const clean = prompt.trim();
    if (!clean || isStreaming) return;
    const userTurn: ChatTurn = { id: `u-${Date.now()}`, role: 'user', text: clean };
    const assistantId = `a-${Date.now() + 1}`;
    setTurns((prev) => [...prev, userTurn, { id: assistantId, role: 'assistant', text: '' }]);
    setPrompt('');
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const res = await localBrainClient.streamChat({
      message: clean,
      sessionId,
      temperature,
      maxTokens,
      signal: controller.signal,
      onMeta: (meta) => {
        if (meta.session_id) setSessionId(meta.session_id);
      },
      onToken: (_delta, accumulated) => {
        setTurns((prev) => prev.map((t) => (t.id === assistantId ? { ...t, text: accumulated } : t)));
      }
    });

    abortRef.current = null;
    setIsStreaming(false);

    if (res.metrics) setLastMetrics(res.metrics);
    setTurns((prev) =>
      prev.map((t) =>
        t.id === assistantId
          ? {
              ...t,
              text: res.ok
                ? res.text
                : res.aborted
                ? `${t.text}\n[Generation cancelled by user]`
                : res.error || 'Local model unavailable. No cloud fallback was used.',
              metrics: res.metrics,
              error: !res.ok && !res.aborted
            }
          : t
      )
    );
    void refresh();
  };

  const handleCancel = () => {
    abortRef.current?.abort();
  };

  const currentMode: OfflineBrainMode = loadingModel
    ? 'LOCAL_MODEL_LOADING'
    : status?.mode || 'LOCAL_MODEL_UNAVAILABLE';

  return (
    <section aria-label="Local AI Brain" className="space-y-4 font-mono text-xs text-cyan-50">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl bg-[#04101f]/90 border border-cyan-500/30">
        <div>
          <h2 className="font-orbitron text-sm md:text-base font-bold tracking-[0.16em] text-white flex items-center gap-2">
            <Cpu className="w-4 h-4 text-cyan-400" /> LOCAL AI BRAIN (OFFLINE GGUF)
          </h2>
          <p className="text-[11px] text-cyan-300/75 mt-0.5">
            Direct localhost inference via llama.cpp · No API keys · No silent cloud fallback.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`px-2.5 py-1 rounded border text-[10px] tracking-wider flex items-center gap-1.5 ${MODE_STYLE[currentMode]}`}>
            {currentMode === 'LOCAL_MODEL_READY' ? (
              <CheckCircle2 className="w-3 h-3" />
            ) : currentMode === 'LOCAL_MODEL_LOADING' ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <WifiOff className="w-3 h-3" />
            )}
            {currentMode}
          </span>
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={loadingStatus}
            className="p-2 rounded-lg border border-cyan-500/30 hover:bg-cyan-500/15 text-cyan-200"
            title="Refresh local model status"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingStatus ? 'animate-spin' : ''}`} />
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

      {statusError && (
        <div className="flex items-start gap-2.5 p-3 rounded-lg bg-amber-500/10 border border-amber-400/40 text-amber-200 text-[11px]">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
          <div>{statusError}</div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left: Model Selector, Config & Telemetry */}
        <div className="lg:col-span-4 space-y-3">
          <div className="p-3.5 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-3">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300 flex items-center gap-1.5">
              <HardDrive className="w-3.5 h-3.5" /> LOCAL GGUF MODEL
            </h3>
            <div className="text-[10px] text-cyan-400/75 break-all">Folder: {modelsDir}</div>

            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              disabled={!backendReachable || models.length === 0}
              className="w-full bg-black/60 border border-cyan-500/30 rounded-lg px-2.5 py-2 text-cyan-100"
            >
              {models.length === 0 ? (
                <option value="">No .gguf model installed</option>
              ) : (
                models.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name} ({m.size_mb.toFixed(0)} MB{m.quantization ? ` · ${m.quantization}` : ''}{m.gguf_valid ? '' : ' · INVALID'})
                  </option>
                ))
              )}
            </select>

            <div className="grid grid-cols-2 gap-2">
              <label className="block">
                <span className="text-[10px] text-cyan-400/80">Context (n_ctx)</span>
                <input
                  type="number"
                  min={512}
                  max={16384}
                  step={512}
                  value={nCtx}
                  onChange={(e) => setNCtx(Number(e.target.value) || 4096)}
                  className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-cyan-400/80">CPU Threads</span>
                <input
                  type="number"
                  min={1}
                  max={32}
                  value={nThreads}
                  onChange={(e) => setNThreads(Number(e.target.value) || 4)}
                  className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-cyan-400/80">Temperature</span>
                <input
                  type="number"
                  min={0}
                  max={2}
                  step={0.1}
                  value={temperature}
                  onChange={(e) => setTemperature(Number(e.target.value))}
                  className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-cyan-400/80">Max Tokens</span>
                <input
                  type="number"
                  min={16}
                  max={4096}
                  step={64}
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(Number(e.target.value) || 512)}
                  className="mt-1 w-full bg-black/60 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
                />
              </label>
            </div>

            <div className="flex gap-2">
              <button
                type="button"
                disabled={!backendReachable || !selectedModel || loadingModel}
                onClick={handleLoadModel}
                className="flex-1 py-1.5 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold disabled:opacity-40 flex items-center justify-center gap-1"
              >
                {loadingModel && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Load Model
              </button>
              <button
                type="button"
                disabled={!backendReachable || !status?.loaded_model || loadingModel}
                onClick={handleUnloadModel}
                className="px-3 py-1.5 rounded-lg border border-rose-400/50 text-rose-300 hover:bg-rose-500/15 disabled:opacity-40"
              >
                Unload
              </button>
            </div>

            {status?.detail && (
              <p className="text-[10px] text-cyan-200/75 leading-relaxed border-t border-cyan-500/15 pt-2">
                {status.detail}
              </p>
            )}
          </div>

          {/* Performance & RAM Stats */}
          <div className="p-3.5 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 space-y-1.5 text-[11px]">
            <h3 className="font-orbitron text-[11px] tracking-widest text-cyan-300 mb-1">
              PERFORMANCE &amp; MEMORY
            </h3>
            <div className="flex justify-between">
              <span className="text-cyan-400/75">Active Model:</span>
              <span className="text-white truncate max-w-[160px]">{status?.loaded_model?.model_id || 'None'}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-cyan-400/75">Host RAM Free:</span>
              <span className="text-white">
                {status?.memory ? `${(status.memory.available_mb / 1024).toFixed(1)} / ${(status.memory.total_mb / 1024).toFixed(1)} GB` : '—'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-cyan-400/75">First-Token Latency:</span>
              <span className="text-white">
                {lastMetrics?.first_token_latency_ms != null ? `${lastMetrics.first_token_latency_ms} ms` : '—'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-cyan-400/75">Throughput:</span>
              <span className="text-white">
                {lastMetrics?.tokens_per_second != null ? `${lastMetrics.tokens_per_second} tok/s` : '—'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-cyan-400/75">Last Completion:</span>
              <span className="text-white">
                {lastMetrics ? `${lastMetrics.duration_ms} ms` : '—'}
              </span>
            </div>
          </div>
        </div>

        {/* Right: Streaming Chat & Phase 11 Unified Console */}
        <div className="lg:col-span-8 flex flex-col p-4 rounded-xl bg-[#04101f]/80 border border-cyan-500/25 min-h-[420px]">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 mb-3 border-b border-cyan-500/20 text-[10px] text-cyan-400/80">
            <div className="flex items-center gap-1.5">
              {(
                [
                  { id: 'chat', label: 'Local Chat' },
                  { id: 'planner', label: 'Unified Plan & Tools' },
                  { id: 'registry', label: `Agents & Registry (${status?.available_tools_count ?? 0})` },
                  { id: 'memory', label: `Memory Center (${status?.memory_entries_count ?? 0})` },
                  { id: 'multimodal', label: 'Multimodal' },
                  { id: 'devices', label: 'Devices Center' }
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`px-2.5 py-1 rounded border text-[10px] transition ${
                    activeTab === tab.id
                      ? 'bg-cyan-500/20 border-cyan-400 text-white font-bold'
                      : 'border-cyan-500/25 text-cyan-300/80 hover:bg-cyan-500/10'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <span>SESSION: {sessionId}</span>
          </div>

          {activeTab === 'devices' ? (
            <DevicesCenterTab backendReachable={backendReachable} />
          ) : activeTab === 'multimodal' ? (
            <MultimodalTab sessionId={sessionId} backendReachable={backendReachable} />
          ) : activeTab === 'memory' ? (
            <MemoryCenterTab backendReachable={backendReachable} />
          ) : activeTab !== 'chat' ? (
            <UnifiedAssistantTab
              mode={activeTab}
              sessionId={sessionId}
              backendReachable={backendReachable}
              modelReady={currentMode === 'LOCAL_MODEL_READY'}
            />
          ) : (
            <>

          <div className="flex-1 overflow-y-auto space-y-3 pr-1 max-h-[380px]">
            {turns.length === 0 ? (
              <div className="py-16 text-center text-cyan-400/60 space-y-1">
                <p>Ask any question to stream a genuine response from your loaded local GGUF model.</p>
                <p className="text-[10px]">
                  If no model is loaded, JARVIS clearly discloses it instead of simulating answers.
                </p>
              </div>
            ) : (
              turns.map((turn) => (
                <div
                  key={turn.id}
                  className={`p-3 rounded-lg border whitespace-pre-wrap break-words ${
                    turn.role === 'user'
                      ? 'bg-cyan-500/10 border-cyan-400/30 text-white ml-8'
                      : turn.error
                      ? 'bg-rose-500/10 border-rose-400/40 text-rose-200 mr-8'
                      : 'bg-black/45 border-cyan-500/20 text-cyan-50 mr-8'
                  }`}
                >
                  <div className="text-[9px] uppercase tracking-widest text-cyan-400/75 mb-1">
                    {turn.role === 'user' ? 'USER' : 'J.A.R.V.I.S. (LOCAL GGUF)'}
                  </div>
                  <div>{turn.text || (isStreaming ? 'Generating…' : '')}</div>
                  {turn.metrics && (
                    <div className="mt-1.5 text-[9px] text-cyan-400/60">
                      {turn.metrics.duration_ms} ms
                      {turn.metrics.tokens_per_second != null ? ` · ${turn.metrics.tokens_per_second} tok/s` : ''}
                      {turn.metrics.first_token_latency_ms != null ? ` · TTFT ${turn.metrics.first_token_latency_ms} ms` : ''}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <div className="pt-3 mt-3 border-t border-cyan-500/20 flex gap-2">
            <input
              type="text"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
              placeholder="Ask your local model (e.g. Explain quantum computing)..."
              disabled={isStreaming}
              className="flex-1 bg-black/60 border border-cyan-500/30 rounded-lg px-3 py-2 text-cyan-50 placeholder:text-cyan-500/40 focus:outline-none focus:border-cyan-400"
            />
            {isStreaming ? (
              <button
                type="button"
                onClick={handleCancel}
                className="px-3.5 py-2 rounded-lg border border-rose-400/60 bg-rose-500/20 text-rose-200 font-bold flex items-center gap-1.5"
              >
                <StopCircle className="w-3.5 h-3.5" /> Cancel
              </button>
            ) : (
              <button
                type="button"
                disabled={!prompt.trim() || !backendReachable}
                onClick={() => void handleSend()}
                className="px-3.5 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold disabled:opacity-40 flex items-center gap-1.5"
              >
                <Send className="w-3.5 h-3.5" /> Send
              </button>
            )}
          </div>
            </>
          )}
        </div>
      </div>
    </section>
  );
};
