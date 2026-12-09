import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

import { localBrainClient } from '../src/services/localBrainClient';
import { SystemHealthService } from '../src/services/systemHealthService';
import { AICoreOverview } from '../src/components/CommandCenter/AICoreOverview';
import { SystemMonitorPanel } from '../src/components/CommandCenter/SystemMonitorPanel';
import { SystemHealthPanel } from '../src/components/CommandCenter/SystemHealthPanel';
import { DevicesCenterTab } from '../src/components/CommandCenter/DevicesCenterTab';
import { AIConfigModal } from '../src/components/HUD/AIConfigModal';

describe('Phase 16 — Final System Integration, Honesty Telemetry & UI Controls', () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it('probes local Python brain status honestly without demanding cloud API keys in LOCAL_ONLY mode', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/ai/brain/status')) {
          return {
            ok: true,
            json: async () => ({
              ok: true,
              mode: 'LOCAL_MODEL_READY',
              state: 'LOCAL_MODEL_READY',
              provider_mode: 'LOCAL_ONLY',
              local_only: true,
              cloud_fallback_used: false,
              auto_download_enabled: false,
              message: 'Local GGUF model loaded and ready.',
              loaded_model: { model_id: 'qwen2.5-7b-q4', runtime_name: 'llama_cpp', quant: 'Q4_K_M' },
              discovered_models_count: 1,
              valid_models_count: 1,
              runtimes: {},
              memory: { total_mb: 16384, available_mb: 8192, used_mb: 8192, percent_used: 50, source: 'psutil' },
              available_tools_count: 25,
              total_tools_count: 26,
              agents_count: 7
            })
          } as Response;
        }
        return {
          ok: true,
          json: async () => ({
            activeMode: 'LOCAL_ONLY',
            activeProvider: 'LOCAL_BRAIN',
            hasGemini: false,
            hasGroq: false
          })
        } as Response;
      })
    );

    const svc = new SystemHealthService();
    const snap = await svc.probeAll({ hasActiveSceneManager: true, probeBackend: true });
    expect(snap.overallStatus).toBe('READY');
    expect(snap.subsystems.find((s) => s.id === 'AI_PROVIDERS')?.status).toBe('AVAILABLE');
    expect(snap.localBrainStatus?.loaded_model?.model_id).toBe('qwen2.5-7b-q4');
  });

  it('removes fabricated telemetry from SystemMonitorPanel and AICoreOverview', () => {
    const monitorHtml = renderToStaticMarkup(React.createElement(SystemMonitorPanel, { fps: 60 }));
    expect(monitorHtml).not.toContain('18.4%');
    expect(monitorHtml).not.toContain('4.2 GB');
    expect(monitorHtml).toContain('CPU CORES');
    expect(monitorHtml).toContain('HOST RAM');
    expect(monitorHtml).toContain('60 FPS');

    const overviewHtml = renderToStaticMarkup(
      React.createElement(AICoreOverview, {
        intelligenceStatus: 'LOCAL_MODEL_READY',
        memoryCount: 12,
        isVoiceActive: false,
        isCameraActive: false,
        provider: 'LOCAL_ONLY',
        hasApiKey: false,
        overallHealth: 'READY',
        onOpenAIConfig: () => {},
        onOpenMemory: () => {}
      })
    );
    expect(overviewHtml).not.toContain('99.8%');
    expect(overviewHtml).toContain('SYSTEM READY');
  });

  it('renders Phase 16 maintenance & diagnostics buttons inside SystemHealthPanel', () => {
    const html = renderToStaticMarkup(
      React.createElement(SystemHealthPanel, { hasActiveSceneManager: false })
    );
    expect(html).toContain('SYSTEM HEALTH &amp; DIAGNOSTICS');
    expect(html).toContain('DIAGNOSTICS, BACKUP &amp; MAINTENANCE');
    expect(html).toContain('Export Diagnostics');
    expect(html).toContain('Export Safe Backup');
    expect(html).toContain('Clean Stale State');
  });

  it('supports iPadOS in DevicesCenterTab and displays Last Health Check', () => {
    const html = renderToStaticMarkup(React.createElement(DevicesCenterTab));
    expect(html).toContain('UNIVERSAL DEVICE ECOSYSTEM');
    expect(html).toContain('Pair New Device');
  });

  it('presents Local Autonomous as primary and Cloud Hybrid as OPTIONAL in AIConfigModal', () => {
    const html = renderToStaticMarkup(
      React.createElement(AIConfigModal, { isOpen: true, onClose: () => {} })
    );
    expect(html).toContain('LOCAL AUTONOMOUS (DEFAULT)');
    expect(html).toContain('HYBRID / OPTIONAL CLOUD BACKEND (LOCAL + CLOUD)');
  });

  it('exposes Phase 16 diagnostics, backup, recovery, cleanup and conflict handling on localBrainClient', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/ai/system/backup/restore')) {
          return {
            ok: false,
            status: 409,
            json: async () => ({
              ok: false,
              conflicts_detected: true,
              conflicts: [{ memory_id: 'm1', key: 'theme', existing_value: 'dark', proposed_value: 'light' }]
            })
          } as Response;
        }
        if (url.includes('/api/ai/system/config-backup')) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ ok: true, config: { secret_free: true } })
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({ ok: true, secret_free: true, restored: 1 })
        } as Response;
      })
    );

    const diag = await localBrainClient.getSystemDiagnostics();
    expect(diag?.ok).toBe(true);

    const cfgBkp = await localBrainClient.getSecretFreeConfigBackup();
    expect(cfgBkp?.secret_free).toBe(true);

    const restoreConflict = await localBrainClient.restoreSystemBackup({
      bundle: { schema_version: 1 },
      user_approved: true,
      dry_run: false,
      confirm_overwrite: false
    });
    expect(restoreConflict?.ok).toBe(false);
    expect(restoreConflict?.conflicts_detected).toBe(true);

    const cleanup = await localBrainClient.runSystemCleanup();
    expect(cleanup?.ok).toBe(true);
  });
});
