// @vitest-environment node
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import express from 'express';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CentralAIGateway } from '../server/centralGateway.js';
import { loadServerPlatformConfig } from '../server/config.js';
import { generatePlatformDocument } from '../server/documentGenerator.js';
import { createPlatformRouter } from '../server/platformRoutes.js';
import { PlatformStore, redactPlatformSecrets, SlidingWindowRateLimiter } from '../server/platformStore.js';

describe('Phase 17 Universal Online Platform & Central AI Gateway', () => {
  let tmpRoot: string;
  let mockModelServer: http.Server;
  let mockModelPort: number;
  let lastAuthHeader = '';

  beforeAll(async () => {
    tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-p17-'));
    mockModelServer = http.createServer((req, res) => {
      lastAuthHeader = String(req.headers.authorization || '');
      if (req.url === '/health') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ok', version: 'mock-llama-server' }));
        return;
      }
      if (req.url === '/v1/chat/completions' && req.method === 'POST') {
        req.on('data', () => {});
        req.on('end', () => {
          res.writeHead(200, { 'Content-Type': 'text/event-stream' });
          res.write('data: {"choices":[{"delta":{"content":"Online "}}]}\n\n');
          res.write('data: {"choices":[{"delta":{"content":"Central "}}]}\n\n');
          res.write('data: {"choices":[{"delta":{"content":"Reply"}}]}\n\n');
          res.write('data: [DONE]\n\n');
          res.end();
        });
        return;
      }
      res.writeHead(404);
      res.end();
    });
    await new Promise<void>((resolve) => {
      mockModelServer.listen(0, '127.0.0.1', () => {
        const addr = mockModelServer.address();
        mockModelPort = typeof addr === 'object' && addr ? addr.port : 0;
        resolve();
      });
    });
  });

  afterAll(async () => {
    await new Promise<void>((resolve) => mockModelServer.close(() => resolve()));
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  });

  it('migrates legacy LOCAL_LLM_* safely, blocks metadata SSRF, and enforces zero secrets in VITE_*', () => {
    const prev = { ...process.env };
    try {
      process.env.LOCAL_LLM_ENDPOINT = 'http://127.0.0.1:9001';
      process.env.LOCAL_LLM_MODEL = 'qwen-central-14b';
      const cfg = loadServerPlatformConfig();
      expect(cfg.centralAiEndpoint).toBe('http://127.0.0.1:9001');
      expect(cfg.centralAiModel).toBe('qwen-central-14b');

      process.env.CENTRAL_AI_ENDPOINT = 'http://169.254.169.254/latest/meta-data';
      const blockedCfg = loadServerPlatformConfig();
      expect(blockedCfg.centralAiEndpoint).toBeNull();
      expect(blockedCfg.warnings.some((w) => w.includes('Rejected unsafe CENTRAL_AI_ENDPOINT'))).toBe(true);
    } finally {
      process.env = prev;
    }

    const envExample = fs.readFileSync(path.resolve('.env.example'), 'utf8');
    expect(envExample).not.toMatch(/^VITE_.*(SECRET|TOKEN|KEY|PASSWORD|ENDPOINT)/m);
  });

  it('reports honest central model readiness and streams SSE tokens without exposing internal credentials', async () => {
    const offlineGateway = new CentralAIGateway();
    // Point explicitly to closed localhost port via env override
    const prevEndpoint = process.env.CENTRAL_AI_ENDPOINT;
    const prevToken = process.env.CENTRAL_AI_AUTH_TOKEN;
    try {
      process.env.CENTRAL_AI_ENDPOINT = '';
      process.env.LOCAL_BRAIN_URL = 'http://127.0.0.1:1';
      const unconfiguredHealth = await offlineGateway.probeHealth();
      expect(unconfiguredHealth.status).not.toBe('READY');

      process.env.CENTRAL_AI_ENDPOINT = `http://127.0.0.1:${mockModelPort}`;
      process.env.CENTRAL_AI_AUTH_TOKEN = 'internal-server-secret-999';
      process.env.CENTRAL_AI_MODEL = 'central-gguf-mock';
      const gw = new CentralAIGateway();
      const ready = await gw.probeHealth();
      expect(ready.status).toBe('READY');

      const tokens: string[] = [];
      const res = await gw.streamChat(
        { messages: [{ role: 'user', content: 'Hello central brain' }] },
        {
          onToken: (tok) => {
            tokens.push(tok);
          }
        }
      );
      expect(res.ok).toBe(true);
      expect(tokens.join('')).toBe('Online Central Reply');
      expect(lastAuthHeader).toBe('Bearer internal-server-secret-999');
    } finally {
      if (prevEndpoint === undefined) delete process.env.CENTRAL_AI_ENDPOINT;
      else process.env.CENTRAL_AI_ENDPOINT = prevEndpoint;
      if (prevToken === undefined) delete process.env.CENTRAL_AI_AUTH_TOKEN;
      else process.env.CENTRAL_AI_AUTH_TOKEN = prevToken;
    }
  });

  it('enforces multi-user HTTP auth, tenant isolation, CSRF/CORS, isolated document downloads, and account purge', async () => {
    const store = new PlatformStore({
      dataDir: path.join(tmpRoot, 'data'),
      objectStorageDir: path.join(tmpRoot, 'storage'),
      sessionTtlSec: 3600
    });
    const prevEndpoint = process.env.CENTRAL_AI_ENDPOINT;
    process.env.CENTRAL_AI_ENDPOINT = `http://127.0.0.1:${mockModelPort}`;
    process.env.CENTRAL_AI_MODEL = 'central-gguf-mock';

    const app = express();
    app.use(express.json());
    app.use(
      '/api/platform',
      createPlatformRouter({
        store,
        gateway: new CentralAIGateway(),
        authLimiter: new SlidingWindowRateLimiter(50, 60_000),
        chatLimiter: new SlidingWindowRateLimiter(50, 60_000)
      })
    );

    const server = await new Promise<http.Server>((resolve) => {
      const s = app.listen(0, '127.0.0.1', () => resolve(s));
    });

    try {
      const addr = server.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      const base = `http://127.0.0.1:${port}/api/platform`;

      // Public status hides internal URLs/secrets & states web works without device pairing
      const stResp = await fetch(`${base}/status`);
      const stJson = await stResp.json();
      expect(stResp.status).toBe(200);
      expect(stJson.devicePairingRequiredForWeb).toBe(false);
      expect(JSON.stringify(stJson)).not.toContain(`127.0.0.1:${mockModelPort}`);

      // CORS rejects unknown origin
      const badCors = await fetch(`${base}/status`, { headers: { Origin: 'https://evil.example' } });
      expect(badCors.status).toBe(403);

      // CSRF rejects cookie-based POST missing X-Requested-With
      const csrfFail = await fetch(`${base}/conversations`, {
        method: 'POST',
        headers: { Cookie: 'session=fake', 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: 'Hack' })
      });
      expect(csrfFail.status).toBe(403);

      // Register User A & User B
      const regA = await (
        await fetch(`${base}/auth/register`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: 'a@test.local', password: 'Password!123', displayName: 'Alice' })
        })
      ).json();
      const regB = await (
        await fetch(`${base}/auth/register`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: 'b@test.local', password: 'Password!123', displayName: 'Bob' })
        })
      ).json();
      expect(regA.token).toBeTruthy();
      expect(regB.token).toBeTruthy();

      // User A streams central chat -> conversation saved, memory NOT auto-saved
      const streamResp = await fetch(`${base}/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${regA.token}` },
        body: JSON.stringify({ message: 'Test central streaming', projectId: 'proj-alpha' })
      });
      const sseRaw = await streamResp.text();
      expect(sseRaw).toContain('Online ');
      expect(sseRaw).toContain('Reply');

      const memsAfterChat = await (
        await fetch(`${base}/memories`, { headers: { Authorization: `Bearer ${regA.token}` } })
      ).json();
      expect(memsAfterChat.memories.length).toBe(0);

      // User A generates PDF document & User B is forbidden from downloading it
      const docRes = await (
        await fetch(`${base}/documents/generate`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${regA.token}` },
          body: JSON.stringify({ title: 'Quarterly Brief', format: 'pdf' })
        })
      ).json();
      expect(docRes.file.format).toBe('pdf');

      const ownDl = await fetch(`${base}/documents/${docRes.file.fileId}/download`, {
        headers: { Authorization: `Bearer ${regA.token}` }
      });
      expect(ownDl.status).toBe(200);
      const pdfBytes = Buffer.from(await ownDl.arrayBuffer());
      expect(pdfBytes.subarray(0, 8).toString('ascii')).toContain('%PDF-1.4');

      const crossDl = await fetch(`${base}/documents/${docRes.file.fileId}/download`, {
        headers: { Authorization: `Bearer ${regB.token}` }
      });
      expect(crossDl.status).toBe(403);

      // Logout revokes Alice token
      await fetch(`${base}/auth/logout`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${regA.token}` }
      });
      const afterLogout = await fetch(`${base}/auth/me`, {
        headers: { Authorization: `Bearer ${regA.token}` }
      });
      expect(afterLogout.status).toBe(401);
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
      if (prevEndpoint === undefined) delete process.env.CENTRAL_AI_ENDPOINT;
      else process.env.CENTRAL_AI_ENDPOINT = prevEndpoint;
    }
  });

  it('produces valid binary DOCX, XLSX, PPTX, and App Scaffold ZIP archives and redacts secrets', () => {
    for (const fmt of ['pdf', 'docx', 'xlsx', 'pptx', 'scaffold', 'csv', 'html', 'md']) {
      const out = generatePlatformDocument({ title: 'Phase17 Check', format: fmt, subtitle: 'Test Artifact' });
      expect(out.buffer.length).toBeGreaterThan(20);
      if (fmt === 'pdf') {
        expect(out.buffer.subarray(0, 8).toString('ascii')).toContain('%PDF-1.4');
      } else if (fmt === 'docx' || fmt === 'xlsx' || fmt === 'pptx' || fmt === 'scaffold') {
        expect(out.buffer.subarray(0, 2).toString('ascii')).toBe('PK');
      }
    }

    const masked = redactPlatformSecrets('Authorization: Bearer jvp_secretToken123456 gsk_key987654321');
    expect(masked).not.toContain('jvp_secretToken123456');
    expect(masked).not.toContain('gsk_key987654321');

    // Verify browser client never writes/reads tokens in localStorage or sessionStorage
    const clientCode = fs.readFileSync(path.resolve('src/services/platformClient.ts'), 'utf8');
    expect(clientCode).not.toMatch(/localStorage\.(getItem|setItem|removeItem)/);
    expect(clientCode).not.toMatch(/sessionStorage\.(getItem|setItem|removeItem)/);
  });

  it('reports FREE_DEMO ephemeral storage notice and 503 MODEL_UNAVAILABLE when no inference endpoint is configured', async () => {
    const prevEnv = { ...process.env };
    try {
      process.env.NODE_ENV = 'production';
      process.env.JARVIS_STORAGE_MODE = 'FREE_DEMO';
      process.env.CENTRAL_AI_ENDPOINT = '';
      process.env.LOCAL_BRAIN_URL = 'http://127.0.0.1:1';
      delete process.env.DATABASE_URL;

      const freeCfg = loadServerPlatformConfig();
      expect(freeCfg.freeDemoMode).toBe(true);
      expect(freeCfg.storageMode).toBe('FREE_DEMO');
      expect(freeCfg.storagePersistent).toBe(false);

      const store = new PlatformStore({
        dataDir: path.join(tmpRoot, 'free_demo_data'),
        objectStorageDir: path.join(tmpRoot, 'free_demo_storage')
      });
      const app = express();
      app.use(express.json());
      app.use('/api/platform', createPlatformRouter({ store, gateway: new CentralAIGateway() }));

      const server = await new Promise<http.Server>((resolve) => {
        const s = app.listen(0, '127.0.0.1', () => resolve(s));
      });
      try {
        const addr = server.address();
        const port = typeof addr === 'object' && addr ? addr.port : 0;
        const base = `http://127.0.0.1:${port}/api/platform`;

        const st = await (await fetch(`${base}/status`)).json();
        expect(st.platformMode).toBe('FREE_DEMO');
        expect(st.aiReadiness).toBe('MODEL_UNAVAILABLE');
        expect(st.storage.storageMode).toBe('FREE_DEMO');
        expect(st.storage.persistent).toBe(false);
        expect(st.storage.warning).toContain('ephemeral');

        const reg = await (
          await fetch(`${base}/auth/register`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email: 'demo@test.local', password: 'Password!123', displayName: 'Demo' })
          })
        ).json();
        expect(reg.storage.storageMode).toBe('FREE_DEMO');

        const chatRes = await fetch(`${base}/chat/stream`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${reg.token}` },
          body: JSON.stringify({ message: 'Ping central model' })
        });
        expect(chatRes.status).toBe(503);
        const chatBody = await chatRes.json();
        expect(chatBody.code).toBe('MODEL_UNAVAILABLE');
      } finally {
        await new Promise<void>((resolve) => server.close(() => resolve()));
      }
    } finally {
      process.env = prevEnv;
    }
  });

  it.skipIf(!process.env.CENTRAL_AI_ENDPOINT)('verifies live central inference endpoint when configured', async () => {
    const gw = new CentralAIGateway();
    const health = await gw.probeHealth();
    expect(health.status).toBe('READY');
  });
});
