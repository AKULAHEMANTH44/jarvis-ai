import React, { useCallback, useEffect, useState } from 'react';
import { Sparkles, RefreshCw, ShieldAlert, Cpu, WifiOff, RotateCcw } from 'lucide-react';
import { contextualAI } from '../../services/contextualAI';
import { localBrainClient, LocalBrainStatus } from '../../services/localBrainClient';
import { BackendLLMStatusResponse, LLMMode, ProviderStatusDetail } from '../../types/assistant';

interface LLMStatusPanelProps {
  provider: string;
  hasApiKey: boolean;
  onOpenAIConfig: () => void;
}

export type LocalEngineDisplayState =
  | 'LOCAL MODEL READY'
  | 'LOCAL MODEL LOADED'
  | 'LOCAL MODEL LOADING'
  | 'LOCAL MODEL NOT FOUND'
  | 'LOCAL INFERENCE FAILED'
  | 'LOCAL MODEL UNAVAILABLE';

export interface DerivedLocalEngineInfo {
  state: LocalEngineDisplayState;
  headline: string;
  reason: string;
  modelName: string | null;
  runtimeName: string | null;
  nCtx: number | null;
  nThreads: number | null;
  discoveredModelsCount: number;
  validModelsCount: number;
  verifiedReady: boolean;
  badgeStyle: string;
  dotStyle: string;
}

/**
 * Derive honest local GGUF engine status strictly from the Python Local AI
 * backend health response — never from a hardcoded frontend flag.
 */
export function deriveLocalEngineStatus(
  brainStatus: LocalBrainStatus | null,
  brainProbeFailed: boolean
): DerivedLocalEngineInfo {
  if (brainProbeFailed || !brainStatus) {
    return {
      state: 'LOCAL MODEL UNAVAILABLE',
      headline: 'LOCAL AI ENGINE: NOT CONFIGURED',
      reason: 'No local GGUF model is loaded. Python local AI backend is unreachable on 127.0.0.1:8000.',
      modelName: null,
      runtimeName: null,
      nCtx: null,
      nThreads: null,
      discoveredModelsCount: 0,
      validModelsCount: 0,
      verifiedReady: false,
      badgeStyle: 'text-zinc-300 bg-zinc-900/70 border-zinc-600/50',
      dotStyle: 'bg-zinc-500'
    };
  }

  const loaded = brainStatus.loaded_model;
  const discovered = brainStatus.discovered_models_count ?? 0;
  const valid = brainStatus.valid_models_count ?? 0;

  if (brainStatus.mode === 'LOCAL_MODEL_READY' && loaded) {
    return {
      state: 'LOCAL MODEL READY',
      headline: 'LOCAL MODEL LOADED',
      reason: brainStatus.detail || 'Verified local GGUF model loaded and ready for offline inference.',
      modelName: loaded.model_id,
      runtimeName: loaded.runtime_name,
      nCtx: loaded.n_ctx,
      nThreads: loaded.n_threads,
      discoveredModelsCount: discovered,
      validModelsCount: valid,
      verifiedReady: true,
      badgeStyle: 'text-emerald-300 bg-emerald-950/60 border-emerald-500/50',
      dotStyle: 'bg-emerald-400'
    };
  }

  if (loaded) {
    return {
      state: 'LOCAL MODEL LOADED',
      headline: 'LOCAL MODEL LOADED',
      reason: brainStatus.detail || 'Model loaded; awaiting readiness check.',
      modelName: loaded.model_id,
      runtimeName: loaded.runtime_name,
      nCtx: loaded.n_ctx,
      nThreads: loaded.n_threads,
      discoveredModelsCount: discovered,
      validModelsCount: valid,
      verifiedReady: false,
      badgeStyle: 'text-cyan-300 bg-cyan-950/60 border-cyan-500/50',
      dotStyle: 'bg-cyan-400'
    };
  }

  if (brainStatus.mode === 'LOCAL_MODEL_LOADING') {
    return {
      state: 'LOCAL MODEL LOADING',
      headline: 'LOCAL AI ENGINE: LOADING',
      reason: brainStatus.detail || 'Loading local GGUF model weights into RAM...',
      modelName: null,
      runtimeName: null,
      nCtx: null,
      nThreads: null,
      discoveredModelsCount: discovered,
      validModelsCount: valid,
      verifiedReady: false,
      badgeStyle: 'text-cyan-200 bg-cyan-950/60 border-cyan-400/50',
      dotStyle: 'bg-cyan-300'
    };
  }

  if (brainStatus.mode === 'LOCAL_MODEL_ERROR') {
    return {
      state: 'LOCAL INFERENCE FAILED',
      headline: 'LOCAL AI ENGINE: ERROR',
      reason: brainStatus.last_error || brainStatus.detail || 'Local model inference or load failed.',
      modelName: null,
      runtimeName: null,
      nCtx: null,
      nThreads: null,
      discoveredModelsCount: discovered,
      validModelsCount: valid,
      verifiedReady: false,
      badgeStyle: 'text-rose-300 bg-rose-950/60 border-rose-500/50',
      dotStyle: 'bg-rose-500'
    };
  }

  if (brainStatus.mode === 'LOCAL_MODEL_NOT_INSTALLED' || valid === 0) {
    return {
      state: 'LOCAL MODEL NOT FOUND',
      headline: 'LOCAL AI ENGINE: NOT CONFIGURED',
      reason: 'No local GGUF model is loaded.',
      modelName: null,
      runtimeName: null,
      nCtx: null,
      nThreads: null,
      discoveredModelsCount: discovered,
      validModelsCount: valid,
      verifiedReady: false,
      badgeStyle: 'text-amber-300 bg-amber-950/60 border-amber-500/50',
      dotStyle: 'bg-amber-400'
    };
  }

  return {
    state: 'LOCAL MODEL UNAVAILABLE',
    headline: 'LOCAL AI ENGINE: NOT CONFIGURED',
    reason: brainStatus.detail || 'No local GGUF model is loaded.',
    modelName: null,
    runtimeName: null,
    nCtx: null,
    nThreads: null,
    discoveredModelsCount: discovered,
    validModelsCount: valid,
    verifiedReady: false,
    badgeStyle: 'text-zinc-300 bg-zinc-900/70 border-zinc-600/50',
    dotStyle: 'bg-zinc-500'
  };
}

/**
 * Derive honest status label for optional cloud adapters.
 * Never reports CONNECTED or ACTIVE PRIMARY when local-only mode is active or disabled.
 */
export function deriveCloudAdapterBadge(
  detail: ProviderStatusDetail | undefined,
  mode: LLMMode,
  cloudEnabled: boolean
): { label: string; style: string; dot: string } {
  const isLocalMode = mode === 'LOCAL_ONLY' || mode === 'LOCAL_HYBRID' || !cloudEnabled;
  if (isLocalMode || !detail || detail.status === 'disabled') {
    return {
      label: 'DISABLED',
      style: 'text-zinc-400 bg-zinc-900/70 border-zinc-700/50',
      dot: 'bg-zinc-600'
    };
  }
  if (detail.status === 'not_configured' || !detail.configured) {
    return {
      label: 'NOT CONFIGURED',
      style: 'text-zinc-400 bg-zinc-900/70 border-zinc-700/50',
      dot: 'bg-zinc-600'
    };
  }
  if (detail.status === 'rate_limited') {
    return {
      label: 'RATE LIMITED',
      style: 'text-amber-300 bg-amber-950/60 border-amber-500/40',
      dot: 'bg-amber-400'
    };
  }
  if (detail.status === 'error') {
    return {
      label: 'ERROR',
      style: 'text-rose-300 bg-rose-950/60 border-rose-500/40',
      dot: 'bg-rose-500'
    };
  }
  if (detail.status === 'connected') {
    return {
      label: 'OPTIONAL READY',
      style: 'text-cyan-300 bg-cyan-950/60 border-cyan-500/40',
      dot: 'bg-cyan-400'
    };
  }
  return {
    label: 'DISABLED',
    style: 'text-zinc-400 bg-zinc-900/70 border-zinc-700/50',
    dot: 'bg-zinc-600'
  };
}

export const LLMStatusPanel: React.FC<LLMStatusPanelProps> = ({
  onOpenAIConfig
}) => {
  const [brainStatus, setBrainStatus] = useState<LocalBrainStatus | null>(null);
  const [brainProbeFailed, setBrainProbeFailed] = useState<boolean>(false);
  const [backendStatus, setBackendStatus] = useState<BackendLLMStatusResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [currentMode, setCurrentMode] = useState<LLMMode>(
    contextualAI.getConfig().backendMode || 'LOCAL_ONLY'
  );

  const fetchStatus = useCallback(async () => {
    setIsLoading(true);
    try {
      const activeMode = contextualAI.getConfig().backendMode || 'LOCAL_ONLY';
      const [localRes, nodeRes] = await Promise.all([
        localBrainClient.getStatus(),
        contextualAI.getBackendStatus(activeMode)
      ]);
      setBrainStatus(localRes);
      setBrainProbeFailed(!localRes);
      setBackendStatus(nodeRes);

      if (nodeRes?.mode) {
        setCurrentMode(nodeRes.mode);
      } else {
        setCurrentMode(activeMode);
      }
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchStatus();
    const interval = setInterval(() => void fetchStatus(), 30000);
    return () => clearInterval(interval);
  }, [fetchStatus]);

  const handleEnforceLocalOnly = async () => {
    contextualAI.clearStaleProviderState();
    setCurrentMode('LOCAL_ONLY');
    await contextualAI.setBackendMode('LOCAL_ONLY');
    await fetchStatus();
  };

  const localInfo = deriveLocalEngineStatus(brainStatus, brainProbeFailed);
  const isLocalOnly = currentMode === 'LOCAL_ONLY' || currentMode === 'LOCAL_HYBRID';
  const cloudEnabled = Boolean(backendStatus?.cloudEnabled) && !isLocalOnly;

  const geminiBadge = deriveCloudAdapterBadge(backendStatus?.gemini, currentMode, cloudEnabled);
  const groqBadge = deriveCloudAdapterBadge(backendStatus?.groq, currentMode, cloudEnabled);

  const activeProviderLabel = isLocalOnly
    ? localInfo.verifiedReady
      ? `Local GGUF (${localInfo.modelName})`
      : 'None (Local Model Not Loaded)'
    : backendStatus?.activeProvider === 'GEMINI' && backendStatus.gemini.configured
    ? 'Gemini (Optional Cloud)'
    : backendStatus?.activeProvider === 'GROQ' && backendStatus.groq.configured
    ? 'Groq (Optional Cloud)'
    : 'None (No Active Provider)';

  return (
    <div className="bg-[#020814]/90 border border-cyan-500/30 rounded-xl p-3 flex flex-col space-y-2.5 shadow-[0_0_20px_rgba(0,240,255,0.1)]">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-cyan-500/20 pb-1.5">
        <div className="flex items-center gap-1.5 flex-wrap">
          <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
          <span className="font-orbitron font-bold text-[11px] text-white tracking-wider">
            LLM NEURAL BACKEND
          </span>
          <span className="flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-mono border border-cyan-500/40 bg-cyan-950/40 text-cyan-200 ml-1">
            {isLocalOnly && <WifiOff className="w-2.5 h-2.5 text-emerald-400" />}
            <span>MODE: {currentMode}</span>
          </span>
          {!isLocalOnly && (
            <button
              type="button"
              onClick={handleEnforceLocalOnly}
              title="Switch back to strict LOCAL_ONLY offline mode and clear stale cloud selection"
              className="flex items-center gap-1 px-1.5 py-0.5 rounded text-[8px] font-mono border border-amber-500/50 bg-amber-950/40 text-amber-200 hover:bg-amber-900/50"
            >
              <RotateCcw className="w-2.5 h-2.5" />
              Reset to LOCAL_ONLY
            </button>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void fetchStatus()}
            disabled={isLoading}
            title="Probe local Python AI backend health"
            className="text-cyan-400 hover:text-white transition-colors"
          >
            <RefreshCw className={`w-3 h-3 ${isLoading ? 'animate-spin text-cyan-200' : ''}`} />
          </button>
          <button
            type="button"
            onClick={onOpenAIConfig}
            className="text-[9px] font-mono text-cyan-300 hover:text-white underline decoration-cyan-500/50"
          >
            Configure
          </button>
        </div>
      </div>

      {/* Primary Local AI Engine Card (Verified from Python Local Brain on 127.0.0.1:8000) */}
      <div className="p-2.5 rounded bg-black/60 border border-cyan-500/30 font-mono text-[10px] space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-white font-bold tracking-wide flex items-center gap-1.5">
            <Cpu className="w-3.5 h-3.5 text-cyan-300" />
            <span>{localInfo.headline}</span>
            <span className="text-[8px] px-1 py-0.2 rounded bg-cyan-950 border border-cyan-500/40 text-cyan-200">
              PRIMARY
            </span>
          </span>
          <div className="flex items-center gap-1.5">
            <span className={`px-1.5 py-0.5 rounded text-[8px] border font-bold uppercase ${localInfo.badgeStyle}`}>
              {localInfo.state}
            </span>
            <span className={`w-2 h-2 rounded-full shrink-0 ${localInfo.dotStyle}`} />
          </div>
        </div>

        {localInfo.modelName ? (
          <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-[9px] text-cyan-300/90">
            <div className="truncate">Model: <span className="text-white">{localInfo.modelName}</span></div>
            <div className="truncate">Runtime: <span className="text-white">{localInfo.runtimeName || 'llama.cpp'}</span></div>
            <div>Context: <span className="text-white">{localInfo.nCtx ?? '—'} tok</span></div>
            <div>
              Free RAM:{' '}
              <span className="text-white">
                {brainStatus?.memory
                  ? `${(brainStatus.memory.available_mb / 1024).toFixed(1)} / ${(brainStatus.memory.total_mb / 1024).toFixed(1)} GB`
                  : '—'}
              </span>
            </div>
          </div>
        ) : (
          <div className="text-[9px] text-amber-200/90 flex items-start gap-1.5">
            <ShieldAlert className="w-3 h-3 text-amber-400 shrink-0 mt-0.5" />
            <span>
              Reason: {localInfo.reason}
              {brainStatus && localInfo.validModelsCount > 0
                ? ` (${localInfo.validModelsCount} local .gguf file(s) discovered — load one in AI Core.)`
                : ''}
            </span>
          </div>
        )}
      </div>

      {/* Optional Cloud Adapters (Disabled in LOCAL_ONLY mode — never fallback automatically) */}
      <div className="grid grid-cols-2 gap-2 font-mono text-[9px]">
        <div className="p-2 rounded bg-black/40 border border-zinc-700/40 flex flex-col justify-between space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-zinc-300 font-semibold">Google Gemini</span>
            <span className={`w-1.5 h-1.5 rounded-full ${geminiBadge.dot}`} />
          </div>
          <div className="flex items-center justify-between">
            <span className="text-[8px] text-zinc-500">Optional Cloud</span>
            <span className={`px-1.5 py-0.5 rounded text-[8px] border font-bold uppercase ${geminiBadge.style}`}>
              {geminiBadge.label}
            </span>
          </div>
        </div>

        <div className="p-2 rounded bg-black/40 border border-zinc-700/40 flex flex-col justify-between space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-zinc-300 font-semibold">Groq</span>
            <span className={`w-1.5 h-1.5 rounded-full ${groqBadge.dot}`} />
          </div>
          <div className="flex items-center justify-between">
            <span className="text-[8px] text-zinc-500">Optional Cloud</span>
            <span className={`px-1.5 py-0.5 rounded text-[8px] border font-bold uppercase ${groqBadge.style}`}>
              {groqBadge.label}
            </span>
          </div>
        </div>
      </div>

      {/* Active Provider Summary */}
      <div className="flex items-center justify-between px-2 py-1 rounded bg-black/30 border border-cyan-500/15 font-mono text-[9px] text-cyan-300/80">
        <span>Active Provider:</span>
        <span className="text-white font-bold truncate ml-2">{activeProviderLabel}</span>
      </div>
    </div>
  );
};
