import { geminiProvider } from './geminiProvider.ts';
import { groqProvider } from './groqProvider.ts';
import { localIntelligenceCore } from './localIntelligenceCore.ts';
import type {
  BackendLLMStatusResponse,
  BackendProviderId,
  InferenceSource,
  LLMChatRequest,
  LLMChatResponse,
  LLMMode,
  LLMStreamEvent,
  MultimodalAttachmentPayload
} from './types.ts';

export const SUPPORTED_LLM_MODES: ReadonlySet<LLMMode> = new Set<LLMMode>([
  'LOCAL_ONLY',
  'LOCAL_HYBRID',
  'AUTO',
  'GEMINI_ONLY',
  'GROQ_ONLY'
]);

const ALLOWED_ATTACHMENT_MIMES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
  'application/pdf',
  'text/plain',
  'text/markdown',
  'text/csv',
  'application/json'
]);

const MAX_ATTACHMENTS_PER_REQUEST = 3;
const MAX_ATTACHMENT_BASE64_CHARS = 11_000_000; // ~8 MB binary

export function isCloudMode(mode: LLMMode): boolean {
  return mode === 'AUTO' || mode === 'GEMINI_ONLY' || mode === 'GROQ_ONLY';
}

export function validateAttachments(attachments?: MultimodalAttachmentPayload[]): {
  ok: boolean;
  sanitized?: MultimodalAttachmentPayload[];
  error?: string;
} {
  if (!attachments || attachments.length === 0) {
    return { ok: true, sanitized: undefined };
  }
  if (!Array.isArray(attachments)) {
    return { ok: false, error: 'Invalid attachments payload.' };
  }
  if (attachments.length > MAX_ATTACHMENTS_PER_REQUEST) {
    return { ok: false, error: `Maximum ${MAX_ATTACHMENTS_PER_REQUEST} attachments allowed per request.` };
  }

  const sanitized: MultimodalAttachmentPayload[] = [];
  for (const att of attachments) {
    if (!att || typeof att.name !== 'string' || typeof att.mimeType !== 'string') {
      return { ok: false, error: 'Malformed attachment metadata.' };
    }
    const lowerMime = att.mimeType.toLowerCase().trim();
    const isTextMime = lowerMime.startsWith('text/') || lowerMime === 'application/json';
    if (!ALLOWED_ATTACHMENT_MIMES.has(lowerMime) && !isTextMime) {
      return { ok: false, error: `Disallowed attachment MIME type: ${att.mimeType}` };
    }
    if (att.base64Data && att.base64Data.length > MAX_ATTACHMENT_BASE64_CHARS) {
      return { ok: false, error: `Attachment "${att.name}" exceeds 8 MB payload limit.` };
    }
    sanitized.push({
      id: String(att.id || att.name),
      name: att.name.slice(0, 120),
      mimeType: lowerMime,
      kind: att.kind === 'IMAGE' || att.kind === 'PDF' ? att.kind : 'TEXT',
      sizeBytes: Number(att.sizeBytes) || 0,
      base64Data: att.base64Data,
      textContent: att.textContent ? String(att.textContent).slice(0, 24000) : undefined
    });
  }
  return { ok: true, sanitized };
}

export class LLMService {
  // Offline-first default: deterministic local core with zero external network calls
  private defaultMode: LLMMode = 'LOCAL_ONLY';

  constructor() {
    const envMode = (process.env.DEFAULT_LLM_MODE || 'LOCAL_ONLY').toUpperCase().trim() as LLMMode;
    if (SUPPORTED_LLM_MODES.has(envMode)) {
      this.defaultMode = envMode;
    }
  }

  public getDefaultMode(): LLMMode {
    return this.defaultMode;
  }

  public setDefaultMode(mode: LLMMode) {
    if (SUPPORTED_LLM_MODES.has(mode)) {
      this.defaultMode = mode;
    }
  }

  public isCloudEnabled(requestedMode?: LLMMode): boolean {
    return isCloudMode(requestedMode || this.defaultMode);
  }

  public async chat(request: LLMChatRequest, signal?: AbortSignal): Promise<LLMChatResponse> {
    const start = Date.now();
    const mode: LLMMode = request.mode || this.defaultMode;

    if (!request.messages || !Array.isArray(request.messages) || request.messages.length === 0) {
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'unknown',
        mode,
        fallbackTriggered: false,
        error: 'Invalid request: messages array is required.',
        durationMs: 0
      };
    }

    const attCheck = validateAttachments(request.attachments);
    if (!attCheck.ok) {
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'unknown',
        mode,
        fallbackTriggered: false,
        error: attCheck.error || 'Attachment validation failed.',
        durationMs: 0
      };
    }
    const attachments = attCheck.sanitized;

    // 1. LOCAL_ONLY MODE (Default — strictly deterministic, zero network calls)
    if (mode === 'LOCAL_ONLY') {
      const localRes = localIntelligenceCore.generateDeterministic({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        model: request.model,
        signal
      });
      return {
        ok: localRes.ok,
        text: localRes.text,
        provider: 'LOCAL_CORE',
        inferenceSource: 'LOCAL_DETERMINISTIC',
        model: localRes.model,
        mode,
        fallbackTriggered: false,
        error: localRes.error,
        durationMs: Date.now() - start
      };
    }

    // 2. LOCAL_HYBRID MODE (Optional loopback local LLM -> Deterministic Local Core fallback; NEVER cloud)
    if (mode === 'LOCAL_HYBRID') {
      let localLlmAttempted = false;
      if (localIntelligenceCore.isLocalLlmConfigured()) {
        localLlmAttempted = true;
        const llmRes = await localIntelligenceCore.generateViaLoopbackLlm({
          messages: request.messages,
          attachments,
          temperature: request.temperature,
          maxTokens: request.maxTokens,
          model: request.model,
          signal
        });

        if (llmRes.aborted || signal?.aborted) {
          return {
            ok: false,
            text: '',
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            model: llmRes.model,
            mode,
            fallbackTriggered: false,
            error: llmRes.error || 'Request aborted by client.',
            durationMs: Date.now() - start
          };
        }

        if (llmRes.ok && llmRes.text) {
          return {
            ok: true,
            text: llmRes.text,
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            model: llmRes.model,
            mode,
            fallbackTriggered: false,
            durationMs: Date.now() - start
          };
        }
      }

      const fallbackRes = localIntelligenceCore.generateDeterministic({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        signal
      });
      return {
        ok: fallbackRes.ok,
        text: fallbackRes.text,
        provider: 'LOCAL_CORE',
        inferenceSource: 'LOCAL_DETERMINISTIC',
        model: fallbackRes.model,
        mode,
        fallbackTriggered: localLlmAttempted,
        error: fallbackRes.error,
        durationMs: Date.now() - start
      };
    }

    // 3. OPTIONAL CLOUD MODE: GEMINI_ONLY (Explicit opt-in only)
    if (mode === 'GEMINI_ONLY') {
      const geminiRes = await geminiProvider.generate({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        model: request.model,
        signal
      });

      return {
        ok: geminiRes.ok,
        text: geminiRes.text,
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiRes.model,
        mode,
        fallbackTriggered: false,
        error: geminiRes.error,
        durationMs: Date.now() - start
      };
    }

    // 4. OPTIONAL CLOUD MODE: GROQ_ONLY (Explicit opt-in only)
    if (mode === 'GROQ_ONLY') {
      const groqRes = await groqProvider.generate({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        model: request.model,
        signal
      });

      return {
        ok: groqRes.ok,
        text: groqRes.text,
        provider: 'GROQ',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: groqRes.model,
        mode,
        fallbackTriggered: false,
        error: groqRes.error,
        durationMs: Date.now() - start
      };
    }

    // 5. OPTIONAL CLOUD MODE: AUTO (Explicit opt-in only: Gemini primary -> Groq fallback)
    const isGeminiConfigured = geminiProvider.isConfigured();
    const isGroqConfigured = groqProvider.isConfigured();

    if (!isGeminiConfigured && !isGroqConfigured) {
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'none',
        mode: 'AUTO',
        fallbackTriggered: false,
        error:
          'Neither GEMINI_API_KEY nor GROQ_API_KEY is configured for optional cloud AUTO mode. Switch to LOCAL_ONLY or LOCAL_HYBRID for offline intelligence without API keys.',
        durationMs: Date.now() - start
      };
    }

    if (!isGeminiConfigured && isGroqConfigured) {
      const groqRes = await groqProvider.generate({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        model: request.model,
        signal
      });

      return {
        ok: groqRes.ok,
        text: groqRes.text,
        provider: 'GROQ',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: groqRes.model,
        mode: 'AUTO',
        fallbackTriggered: true,
        error: groqRes.error,
        durationMs: Date.now() - start
      };
    }

    const geminiRes = await geminiProvider.generate({
      messages: request.messages,
      attachments,
      temperature: request.temperature,
      maxTokens: request.maxTokens,
      model: request.model,
      signal
    });

    if (geminiRes.aborted || signal?.aborted) {
      return {
        ok: false,
        text: '',
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiRes.model,
        mode: 'AUTO',
        fallbackTriggered: false,
        error: geminiRes.error || 'Request aborted by client.',
        durationMs: Date.now() - start
      };
    }

    if (geminiRes.ok && geminiRes.text) {
      return {
        ok: true,
        text: geminiRes.text,
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiRes.model,
        mode: 'AUTO',
        fallbackTriggered: false,
        durationMs: Date.now() - start
      };
    }

    console.warn(
      `[JARVIS LLM AUTO] Optional primary Gemini provider failed (${geminiRes.error || 'unknown error'}). Evaluating optional Groq fallback...`
    );

    if (isGroqConfigured) {
      const groqRes = await groqProvider.generate({
        messages: request.messages,
        attachments,
        temperature: request.temperature,
        maxTokens: request.maxTokens,
        signal
      });

      if (groqRes.ok && groqRes.text) {
        return {
          ok: true,
          text: groqRes.text,
          provider: 'GROQ',
          inferenceSource: 'CLOUD_OPTIONAL',
          model: groqRes.model,
          mode: 'AUTO',
          fallbackTriggered: true,
          durationMs: Date.now() - start
        };
      }

      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: `${geminiRes.model} -> ${groqRes.model}`,
        mode: 'AUTO',
        fallbackTriggered: true,
        error: `Primary provider failed: [${geminiRes.error}]. Fallback provider failed: [${groqRes.error}].`,
        durationMs: Date.now() - start
      };
    }

    return {
      ok: false,
      text: '',
      provider: 'GEMINI',
      inferenceSource: 'CLOUD_OPTIONAL',
      model: geminiRes.model,
      mode: 'AUTO',
      fallbackTriggered: false,
      error: `${geminiRes.error} (Note: GROQ_API_KEY is not configured for optional fallback).`,
      durationMs: Date.now() - start
    };
  }

  public async chatStream(
    request: LLMChatRequest,
    onEvent: (event: LLMStreamEvent) => void,
    signal?: AbortSignal
  ): Promise<LLMChatResponse> {
    const start = Date.now();
    const mode: LLMMode = request.mode || this.defaultMode;

    if (!request.messages || !Array.isArray(request.messages) || request.messages.length === 0) {
      const error = 'Invalid request: messages array is required.';
      onEvent({ type: 'error', error, provider: 'NONE', inferenceSource: 'NONE', mode });
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'unknown',
        mode,
        fallbackTriggered: false,
        error,
        durationMs: 0
      };
    }

    const attCheck = validateAttachments(request.attachments);
    if (!attCheck.ok) {
      const error = attCheck.error || 'Attachment validation failed.';
      onEvent({ type: 'error', error, provider: 'NONE', inferenceSource: 'NONE', mode });
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'unknown',
        mode,
        fallbackTriggered: false,
        error,
        durationMs: 0
      };
    }
    const attachments = attCheck.sanitized;

    const runLocalDeterministicStream = async (fallbackTriggered: boolean): Promise<LLMChatResponse> => {
      const coreStatus = localIntelligenceCore.getCoreStatus();
      onEvent({
        type: 'meta',
        provider: 'LOCAL_CORE',
        inferenceSource: 'LOCAL_DETERMINISTIC',
        model: coreStatus.model,
        mode,
        fallbackTriggered
      });
      const res = await localIntelligenceCore.generateDeterministicStream(
        {
          messages: request.messages,
          attachments,
          temperature: request.temperature,
          maxTokens: request.maxTokens,
          signal
        },
        (delta) => {
          onEvent({
            type: 'chunk',
            text: delta,
            provider: 'LOCAL_CORE',
            inferenceSource: 'LOCAL_DETERMINISTIC',
            fallbackTriggered
          });
        }
      );
      const out: LLMChatResponse = {
        ok: res.ok,
        text: res.text,
        provider: 'LOCAL_CORE',
        inferenceSource: 'LOCAL_DETERMINISTIC',
        model: res.model,
        mode,
        fallbackTriggered,
        error: res.error,
        durationMs: Date.now() - start
      };
      onEvent(
        res.ok
          ? { type: 'done', ...out }
          : { type: 'error', error: res.error, provider: 'LOCAL_CORE', inferenceSource: 'LOCAL_DETERMINISTIC', mode }
      );
      return out;
    };

    // 1. LOCAL_ONLY MODE (Default)
    if (mode === 'LOCAL_ONLY') {
      return runLocalDeterministicStream(false);
    }

    // 2. LOCAL_HYBRID MODE (Optional loopback local LLM -> Deterministic Local Core fallback; NEVER cloud)
    if (mode === 'LOCAL_HYBRID') {
      let localLlmAttempted = false;
      if (localIntelligenceCore.isLocalLlmConfigured()) {
        localLlmAttempted = true;
        const llmRes = await localIntelligenceCore.generateViaLoopbackLlm({
          messages: request.messages,
          attachments,
          temperature: request.temperature,
          maxTokens: request.maxTokens,
          model: request.model,
          signal
        });
        if (llmRes.aborted || signal?.aborted) {
          const out: LLMChatResponse = {
            ok: false,
            text: '',
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            model: llmRes.model,
            mode,
            fallbackTriggered: false,
            error: llmRes.error || 'Stream cancelled.',
            durationMs: Date.now() - start
          };
          onEvent({ type: 'error', error: out.error, provider: 'LOCAL_LLM', inferenceSource: 'LOCAL_LLM', mode });
          return out;
        }
        if (llmRes.ok && llmRes.text) {
          onEvent({
            type: 'meta',
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            model: llmRes.model,
            mode,
            fallbackTriggered: false
          });
          onEvent({
            type: 'chunk',
            text: llmRes.text,
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            fallbackTriggered: false
          });
          const out: LLMChatResponse = {
            ok: true,
            text: llmRes.text,
            provider: 'LOCAL_LLM',
            inferenceSource: 'LOCAL_LLM',
            model: llmRes.model,
            mode,
            fallbackTriggered: false,
            durationMs: Date.now() - start
          };
          onEvent({ type: 'done', ...out });
          return out;
        }
      }
      return runLocalDeterministicStream(localLlmAttempted);
    }

    // Optional cloud streaming helpers (explicit opt-in modes only)
    const runGeminiStream = async (fallbackNote: boolean) => {
      let emitted = false;
      onEvent({
        type: 'meta',
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiProvider.getModelName(request.model),
        mode,
        fallbackTriggered: fallbackNote
      });
      const res = await geminiProvider.generateStream(
        {
          messages: request.messages,
          attachments,
          temperature: request.temperature,
          maxTokens: request.maxTokens,
          model: request.model,
          signal
        },
        (delta) => {
          emitted = true;
          onEvent({ type: 'chunk', text: delta, provider: 'GEMINI', inferenceSource: 'CLOUD_OPTIONAL' });
        }
      );
      return { res, emitted };
    };

    const runGroqStream = async (fallbackTriggered: boolean) => {
      onEvent({
        type: 'meta',
        provider: 'GROQ',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: groqProvider.getModelName(mode === 'GROQ_ONLY' ? request.model : undefined),
        mode,
        fallbackTriggered
      });
      return groqProvider.generateStream(
        {
          messages: request.messages,
          attachments,
          temperature: request.temperature,
          maxTokens: request.maxTokens,
          model: mode === 'GROQ_ONLY' ? request.model : undefined,
          signal
        },
        (delta) => {
          onEvent({
            type: 'chunk',
            text: delta,
            provider: 'GROQ',
            inferenceSource: 'CLOUD_OPTIONAL',
            fallbackTriggered
          });
        }
      );
    };

    if (mode === 'GEMINI_ONLY') {
      const { res } = await runGeminiStream(false);
      const out: LLMChatResponse = {
        ok: res.ok,
        text: res.text,
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: res.model,
        mode,
        fallbackTriggered: false,
        error: res.error,
        durationMs: Date.now() - start
      };
      onEvent(res.ok ? { type: 'done', ...out } : { type: 'error', error: res.error, provider: 'GEMINI', inferenceSource: 'CLOUD_OPTIONAL', mode });
      return out;
    }

    if (mode === 'GROQ_ONLY') {
      const res = await runGroqStream(false);
      const out: LLMChatResponse = {
        ok: res.ok,
        text: res.text,
        provider: 'GROQ',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: res.model,
        mode,
        fallbackTriggered: false,
        error: res.error,
        durationMs: Date.now() - start
      };
      onEvent(res.ok ? { type: 'done', ...out } : { type: 'error', error: res.error, provider: 'GROQ', inferenceSource: 'CLOUD_OPTIONAL', mode });
      return out;
    }

    // Explicit optional cloud AUTO mode
    const isGeminiConfigured = geminiProvider.isConfigured();
    const isGroqConfigured = groqProvider.isConfigured();

    if (!isGeminiConfigured && !isGroqConfigured) {
      const error =
        'Neither GEMINI_API_KEY nor GROQ_API_KEY is configured for optional cloud AUTO mode. Switch to LOCAL_ONLY or LOCAL_HYBRID for offline intelligence without API keys.';
      onEvent({ type: 'error', error, provider: 'NONE', inferenceSource: 'NONE', mode });
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: 'none',
        mode: 'AUTO',
        fallbackTriggered: false,
        error,
        durationMs: Date.now() - start
      };
    }

    if (!isGeminiConfigured && isGroqConfigured) {
      const res = await runGroqStream(true);
      const out: LLMChatResponse = {
        ok: res.ok,
        text: res.text,
        provider: 'GROQ',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: res.model,
        mode: 'AUTO',
        fallbackTriggered: true,
        error: res.error,
        durationMs: Date.now() - start
      };
      onEvent(res.ok ? { type: 'done', ...out } : { type: 'error', error: res.error, provider: 'GROQ', inferenceSource: 'CLOUD_OPTIONAL', mode });
      return out;
    }

    const { res: geminiRes, emitted } = await runGeminiStream(false);
    if (geminiRes.aborted || signal?.aborted) {
      const out: LLMChatResponse = {
        ok: false,
        text: '',
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiRes.model,
        mode: 'AUTO',
        fallbackTriggered: false,
        error: geminiRes.error || 'Stream cancelled.',
        durationMs: Date.now() - start
      };
      onEvent({ type: 'error', error: out.error, provider: 'GEMINI', inferenceSource: 'CLOUD_OPTIONAL', mode });
      return out;
    }

    if (geminiRes.ok && geminiRes.text) {
      const out: LLMChatResponse = {
        ok: true,
        text: geminiRes.text,
        provider: 'GEMINI',
        inferenceSource: 'CLOUD_OPTIONAL',
        model: geminiRes.model,
        mode: 'AUTO',
        fallbackTriggered: false,
        durationMs: Date.now() - start
      };
      onEvent({ type: 'done', ...out });
      return out;
    }

    if (isGroqConfigured && !emitted) {
      const groqRes = await runGroqStream(true);
      if (groqRes.ok && groqRes.text) {
        const out: LLMChatResponse = {
          ok: true,
          text: groqRes.text,
          provider: 'GROQ',
          inferenceSource: 'CLOUD_OPTIONAL',
          model: groqRes.model,
          mode: 'AUTO',
          fallbackTriggered: true,
          durationMs: Date.now() - start
        };
        onEvent({ type: 'done', ...out });
        return out;
      }

      const error = `Primary provider failed: [${geminiRes.error}]. Fallback provider failed: [${groqRes.error}].`;
      onEvent({ type: 'error', error, provider: 'NONE', inferenceSource: 'NONE', mode });
      return {
        ok: false,
        text: '',
        provider: 'NONE',
        inferenceSource: 'NONE',
        model: `${geminiRes.model} -> ${groqRes.model}`,
        mode: 'AUTO',
        fallbackTriggered: true,
        error,
        durationMs: Date.now() - start
      };
    }

    const error = isGroqConfigured
      ? `${geminiRes.error}`
      : `${geminiRes.error} (Note: GROQ_API_KEY is not configured for optional fallback).`;
    onEvent({ type: 'error', error, provider: 'GEMINI', inferenceSource: 'CLOUD_OPTIONAL', mode });
    return {
      ok: false,
      text: '',
      provider: 'GEMINI',
      inferenceSource: 'CLOUD_OPTIONAL',
      model: geminiRes.model,
      mode: 'AUTO',
      fallbackTriggered: false,
      error,
      durationMs: Date.now() - start
    };
  }

  public async getStatus(requestedMode?: LLMMode): Promise<BackendLLMStatusResponse> {
    const mode = requestedMode || this.defaultMode;
    const now = Date.now();
    const localCore = localIntelligenceCore.getCoreStatus();
    const localLlm = localIntelligenceCore.getLocalLlmStatus();
    const cloudEnabled = isCloudMode(mode);

    // In local modes, never probe external cloud services
    if (!cloudEnabled) {
      const geminiConfigured = geminiProvider.isConfigured();
      const groqConfigured = groqProvider.isConfigured();
      const useLocalLlm = mode === 'LOCAL_HYBRID' && localLlm.configured;

      return {
        ok: true,
        mode,
        primaryProvider: useLocalLlm ? 'LOCAL_LLM' : 'LOCAL_CORE',
        fallbackProvider: 'LOCAL_CORE',
        localCore,
        localLlm,
        cloudEnabled: false,
        gemini: {
          configured: geminiConfigured,
          model: geminiProvider.getModelName(),
          status: 'disabled',
          message: 'Optional cloud adapter disabled in local mode.',
          lastChecked: now
        },
        groq: {
          configured: groqConfigured,
          model: groqProvider.getModelName(),
          status: 'disabled',
          message: 'Optional cloud adapter disabled in local mode.',
          lastChecked: now
        },
        activeProvider: useLocalLlm ? 'LOCAL_LLM' : 'LOCAL_CORE',
        activeInferenceSource: useLocalLlm ? 'LOCAL_LLM' : 'LOCAL_DETERMINISTIC',
        serverTime: now
      };
    }

    const [geminiStatus, groqStatus] = await Promise.all([
      geminiProvider.getStatus(),
      groqProvider.getStatus()
    ]);

    let activeProvider: BackendProviderId = 'NONE';
    if (mode === 'GEMINI_ONLY') {
      activeProvider = geminiStatus.configured ? 'GEMINI' : 'NONE';
    } else if (mode === 'GROQ_ONLY') {
      activeProvider = groqStatus.configured ? 'GROQ' : 'NONE';
    } else if (geminiStatus.configured) {
      activeProvider = 'GEMINI';
    } else if (groqStatus.configured) {
      activeProvider = 'GROQ';
    }

    const activeInferenceSource: InferenceSource =
      activeProvider === 'GEMINI' || activeProvider === 'GROQ' ? 'CLOUD_OPTIONAL' : 'NONE';

    return {
      ok: true,
      mode,
      primaryProvider: 'GEMINI',
      fallbackProvider: 'GROQ',
      localCore,
      localLlm,
      cloudEnabled: true,
      gemini: geminiStatus,
      groq: groqStatus,
      activeProvider,
      activeInferenceSource,
      serverTime: now
    };
  }
}

export const llmService = new LLMService();
