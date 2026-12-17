import { type ServerPlatformConfig, loadServerPlatformConfig } from './config.ts';
import type { ChatMessage } from './types.ts';

export interface CentralModelHealthStatus {
  configured: boolean;
  reachable: boolean;
  status: 'READY' | 'UNAVAILABLE' | 'NOT_CONFIGURED';
  runtimeKind: 'central_model_server' | 'python_central_brain' | 'none';
  model: string;
  modelVersion: string | null;
  detail: string;
  checkedAt: number;
  activeRequests: number;
  maxConcurrent: number;
}

export interface CentralChatStreamCallbacks {
  onMeta?: (meta: { model: string; runtime: string }) => void;
  onToken?: (delta: string) => void;
}

export interface CentralInferenceResult {
  ok: boolean;
  text: string;
  model: string;
  runtime: string;
  durationMs: number;
  aborted?: boolean;
  errorCode?: string;
  error?: string;
  statusCode?: number;
}

/**
 * Private server-side AI gateway.
 * Connects to the operator-controlled CENTRAL_AI_ENDPOINT (or private LOCAL_BRAIN_URL)
 * with server-side credentials, concurrency limits, timeouts, and cancellation.
 * Never exposes internal endpoints or tokens to browser JS and never fakes readiness.
 */
export class CentralAIGateway {
  private activeRequests = 0;
  private readonly maxConcurrent: number;

  constructor(maxConcurrent = 8) {
    this.maxConcurrent = Math.max(1, maxConcurrent);
  }

  public getConcurrencyStats() {
    return {
      activeRequests: this.activeRequests,
      maxConcurrent: this.maxConcurrent
    };
  }

  public async probeHealth(cfg: ServerPlatformConfig = loadServerPlatformConfig()): Promise<CentralModelHealthStatus> {
    const checkedAt = Date.now();

    if (cfg.centralAiEndpoint) {
      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), Math.min(4000, cfg.centralAiTimeoutMs));
        const headers: Record<string, string> = { Accept: 'application/json' };
        if (cfg.centralAiAuthToken) {
          headers.Authorization = `Bearer ${cfg.centralAiAuthToken}`;
        }
        const res = await fetch(`${cfg.centralAiEndpoint}/health`, {
          method: 'GET',
          headers,
          signal: controller.signal
        }).finally(() => clearTimeout(timer));

        if (res.ok) {
          let modelVersion: string | null = null;
          try {
            const body = (await res.json()) as { model?: string; version?: string };
            if (body?.model || body?.version) {
              modelVersion = String(body.model || body.version);
            }
          } catch {
            // Optional JSON health body
          }
          return {
            configured: true,
            reachable: true,
            status: 'READY',
            runtimeKind: 'central_model_server',
            model: cfg.centralAiModel,
            modelVersion: modelVersion || cfg.centralAiModel,
            detail: 'Central self-hosted inference server is online and verified.',
            checkedAt,
            activeRequests: this.activeRequests,
            maxConcurrent: this.maxConcurrent
          };
        }

        return {
          configured: true,
          reachable: false,
          status: 'UNAVAILABLE',
          runtimeKind: 'central_model_server',
          model: cfg.centralAiModel,
          modelVersion: null,
          detail: `Central inference server responded with HTTP ${res.status}.`,
          checkedAt,
          activeRequests: this.activeRequests,
          maxConcurrent: this.maxConcurrent
        };
      } catch (err) {
        return {
          configured: true,
          reachable: false,
          status: 'UNAVAILABLE',
          runtimeKind: 'central_model_server',
          model: cfg.centralAiModel,
          modelVersion: null,
          detail: `Central inference server unreachable: ${err instanceof Error ? err.message : 'network error'}.`,
          checkedAt,
          activeRequests: this.activeRequests,
          maxConcurrent: this.maxConcurrent
        };
      }
    }

    // Check private Python Brain on LOCAL_BRAIN_URL (still server-to-server only)
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 2000);
      const headers: Record<string, string> = { Accept: 'application/json' };
      if (cfg.localBrainAuthToken) {
        headers.Authorization = `Bearer ${cfg.localBrainAuthToken}`;
      }
      const res = await fetch(`${cfg.localBrainUrl}/api/ai/health`, {
        method: 'GET',
        headers,
        signal: controller.signal
      }).finally(() => clearTimeout(timer));

      if (res.ok) {
        const data = (await res.json()) as { model_loaded?: boolean; loaded_model_id?: string; version?: string };
        if (data.model_loaded && data.loaded_model_id) {
          return {
            configured: true,
            reachable: true,
            status: 'READY',
            runtimeKind: 'python_central_brain',
            model: data.loaded_model_id,
            modelVersion: data.version || null,
            detail: `Central Python AI Brain online with loaded model ${data.loaded_model_id}.`,
            checkedAt,
            activeRequests: this.activeRequests,
            maxConcurrent: this.maxConcurrent
          };
        }
        return {
          configured: true,
          reachable: true,
          status: 'UNAVAILABLE',
          runtimeKind: 'python_central_brain',
          model: cfg.centralAiModel,
          modelVersion: data.version || null,
          detail: 'Central Python AI Brain is reachable, but no open-weight model is loaded yet.',
          checkedAt,
          activeRequests: this.activeRequests,
          maxConcurrent: this.maxConcurrent
        };
      }
    } catch {
      // Fall through cleanly to NOT_CONFIGURED
    }

    return {
      configured: false,
      reachable: false,
      status: 'NOT_CONFIGURED',
      runtimeKind: 'none',
      model: cfg.centralAiModel,
      modelVersion: null,
      detail:
        'No active central inference server is reachable. Configure CENTRAL_AI_ENDPOINT (or start the Python AI Brain with a loaded model). No external cloud AI fallback was used.',
      checkedAt,
      activeRequests: this.activeRequests,
      maxConcurrent: this.maxConcurrent
    };
  }

  public async streamChat(
    params: {
      messages: ChatMessage[];
      temperature?: number;
      maxTokens?: number;
      signal?: AbortSignal;
    },
    callbacks: CentralChatStreamCallbacks = {},
    cfg: ServerPlatformConfig = loadServerPlatformConfig()
  ): Promise<CentralInferenceResult> {
    const start = Date.now();
    if (this.activeRequests >= this.maxConcurrent) {
      return {
        ok: false,
        text: '',
        model: cfg.centralAiModel,
        runtime: 'none',
        durationMs: 0,
        statusCode: 503,
        errorCode: 'INFERENCE_QUEUE_FULL',
        error: 'Central inference server is busy handling concurrent requests. Please retry shortly.'
      };
    }

    const health = await this.probeHealth(cfg);
    if (health.status !== 'READY') {
      return {
        ok: false,
        text: '',
        model: health.model,
        runtime: health.runtimeKind,
        durationMs: Date.now() - start,
        statusCode: 503,
        errorCode: 'CENTRAL_MODEL_UNAVAILABLE',
        error: health.detail
      };
    }

    this.activeRequests += 1;
    const timeoutController = new AbortController();
    const timer = setTimeout(() => timeoutController.abort(), cfg.centralAiTimeoutMs);
    const onExternalAbort = () => timeoutController.abort();
    params.signal?.addEventListener('abort', onExternalAbort, { once: true });

    try {
      const useCentral = Boolean(cfg.centralAiEndpoint);
      const targetUrl = useCentral
        ? `${cfg.centralAiEndpoint}/v1/chat/completions`
        : `${cfg.localBrainUrl}/api/ai/chat/stream`;

      const headers: Record<string, string> = {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream'
      };
      const bearer = useCentral ? cfg.centralAiAuthToken : cfg.localBrainAuthToken;
      if (bearer) {
        headers.Authorization = `Bearer ${bearer}`;
      }

      const trimmedMessages = params.messages.slice(-24);
      const bodyPayload = useCentral
        ? {
            model: cfg.centralAiModel,
            messages: trimmedMessages,
            temperature: typeof params.temperature === 'number' ? params.temperature : 0.4,
            max_tokens: typeof params.maxTokens === 'number' ? params.maxTokens : 768,
            stream: true
          }
        : {
            message: trimmedMessages[trimmedMessages.length - 1]?.content || '',
            system_prompt: trimmedMessages.find((m) => m.role === 'system')?.content,
            temperature: typeof params.temperature === 'number' ? params.temperature : 0.4,
            max_tokens: typeof params.maxTokens === 'number' ? params.maxTokens : 768
          };

      callbacks.onMeta?.({ model: health.model, runtime: health.runtimeKind });

      const resp = await fetch(targetUrl, {
        method: 'POST',
        headers,
        body: JSON.stringify(bodyPayload),
        signal: timeoutController.signal
      });

      if (!resp.ok || !resp.body) {
        const errBody = await resp.text().catch(() => '');
        return {
          ok: false,
          text: '',
          model: health.model,
          runtime: health.runtimeKind,
          durationMs: Date.now() - start,
          statusCode: resp.status === 429 ? 429 : 503,
          errorCode: 'CENTRAL_INFERENCE_FAILED',
          error: errBody || `Central model server returned HTTP ${resp.status}.`
        };
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let accumulated = '';

      while (true) {
        if (params.signal?.aborted) {
          await reader.cancel().catch(() => {});
          return {
            ok: false,
            text: accumulated,
            model: health.model,
            runtime: health.runtimeKind,
            durationMs: Date.now() - start,
            aborted: true,
            statusCode: 499,
            errorCode: 'INFERENCE_CANCELLED',
            error: 'Generation cancelled by user.'
          };
        }

        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';

        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith('data:')) continue;
          const payloadStr = line.slice(5).trim();
          if (!payloadStr || payloadStr === '[DONE]') continue;
          try {
            const parsed = JSON.parse(payloadStr) as {
              choices?: Array<{ delta?: { content?: string } }>;
              delta?: string;
              text?: string;
            };
            const token =
              parsed?.choices?.[0]?.delta?.content ??
              parsed?.delta ??
              parsed?.text ??
              '';
            if (token) {
              accumulated += token;
              callbacks.onToken?.(token);
            }
          } catch {
            // Skip malformed SSE lines cleanly
          }
        }
      }

      return {
        ok: true,
        text: accumulated,
        model: health.model,
        runtime: health.runtimeKind,
        durationMs: Date.now() - start
      };
    } catch (err) {
      const isAbort = params.signal?.aborted;
      return {
        ok: false,
        text: '',
        model: health.model,
        runtime: health.runtimeKind,
        durationMs: Date.now() - start,
        aborted: Boolean(isAbort),
        statusCode: isAbort ? 499 : 503,
        errorCode: isAbort ? 'INFERENCE_CANCELLED' : 'CENTRAL_INFERENCE_ERROR',
        error: isAbort
          ? 'Generation cancelled by user.'
          : `Central AI inference error: ${err instanceof Error ? err.message : 'network failure'}`
      };
    } finally {
      clearTimeout(timer);
      params.signal?.removeEventListener('abort', onExternalAbort);
      this.activeRequests = Math.max(0, this.activeRequests - 1);
    }
  }
}

export const centralGateway = new CentralAIGateway();
