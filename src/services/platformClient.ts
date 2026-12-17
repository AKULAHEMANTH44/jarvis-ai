/**
 * Phase 17 Universal Online Platform Browser Client.
 *
 * Security rules:
 * - Holds the bearer session token strictly in JavaScript memory (NEVER localStorage/sessionStorage).
 * - Never receives or exposes internal CENTRAL_AI_ENDPOINT addresses or private credentials.
 */

export interface CentralModelStatusInfo {
  status: 'READY' | 'UNAVAILABLE' | 'NOT_CONFIGURED' | 'MODEL_UNAVAILABLE';
  modelId: string;
  runtime: string;
  detail: string;
  checkedAt?: number;
}

export interface PlatformStorageNotice {
  storageMode?: string;
  storage_mode?: string;
  persistent?: boolean;
  ephemeral?: boolean;
  longTermMemoryAvailable?: boolean;
  long_term_memory_available?: boolean;
  permanentFileStorageAvailable?: boolean;
  permanent_file_storage_available?: boolean;
  warning?: string | null;
}

export interface PlatformStatusResponse {
  ok: boolean;
  platformMode: string;
  aiReadiness?: string;
  centralModel: CentralModelStatusInfo;
  storage?: PlatformStorageNotice;
  devicePairingRequiredForWeb: boolean;
  localInstallationRequired: boolean;
}

export interface PlatformUserProfile {
  userId: string;
  email: string;
  displayName: string;
  retentionDays: number;
  createdAt: number;
  updatedAt: number;
}

export interface AuthSessionResponse {
  ok: boolean;
  user: PlatformUserProfile;
  token: string;
  sessionId: string;
  expiresAt: number;
}

export interface PlatformConversationSummary {
  conversationId: string;
  title: string;
  projectId: string;
  messageCount: number;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformConversationDetail {
  conversationId: string;
  userId: string;
  title: string;
  projectId: string;
  messages: Array<{ role: 'user' | 'assistant' | 'system'; content: string; timestamp: number }>;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformMemoryItem {
  memoryId: string;
  userId: string;
  projectId: string;
  category: string;
  content: string;
  sourceType: string;
  sourceConversationId: string | null;
  importance: number;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformTaskItem {
  taskId: string;
  userId: string;
  title: string;
  objective: string;
  status: 'planned' | 'running' | 'awaiting_approval' | 'completed' | 'cancelled' | 'failed';
  requiresApproval: boolean;
  approved: boolean;
  steps: Array<{ stepId: string; title: string; status: string }>;
  checkpoints: Array<{ stage: string; timestamp: number; note: string }>;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformDocumentItem {
  fileId: string;
  userId: string;
  filename: string;
  format: string;
  mimeType: string;
  sizeBytes: number;
  engineUsed: string;
  createdAt: number;
}

export interface PlatformDeviceItem {
  deviceId: string;
  deviceName: string;
  platform: string;
  capabilities: string[];
  status: 'pending_pairing' | 'connected' | 'disconnected' | 'revoked';
  lastSeenAt: number | null;
  version: number;
  revoked: boolean;
  createdAt: number;
}

export interface PlatformAuditLogItem {
  auditId: string;
  action: string;
  resource: string;
  outcome: 'success' | 'denied' | 'error';
  detail: string;
  createdAt: number;
}

export interface PlatformStreamCallbacks {
  onMeta?: (meta: { conversationId?: string; model?: string }) => void;
  onToken?: (token: string) => void;
  onDone?: (done: { conversationId?: string; text?: string; model?: string }) => void;
  onError?: (message: string) => void;
}

class PlatformApiClient {
  private memoryToken: string | null = null;
  private readonly baseUrl = '/api/platform';

  setToken(token: string | null): void {
    this.memoryToken = token;
  }

  getToken(): string | null {
    return this.memoryToken;
  }

  hasSession(): boolean {
    return Boolean(this.memoryToken);
  }

  private async requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-Requested-With': 'JARVIS-Platform',
      ...(init.headers as Record<string, string> | undefined)
    };
    if (this.memoryToken) {
      headers.Authorization = `Bearer ${this.memoryToken}`;
    }
    const resp = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data?.ok === false) {
      const errMsg = data?.error || data?.detail?.message || `Request failed (${resp.status})`;
      throw new Error(errMsg);
    }
    return data as T;
  }

  async getStatus(): Promise<PlatformStatusResponse> {
    return this.requestJson<PlatformStatusResponse>('/status', { method: 'GET' });
  }

  async register(email: string, password: string, displayName: string): Promise<AuthSessionResponse> {
    const res = await this.requestJson<AuthSessionResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password, displayName, deviceLabel: 'Web Browser' })
    });
    this.memoryToken = res.token;
    return res;
  }

  async login(email: string, password: string): Promise<AuthSessionResponse> {
    const res = await this.requestJson<AuthSessionResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password, deviceLabel: 'Web Browser' })
    });
    this.memoryToken = res.token;
    return res;
  }

  async logout(): Promise<void> {
    try {
      if (this.memoryToken) {
        await this.requestJson('/auth/logout', { method: 'POST', body: '{}' });
      }
    } finally {
      this.memoryToken = null;
    }
  }

  async revokeAllSessions(): Promise<{ revokedCount: number }> {
    const res = await this.requestJson<{ revokedCount: number }>('/auth/revoke-all', { method: 'POST', body: '{}' });
    this.memoryToken = null;
    return res;
  }

  async getMe(): Promise<{ user: PlatformUserProfile; sessionId: string; expiresAt: number }> {
    return this.requestJson('/auth/me', { method: 'GET' });
  }

  async updateProfile(patch: { displayName?: string; retentionDays?: number }): Promise<{ user: PlatformUserProfile }> {
    return this.requestJson('/auth/profile', {
      method: 'PATCH',
      body: JSON.stringify(patch)
    });
  }

  async requestPasswordReset(email: string): Promise<{ resetIssued: boolean; resetToken?: string | null }> {
    return this.requestJson('/auth/password-reset/request', {
      method: 'POST',
      body: JSON.stringify({ email })
    });
  }

  async confirmPasswordReset(resetToken: string, newPassword: string): Promise<{ passwordUpdated: boolean }> {
    return this.requestJson('/auth/password-reset/confirm', {
      method: 'POST',
      body: JSON.stringify({ resetToken, newPassword })
    });
  }

  async deleteAccount(password: string): Promise<void> {
    await this.requestJson('/auth/delete-account', {
      method: 'POST',
      body: JSON.stringify({ password })
    });
    this.memoryToken = null;
  }

  async listConversations(): Promise<PlatformConversationSummary[]> {
    const res = await this.requestJson<{ conversations: PlatformConversationSummary[] }>('/conversations', { method: 'GET' });
    return res.conversations || [];
  }

  async createConversation(title: string, projectId = 'general'): Promise<PlatformConversationDetail> {
    const res = await this.requestJson<{ conversation: PlatformConversationDetail }>('/conversations', {
      method: 'POST',
      body: JSON.stringify({ title, projectId })
    });
    return res.conversation;
  }

  async getConversation(id: string): Promise<PlatformConversationDetail> {
    const res = await this.requestJson<{ conversation: PlatformConversationDetail }>(`/conversations/${encodeURIComponent(id)}`, {
      method: 'GET'
    });
    return res.conversation;
  }

  async deleteConversation(id: string): Promise<void> {
    await this.requestJson(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }

  async streamChat(
    input: { message: string; conversationId?: string; projectId?: string },
    callbacks: PlatformStreamCallbacks,
    signal?: AbortSignal
  ): Promise<void> {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-Requested-With': 'JARVIS-Platform'
    };
    if (this.memoryToken) {
      headers.Authorization = `Bearer ${this.memoryToken}`;
    }
    const resp = await fetch(`${this.baseUrl}/chat/stream`, {
      method: 'POST',
      headers,
      body: JSON.stringify(input),
      signal
    });

    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      const msg = data?.error || data?.detail?.message || `Central chat failed (${resp.status})`;
      callbacks.onError?.(msg);
      throw new Error(msg);
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      throw new Error('Streaming response body unavailable.');
    }

    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        for (const line of block.split('\n')) {
          if (!line.startsWith('data:')) continue;
          const raw = line.slice(5).trim();
          if (!raw) continue;
          try {
            const ev = JSON.parse(raw);
            if (ev.type === 'meta') callbacks.onMeta?.(ev);
            else if (ev.type === 'token' && typeof ev.token === 'string') callbacks.onToken?.(ev.token);
            else if (ev.type === 'done') callbacks.onDone?.(ev);
            else if (ev.type === 'error') callbacks.onError?.(ev.error || 'Central streaming error');
          } catch {
            // Ignore malformed SSE fragment
          }
        }
      }
    }
  }

  async listMemories(projectId?: string, query?: string): Promise<PlatformMemoryItem[]> {
    const params = new URLSearchParams();
    if (projectId) params.set('projectId', projectId);
    if (query) params.set('q', query);
    const qs = params.toString() ? `?${params.toString()}` : '';
    const res = await this.requestJson<{ memories: PlatformMemoryItem[] }>(`/memories${qs}`, { method: 'GET' });
    return res.memories || [];
  }

  async addMemory(input: {
    content: string;
    projectId?: string;
    category?: string;
    sourceType?: string;
    sourceConversationId?: string | null;
    replaceExisting?: boolean;
  }): Promise<{ created: boolean; duplicateDetected: boolean; memory: PlatformMemoryItem }> {
    return this.requestJson('/memories', {
      method: 'POST',
      body: JSON.stringify(input)
    });
  }

  async updateMemory(memoryId: string, content: string): Promise<PlatformMemoryItem> {
    const res = await this.requestJson<{ memory: PlatformMemoryItem }>(`/memories/${encodeURIComponent(memoryId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ content })
    });
    return res.memory;
  }

  async deleteMemory(memoryId: string): Promise<void> {
    await this.requestJson(`/memories/${encodeURIComponent(memoryId)}`, { method: 'DELETE' });
  }

  async exportMemories(): Promise<{ count: number; exportedAt: number; memories: PlatformMemoryItem[] }> {
    return this.requestJson('/memories/export', { method: 'GET' });
  }

  async listTasks(): Promise<PlatformTaskItem[]> {
    const res = await this.requestJson<{ tasks: PlatformTaskItem[] }>('/tasks', { method: 'GET' });
    return res.tasks || [];
  }

  async createTask(title: string, objective: string, requiresApproval = false): Promise<PlatformTaskItem> {
    const res = await this.requestJson<{ task: PlatformTaskItem }>('/tasks', {
      method: 'POST',
      body: JSON.stringify({ title, objective, requiresApproval })
    });
    return res.task;
  }

  async approveTask(taskId: string): Promise<PlatformTaskItem> {
    const res = await this.requestJson<{ task: PlatformTaskItem }>(`/tasks/${encodeURIComponent(taskId)}/approve`, {
      method: 'POST',
      body: '{}'
    });
    return res.task;
  }

  async cancelTask(taskId: string): Promise<PlatformTaskItem> {
    const res = await this.requestJson<{ task: PlatformTaskItem }>(`/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: 'POST',
      body: '{}'
    });
    return res.task;
  }

  async listDocuments(): Promise<PlatformDocumentItem[]> {
    const res = await this.requestJson<{ files: PlatformDocumentItem[] }>('/documents', { method: 'GET' });
    return res.files || [];
  }

  async generateDocument(input: {
    title: string;
    format: string;
    subtitle?: string;
  }): Promise<PlatformDocumentItem> {
    const res = await this.requestJson<{ file: PlatformDocumentItem }>('/documents/generate', {
      method: 'POST',
      body: JSON.stringify(input)
    });
    return res.file;
  }

  async downloadDocumentBlob(fileId: string): Promise<Blob> {
    const headers: Record<string, string> = {};
    if (this.memoryToken) headers.Authorization = `Bearer ${this.memoryToken}`;
    const resp = await fetch(`${this.baseUrl}/documents/${encodeURIComponent(fileId)}/download`, { headers });
    if (!resp.ok) {
      throw new Error(`Document download failed (${resp.status})`);
    }
    return resp.blob();
  }

  async deleteDocument(fileId: string): Promise<void> {
    await this.requestJson(`/documents/${encodeURIComponent(fileId)}`, { method: 'DELETE' });
  }

  async listDevices(): Promise<PlatformDeviceItem[]> {
    const res = await this.requestJson<{ devices: PlatformDeviceItem[] }>('/devices', { method: 'GET' });
    return res.devices || [];
  }

  async pairDevice(deviceName: string, platform: string, capabilities: string[]): Promise<{
    deviceId: string;
    deviceName: string;
    platform: string;
    pairingCode: string;
    status: string;
  }> {
    const res = await this.requestJson<{ device: any }>('/devices/pair', {
      method: 'POST',
      body: JSON.stringify({ deviceName, platform, capabilities })
    });
    return res.device;
  }

  async verifyDevice(deviceId: string, pairingCode: string): Promise<{ deviceId: string; status: string }> {
    return this.requestJson('/devices/verify', {
      method: 'POST',
      body: JSON.stringify({ deviceId, pairingCode })
    });
  }

  async revokeDevice(deviceId: string): Promise<{ deviceId: string; revoked: boolean }> {
    return this.requestJson(`/devices/${encodeURIComponent(deviceId)}/revoke`, {
      method: 'POST',
      body: '{}'
    });
  }

  async getAuditLogs(limit = 40): Promise<PlatformAuditLogItem[]> {
    const res = await this.requestJson<{ logs: PlatformAuditLogItem[] }>(`/audit?limit=${limit}`, { method: 'GET' });
    return res.logs || [];
  }
}

export const platformClient = new PlatformApiClient();
