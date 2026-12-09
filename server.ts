import express from 'express';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';
import dotenv from 'dotenv';
import { apiRouter } from './server/routes.js';
import { loadServerPlatformConfig } from './server/config.js';

// Load environment variables from .env if present
dotenv.config();

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = parseInt(process.env.PORT || '3000', 10);
const isProduction = process.env.NODE_ENV === 'production';

async function startServer() {
  const platformCfg = loadServerPlatformConfig();
  for (const warn of platformCfg.warnings) {
    console.warn(`[JARVIS Platform Config] ${warn}`);
  }
  const app = express();

  // Basic request parsers
  app.use(express.json({ limit: '10mb' }));
  app.use(express.urlencoded({ extended: true, limit: '10mb' }));

  // Root health endpoints for Cloud Run & Render
  app.get('/health', (_req, res) => {
    res.status(200).json({ ok: true, status: 'healthy', timestamp: Date.now() });
  });
  app.get('/ready', (_req, res) => {
    res.status(200).json({ ok: true, status: 'ready', timestamp: Date.now() });
  });

  // Mount backend API routes
  app.use('/api', apiRouter);

  if (!isProduction) {
    // Development mode: Mount Vite dev server middleware
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa'
    });

    app.use(vite.middlewares);
    console.log('[JARVIS Server] Vite development middleware attached.');
  } else {
    // Production mode: Serve pre-built static bundle safely with fallback
    const distPath = path.resolve(__dirname, 'dist');
    const indexPath = path.resolve(distPath, 'index.html');
    if (fs.existsSync(distPath)) {
      app.use(express.static(distPath));
    }

    app.get('*', (_req, res) => {
      if (fs.existsSync(indexPath)) {
        res.sendFile(indexPath);
      } else {
        res.status(200).send(
          '<!DOCTYPE html><html><head><title>JARVIS Platform</title></head><body style="background:#0f172a;color:#f8fafc;font-family:sans-serif;padding:40px;text-align:center;"><h1>JARVIS Platform Gateway</h1><p>Application is online. Static build assets are compiling or initializing...</p></body></html>'
        );
      }
    });
    console.log('[JARVIS Server] Production static assets mounted from dist with fallback.');
  }

  const server = app.listen(PORT, '0.0.0.0', () => {
    console.log(`[JARVIS Server] Running on http://0.0.0.0:${PORT} in ${isProduction ? 'production' : 'development'} mode.`);
  });

  return { app, server };
}

// Start server if executed directly
if (process.env.NODE_ENV !== 'test') {
  startServer().catch((err) => {
    console.error('[JARVIS Server] Startup failure:', err);
    process.exit(1);
  });
}

export { startServer };
