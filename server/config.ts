import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export type PlatformStorageMode = 'FREE_DEMO' | 'postgresql' | 'persistent_disk' | 'local_disk';

export interface ServerPlatformConfig {
  port: number;
  nodeEnv: string;
  isProduction: boolean;
  publicAppUrl: string;
  corsOrigins: string[];
  centralAiEndpoint: string | null;
  centralAiEndpointMigratedFromLegacy: boolean;
  centralAiModel: string;
  centralAiTimeoutMs: number;
  centralAiAuthToken: string;
  localBrainUrl: string;
  localBrainAuthToken: string;
  databaseUrl: string;
  redisUrl: string | null;
  objectStorageDir: string;
  objectStorageBucket: string | null;
  objectStorageEndpoint: string | null;
  freeDemoMode: boolean;
  storageMode: PlatformStorageMode;
  storagePersistent: boolean;
  sessionSecret: string;
  sessionSecretEphemeral: boolean;
  cookieSigningSecret: string;
  authTokenTtlSec: number;
  rateLimitMax: number;
  rateLimitWindowMs: number;
  warnings: string[];
}

let cachedRuntimeSessionSecret: string | null = null;
let cachedRuntimeCookieSecret: string | null = null;

function getEphemeralSecret(kind: 'session' | 'cookie'): string {
  if (kind === 'session') {
    if (!cachedRuntimeSessionSecret) {
      cachedRuntimeSessionSecret = crypto.randomBytes(32).toString('hex');
    }
    return cachedRuntimeSessionSecret;
  }
  if (!cachedRuntimeCookieSecret) {
    cachedRuntimeCookieSecret = crypto.randomBytes(32).toString('hex');
  }
  return cachedRuntimeCookieSecret;
}

export function isValidHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl.trim());
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function isBlockedMetadataOrPrivateUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl.trim());
    const host = parsed.hostname.toLowerCase();
    return host === '169.254.169.254' || host === 'metadata.google.internal';
  } catch {
    return true;
  }
}

function parseOrigins(raw: string | undefined, publicUrl: string): string[] {
  const defaults = ['http://localhost:3000', 'http://127.0.0.1:3000'];
  const items = (raw || '')
    .split(',')
    .map((s) => s.trim().replace(/\/+$/, ''))
    .filter((s) => s && s !== '*' && isValidHttpUrl(s));
  const combined = new Set<string>(items.length > 0 ? items : defaults);
  if (publicUrl && isValidHttpUrl(publicUrl)) {
    combined.add(publicUrl.replace(/\/+$/, ''));
  }
  return Array.from(combined);
}

/**
 * Load & validate Phase 17 central platform environment configuration.
 * Safely migrates legacy LOCAL_LLM_ENDPOINT / LOCAL_LLM_MODEL / LOCAL_LLM_TIMEOUT_MS
 * while ensuring secrets and internal inference URLs stay strictly server-side.
 */
export function loadServerPlatformConfig(env: NodeJS.ProcessEnv = process.env): ServerPlatformConfig {
  const warnings: string[] = [];
  const nodeEnv = (env.NODE_ENV || 'development').trim().toLowerCase();
  const isProduction = nodeEnv === 'production';
  const port = Math.max(1024, Math.min(65535, parseInt(env.PORT || '3000', 10) || 3000));

  const rawPublicUrl = (env.PUBLIC_APP_URL || '').trim();
  const publicAppUrl = isValidHttpUrl(rawPublicUrl)
    ? rawPublicUrl.replace(/\/+$/, '')
    : `http://localhost:${port}`;

  const corsOrigins = parseOrigins(env.CORS_ORIGINS, publicAppUrl);

  // Safe migration from legacy LOCAL_LLM_* to CENTRAL_AI_*
  const explicitCentral = (env.CENTRAL_AI_ENDPOINT || '').trim();
  const legacyLocal = (env.LOCAL_LLM_ENDPOINT || '').trim();
  let centralAiEndpoint: string | null = null;
  let centralAiEndpointMigratedFromLegacy = false;

  const candidateEndpoint = explicitCentral || legacyLocal;
  if (candidateEndpoint) {
    if (!isValidHttpUrl(candidateEndpoint) || isBlockedMetadataOrPrivateUrl(candidateEndpoint)) {
      warnings.push('Rejected unsafe CENTRAL_AI_ENDPOINT (must be valid http/https and never link-local metadata).');
    } else {
      centralAiEndpoint = candidateEndpoint.replace(/\/+$/, '');
      if (!explicitCentral && legacyLocal) {
        centralAiEndpointMigratedFromLegacy = true;
        warnings.push('Migrated legacy LOCAL_LLM_ENDPOINT to CENTRAL_AI_ENDPOINT. Update env to CENTRAL_AI_ENDPOINT.');
      }
    }
  }

  const centralAiModel = (
    env.CENTRAL_AI_MODEL ||
    env.LOCAL_LLM_MODEL ||
    'qwen2.5-3b-instruct'
  ).trim();

  const rawTimeout = parseInt(
    env.CENTRAL_AI_TIMEOUT_MS || env.LOCAL_LLM_TIMEOUT_MS || '60000',
    10
  );
  const centralAiTimeoutMs = Number.isFinite(rawTimeout)
    ? Math.max(3000, Math.min(300000, rawTimeout))
    : 60000;

  const centralAiAuthToken = (env.CENTRAL_AI_AUTH_TOKEN || '').trim();

  const rawBrainUrl = (env.LOCAL_BRAIN_URL || 'http://127.0.0.1:8000').trim();
  const localBrainUrl = isValidHttpUrl(rawBrainUrl) && !isBlockedMetadataOrPrivateUrl(rawBrainUrl)
    ? rawBrainUrl.replace(/\/+$/, '')
    : 'http://127.0.0.1:8000';
  const localBrainAuthToken = (env.LOCAL_BRAIN_AUTH_TOKEN || env.JARVIS_AI_AUTH_TOKEN || '').trim();

  // Phase 17 Free-Tier / Ephemeral Storage Detection
  const rawStorageMode = (env.JARVIS_STORAGE_MODE || '').trim().toUpperCase();
  const explicitFreeDemo =
    rawStorageMode === 'FREE_DEMO' || (env.JARVIS_FREE_DEMO || '').trim().toLowerCase() === 'true';
  const rawDbUrl = (env.DATABASE_URL || '').trim();
  const isPg = rawDbUrl.startsWith('postgresql://') || rawDbUrl.startsWith('postgres://');
  const varDataMounted = fs.existsSync('/var/data');

  let freeDemoMode = false;
  let storageMode: PlatformStorageMode = 'local_disk';
  let storagePersistent = true;

  if (explicitFreeDemo || (isProduction && !isPg && !varDataMounted)) {
    freeDemoMode = true;
    storageMode = 'FREE_DEMO';
    storagePersistent = false;
  } else if (isPg) {
    storageMode = 'postgresql';
    storagePersistent = true;
  } else if (varDataMounted && rawDbUrl.includes('/var/data')) {
    storageMode = 'persistent_disk';
    storagePersistent = true;
  } else {
    storageMode = 'local_disk';
    storagePersistent = !isProduction;
  }

  const demoRoot = path.join(os.tmpdir(), 'jarvis_free_demo');
  const databaseUrl = rawDbUrl
    ? freeDemoMode && rawDbUrl.includes('/var/data')
      ? `sqlite:///${path.join(demoRoot, 'jarvis_platform.db')}`
      : rawDbUrl
    : freeDemoMode
      ? `sqlite:///${path.join(demoRoot, 'jarvis_platform.db')}`
      : 'sqlite://./ai_backend/data/jarvis_platform.db';
  const redisUrl = (env.REDIS_URL || '').trim() || null;

  const rawStorageDir = (env.OBJECT_STORAGE_DIR || '').trim();
  const objectStorageDir =
    freeDemoMode && (!rawStorageDir || rawStorageDir.startsWith('/var/data'))
      ? path.join(demoRoot, 'object_storage')
      : path.resolve(rawStorageDir || './ai_backend/data/object_storage');
  const objectStorageBucket = (env.OBJECT_STORAGE_BUCKET || '').trim() || null;
  const objectStorageEndpoint = (env.OBJECT_STORAGE_ENDPOINT || '').trim() || null;

  const rawSessionSecret = (env.SESSION_SECRET || '').trim();
  const sessionSecretEphemeral = rawSessionSecret.length < 16;
  const sessionSecret = sessionSecretEphemeral ? getEphemeralSecret('session') : rawSessionSecret;

  const rawCookieSecret = (env.COOKIE_SIGNING_SECRET || '').trim();
  const cookieSigningSecret = rawCookieSecret.length >= 16 ? rawCookieSecret : getEphemeralSecret('cookie');

  const authTokenTtlSec = Math.max(
    300,
    Math.min(30 * 86400, parseInt(env.AUTH_TOKEN_TTL_SEC || '86400', 10) || 86400)
  );
  const rateLimitMax = Math.max(10, Math.min(2000, parseInt(env.PLATFORM_RATE_LIMIT_MAX || '120', 10) || 120));
  const rateLimitWindowMs = Math.max(
    1000,
    Math.min(3600000, parseInt(env.PLATFORM_RATE_LIMIT_WINDOW_MS || '60000', 10) || 60000)
  );

  if (isProduction) {
    if (sessionSecretEphemeral) {
      warnings.push('SESSION_SECRET is missing or shorter than 16 chars in production; using ephemeral process secret.');
    }
    if (!centralAiEndpoint) {
      warnings.push('CENTRAL_AI_ENDPOINT is not configured; central inference routes will report model unavailable.');
    }
    if (freeDemoMode) {
      warnings.push('Running in FREE_DEMO ephemeral storage mode; temporary accounts, memories, and files disappear on restart or spin-down.');
    }
  }

  return {
    port,
    nodeEnv,
    isProduction,
    publicAppUrl,
    corsOrigins,
    centralAiEndpoint,
    centralAiEndpointMigratedFromLegacy,
    centralAiModel,
    centralAiTimeoutMs,
    centralAiAuthToken,
    localBrainUrl,
    localBrainAuthToken,
    databaseUrl,
    redisUrl,
    objectStorageDir,
    objectStorageBucket,
    objectStorageEndpoint,
    freeDemoMode,
    storageMode,
    storagePersistent,
    sessionSecret,
    sessionSecretEphemeral,
    cookieSigningSecret,
    authTokenTtlSec,
    rateLimitMax,
    rateLimitWindowMs,
    warnings
  };
}
