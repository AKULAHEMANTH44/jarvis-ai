import type {
  ChatMessage,
  InferenceSource,
  MultimodalAttachmentPayload,
  ProviderStatusDetail
} from './types.ts';

export const LOCAL_CORE_MODEL_ID = 'jarvis-local-core-deterministic-v1';
const DEFAULT_LOCAL_LLM_TIMEOUT_MS = 15000;

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

/**
 * Strictly validates that a local language model endpoint targets loopback only.
 * Prevents SSRF and guarantees LOCAL_HYBRID never transmits prompts off-device.
 */
export function isLoopbackEndpoint(rawUrl?: string): boolean {
  if (!rawUrl || typeof rawUrl !== 'string') return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return false;
    }
    const host = parsed.hostname.toLowerCase();
    return LOOPBACK_HOSTS.has(host);
  } catch {
    return false;
  }
}

export interface LocalGenerationOptions {
  messages: ChatMessage[];
  attachments?: MultimodalAttachmentPayload[];
  temperature?: number;
  maxTokens?: number;
  model?: string;
  signal?: AbortSignal;
}

export interface LocalGenerationResult {
  ok: boolean;
  text: string;
  model: string;
  inferenceSource: InferenceSource;
  aborted?: boolean;
  error?: string;
  durationMs: number;
}

function getLatestUserMessage(messages: ChatMessage[]): string {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i]?.role === 'user' && typeof messages[i].content === 'string') {
      return messages[i].content.trim();
    }
  }
  return '';
}

function safeEvaluateArithmetic(input: string): string | null {
  const cleaned = input
    .toLowerCase()
    .replace(/^(?:calculate|compute|what is|what's|eval|solve)\s+/i, '')
    .replace(/[?!.]+$/, '')
    .trim();

  // Only allow digits, whitespace, parentheses, decimal points, and basic arithmetic operators
  if (!/^[0-9+\-*/().\s]{3,64}$/.test(cleaned)) return null;
  if (!/[+\-*/]/.test(cleaned)) return null;

  try {
    // Tokenize and evaluate safely using a tiny recursive-descent parser (no eval / Function)
    const tokens = cleaned.match(/\d+(?:\.\d+)?|[+\-*/()]/g);
    if (!tokens || tokens.length === 0) return null;
    let pos = 0;

    const parseExpr = (): number => {
      let left = parseTerm();
      while (pos < tokens.length && (tokens[pos] === '+' || tokens[pos] === '-')) {
        const op = tokens[pos++];
        const right = parseTerm();
        left = op === '+' ? left + right : left - right;
      }
      return left;
    };

    const parseTerm = (): number => {
      let left = parseFactor();
      while (pos < tokens.length && (tokens[pos] === '*' || tokens[pos] === '/')) {
        const op = tokens[pos++];
        const right = parseFactor();
        if (op === '/' && right === 0) throw new Error('Division by zero');
        left = op === '*' ? left * right : left / right;
      }
      return left;
    };

    const parseFactor = (): number => {
      if (tokens[pos] === '-') {
        pos++;
        return -parseFactor();
      }
      if (tokens[pos] === '+') {
        pos++;
        return parseFactor();
      }
      if (tokens[pos] === '(') {
        pos++;
        const val = parseExpr();
        if (tokens[pos] !== ')') throw new Error('Unbalanced parentheses');
        pos++;
        return val;
      }
      const raw = tokens[pos++];
      if (raw === undefined) throw new Error('Unexpected end of expression');
      const num = Number(raw);
      if (!Number.isFinite(num)) throw new Error('Invalid number');
      return num;
    };

    const result = parseExpr();
    if (pos !== tokens.length || !Number.isFinite(result)) return null;
    const formatted = Number.isInteger(result) ? String(result) : Number(result.toFixed(6)).toString();
    return `${cleaned} = ${formatted}`;
  } catch {
    return null;
  }
}

function inspectAttachmentsDeterministically(attachments?: MultimodalAttachmentPayload[]): string[] {
  if (!attachments || attachments.length === 0) return [];
  const lines: string[] = [];

  for (const att of attachments) {
    if (att.kind === 'TEXT' && att.textContent) {
      const content = att.textContent;
      const lineList = content.split('\n');
      const todoCount = lineList.filter((l) => /\b(TODO|FIXME|HACK)\b/.test(l)).length;
      const consoleCount = lineList.filter((l) => /\bconsole\.(log|debug|info)\b/.test(l)).length;
      const fnCount = (content.match(/\b(function\s+[A-Za-z0-9_]+|=>\s*\{)/g) || []).length;
      const classCount = (content.match(/\bclass\s+[A-Za-z0-9_]+/g) || []).length;
      const anyCount = (content.match(/:\s*any\b/g) || []).length;
      lines.push(
        `- **${att.name}** (${lineList.length} lines, ${att.mimeType}): ~${fnCount} function/arrow blocks, ${classCount} class(es), ${todoCount} TODO/FIXME marker(s), ${consoleCount} console log(s), ${anyCount} explicit \`any\` annotation(s).`
      );
    } else if (att.kind === 'PDF') {
      const excerptLen = att.textContent?.length ?? 0;
      lines.push(
        `- **${att.name}** (PDF, ${Math.round(att.sizeBytes / 1024)} KB): ${
          excerptLen > 0
            ? `${excerptLen} characters of extracted text available locally.`
            : 'No local text stream extracted; attach extracted text or configure a local model with PDF support.'
        }`
      );
    } else {
      lines.push(
        `- **${att.name}** (${att.kind}, ${att.mimeType}, ${Math.round(att.sizeBytes / 1024)} KB): Binary image received locally. Deterministic core cannot interpret pixels without a local vision model.`
      );
    }
  }
  return lines;
}

/**
 * Initial backend Local Intelligence Core.
 * Provides zero-dependency, offline-first deterministic synthesis and an optional
 * loopback-only local language model bridge (never calls external cloud APIs and
 * never downloads model weights automatically).
 */
export class LocalIntelligenceCore {
  public getCoreStatus(): ProviderStatusDetail {
    return {
      configured: true,
      model: LOCAL_CORE_MODEL_ID,
      status: 'connected',
      message: 'Deterministic local intelligence core active (offline-ready, no API keys required).',
      lastChecked: Date.now()
    };
  }

  public getLocalLlmEndpoint(): string | undefined {
    const raw = (process.env.LOCAL_LLM_ENDPOINT || '').trim();
    return raw || undefined;
  }

  public getLocalLlmModelName(override?: string): string {
    return (override || process.env.LOCAL_LLM_MODEL || 'local-gguf-model').trim();
  }

  public isLocalLlmConfigured(): boolean {
    const endpoint = this.getLocalLlmEndpoint();
    return Boolean(endpoint && isLoopbackEndpoint(endpoint));
  }

  public getLocalLlmStatus(): ProviderStatusDetail & { endpoint?: string; isLoopback?: boolean } {
    const rawEndpoint = this.getLocalLlmEndpoint();
    const model = this.getLocalLlmModelName();

    if (!rawEndpoint) {
      return {
        configured: false,
        model,
        status: 'not_configured',
        message: 'No local language model endpoint configured. Set LOCAL_LLM_ENDPOINT (e.g. http://127.0.0.1:11434/v1) for LOCAL_HYBRID inference.',
        lastChecked: Date.now()
      };
    }

    const loopback = isLoopbackEndpoint(rawEndpoint);
    if (!loopback) {
      return {
        configured: false,
        model,
        status: 'disabled',
        endpoint: rawEndpoint,
        isLoopback: false,
        message: 'Blocked: LOCAL_LLM_ENDPOINT must be a loopback address (127.0.0.1, localhost, or ::1).',
        lastChecked: Date.now()
      };
    }

    return {
      configured: true,
      model,
      status: 'connected',
      endpoint: rawEndpoint,
      isLoopback: true,
      message: `Loopback local model configured at ${rawEndpoint}.`,
      lastChecked: Date.now()
    };
  }

  public generateDeterministic(options: LocalGenerationOptions): LocalGenerationResult {
    const start = Date.now();
    if (options.signal?.aborted) {
      return {
        ok: false,
        text: '',
        model: LOCAL_CORE_MODEL_ID,
        inferenceSource: 'LOCAL_DETERMINISTIC',
        aborted: true,
        error: 'Request cancelled.',
        durationMs: Date.now() - start
      };
    }

    const userPrompt = getLatestUserMessage(options.messages);
    const lower = userPrompt.toLowerCase();
    const turnCount = options.messages.filter((m) => m.role === 'user').length;
    const attachmentNotes = inspectAttachmentsDeterministically(options.attachments);

    let body: string;

    // 1. Safe deterministic arithmetic
    const calc = safeEvaluateArithmetic(userPrompt);
    if (calc) {
      body = `Calculated locally: **${calc}**.`;
    } else if (!userPrompt) {
      body = 'Ready for your instruction, sir. Local intelligence core is standing by with zero external dependencies.';
    } else if (/^(hi|hello|hey|good\s+(morning|afternoon|evening)|greetings)\b/.test(lower)) {
      body = 'Hello, sir. JARVIS Local Intelligence Core is online and operating in offline-first deterministic mode. No external API keys or internet access are required for core commands, workspace controls, memory, or Dev Studio inspection.';
    } else if (/\b(who are you|what are you|identity|introduce yourself)\b/.test(lower)) {
      body = 'I am J.A.R.V.I.S. — operating on the **Deterministic Local Intelligence Core**. I coordinate holographic workspace actions, gesture routing, local memory, structured planning, desktop automation, and approved-folder Dev Studio tools entirely on this device.';
    } else if (/\b(status|health|diagnostics|online|offline|api key)\b/.test(lower)) {
      const localLlm = this.getLocalLlmStatus();
      body = [
        'Local Intelligence Core diagnostics:',
        `- **Deterministic Core**: Ready (\`${LOCAL_CORE_MODEL_ID}\`)`,
        `- **Optional Local LLM (Loopback)**: ${localLlm.configured ? `Configured (${localLlm.endpoint})` : 'Not configured (using deterministic core)'}`,
        `- **External Cloud AI**: Disabled by default (zero automatic outbound calls)`,
        `- **Session Context**: ${turnCount} user turn(s) loaded in current request.`
      ].join('\n');
    } else if (/\b(help|capabilities|what can you do|commands)\b/.test(lower)) {
      body = [
        'Available offline-first capabilities:',
        '1. **3D Hologram & Spatial Controls**: Rotate, scale, frame, explode/reconstruct, formations (orbit/grid/line), gestures (incl. Swipe-Up HUD scroll).',
        '2. **Structured Planning & Agents**: Multi-step task plans with dependency checks and explicit confirmation gates.',
        '3. **Dev Studio**: Inspect approved projects, read source files, preview/apply/rollback diffs, run approved commands, scaffold offline-safe app templates.',
        '4. **Local Memory & Notes**: Save/search/export non-secret workspace preferences and mission notes.',
        '5. **Desktop Automation**: Launch allowlisted apps and manage approved folders/files.'
      ].join('\n');
    } else if (attachmentNotes.length > 0) {
      body = [
        `Completed local deterministic analysis of ${attachmentNotes.length} attachment(s) for request: "${userPrompt.slice(0, 140)}".`,
        '',
        ...attachmentNotes,
        '',
        'For free-form semantic rewriting or deep natural-language synthesis, optionally attach a local quantized model via `LOCAL_LLM_ENDPOINT` (loopback only) in `LOCAL_HYBRID` mode.'
      ].join('\n');
    } else if (/\b(plan|roadmap|steps|how should i|decompose|strategy|workflow)\b/.test(lower)) {
      body = [
        `Drafted an offline structured plan outline for: **${userPrompt.slice(0, 160)}**`,
        '1. **Understand & Scope**: Confirm target files, workspace objects, or approved desktop paths.',
        '2. **Inspect Context**: Read existing state/metadata before proposing modifications.',
        '3. **Authorize**: Require explicit confirmation for any write, delete, or command execution.',
        '4. **Execute Incrementally**: Apply minimal, reversible changes with backups enabled.',
        '5. **Verify**: Run checks (`tsc`, `vitest`, or build) and record outcome in workspace memory.'
      ].join('\n');
    } else {
      const hasSystemContext = options.messages.some(
        (m) => m.role === 'system' && m.content.trim().length > 0
      );
      body = [
        `Acknowledged locally: "${userPrompt.slice(0, 220)}"`,
        hasSystemContext
          ? `Session context received (${turnCount} user turn(s)). I executed a deterministic local pass without contacting any external AI service.`
          : 'Processed locally without contacting any external AI service.',
        'Note: Open-ended neural generation requires an optional local language model (`LOCAL_HYBRID` with a loopback `LOCAL_LLM_ENDPOINT`). Direct workspace, planning, memory, desktop, and Dev Studio commands execute deterministically right now.'
      ].join('\n\n');
    }

    const text = `[Local Deterministic Core] ${body}`;

    return {
      ok: true,
      text,
      model: LOCAL_CORE_MODEL_ID,
      inferenceSource: 'LOCAL_DETERMINISTIC',
      durationMs: Date.now() - start
    };
  }

  public async generateDeterministicStream(
    options: LocalGenerationOptions,
    onChunk: (delta: string) => void
  ): Promise<LocalGenerationResult> {
    const res = this.generateDeterministic(options);
    if (!res.ok || !res.text) return res;

    // Emit clean word-boundary chunks for responsive streaming UX
    const chunkSize = 48;
    for (let i = 0; i < res.text.length; i += chunkSize) {
      if (options.signal?.aborted) {
        return {
          ok: false,
          text: '',
          model: LOCAL_CORE_MODEL_ID,
          inferenceSource: 'LOCAL_DETERMINISTIC',
          aborted: true,
          error: 'Stream cancelled.',
          durationMs: res.durationMs
        };
      }
      onChunk(res.text.slice(i, i + chunkSize));
    }
    return res;
  }

  /**
   * Optional loopback-only local language model query (OpenAI-compatible /v1/chat/completions,
   * such as llama-server, Ollama, or LM Studio running on 127.0.0.1 / localhost).
   * Rejects any non-loopback host immediately without issuing a network request.
   */
  public async generateViaLoopbackLlm(
    options: LocalGenerationOptions
  ): Promise<LocalGenerationResult> {
    const start = Date.now();
    const rawEndpoint = this.getLocalLlmEndpoint();
    const model = this.getLocalLlmModelName(options.model);

    if (!rawEndpoint) {
      return {
        ok: false,
        text: '',
        model,
        inferenceSource: 'LOCAL_LLM',
        error: 'LOCAL_LLM_ENDPOINT is not configured.',
        durationMs: Date.now() - start
      };
    }

    if (!isLoopbackEndpoint(rawEndpoint)) {
      return {
        ok: false,
        text: '',
        model,
        inferenceSource: 'LOCAL_LLM',
        error: 'Security block: LOCAL_LLM_ENDPOINT must target a loopback address (127.0.0.1, localhost, or ::1).',
        durationMs: Date.now() - start
      };
    }

    const base = rawEndpoint.replace(/\/+$/, '');
    const url = base.endsWith('/chat/completions') ? base : `${base}/chat/completions`;
    const timeoutMs = Number(process.env.LOCAL_LLM_TIMEOUT_MS) || DEFAULT_LOCAL_LLM_TIMEOUT_MS;
    const timeoutController = new AbortController();
    const timer = setTimeout(() => timeoutController.abort(), timeoutMs);
    const onExternalAbort = () => timeoutController.abort();
    options.signal?.addEventListener('abort', onExternalAbort, { once: true });

    try {
      const response = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: timeoutController.signal,
        body: JSON.stringify({
          model,
          messages: options.messages.map((m) => ({ role: m.role, content: m.content })),
          temperature: options.temperature ?? 0.4,
          max_tokens: options.maxTokens ?? 512,
          stream: false
        })
      });

      if (!response.ok) {
        const errText = await response.text().catch(() => '');
        return {
          ok: false,
          text: '',
          model,
          inferenceSource: 'LOCAL_LLM',
          error: `Local LLM returned HTTP ${response.status}${errText ? `: ${errText.slice(0, 160)}` : ''}`,
          durationMs: Date.now() - start
        };
      }

      const data = (await response.json()) as {
        choices?: Array<{ message?: { content?: string } }>;
        model?: string;
      };
      const content = data?.choices?.[0]?.message?.content?.trim() || '';
      if (!content) {
        return {
          ok: false,
          text: '',
          model: data?.model || model,
          inferenceSource: 'LOCAL_LLM',
          error: 'Local LLM returned an empty completion.',
          durationMs: Date.now() - start
        };
      }

      return {
        ok: true,
        text: content,
        model: data?.model || model,
        inferenceSource: 'LOCAL_LLM',
        durationMs: Date.now() - start
      };
    } catch (err: unknown) {
      if (options.signal?.aborted) {
        return {
          ok: false,
          text: '',
          model,
          inferenceSource: 'LOCAL_LLM',
          aborted: true,
          error: 'Local LLM request aborted by client.',
          durationMs: Date.now() - start
        };
      }
      const message = err instanceof Error ? err.message : String(err);
      return {
        ok: false,
        text: '',
        model,
        inferenceSource: 'LOCAL_LLM',
        error: `Local LLM unreachable at ${rawEndpoint}: ${message}`,
        durationMs: Date.now() - start
      };
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener('abort', onExternalAbort);
    }
  }
}

export const localIntelligenceCore = new LocalIntelligenceCore();
