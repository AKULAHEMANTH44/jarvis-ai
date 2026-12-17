import { Router, type Request, type Response } from 'express';
import { llmService } from './llmService.ts';
import type { LLMChatRequest, LLMMode } from './types.ts';
import { desktopAutomationService } from './desktopAutomation.ts';
import { devStudioService } from './devStudioService.ts';
import { createPlatformRouter } from './platformRoutes.ts';

export const apiRouter = Router();
apiRouter.use('/platform', createPlatformRouter());

apiRouter.get('/health', (_req: Request, res: Response) => {
  res.json({
    status: 'ok',
    service: 'jarvis-ai-brain-backend',
    phase: 7,
    timestamp: Date.now()
  });
});

apiRouter.post('/llm/chat', async (req: Request, res: Response) => {
  const abortController = new AbortController();
  const onClose = () => {
    if (!res.writableEnded) {
      abortController.abort();
    }
  };
  req.on('aborted', onClose);
  res.on('close', onClose);

  try {
    const chatRequest: LLMChatRequest = req.body || {};
    const result = await llmService.chat(chatRequest, abortController.signal);
    if (res.writableEnded) return;
    const statusCode = result.ok ? 200 : result.error?.includes('Neither') ? 400 : 502;
    res.status(statusCode).json(result);
  } catch (err: unknown) {
    if (res.writableEnded) return;
    const message = err instanceof Error ? err.message : String(err);
    res.status(500).json({
      ok: false,
      text: '',
      provider: 'NONE',
      inferenceSource: 'NONE',
      model: 'unknown',
      mode: req.body?.mode || 'LOCAL_ONLY',
      fallbackTriggered: false,
      error: `Server internal LLM routing exception: ${message}`,
      durationMs: 0
    });
  } finally {
    req.off('aborted', onClose);
    res.off('close', onClose);
  }
});

apiRouter.post('/llm/chat/stream', async (req: Request, res: Response) => {
  const abortController = new AbortController();
  let clientClosed = false;
  const onClose = () => {
    if (!res.writableEnded) {
      clientClosed = true;
      abortController.abort();
    }
  };
  req.on('aborted', onClose);
  res.on('close', onClose);

  res.status(200);
  res.setHeader('Content-Type', 'text/event-stream; charset=utf-8');
  res.setHeader('Cache-Control', 'no-cache, no-transform');
  res.setHeader('Connection', 'keep-alive');
  res.flushHeaders?.();

  const writeEvent = (ev: unknown) => {
    if (clientClosed || res.writableEnded) return;
    try {
      res.write(`data: ${JSON.stringify(ev)}\n\n`);
    } catch {
      clientClosed = true;
      abortController.abort();
    }
  };

  try {
    const chatRequest: LLMChatRequest = req.body || {};
    await llmService.chatStream(chatRequest, writeEvent, abortController.signal);
  } catch (err: unknown) {
    if (!clientClosed && !res.writableEnded) {
      const message = err instanceof Error ? err.message : String(err);
      writeEvent({
        type: 'error',
        provider: 'NONE',
        inferenceSource: 'NONE',
        mode: req.body?.mode || 'LOCAL_ONLY',
        error: `Server internal LLM streaming exception: ${message}`
      });
    }
  } finally {
    req.off('aborted', onClose);
    res.off('close', onClose);
    if (!res.writableEnded) {
      res.end();
    }
  }
});

apiRouter.get('/llm/status', async (req: Request, res: Response) => {
  try {
    const mode = (req.query.mode as LLMMode) || undefined;
    const status = await llmService.getStatus(mode);
    res.json(status);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    res.status(500).json({
      ok: false,
      error: `Failed to retrieve LLM status: ${message}`
    });
  }
});

apiRouter.post('/llm/mode', (req: Request, res: Response) => {
  const { mode } = req.body || {};
  if (
    mode === 'LOCAL_ONLY' ||
    mode === 'LOCAL_HYBRID' ||
    mode === 'AUTO' ||
    mode === 'GEMINI_ONLY' ||
    mode === 'GROQ_ONLY'
  ) {
    llmService.setDefaultMode(mode);
    res.json({ ok: true, currentMode: llmService.getDefaultMode() });
  } else {
    res.status(400).json({
      ok: false,
      error: 'Invalid mode. Supported modes: LOCAL_ONLY | LOCAL_HYBRID | AUTO | GEMINI_ONLY | GROQ_ONLY'
    });
  }
});

// =============================================================================
// Phase 7 — Windows Desktop Automation Endpoints
// =============================================================================

// List approved applications
apiRouter.get('/desktop/apps', (_req: Request, res: Response) => {
  res.json({
    ok: true,
    applications: desktopAutomationService.getAllowedApplications().map((app) => ({
      id: app.id,
      displayName: app.displayName,
      description: app.description,
      category: app.category || 'APP'
    }))
  });
});

// Register a user-selected/approved folder or file path
apiRouter.post('/desktop/paths/approve', (req: Request, res: Response) => {
  const { path: rawPath } = req.body || {};
  if (!rawPath || typeof rawPath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PATH' });
    return;
  }
  const approved = desktopAutomationService.approvePath(rawPath);
  res.status(approved.ok ? 200 : 400).json(approved);
});

apiRouter.get('/desktop/paths', (_req: Request, res: Response) => {
  res.json({ ok: true, approvedPaths: desktopAutomationService.getApprovedPaths() });
});

apiRouter.post('/desktop/paths/revoke', (req: Request, res: Response) => {
  const { path: rawPath } = req.body || {};
  if (!rawPath || typeof rawPath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PATH' });
    return;
  }
  const revoked = desktopAutomationService.revokeApprovedPath(rawPath);
  res.json(revoked);
});

apiRouter.get('/desktop/permissions', (_req: Request, res: Response) => {
  res.json({ ok: true, config: desktopAutomationService.getPermissionPolicy() });
});

apiRouter.post('/desktop/permissions', (req: Request, res: Response) => {
  const updated = desktopAutomationService.updatePermissionPolicy(req.body);
  res.json({ ok: true, config: updated });
});

apiRouter.post('/desktop/permissions/reset', (req: Request, res: Response) => {
  const clearSetupCompleted = Boolean(req.body?.clearSetupCompleted);
  const reset = desktopAutomationService.resetPermissionPolicy(clearSetupCompleted);
  res.json({ ok: true, config: reset });
});

apiRouter.get('/desktop/audit', (_req: Request, res: Response) => {
  res.json({ ok: true, auditLog: desktopAutomationService.getAuditLog(40) });
});

// Launch approved application
apiRouter.post('/desktop/launch', async (req: Request, res: Response) => {
  const { applicationId, args } = req.body || {};
  if (!applicationId) {
    res.status(400).json({
      ok: false,
      summary: 'Missing applicationId in request body.',
      error: 'MISSING_APPLICATION_ID'
    });
    return;
  }

  const result = await desktopAutomationService.launchApprovedApplication(
    String(applicationId),
    Array.isArray(args) ? args : []
  );
  res.status(result.ok ? 200 : 403).json(result);
});

// Open approved file
apiRouter.post('/desktop/file/open', async (req: Request, res: Response) => {
  const { filePath } = req.body || {};
  if (!filePath) {
    res.status(400).json({
      ok: false,
      summary: 'Missing filePath in request body.',
      error: 'MISSING_FILE_PATH'
    });
    return;
  }

  const result = await desktopAutomationService.openApprovedFile(String(filePath));
  res.status(result.ok ? 200 : 403).json(result);
});

// Open approved folder
apiRouter.post('/desktop/folder/open', async (req: Request, res: Response) => {
  const { folderPath } = req.body || {};
  if (!folderPath) {
    res.status(400).json({
      ok: false,
      summary: 'Missing folderPath in request body.',
      error: 'MISSING_FOLDER_PATH'
    });
    return;
  }

  const result = await desktopAutomationService.openApprovedFolder(String(folderPath));
  res.status(result.ok ? 200 : 403).json(result);
});

// Open default browser
apiRouter.post('/desktop/browser/open', async (req: Request, res: Response) => {
  const { url } = req.body || {};
  const result = await desktopAutomationService.openApprovedBrowser(url ? String(url) : undefined);
  res.status(result.ok ? 200 : 400).json(result);
});

// Search web in browser
apiRouter.post('/desktop/search', async (req: Request, res: Response) => {
  const { query, engine } = req.body || {};
  const result = await desktopAutomationService.searchWeb(
    String(query || ''),
    engine ? String(engine) : 'google'
  );
  res.status(result.ok ? 200 : 400).json(result);
});

// Launch music app
apiRouter.post('/desktop/music', async (req: Request, res: Response) => {
  const { musicTarget } = req.body || {};
  const result = await desktopAutomationService.launchMusicApp(
    musicTarget ? String(musicTarget) : 'SPOTIFY'
  );
  res.status(result.ok ? 200 : 403).json(result);
});

// Find files in folder
apiRouter.post('/desktop/folder/find', (req: Request, res: Response) => {
  const { folderPath, filterPattern } = req.body || {};
  if (!folderPath) {
    res.status(400).json({
      ok: false,
      summary: 'Missing folderPath in request body.',
      error: 'MISSING_FOLDER_PATH'
    });
    return;
  }

  const result = desktopAutomationService.findFilesInFolder(
    String(folderPath),
    filterPattern ? String(filterPattern) : undefined
  );
  res.status(result.ok ? 200 : 400).json(result);
});

// Discover installed applications
apiRouter.get('/desktop/apps/discover', async (_req: Request, res: Response) => {
  try {
    const apps = await desktopAutomationService.discoverApplications();
    res.json({ ok: true, applications: apps });
  } catch (err: unknown) {
    res.status(500).json({ ok: false, error: err instanceof Error ? err.message : String(err) });
  }
});

// List files and directories with metadata
apiRouter.post('/desktop/folder/list', (req: Request, res: Response) => {
  const { folderPath } = req.body || {};
  if (!folderPath) {
    res.status(400).json({ ok: false, summary: 'Missing folderPath.', error: 'MISSING_FOLDER_PATH' });
    return;
  }
  const result = desktopAutomationService.listApprovedFolder(String(folderPath));
  res.status(result.ok ? 200 : 400).json(result);
});

// Read safe text or document content
apiRouter.post('/desktop/file/read', (req: Request, res: Response) => {
  const { filePath } = req.body || {};
  if (!filePath) {
    res.status(400).json({ ok: false, summary: 'Missing filePath.', error: 'MISSING_FILE_PATH' });
    return;
  }
  const result = desktopAutomationService.readApprovedFile(String(filePath));
  res.status(result.ok ? 200 : 400).json(result);
});

// Create text file with approval
apiRouter.post('/desktop/file/create', (req: Request, res: Response) => {
  const { filePath, content, overwrite } = req.body || {};
  if (!filePath) {
    res.status(400).json({ ok: false, summary: 'Missing filePath.', error: 'MISSING_FILE_PATH' });
    return;
  }
  const result = desktopAutomationService.createApprovedFile(
    String(filePath),
    typeof content === 'string' ? content : '',
    Boolean(overwrite)
  );
  res.status(result.ok ? 200 : 400).json(result);
});

// Inspect web page title and description
apiRouter.post('/desktop/browser/inspect', async (req: Request, res: Response) => {
  const { url } = req.body || {};
  if (!url) {
    res.status(400).json({ ok: false, error: 'MISSING_URL' });
    return;
  }
  const result = await desktopAutomationService.inspectWebPage(String(url));
  res.status(result.ok ? 200 : 400).json(result);
});

// =============================================================================
// Batch 5 — AI Development Studio Endpoints
// =============================================================================

apiRouter.post('/dev/project/inspect', (req: Request, res: Response) => {
  const { projectPath } = req.body || {};
  if (!projectPath || typeof projectPath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PROJECT_PATH' });
    return;
  }
  const report = devStudioService.inspectProjectWorkspace(projectPath);
  res.status(report.ok ? 200 : 400).json(report);
});

apiRouter.post('/dev/source/read', (req: Request, res: Response) => {
  const { projectPath, filePath } = req.body || {};
  if (!projectPath || !filePath || typeof projectPath !== 'string' || typeof filePath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PROJECT_OR_FILE_PATH' });
    return;
  }
  const result = devStudioService.readSourceFile(projectPath, filePath);
  res.status(result.ok ? 200 : 400).json(result);
});

apiRouter.post('/dev/patch/preview', (req: Request, res: Response) => {
  const { projectPath, filePath, proposedContent } = req.body || {};
  if (!projectPath || !filePath || typeof projectPath !== 'string' || typeof filePath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PATCH_PARAMETERS' });
    return;
  }
  const preview = devStudioService.previewPatch({
    projectPath,
    filePath,
    proposedContent: typeof proposedContent === 'string' ? proposedContent : ''
  });
  res.status(preview.ok ? 200 : 400).json(preview);
});

apiRouter.post('/dev/patch/apply', (req: Request, res: Response) => {
  const { projectPath, filePath, proposedContent, overwrite, expectedOriginalHash, summary } = req.body || {};
  if (!projectPath || !filePath || typeof projectPath !== 'string' || typeof filePath !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PATCH_PARAMETERS' });
    return;
  }
  const result = devStudioService.applyPatch({
    projectPath,
    filePath,
    proposedContent: typeof proposedContent === 'string' ? proposedContent : '',
    overwrite: Boolean(overwrite),
    expectedOriginalHash: typeof expectedOriginalHash === 'string' ? expectedOriginalHash : undefined,
    summary: typeof summary === 'string' ? summary : undefined
  });
  res.status(result.ok ? 200 : 400).json(result);
});

apiRouter.post('/dev/patch/rollback', (req: Request, res: Response) => {
  const { patchId, projectPath } = req.body || {};
  if (!patchId || typeof patchId !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_PATCH_ID' });
    return;
  }
  const result = devStudioService.rollbackPatch(
    patchId,
    typeof projectPath === 'string' ? projectPath : undefined
  );
  res.status(result.ok ? 200 : 400).json(result);
});

apiRouter.get('/dev/patch/backups', (_req: Request, res: Response) => {
  res.json({ ok: true, backups: devStudioService.getPatchBackups() });
});

apiRouter.get('/dev/tools', async (_req: Request, res: Response) => {
  const tools = await devStudioService.detectInstalledDevTools();
  res.json({ ok: true, tools });
});

apiRouter.post('/dev/command/run', async (req: Request, res: Response) => {
  const { projectPath, tool, args, timeoutMs, taskId } = req.body || {};
  if (!projectPath || !tool || typeof projectPath !== 'string' || typeof tool !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_COMMAND_PARAMETERS' });
    return;
  }
  const result = await devStudioService.runApprovedCommand({
    projectPath,
    tool: tool as 'npm' | 'npx' | 'node' | 'python' | 'pytest' | 'tsc' | 'git',
    args: Array.isArray(args) ? args.map(String) : [],
    timeoutMs: typeof timeoutMs === 'number' ? timeoutMs : undefined,
    taskId: typeof taskId === 'string' ? taskId : undefined
  });
  res.status(result.ok ? 200 : result.cancelled ? 200 : 400).json(result);
});

apiRouter.post('/dev/command/cancel', (req: Request, res: Response) => {
  const { taskId } = req.body || {};
  if (!taskId || typeof taskId !== 'string') {
    res.status(400).json({ ok: false, error: 'MISSING_TASK_ID' });
    return;
  }
  const cancelled = devStudioService.cancelCommand(taskId);
  res.json({ ok: cancelled, taskId });
});

apiRouter.post('/dev/scaffold', (req: Request, res: Response) => {
  const { templateId, projectPath, appName } = req.body || {};
  if (!templateId || !projectPath) {
    res.status(400).json({ ok: false, error: 'Missing templateId or projectPath.' });
    return;
  }
  const result = devStudioService.scaffoldAppTemplate({ templateId, projectPath, appName });
  res.status(result.ok ? 200 : 400).json(result);
});




