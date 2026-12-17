/**
 * Phase 17 Universal Online Platform Express Router (`/api/platform/*`).
 *
 * Enforces:
 * - Verified Bearer session token -> server-derived userId (never trusts client userId)
 * - Strict CORS + CSRF Origin checks when cookies or browser origins are present
 * - Rate limiting on authentication and inference endpoints
 * - Zero leakage of CENTRAL_AI_ENDPOINT or internal secrets to clients
 */

import { Router, type Request, type Response, type NextFunction } from 'express';
import { centralGateway, type CentralAIGateway } from './centralGateway.ts';
import { loadServerPlatformConfig } from './config.ts';
import { generatePlatformDocument } from './documentGenerator.ts';
import {
  PlatformHttpError,
  PlatformStore,
  SlidingWindowRateLimiter
} from './platformStore.ts';

export interface PlatformRouterDeps {
  store?: PlatformStore;
  gateway?: CentralAIGateway;
  authLimiter?: SlidingWindowRateLimiter;
  chatLimiter?: SlidingWindowRateLimiter;
}

export function createPlatformRouter(deps: PlatformRouterDeps = {}): Router {
  const router = Router();
  const cfg = loadServerPlatformConfig();
  const store = deps.store || new PlatformStore();
  const gateway = deps.gateway || centralGateway;
  const authLimiter = deps.authLimiter || new SlidingWindowRateLimiter(Math.min(40, cfg.rateLimitMax), cfg.rateLimitWindowMs);
  const chatLimiter = deps.chatLimiter || new SlidingWindowRateLimiter(cfg.rateLimitMax, cfg.rateLimitWindowMs);

  // Strict non-wildcard CORS + CSRF origin defense for authenticated routes
  router.use((req: Request, res: Response, next: NextFunction) => {
    const origin = req.headers.origin;
    if (origin) {
      const hostHeader = req.headers['x-forwarded-host'] || req.headers.host;
      const sameOriginHttp = hostHeader ? `http://${hostHeader}` : '';
      const sameOriginHttps = hostHeader ? `https://${hostHeader}` : '';
      const allowed =
        cfg.corsOrigins.includes(origin) ||
        origin === sameOriginHttp ||
        origin === sameOriginHttps;
      if (!allowed) {
        res.status(403).json({
          ok: false,
          code: 'CORS_ORIGIN_DENIED',
          error: 'Origin not permitted by server CORS policy.'
        });
        return;
      }
      res.setHeader('Access-Control-Allow-Origin', origin);
      res.setHeader('Vary', 'Origin');
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, PATCH, DELETE, OPTIONS');
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Requested-With');
    }
    if (req.method === 'OPTIONS') {
      res.status(204).end();
      return;
    }
    // State-changing browser requests relying on cookies must include X-Requested-With or Bearer auth
    if (
      ['POST', 'PATCH', 'PUT', 'DELETE'].includes(req.method) &&
      req.headers.cookie &&
      !req.headers.authorization &&
      req.headers['x-requested-with'] !== 'JARVIS-Platform'
    ) {
      res.status(403).json({
        ok: false,
        code: 'CSRF_CHECK_FAILED',
        error: 'State-changing request rejected by CSRF protection.'
      });
      return;
    }
    next();
  });

  const handleError = (res: Response, err: unknown) => {
    if (err instanceof PlatformHttpError) {
      res.status(err.statusCode).json({ ok: false, code: err.code, error: err.message });
      return;
    }
    const msg = err instanceof Error ? err.message : String(err);
    res.status(500).json({ ok: false, code: 'INTERNAL_ERROR', error: msg });
  };

  const requireAuth = (req: Request) => store.authenticateBearerHeader(req.headers.authorization);

  const getStorageNotice = () => ({
    storageMode: cfg.storageMode,
    persistent: cfg.storagePersistent,
    ephemeral: !cfg.storagePersistent,
    longTermMemoryAvailable: cfg.storagePersistent,
    permanentFileStorageAvailable: cfg.storagePersistent,
    warning: !cfg.storagePersistent
      ? 'FREE_DEMO temporary storage active: accounts, conversations, memories, and generated files are ephemeral and may disappear on restart, redeploy, or spin-down.'
      : null
  });

  // Public honest health/status endpoint — NEVER returns private CENTRAL_AI_ENDPOINT URL or secrets
  router.get('/status', async (_req: Request, res: Response) => {
    const health = await gateway.probeHealth();
    const storage = getStorageNotice();
    res.json({
      ok: true,
      platformMode: cfg.freeDemoMode ? 'FREE_DEMO' : 'CENTRAL_ONLINE',
      aiReadiness: health.status === 'READY' ? 'READY' : 'MODEL_UNAVAILABLE',
      centralModel: {
        status: health.status,
        modelId: health.model,
        runtime: health.runtimeKind,
        detail: health.detail,
        checkedAt: health.checkedAt
      },
      storage,
      devicePairingRequiredForWeb: false,
      localInstallationRequired: false
    });
  });

  router.post('/auth/register', (req: Request, res: Response) => {
    try {
      authLimiter.check(`reg:${req.ip || 'local'}`);
      const { email, password, displayName, deviceLabel } = req.body || {};
      const result = store.registerUser(email, password, displayName, deviceLabel);
      res.status(201).json({ ok: true, ...result, storage: getStorageNotice() });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/login', (req: Request, res: Response) => {
    try {
      authLimiter.check(`login:${req.ip || 'local'}`);
      const { email, password, deviceLabel } = req.body || {};
      const result = store.loginUser(email, password, deviceLabel);
      res.json({ ok: true, ...result });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/logout', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      store.logoutSession(auth.userId, auth.sessionId);
      res.json({ ok: true, loggedOut: true });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/revoke-all', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const revokedCount = store.revokeAllSessions(auth.userId);
      res.json({ ok: true, revokedCount });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/password-reset/request', (req: Request, res: Response) => {
    try {
      authLimiter.check(`reset:${req.ip || 'local'}`);
      const { email } = req.body || {};
      res.json(store.requestPasswordReset(email));
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/password-reset/confirm', (req: Request, res: Response) => {
    try {
      const { resetToken, newPassword } = req.body || {};
      res.json(store.confirmPasswordReset(resetToken, newPassword));
    } catch (err) {
      handleError(res, err);
    }
  });

  router.get('/auth/me', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({
        ok: true,
        user: store.getUserProfile(auth.userId),
        sessionId: auth.sessionId,
        expiresAt: auth.expiresAt
      });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.patch('/auth/profile', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { displayName, retentionDays } = req.body || {};
      res.json({ ok: true, user: store.updateUserProfile(auth.userId, { displayName, retentionDays }) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/auth/delete-account', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { password } = req.body || {};
      res.json(store.deleteAccount(auth.userId, password));
    } catch (err) {
      handleError(res, err);
    }
  });

  // ---------------------------------------------------------------------------
  // Conversations & Central AI Chat Streaming
  // ---------------------------------------------------------------------------
  router.get('/conversations', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, conversations: store.listConversations(auth.userId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/conversations', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { title, projectId } = req.body || {};
      res.status(201).json({ ok: true, conversation: store.createConversation(auth.userId, title, projectId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.get('/conversations/:id', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, conversation: store.getConversation(auth.userId, String(req.params.id)) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.delete('/conversations/:id', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      store.deleteConversation(auth.userId, String(req.params.id));
      res.json({ ok: true, deleted: true });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/chat/stream', async (req: Request, res: Response) => {
    const abortController = new AbortController();
    let closed = false;
    const onClose = () => {
      if (!res.writableEnded) {
        closed = true;
        abortController.abort();
      }
    };
    req.on('aborted', onClose);
    res.on('close', onClose);

    try {
      const auth = requireAuth(req);
      chatLimiter.check(`chat:${auth.userId}`);
      const { message, conversationId, projectId, maxTokens, temperature } = req.body || {};
      const cleaned = String(message || '').trim();
      if (!cleaned) {
        res.status(400).json({ ok: false, code: 'EMPTY_MESSAGE', error: 'Message cannot be empty.' });
        return;
      }

      const health = await gateway.probeHealth();
      if (health.status !== 'READY') {
        res.status(503).json({
          ok: false,
          code: 'MODEL_UNAVAILABLE',
          error: health.detail,
          centralModel: { status: health.status, modelId: health.model }
        });
        return;
      }

      const conv = conversationId
        ? store.getConversation(auth.userId, String(conversationId))
        : store.createConversation(auth.userId, cleaned.slice(0, 60), projectId || 'general');

      store.appendConversationTurn(auth.userId, conv.conversationId, 'user', cleaned);
      const latestConv = store.getConversation(auth.userId, conv.conversationId);
      const relevantMemories = store
        .listMemories(auth.userId, { projectId: conv.projectId, query: cleaned })
        .slice(0, 5);

      const systemContext = [
        'You are JARVIS, a helpful central assistant.',
        relevantMemories.length
          ? `User-approved memories for project ${conv.projectId}:\n${relevantMemories.map((m) => `- ${m.content}`).join('\n')}`
          : ''
      ]
        .filter(Boolean)
        .join('\n\n');

      const messages = [
        { role: 'system' as const, content: systemContext },
        ...latestConv.messages.map((m) => ({ role: m.role, content: m.content }))
      ];

      res.status(200);
      res.setHeader('Content-Type', 'text/event-stream; charset=utf-8');
      res.setHeader('Cache-Control', 'no-cache, no-transform');
      res.setHeader('Connection', 'keep-alive');
      res.flushHeaders?.();

      const writeEvent = (ev: unknown) => {
        if (closed || res.writableEnded) return;
        res.write(`data: ${JSON.stringify(ev)}\n\n`);
      };

      writeEvent({ type: 'meta', conversationId: conv.conversationId, model: health.model });
      let assistantText = '';
      const result = await gateway.streamChat(
        { messages, maxTokens, temperature, signal: abortController.signal },
        {
          onToken: (tok) => {
            assistantText += tok;
            writeEvent({ type: 'token', token: tok });
          }
        }
      );

      if (result.ok) {
        const finalText = assistantText || result.text;
        store.appendConversationTurn(auth.userId, conv.conversationId, 'assistant', finalText);
        writeEvent({ type: 'done', conversationId: conv.conversationId, text: finalText, model: result.model });
      }
      if (!res.writableEnded) res.end();
    } catch (err) {
      if (!res.headersSent) {
        handleError(res, err);
      } else if (!res.writableEnded) {
        res.write(`data: ${JSON.stringify({ type: 'error', error: err instanceof Error ? err.message : String(err) })}\n\n`);
        res.end();
      }
    } finally {
      req.off('aborted', onClose);
      res.off('close', onClose);
    }
  });

  // ---------------------------------------------------------------------------
  // Cloud Memory (Explicit Opt-In, Tenant-Isolated)
  // ---------------------------------------------------------------------------
  router.get('/memories', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const projectId = typeof req.query.projectId === 'string' ? req.query.projectId : undefined;
      const query = typeof req.query.q === 'string' ? req.query.q : undefined;
      res.json({ ok: true, memories: store.listMemories(auth.userId, { projectId, query }) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/memories', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const result = store.addMemory(auth.userId, req.body || {});
      res.status(result.created ? 201 : 200).json({ ok: true, ...result, storage: getStorageNotice() });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.patch('/memories/:id', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { content } = req.body || {};
      res.json({ ok: true, memory: store.updateMemory(auth.userId, String(req.params.id), content) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.delete('/memories/:id', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      store.deleteMemory(auth.userId, String(req.params.id));
      res.json({ ok: true, deleted: true });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.get('/memories/export', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, ...store.exportMemories(auth.userId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  // ---------------------------------------------------------------------------
  // Tasks & Checkpoints
  // ---------------------------------------------------------------------------
  router.get('/tasks', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, tasks: store.listTasks(auth.userId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/tasks', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { title, objective, requiresApproval } = req.body || {};
      if (!title || !objective) {
        throw new PlatformHttpError(400, 'INVALID_TASK', 'Task title and objective are required.');
      }
      const task = store.createTask(auth.userId, { title, objective, requiresApproval });
      res.status(201).json({ ok: true, task });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/tasks/:id/approve', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, task: store.approveTask(auth.userId, String(req.params.id)) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/tasks/:id/cancel', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, task: store.cancelTask(auth.userId, String(req.params.id)) });
    } catch (err) {
      handleError(res, err);
    }
  });

  // ---------------------------------------------------------------------------
  // Document Generation & Isolated Download
  // ---------------------------------------------------------------------------
  router.get('/documents', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, files: store.listUserFiles(auth.userId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/documents/generate', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { title, format, subtitle, sections } = req.body || {};
      const generated = generatePlatformDocument({
        title: title || 'JARVIS Report',
        format: format || 'pdf',
        subtitle,
        author: auth.displayName,
        sections
      });
      const meta = store.saveUserFile(auth.userId, {
        filename: generated.filename,
        format: generated.format,
        mimeType: generated.mimeType,
        content: generated.buffer,
        engineUsed: generated.engineUsed
      });
      res.status(201).json({ ok: true, file: meta, storage: getStorageNotice() });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.get('/documents/:id/download', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { meta, buffer } = store.readUserFileBytes(auth.userId, String(req.params.id));
      res.setHeader('Content-Type', meta.mimeType);
      res.setHeader('Content-Disposition', `attachment; filename="${meta.filename}"`);
      res.send(buffer);
    } catch (err) {
      handleError(res, err);
    }
  });

  router.delete('/documents/:id', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      store.deleteUserFile(auth.userId, String(req.params.id));
      res.json({ ok: true, deleted: true });
    } catch (err) {
      handleError(res, err);
    }
  });

  // ---------------------------------------------------------------------------
  // Companion Devices (Optional for Web, Replay Protected, Per-User)
  // ---------------------------------------------------------------------------
  router.get('/devices', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, devices: store.listDevices(auth.userId) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/devices/pair', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { deviceName, platform, capabilities } = req.body || {};
      res.status(201).json({
        ok: true,
        device: store.createDevicePairing(auth.userId, deviceName, platform, capabilities)
      });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/devices/verify', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { deviceId, pairingCode } = req.body || {};
      res.json({ ok: true, ...store.verifyDevicePairing(auth.userId, deviceId, pairingCode) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/devices/:id/heartbeat', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const { nonce, expectedVersion } = req.body || {};
      res.json({
        ok: true,
        ...store.recordDeviceHeartbeat(auth.userId, String(req.params.id), nonce, expectedVersion)
      });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.post('/devices/:id/revoke', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      res.json({ ok: true, ...store.revokeDevice(auth.userId, String(req.params.id)) });
    } catch (err) {
      handleError(res, err);
    }
  });

  router.get('/audit', (req: Request, res: Response) => {
    try {
      const auth = requireAuth(req);
      const limit = parseInt(String(req.query.limit || '40'), 10);
      res.json({ ok: true, logs: store.getAuditLogs(auth.userId, Number.isFinite(limit) ? limit : 40) });
    } catch (err) {
      handleError(res, err);
    }
  });

  return router;
}
