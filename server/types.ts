export type LLMMode = 'LOCAL_ONLY' | 'LOCAL_HYBRID' | 'AUTO' | 'GEMINI_ONLY' | 'GROQ_ONLY';

export type InferenceSource = 'LOCAL_DETERMINISTIC' | 'LOCAL_LLM' | 'CLOUD_OPTIONAL' | 'NONE';

export type BackendProviderId = 'LOCAL_CORE' | 'LOCAL_LLM' | 'GEMINI' | 'GROQ' | 'NONE';

export interface MultimodalAttachmentPayload {
  id: string;
  name: string;
  mimeType: string;
  kind: 'IMAGE' | 'PDF' | 'TEXT';
  sizeBytes: number;
  base64Data?: string;
  textContent?: string;
}

export interface ChatMessage {
  role: 'system' | 'user' | 'assistant';
  content: string;
}

export interface LLMChatRequest {
  messages: ChatMessage[];
  attachments?: MultimodalAttachmentPayload[];
  mode?: LLMMode;
  temperature?: number;
  maxTokens?: number;
  model?: string;
}

export interface LLMChatResponse {
  ok: boolean;
  text: string;
  provider: BackendProviderId;
  inferenceSource?: InferenceSource;
  model: string;
  mode: LLMMode;
  fallbackTriggered: boolean;
  error?: string;
  durationMs: number;
}

export interface LLMStreamEvent {
  type: 'meta' | 'chunk' | 'done' | 'error';
  text?: string;
  provider?: BackendProviderId;
  inferenceSource?: InferenceSource;
  model?: string;
  mode?: LLMMode;
  fallbackTriggered?: boolean;
  error?: string;
  durationMs?: number;
}

export type ProviderStatusState = 'connected' | 'not_configured' | 'error' | 'rate_limited' | 'disabled';

export interface ProviderStatusDetail {
  configured: boolean;
  model: string;
  status: ProviderStatusState;
  message?: string;
  lastChecked: number;
}

export interface BackendLLMStatusResponse {
  ok: boolean;
  mode: LLMMode;
  primaryProvider: 'LOCAL_CORE' | 'LOCAL_LLM' | 'GEMINI';
  fallbackProvider: 'LOCAL_CORE' | 'GROQ';
  localCore: ProviderStatusDetail;
  localLlm: ProviderStatusDetail & { endpoint?: string; isLoopback?: boolean };
  cloudEnabled: boolean;
  gemini: ProviderStatusDetail;
  groq: ProviderStatusDetail;
  activeProvider: BackendProviderId;
  activeInferenceSource: InferenceSource;
  serverTime: number;
}
