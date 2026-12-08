import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { ContextualAIService, DEFAULT_AI_CONFIG } from '../src/services/contextualAI';
import { localBrainClient, LocalBrainStatus } from '../src/services/localBrainClient';
import {
  deriveLocalEngineStatus,
  deriveCloudAdapterBadge
} from '../src/components/CommandCenter/LLMStatusPanel';
import { LLMService } from '../server/llmService';

function createMemoryStorage(initial: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(initial));
  return {
    getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
    setItem: (k: string, v: string) => {
      store.set(k, String(v));
    },
    removeItem: (k: string) => {
      store.delete(k);
    },
    clear: () => store.clear(),
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    get length() {
      return store.size;
    }
  };
}

describe('Local-First AI Provider Routing & Stale State Audit', () => {
  const origWindow = globalThis.window;

  beforeEach(() => {
    vi.restoreAllMocks();
    const mockStorage = createMemoryStorage();
    vi.stubGlobal('window', { localStorage: mockStorage });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    if (origWindow !== undefined) {
      globalThis.window = origWindow;
    }
  });

  it('defaults to LOCAL_ONLY mode and LOCAL_LLM provider without cloud fallback', () => {
    expect(DEFAULT_AI_CONFIG.backendMode).toBe('LOCAL_ONLY');
    expect(DEFAULT_AI_CONFIG.provider).toBe('LOCAL_LLM');
    const ai = new ContextualAIService();
    expect(ai.getConfig().backendMode).toBe('LOCAL_ONLY');
    expect(ai.getConfig().provider).toBe('LOCAL_LLM');
  });

  it('reports Gemini and Groq as disabled in Node LLMService LOCAL_ONLY mode without probing cloud', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const svc = new LLMService();
    expect(svc.getDefaultMode()).toBe('LOCAL_ONLY');
    const status = await svc.getStatus('LOCAL_ONLY');

    expect(status.ok).toBe(true);
    expect(status.mode).toBe('LOCAL_ONLY');
    expect(status.cloudEnabled).toBe(false);
    expect(status.gemini.status).toBe('disabled');
    expect(status.groq.status).toBe('disabled');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('safely migrates stale pre-v2 browser GROQ_ONLY state to LOCAL_ONLY without removing unrelated user data', () => {
    const storage = createMemoryStorage({
      unrelated_user_pref: 'keep-me',
      jarvis_ai_provider_config: JSON.stringify({
        provider: 'GROQ',
        modelName: 'JARVIS Dual-Neural Core',
        backendMode: 'GROQ_ONLY',
        temperature: 0.3,
        apiKey: 'sk-legacy-should-be-scrubbed'
      })
    });
    vi.stubGlobal('window', { localStorage: storage });

    const ai = new ContextualAIService();
    const cfg = ai.getConfig();

    expect(cfg.provider).toBe('LOCAL_LLM');
    expect(cfg.backendMode).toBe('LOCAL_ONLY');
    expect(cfg.temperature).toBe(0.3);
    expect(cfg.apiKey).toBeUndefined();
    expect(storage.getItem('unrelated_user_pref')).toBe('keep-me');

    const persisted = JSON.parse(storage.getItem('jarvis_ai_provider_config') || '{}');
    expect(persisted.configVersion).toBe(2);
    expect(persisted.apiKey).toBeUndefined();
    expect(persisted.backendMode).toBe('LOCAL_ONLY');
  });

  it('persists explicit v2 provider mode across restarts and clears cleanly via clearStaleProviderState', () => {
    const storage = createMemoryStorage();
    vi.stubGlobal('window', { localStorage: storage });

    const ai1 = new ContextualAIService();
    ai1.saveConfig({ backendMode: 'LOCAL_HYBRID', temperature: 0.5 });

    const ai2 = new ContextualAIService();
    expect(ai2.getConfig().backendMode).toBe('LOCAL_HYBRID');
    expect(ai2.getConfig().temperature).toBe(0.5);

    ai2.clearStaleProviderState();
    const ai3 = new ContextualAIService();
    expect(ai3.getConfig().provider).toBe('LOCAL_LLM');
    expect(ai3.getConfig().backendMode).toBe('LOCAL_ONLY');
  });

  it('routes LOCAL_LLM queries to the Python local brain and never falls back to Gemini or Groq on failure', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const streamSpy = vi.spyOn(localBrainClient, 'streamChat').mockResolvedValueOnce({
      ok: false,
      text: '',
      error: 'No local GGUF model is loaded.'
    });

    const ai = new ContextualAIService();
    const failed = await ai.queryStructuredCompletion({
      messages: [{ role: 'user', content: 'Hello local brain' }]
    });

    expect(streamSpy).toHaveBeenCalledTimes(1);
    expect(failed.ok).toBe(false);
    expect(failed.provider).toBe('LOCAL_LLM');
    expect(failed.fallbackTriggered).toBe(false);
    expect(failed.error).toContain('No local GGUF model is loaded');
    expect(fetchSpy).not.toHaveBeenCalled();

    // Success case with mocked local GGUF response
    streamSpy.mockResolvedValueOnce({
      ok: true,
      text: 'Hello from local Qwen GGUF.',
      modelId: 'qwen2.5-3b-instruct-q4_k_m.gguf'
    });

    const okRes = await ai.queryStructuredCompletion({
      messages: [{ role: 'user', content: 'Ping' }]
    });
    expect(okRes.ok).toBe(true);
    expect(okRes.text).toBe('Hello from local Qwen GGUF.');
    expect(okRes.model).toBe('qwen2.5-3b-instruct-q4_k_m.gguf');
    expect(okRes.fallbackTriggered).toBe(false);
  });

  it('derives accurate honest local engine states for missing, loading, failed, unavailable, and loaded GGUF models', () => {
    // 1. Unreachable backend
    const unavail = deriveLocalEngineStatus(null, true);
    expect(unavail.state).toBe('LOCAL MODEL UNAVAILABLE');
    expect(unavail.headline).toBe('LOCAL AI ENGINE: NOT CONFIGURED');
    expect(unavail.verifiedReady).toBe(false);

    // 2. Missing GGUF model
    const notInstalled: LocalBrainStatus = {
      mode: 'LOCAL_MODEL_NOT_INSTALLED',
      detail: 'No .gguf files found.',
      offline_independent: true,
      cloud_fallback_used: false,
      loaded_model: null,
      discovered_models_count: 0,
      valid_models_count: 0
    };
    const missing = deriveLocalEngineStatus(notInstalled, false);
    expect(missing.state).toBe('LOCAL MODEL NOT FOUND');
    expect(missing.headline).toBe('LOCAL AI ENGINE: NOT CONFIGURED');
    expect(missing.reason).toBe('No local GGUF model is loaded.');
    expect(missing.verifiedReady).toBe(false);

    // 3. Loading
    const loading = deriveLocalEngineStatus({ ...notInstalled, mode: 'LOCAL_MODEL_LOADING' }, false);
    expect(loading.state).toBe('LOCAL MODEL LOADING');
    expect(loading.verifiedReady).toBe(false);

    // 4. Error
    const failed = deriveLocalEngineStatus(
      { ...notInstalled, mode: 'LOCAL_MODEL_ERROR', last_error: 'GGUF header corrupt' },
      false
    );
    expect(failed.state).toBe('LOCAL INFERENCE FAILED');
    expect(failed.reason).toContain('GGUF header corrupt');

    // 5. Verified loaded & ready
    const ready = deriveLocalEngineStatus(
      {
        ...notInstalled,
        mode: 'LOCAL_MODEL_READY',
        discovered_models_count: 1,
        valid_models_count: 1,
        loaded_model: {
          model_id: 'qwen2.5-3b-instruct-q4_k_m.gguf',
          runtime_name: 'llama_cpp_python',
          n_ctx: 4096,
          n_threads: 4,
          n_gpu_layers: 0,
          loaded_at: Date.now()
        }
      },
      false
    );
    expect(ready.state).toBe('LOCAL MODEL READY');
    expect(ready.modelName).toBe('qwen2.5-3b-instruct-q4_k_m.gguf');
    expect(ready.runtimeName).toBe('llama_cpp_python');
    expect(ready.verifiedReady).toBe(true);
  });

  it('never displays CONNECTED or ACTIVE PRIMARY for Gemini or Groq when disabled or in LOCAL_ONLY mode', () => {
    const staleConnected = {
      configured: true,
      model: 'openai/gpt-oss-120b',
      status: 'connected' as const,
      lastChecked: Date.now()
    };

    const inLocalOnly = deriveCloudAdapterBadge(staleConnected, 'LOCAL_ONLY', false);
    expect(inLocalOnly.label).toBe('DISABLED');

    const disabledDetail = deriveCloudAdapterBadge(
      { ...staleConnected, status: 'disabled' },
      'GROQ_ONLY',
      true
    );
    expect(disabledDetail.label).toBe('DISABLED');

    const notConfigured = deriveCloudAdapterBadge(
      { configured: false, model: 'llama-3.3-70b-versatile', status: 'not_configured', lastChecked: Date.now() },
      'AUTO',
      true
    );
    expect(notConfigured.label).toBe('NOT CONFIGURED');
  });
});
