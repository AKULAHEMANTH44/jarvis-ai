/**
 * Phase 17 Node Multi-User Platform Persistence, Auth & Tenant Isolation Store.
 *
 * Uses scrypt password hashing, SHA-256 hashed bearer tokens with TTL &
 * revocation, isolated per-user object storage with strict path confinement,
 * secret redaction, sliding-window rate limiting, and explicit opt-in memory.
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

export class PlatformHttpError extends Error {
  statusCode: number;
  code: string;

  constructor(statusCode: number, code: string, message: string) {
    super(message);
    this.statusCode = statusCode;
    this.code = code;
  }
}

export interface PlatformUser {
  userId: string;
  email: string;
  displayName: string;
  passwordHash: string;
  retentionDays: number;
  createdAt: number;
  updatedAt: number;
}

export interface PublicUserProfile {
  userId: string;
  email: string;
  displayName: string;
  retentionDays: number;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformSessionRecord {
  sessionId: string;
  tokenHash: string;
  userId: string;
  deviceLabel: string;
  createdAt: number;
  expiresAt: number;
  revoked: boolean;
}

export interface PasswordResetRecord {
  resetId: string;
  tokenHash: string;
  userId: string;
  createdAt: number;
  expiresAt: number;
  used: boolean;
}

export interface ConversationMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: number;
}

export interface PlatformConversation {
  conversationId: string;
  userId: string;
  title: string;
  projectId: string;
  messages: ConversationMessage[];
  createdAt: number;
  updatedAt: number;
}

export interface PlatformMemory {
  memoryId: string;
  userId: string;
  projectId: string;
  category: string;
  content: string;
  sourceType: string;
  sourceConversationId: string | null;
  importance: number;
  contentHash: string;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformTaskStep {
  stepId: string;
  title: string;
  status: string;
}

export interface PlatformTask {
  taskId: string;
  userId: string;
  title: string;
  objective: string;
  status: 'planned' | 'running' | 'awaiting_approval' | 'completed' | 'cancelled' | 'failed';
  requiresApproval: boolean;
  approved: boolean;
  steps: PlatformTaskStep[];
  checkpoints: Array<{ stage: string; timestamp: number; note: string }>;
  createdAt: number;
  updatedAt: number;
}

export interface PlatformFileMeta {
  fileId: string;
  userId: string;
  filename: string;
  format: string;
  mimeType: string;
  storageName: string;
  sizeBytes: number;
  engineUsed: string;
  createdAt: number;
}

export interface PlatformDevice {
  deviceId: string;
  userId: string;
  deviceName: string;
  platform: string;
  capabilities: string[];
  pairingCode: string | null;
  tokenHash: string | null;
  status: 'pending_pairing' | 'connected' | 'disconnected' | 'revoked';
  lastSeenAt: number | null;
  revoked: boolean;
  version: number;
  usedNonces: string[];
  createdAt: number;
}

export interface PlatformAuditEntry {
  auditId: string;
  userId: string | null;
  action: string;
  resource: string;
  outcome: 'success' | 'denied' | 'error';
  detail: string;
  createdAt: number;
}

interface PersistedState {
  users: PlatformUser[];
  sessions: PlatformSessionRecord[];
  passwordResets: PasswordResetRecord[];
  conversations: PlatformConversation[];
  memories: PlatformMemory[];
  tasks: PlatformTask[];
  files: PlatformFileMeta[];
  devices: PlatformDevice[];
  auditLogs: PlatformAuditEntry[];
}

const SECRET_PATTERNS: Array<[RegExp, string]> = [
  [/(Authorization\s*:\s*Bearer\s+)[^\s"']+/gi, '$1***REDACTED***'],
  [/\b(gsk_[A-Za-z0-9_-]{8,})\b/g, '***REDACTED***'],
  [/\b(AIza[A-Za-z0-9_-]{12,})\b/g, '***REDACTED***'],
  [/\b(sk-[A-Za-z0-9_-]{12,})\b/g, '***REDACTED***'],
  [/\b(jvp_[A-Za-z0-9_-]{12,})\b/g, '***REDACTED***'],
  [/\b(jvr_[A-Za-z0-9_-]{12,})\b/g, '***REDACTED***'],
  [/([a-zA-Z0-9+.-]+:\/\/[^/\s:@]+:)[^@\s/]+(@)/g, '$1***REDACTED***$2']
];

export function redactPlatformSecrets(input: string): string {
  let out = String(input || '');
  for (const [pattern, replacement] of SECRET_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

function normalizeEmail(email: string): string {
  const cleaned = String(email || '').trim().toLowerCase();
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cleaned)) {
    throw new PlatformHttpError(400, 'INVALID_EMAIL', 'Please enter a valid email address.');
  }
  return cleaned;
}

function validatePassword(password: string): void {
  if (typeof password !== 'string' || password.length < 8) {
    throw new PlatformHttpError(400, 'INVALID_PASSWORD', 'Password must be at least 8 characters.');
  }
  if (password.length > 128) {
    throw new PlatformHttpError(400, 'INVALID_PASSWORD', 'Password exceeds 128 characters.');
  }
}

function hashPassword(password: string): string {
  const salt = crypto.randomBytes(16);
  const derived = crypto.scryptSync(password, salt, 32, { N: 16384, r: 8, p: 1 });
  return `scrypt$16384$8$1$${salt.toString('hex')}$${derived.toString('hex')}`;
}

function verifyPassword(password: string, encoded: string): boolean {
  try {
    const [scheme, nStr, rStr, pStr, saltHex, hashHex] = encoded.split('$');
    if (scheme !== 'scrypt') return false;
    const derived = crypto.scryptSync(password, Buffer.from(saltHex, 'hex'), 32, {
      N: Number(nStr),
      r: Number(rStr),
      p: Number(pStr)
    });
    const target = Buffer.from(hashHex, 'hex');
    return derived.length === target.length && crypto.timingSafeEqual(derived, target);
  } catch {
    return false;
  }
}

function hashToken(raw: string): string {
  return crypto.createHash('sha256').update(raw, 'utf8').digest('hex');
}

export class SlidingWindowRateLimiter {
  private readonly maxRequests: number;
  private readonly windowMs: number;
  private readonly hits = new Map<string, number[]>();

  constructor(maxRequests = 60, windowMs = 60_000) {
    this.maxRequests = Math.max(1, maxRequests);
    this.windowMs = Math.max(1000, windowMs);
  }

  check(key: string, maxOverride?: number): void {
    const limit = Math.max(1, maxOverride ?? this.maxRequests);
    const now = Date.now();
    const cutoff = now - this.windowMs;
    const arr = (this.hits.get(key) || []).filter((ts) => ts >= cutoff);
    if (arr.length >= limit) {
      throw new PlatformHttpError(429, 'RATE_LIMITED', 'Rate limit exceeded. Please wait before retrying.');
    }
    arr.push(now);
    this.hits.set(key, arr);
  }
}

export class UserObjectStorage {
  readonly rootDir: string;

  constructor(rootDir: string) {
    this.rootDir = path.resolve(rootDir);
    fs.mkdirSync(this.rootDir, { recursive: true });
  }

  private safeSegment(raw: string): string {
    const cleaned = String(raw || '')
      .replace(/[^A-Za-z0-9._-]/g, '_')
      .replace(/^[._]+|[._]+$/g, '');
    if (!cleaned || cleaned.includes('..')) {
      throw new PlatformHttpError(403, 'UNSAFE_PATH', 'Unsafe storage identifier rejected.');
    }
    return cleaned;
  }

  userRoot(userId: string): string {
    const safeUid = this.safeSegment(userId);
    const resolved = path.resolve(this.rootDir, 'users', safeUid);
    const rootPrefix = this.rootDir + path.sep;
    if (!resolved.startsWith(rootPrefix)) {
      throw new PlatformHttpError(403, 'PATH_ESCAPE', 'Storage path escaped root boundary.');
    }
    fs.mkdirSync(resolved, { recursive: true });
    return resolved;
  }

  resolveUserFile(userId: string, filename: string): string {
    const base = this.userRoot(userId);
    const baseName = path.basename(String(filename || ''));
    if (!baseName || baseName === '.' || baseName === '..' || baseName.includes('/') || baseName.includes('\\')) {
      throw new PlatformHttpError(403, 'UNSAFE_FILENAME', 'Invalid file path.');
    }
    const resolved = path.resolve(base, baseName);
    const basePrefix = base + path.sep;
    if (!resolved.startsWith(basePrefix)) {
      throw new PlatformHttpError(403, 'PATH_ESCAPE', 'File path escaped user storage boundary.');
    }
    return resolved;
  }

  writeBytes(userId: string, filename: string, content: Buffer): string {
    const target = this.resolveUserFile(userId, filename);
    fs.writeFileSync(target, content);
    return target;
  }

  readBytes(userId: string, filename: string): Buffer {
    const target = this.resolveUserFile(userId, filename);
    if (!fs.existsSync(target)) {
      throw new PlatformHttpError(404, 'FILE_NOT_FOUND', 'Stored file not found.');
    }
    return fs.readFileSync(target);
  }

  deleteFile(userId: string, filename: string): boolean {
    const target = this.resolveUserFile(userId, filename);
    if (fs.existsSync(target)) {
      fs.unlinkSync(target);
      return true;
    }
    return false;
  }

  purgeUser(userId: string): void {
    const safeUid = this.safeSegment(userId);
    const resolved = path.resolve(this.rootDir, 'users', safeUid);
    const rootPrefix = this.rootDir + path.sep;
    if (resolved.startsWith(rootPrefix) && fs.existsSync(resolved)) {
      fs.rmSync(resolved, { recursive: true, force: true });
    }
  }
}

export interface PlatformStoreOptions {
  dataDir?: string;
  objectStorageDir?: string;
  sessionTtlSec?: number;
}

export class PlatformStore {
  private readonly statePath: string;
  readonly storage: UserObjectStorage;
  private readonly sessionTtlMs: number;
  private state: PersistedState;

  constructor(options: PlatformStoreOptions = {}) {
    const dataDir = path.resolve(options.dataDir || process.env.PLATFORM_DATA_DIR || './data/platform');
    const storageDir = path.resolve(options.objectStorageDir || process.env.OBJECT_STORAGE_DIR || './data/object_storage');
    fs.mkdirSync(dataDir, { recursive: true });
    this.statePath = path.join(dataDir, 'platform_state.json');
    this.storage = new UserObjectStorage(storageDir);
    const ttlSec = options.sessionTtlSec ?? parseInt(process.env.AUTH_TOKEN_TTL_SEC || '86400', 10);
    this.sessionTtlMs = Math.max(60, Number.isFinite(ttlSec) ? ttlSec : 86400) * 1000;
    this.state = this.loadState();
  }

  private emptyState(): PersistedState {
    return {
      users: [],
      sessions: [],
      passwordResets: [],
      conversations: [],
      memories: [],
      tasks: [],
      files: [],
      devices: [],
      auditLogs: []
    };
  }

  private loadState(): PersistedState {
    if (!fs.existsSync(this.statePath)) {
      return this.emptyState();
    }
    try {
      const parsed = JSON.parse(fs.readFileSync(this.statePath, 'utf8')) as Partial<PersistedState>;
      return {
        users: parsed.users || [],
        sessions: parsed.sessions || [],
        passwordResets: parsed.passwordResets || [],
        conversations: parsed.conversations || [],
        memories: parsed.memories || [],
        tasks: parsed.tasks || [],
        files: parsed.files || [],
        devices: parsed.devices || [],
        auditLogs: parsed.auditLogs || []
      };
    } catch {
      return this.emptyState();
    }
  }

  private persist(): void {
    const tmp = `${this.statePath}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(this.state, null, 2), 'utf8');
    fs.renameSync(tmp, this.statePath);
  }

  private toPublicProfile(user: PlatformUser): PublicUserProfile {
    return {
      userId: user.userId,
      email: user.email,
      displayName: user.displayName,
      retentionDays: user.retentionDays,
      createdAt: user.createdAt,
      updatedAt: user.updatedAt
    };
  }

  recordAudit(userId: string | null, action: string, resource: string, outcome: 'success' | 'denied' | 'error', detail = ''): void {
    this.state.auditLogs.unshift({
      auditId: `aud_${crypto.randomBytes(6).toString('hex')}`,
      userId,
      action,
      resource: redactPlatformSecrets(resource),
      outcome,
      detail: redactPlatformSecrets(detail),
      createdAt: Date.now()
    });
    if (this.state.auditLogs.length > 2000) {
      this.state.auditLogs.length = 2000;
    }
    this.persist();
  }

  getAuditLogs(userId: string, limit = 50): PlatformAuditEntry[] {
    return this.state.auditLogs.filter((entry) => entry.userId === userId).slice(0, Math.max(1, Math.min(200, limit)));
  }

  // ---------------------------------------------------------------------------
  // Authentication & Sessions
  // ---------------------------------------------------------------------------
  registerUser(email: string, password: string, displayName = '', deviceLabel = 'Web Browser') {
    const normEmail = normalizeEmail(email);
    validatePassword(password);
    if (this.state.users.some((u) => u.email === normEmail)) {
      throw new PlatformHttpError(409, 'EMAIL_EXISTS', 'An account with this email already exists.');
    }
    const now = Date.now();
    const user: PlatformUser = {
      userId: `usr_${crypto.randomBytes(6).toString('hex')}`,
      email: normEmail,
      displayName: (displayName || normEmail.split('@')[0]).trim().slice(0, 80),
      passwordHash: hashPassword(password),
      retentionDays: 90,
      createdAt: now,
      updatedAt: now
    };
    this.state.users.push(user);
    const session = this.createSession(user.userId, deviceLabel);
    this.recordAudit(user.userId, 'auth_register', normEmail, 'success', `device=${deviceLabel}`);
    return {
      user: this.toPublicProfile(user),
      ...session
    };
  }

  loginUser(email: string, password: string, deviceLabel = 'Web Browser') {
    const normEmail = normalizeEmail(email);
    const user = this.state.users.find((u) => u.email === normEmail);
    if (!user || !verifyPassword(password, user.passwordHash)) {
      this.recordAudit(null, 'auth_login', normEmail, 'denied', 'invalid_credentials');
      throw new PlatformHttpError(401, 'INVALID_CREDENTIALS', 'Invalid email or password.');
    }
    const session = this.createSession(user.userId, deviceLabel);
    this.recordAudit(user.userId, 'auth_login', normEmail, 'success', `device=${deviceLabel}`);
    return {
      user: this.toPublicProfile(user),
      ...session
    };
  }

  private createSession(userId: string, deviceLabel: string) {
    const now = Date.now();
    const rawToken = `jvp_${crypto.randomBytes(24).toString('base64url')}`;
    const rec: PlatformSessionRecord = {
      sessionId: `ses_${crypto.randomBytes(6).toString('hex')}`,
      tokenHash: hashToken(rawToken),
      userId,
      deviceLabel: (deviceLabel || 'Web Browser').slice(0, 80),
      createdAt: now,
      expiresAt: now + this.sessionTtlMs,
      revoked: false
    };
    this.state.sessions.push(rec);
    this.persist();
    return { token: rawToken, sessionId: rec.sessionId, expiresAt: rec.expiresAt };
  }

  authenticateBearerHeader(authHeader?: string | null) {
    if (!authHeader || typeof authHeader !== 'string') {
      throw new PlatformHttpError(401, 'AUTH_REQUIRED', 'Authentication token required.');
    }
    const raw = authHeader.trim().replace(/^Bearer\s+/i, '').trim();
    if (!raw) {
      throw new PlatformHttpError(401, 'AUTH_REQUIRED', 'Empty authentication token.');
    }
    const tHash = hashToken(raw);
    const session = this.state.sessions.find((s) => s.tokenHash === tHash);
    if (!session) {
      throw new PlatformHttpError(401, 'INVALID_TOKEN', 'Invalid session token.');
    }
    if (session.revoked) {
      throw new PlatformHttpError(401, 'SESSION_REVOKED', 'Session has been revoked.');
    }
    if (Date.now() >= session.expiresAt) {
      throw new PlatformHttpError(401, 'SESSION_EXPIRED', 'Session has expired. Please sign in again.');
    }
    const user = this.state.users.find((u) => u.userId === session.userId);
    if (!user) {
      throw new PlatformHttpError(401, 'USER_NOT_FOUND', 'Associated user no longer exists.');
    }
    return {
      userId: user.userId,
      email: user.email,
      displayName: user.displayName,
      retentionDays: user.retentionDays,
      sessionId: session.sessionId,
      expiresAt: session.expiresAt
    };
  }

  logoutSession(userId: string, sessionId: string): void {
    const session = this.state.sessions.find((s) => s.sessionId === sessionId && s.userId === userId);
    if (session) {
      session.revoked = true;
      this.persist();
    }
    this.recordAudit(userId, 'auth_logout', sessionId, 'success');
  }

  revokeAllSessions(userId: string): number {
    let count = 0;
    for (const s of this.state.sessions) {
      if (s.userId === userId && !s.revoked) {
        s.revoked = true;
        count += 1;
      }
    }
    this.persist();
    this.recordAudit(userId, 'auth_revoke_all', userId, 'success', `revoked=${count}`);
    return count;
  }

  requestPasswordReset(email: string) {
    const normEmail = normalizeEmail(email);
    const user = this.state.users.find((u) => u.email === normEmail);
    if (!user) {
      return { ok: true, resetIssued: true, resetToken: null };
    }
    const rawReset = `jvr_${crypto.randomBytes(18).toString('base64url')}`;
    const now = Date.now();
    this.state.passwordResets.push({
      resetId: `rst_${crypto.randomBytes(5).toString('hex')}`,
      tokenHash: hashToken(rawReset),
      userId: user.userId,
      createdAt: now,
      expiresAt: now + 900_000,
      used: false
    });
    this.persist();
    this.recordAudit(user.userId, 'auth_password_reset_request', normEmail, 'success');
    return { ok: true, resetIssued: true, resetToken: rawReset, expiresInSec: 900 };
  }

  confirmPasswordReset(resetToken: string, newPassword: string) {
    validatePassword(newPassword);
    const tHash = hashToken(String(resetToken || '').trim());
    const rec = this.state.passwordResets.find((r) => r.tokenHash === tHash);
    if (!rec || rec.used || Date.now() >= rec.expiresAt) {
      throw new PlatformHttpError(401, 'INVALID_RESET_TOKEN', 'Invalid or expired password reset token.');
    }
    const user = this.state.users.find((u) => u.userId === rec.userId);
    if (!user) {
      throw new PlatformHttpError(404, 'USER_NOT_FOUND', 'User not found.');
    }
    rec.used = true;
    user.passwordHash = hashPassword(newPassword);
    user.updatedAt = Date.now();
    for (const s of this.state.sessions) {
      if (s.userId === user.userId) s.revoked = true;
    }
    this.persist();
    this.recordAudit(user.userId, 'auth_password_reset_confirm', user.userId, 'success');
    return { ok: true, passwordUpdated: true, sessionsRevoked: true };
  }

  getUserProfile(userId: string): PublicUserProfile {
    const user = this.state.users.find((u) => u.userId === userId);
    if (!user) throw new PlatformHttpError(404, 'USER_NOT_FOUND', 'User not found.');
    return this.toPublicProfile(user);
  }

  updateUserProfile(userId: string, patch: { displayName?: string; retentionDays?: number }): PublicUserProfile {
    const user = this.state.users.find((u) => u.userId === userId);
    if (!user) throw new PlatformHttpError(404, 'USER_NOT_FOUND', 'User not found.');
    if (typeof patch.displayName === 'string' && patch.displayName.trim()) {
      user.displayName = patch.displayName.trim().slice(0, 80);
    }
    if (typeof patch.retentionDays === 'number' && Number.isFinite(patch.retentionDays)) {
      user.retentionDays = Math.max(1, Math.min(3650, Math.round(patch.retentionDays)));
    }
    user.updatedAt = Date.now();
    this.persist();
    this.recordAudit(userId, 'profile_update', userId, 'success', `retentionDays=${user.retentionDays}`);
    return this.toPublicProfile(user);
  }

  deleteAccount(userId: string, password: string) {
    const user = this.state.users.find((u) => u.userId === userId);
    if (!user) throw new PlatformHttpError(404, 'USER_NOT_FOUND', 'Account not found.');
    if (!verifyPassword(password, user.passwordHash)) {
      throw new PlatformHttpError(401, 'INVALID_PASSWORD', 'Password confirmation failed.');
    }
    this.state.users = this.state.users.filter((u) => u.userId !== userId);
    this.state.sessions = this.state.sessions.filter((s) => s.userId !== userId);
    this.state.passwordResets = this.state.passwordResets.filter((r) => r.userId !== userId);
    this.state.conversations = this.state.conversations.filter((c) => c.userId !== userId);
    this.state.memories = this.state.memories.filter((m) => m.userId !== userId);
    this.state.tasks = this.state.tasks.filter((t) => t.userId !== userId);
    this.state.files = this.state.files.filter((f) => f.userId !== userId);
    this.state.devices = this.state.devices.filter((d) => d.userId !== userId);
    this.state.auditLogs = this.state.auditLogs.filter((a) => a.userId !== userId);
    this.storage.purgeUser(userId);
    this.persist();
    return { ok: true, deleted: true };
  }

  // ---------------------------------------------------------------------------
  // Per-User Conversations (Raw transcripts are NEVER auto-promoted to memory)
  // ---------------------------------------------------------------------------
  createConversation(userId: string, title = 'New Session', projectId = 'general'): PlatformConversation {
    const now = Date.now();
    const conv: PlatformConversation = {
      conversationId: `conv_${crypto.randomBytes(6).toString('hex')}`,
      userId,
      title: (title || 'New Session').slice(0, 120),
      projectId: (projectId || 'general').slice(0, 64),
      messages: [],
      createdAt: now,
      updatedAt: now
    };
    this.state.conversations.unshift(conv);
    this.persist();
    return conv;
  }

  listConversations(userId: string) {
    return this.state.conversations
      .filter((c) => c.userId === userId)
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .map((c) => ({
        conversationId: c.conversationId,
        title: c.title,
        projectId: c.projectId,
        messageCount: c.messages.length,
        createdAt: c.createdAt,
        updatedAt: c.updatedAt
      }));
  }

  getConversation(userId: string, conversationId: string): PlatformConversation {
    const conv = this.state.conversations.find((c) => c.conversationId === conversationId);
    if (!conv) throw new PlatformHttpError(404, 'CONVERSATION_NOT_FOUND', 'Conversation not found.');
    if (conv.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user conversation.');
    return conv;
  }

  appendConversationTurn(
    userId: string,
    conversationId: string,
    role: 'user' | 'assistant' | 'system',
    content: string
  ): PlatformConversation {
    const conv = this.getConversation(userId, conversationId);
    conv.messages.push({ role, content, timestamp: Date.now() });
    conv.updatedAt = Date.now();
    this.persist();
    return conv;
  }

  deleteConversation(userId: string, conversationId: string): void {
    this.getConversation(userId, conversationId);
    this.state.conversations = this.state.conversations.filter(
      (c) => !(c.conversationId === conversationId && c.userId === userId)
    );
    this.persist();
  }

  // ---------------------------------------------------------------------------
  // Per-User Persistent Memory (Explicit User Save + Provenance)
  // ---------------------------------------------------------------------------
  addMemory(
    userId: string,
    input: {
      content: string;
      projectId?: string;
      category?: string;
      sourceType?: string;
      sourceConversationId?: string | null;
      importance?: number;
      replaceExisting?: boolean;
    }
  ) {
    const cleaned = String(input.content || '').trim();
    if (!cleaned) {
      throw new PlatformHttpError(400, 'EMPTY_MEMORY', 'Memory content cannot be empty.');
    }
    const projectId = (input.projectId || 'general').slice(0, 64);
    const category = (input.category || 'preference').slice(0, 32);
    const cHash = hashToken(`${projectId}:${category}:${cleaned.toLowerCase()}`);
    const now = Date.now();
    const dup = this.state.memories.find((m) => m.userId === userId && m.contentHash === cHash);
    if (dup) {
      if (input.replaceExisting) {
        dup.updatedAt = now;
        dup.importance = Math.max(0, Math.min(1, input.importance ?? dup.importance));
        this.persist();
        return { created: false, duplicateDetected: true, updated: true, memory: dup };
      }
      return { created: false, duplicateDetected: true, updated: false, memory: dup };
    }

    const mem: PlatformMemory = {
      memoryId: `mem_${crypto.randomBytes(6).toString('hex')}`,
      userId,
      projectId,
      category,
      content: cleaned,
      sourceType: (input.sourceType || 'explicit_user_save').slice(0, 48),
      sourceConversationId: input.sourceConversationId ?? null,
      importance: Math.max(0, Math.min(1, Number(input.importance ?? 0.75))),
      contentHash: cHash,
      createdAt: now,
      updatedAt: now
    };
    this.state.memories.unshift(mem);
    this.persist();
    return { created: true, duplicateDetected: false, updated: false, memory: mem };
  }

  listMemories(userId: string, options: { projectId?: string; query?: string } = {}): PlatformMemory[] {
    let items = this.state.memories.filter((m) => m.userId === userId);
    if (options.projectId) {
      items = items.filter((m) => m.projectId === options.projectId);
    }
    if (options.query) {
      const terms = options.query.toLowerCase().split(/\s+/).filter(Boolean);
      items = items
        .map((item) => {
          const hay = `${item.content} ${item.projectId} ${item.category}`.toLowerCase();
          const score = terms.reduce((acc, term) => acc + (hay.includes(term) ? 1 : 0), 0);
          return { item, score };
        })
        .filter((x) => x.score > 0)
        .sort((a, b) => b.score - a.score || b.item.importance - a.item.importance || b.item.updatedAt - a.item.updatedAt)
        .map((x) => x.item);
    } else {
      items = [...items].sort((a, b) => b.importance - a.importance || b.updatedAt - a.updatedAt);
    }
    return items;
  }

  getMemory(userId: string, memoryId: string): PlatformMemory {
    const mem = this.state.memories.find((m) => m.memoryId === memoryId);
    if (!mem) throw new PlatformHttpError(404, 'MEMORY_NOT_FOUND', 'Memory record not found.');
    if (mem.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user memory.');
    return mem;
  }

  updateMemory(userId: string, memoryId: string, content: string): PlatformMemory {
    const mem = this.getMemory(userId, memoryId);
    const cleaned = String(content || '').trim();
    if (!cleaned) throw new PlatformHttpError(400, 'EMPTY_MEMORY', 'Memory content cannot be empty.');
    mem.content = cleaned;
    mem.updatedAt = Date.now();
    mem.contentHash = hashToken(`${mem.projectId}:${mem.category}:${cleaned.toLowerCase()}`);
    this.persist();
    return mem;
  }

  deleteMemory(userId: string, memoryId: string): void {
    this.getMemory(userId, memoryId);
    this.state.memories = this.state.memories.filter((m) => !(m.memoryId === memoryId && m.userId === userId));
    this.persist();
  }

  exportMemories(userId: string) {
    const memories = this.listMemories(userId);
    return { userId, exportedAt: Date.now(), count: memories.length, memories };
  }

  // ---------------------------------------------------------------------------
  // Per-User Tasks & Checkpoints
  // ---------------------------------------------------------------------------
  createTask(userId: string, input: { title: string; objective: string; requiresApproval?: boolean }): PlatformTask {
    const now = Date.now();
    const requiresApproval = Boolean(input.requiresApproval);
    const status = requiresApproval ? 'awaiting_approval' : 'running';
    const task: PlatformTask = {
      taskId: `tsk_${crypto.randomBytes(6).toString('hex')}`,
      userId,
      title: String(input.title || 'Task').trim().slice(0, 140),
      objective: String(input.objective || '').trim(),
      status,
      requiresApproval,
      approved: false,
      steps: [
        { stepId: 's1', title: 'Validate central permissions and context', status: 'completed' },
        {
          stepId: 's2',
          title: 'Execute central task action',
          status: requiresApproval ? 'awaiting_approval' : 'in_progress'
        }
      ],
      checkpoints: [{ stage: status, timestamp: now, note: 'Task queued on central backend' }],
      createdAt: now,
      updatedAt: now
    };
    this.state.tasks.unshift(task);
    this.persist();
    return task;
  }

  listTasks(userId: string): PlatformTask[] {
    return this.state.tasks.filter((t) => t.userId === userId).sort((a, b) => b.updatedAt - a.updatedAt);
  }

  getTask(userId: string, taskId: string): PlatformTask {
    const task = this.state.tasks.find((t) => t.taskId === taskId);
    if (!task) throw new PlatformHttpError(404, 'TASK_NOT_FOUND', 'Task not found.');
    if (task.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user task.');
    return task;
  }

  approveTask(userId: string, taskId: string): PlatformTask {
    const task = this.getTask(userId, taskId);
    const now = Date.now();
    task.approved = true;
    task.status = 'completed';
    task.steps = task.steps.map((s) => ({ ...s, status: 'completed' }));
    task.checkpoints.push({ stage: 'completed', timestamp: now, note: 'Approved by verified session owner' });
    task.updatedAt = now;
    this.persist();
    return task;
  }

  cancelTask(userId: string, taskId: string): PlatformTask {
    const task = this.getTask(userId, taskId);
    const now = Date.now();
    task.status = 'cancelled';
    task.checkpoints.push({ stage: 'cancelled', timestamp: now, note: 'Cancelled by user' });
    task.updatedAt = now;
    this.persist();
    return task;
  }

  // ---------------------------------------------------------------------------
  // Per-User Documents / Object Storage
  // ---------------------------------------------------------------------------
  saveUserFile(userId: string, metaInput: { filename: string; format: string; mimeType: string; content: Buffer; engineUsed: string }): PlatformFileMeta {
    const fileId = `fil_${crypto.randomBytes(6).toString('hex')}`;
    const safeName = path.basename(metaInput.filename).replace(/[^A-Za-z0-9._-]/g, '_') || `document.${metaInput.format}`;
    const storageName = `${fileId}_${safeName}`;
    this.storage.writeBytes(userId, storageName, metaInput.content);
    const meta: PlatformFileMeta = {
      fileId,
      userId,
      filename: safeName,
      format: metaInput.format,
      mimeType: metaInput.mimeType,
      storageName,
      sizeBytes: metaInput.content.length,
      engineUsed: metaInput.engineUsed,
      createdAt: Date.now()
    };
    this.state.files.unshift(meta);
    this.persist();
    return meta;
  }

  listUserFiles(userId: string): PlatformFileMeta[] {
    return this.state.files.filter((f) => f.userId === userId).sort((a, b) => b.createdAt - a.createdAt);
  }

  getUserFile(userId: string, fileId: string): PlatformFileMeta {
    const file = this.state.files.find((f) => f.fileId === fileId);
    if (!file) throw new PlatformHttpError(404, 'FILE_NOT_FOUND', 'Document not found.');
    if (file.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user document.');
    return file;
  }

  readUserFileBytes(userId: string, fileId: string): { meta: PlatformFileMeta; buffer: Buffer } {
    const meta = this.getUserFile(userId, fileId);
    const buffer = this.storage.readBytes(userId, meta.storageName);
    return { meta, buffer };
  }

  deleteUserFile(userId: string, fileId: string): void {
    const meta = this.getUserFile(userId, fileId);
    this.storage.deleteFile(userId, meta.storageName);
    this.state.files = this.state.files.filter((f) => !(f.fileId === fileId && f.userId === userId));
    this.persist();
  }

  // ---------------------------------------------------------------------------
  // Per-User Companion Device Ecosystem (Optional for Web)
  // ---------------------------------------------------------------------------
  createDevicePairing(userId: string, deviceName: string, platform: string, capabilities: string[] = []) {
    const code = String(crypto.randomInt(100000, 999999));
    const dev: PlatformDevice = {
      deviceId: `dev_${crypto.randomBytes(5).toString('hex')}`,
      userId,
      deviceName: String(deviceName || 'Companion Device').trim().slice(0, 80),
      platform: String(platform || 'web').trim().slice(0, 32),
      capabilities: Array.isArray(capabilities) ? capabilities.slice(0, 20) : [],
      pairingCode: code,
      tokenHash: null,
      status: 'pending_pairing',
      lastSeenAt: null,
      revoked: false,
      version: 1,
      usedNonces: [],
      createdAt: Date.now()
    };
    this.state.devices.unshift(dev);
    this.persist();
    return {
      deviceId: dev.deviceId,
      deviceName: dev.deviceName,
      platform: dev.platform,
      pairingCode: code,
      status: dev.status
    };
  }

  verifyDevicePairing(userId: string, deviceId: string, pairingCode: string) {
    const dev = this.state.devices.find((d) => d.deviceId === deviceId);
    if (!dev) throw new PlatformHttpError(404, 'DEVICE_NOT_FOUND', 'Device not found.');
    if (dev.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user device.');
    if (dev.revoked || !dev.pairingCode) {
      throw new PlatformHttpError(401, 'PAIRING_UNAVAILABLE', 'Device pairing code is unavailable or revoked.');
    }
    const a = Buffer.from(dev.pairingCode, 'utf8');
    const b = Buffer.from(String(pairingCode || ''), 'utf8');
    if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
      throw new PlatformHttpError(401, 'INVALID_PAIRING_CODE', 'Pairing challenge code did not match.');
    }
    const deviceToken = `jvd_${crypto.randomBytes(18).toString('base64url')}`;
    dev.pairingCode = null;
    dev.tokenHash = hashToken(deviceToken);
    dev.status = 'connected';
    dev.lastSeenAt = Date.now();
    this.persist();
    return { deviceId: dev.deviceId, status: dev.status, deviceToken };
  }

  recordDeviceHeartbeat(userId: string, deviceId: string, nonce: string, expectedVersion?: number) {
    if (!nonce || nonce.length < 8) {
      throw new PlatformHttpError(400, 'INVALID_NONCE', 'Replay protection requires a nonce of at least 8 characters.');
    }
    const dev = this.state.devices.find((d) => d.deviceId === deviceId);
    if (!dev) throw new PlatformHttpError(404, 'DEVICE_NOT_FOUND', 'Device not found.');
    if (dev.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user device.');
    if (dev.revoked) throw new PlatformHttpError(401, 'DEVICE_REVOKED', 'Device has been revoked.');
    if (typeof expectedVersion === 'number' && expectedVersion !== dev.version) {
      throw new PlatformHttpError(409, 'SYNC_CONFLICT', 'Device sync state conflict detected.');
    }
    if (dev.usedNonces.includes(nonce)) {
      throw new PlatformHttpError(401, 'REPLAY_DETECTED', 'Duplicate device nonce rejected.');
    }
    dev.usedNonces.push(nonce);
    if (dev.usedNonces.length > 200) dev.usedNonces = dev.usedNonces.slice(-200);
    dev.version += 1;
    dev.lastSeenAt = Date.now();
    dev.status = 'connected';
    this.persist();
    return { deviceId: dev.deviceId, status: dev.status, version: dev.version, lastSeenAt: dev.lastSeenAt };
  }

  listDevices(userId: string, staleAfterMs = 120_000) {
    const now = Date.now();
    return this.state.devices
      .filter((d) => d.userId === userId)
      .map((d) => {
        let computedStatus = d.status;
        if (d.revoked) computedStatus = 'revoked';
        else if (d.status === 'connected' && d.lastSeenAt && now - d.lastSeenAt > staleAfterMs) {
          computedStatus = 'disconnected';
        }
        return {
          deviceId: d.deviceId,
          deviceName: d.deviceName,
          platform: d.platform,
          capabilities: d.capabilities,
          status: computedStatus,
          lastSeenAt: d.lastSeenAt,
          version: d.version,
          revoked: d.revoked,
          createdAt: d.createdAt
        };
      });
  }

  revokeDevice(userId: string, deviceId: string) {
    const dev = this.state.devices.find((d) => d.deviceId === deviceId);
    if (!dev) throw new PlatformHttpError(404, 'DEVICE_NOT_FOUND', 'Device not found.');
    if (dev.userId !== userId) throw new PlatformHttpError(403, 'TENANT_FORBIDDEN', 'Access denied to another user device.');
    dev.revoked = true;
    dev.status = 'revoked';
    dev.tokenHash = null;
    this.persist();
    return { deviceId: dev.deviceId, revoked: true, status: 'revoked' };
  }
}
