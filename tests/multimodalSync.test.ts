import { describe, it, expect, vi, afterEach } from 'vitest';
import { localBrainClient } from '../src/services/localBrainClient';
import { DEFAULT_AI_CONFIG } from '../src/services/contextualAI';
import { GestureEngine } from '../src/services/gestureEngine';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Phase 14 — Multimodal frontend sync, LOCAL_ONLY routing & gesture compatibility (O, P, R, S)', () => {
  it('preserves LOCAL_ONLY default provider mode with no cloud fallback (O, P)', () => {
    expect(DEFAULT_AI_CONFIG.backendMode).toBe('LOCAL_ONLY');
    expect(DEFAULT_AI_CONFIG.provider).toBe('LOCAL_LLM');
  });

  it('synchronizes multimodal status payload honestly from localhost backend (R)', async () => {
    const mockStatus = {
      ok: true,
      provider_mode: 'LOCAL_ONLY',
      local_only: true,
      cloud_fallback_used: false,
      auto_download_enabled: false,
      voice: {
        state: 'IDLE',
        last_error: null,
        wake_word: 'jarvis',
        wake_word_enabled: false,
        microphone_permission: false,
        stt_backend_attached: false,
        tts_backend_attached: false
      },
      vision: {
        status: 'IDLE',
        last_error: null,
        ocr_available: false,
        detector_available: false,
        vlm_available: false,
        camera_permission: false,
        screenshot_permission: false
      },
      privacy: {
        permissions: { microphone: false, camera: false, screenshot: false, wake_word: false },
        recording_indicators: { microphone: false, camera: false },
        background_recording_allowed: false,
        temp_media_files: 0,
        updated_at: 123456
      },
      resources: {
        hardware_profile: 'Intel Core i7-1185G7 / 16 GB RAM (CPU-only tuned)',
        default_max_image_dim: 1024,
        min_frame_interval_ms: 1000,
        target_camera_sample_hz: 1,
        min_free_ram_mb: 1024,
        available_ram_mb: 8192,
        limits: { max_concurrent_vision: 1, max_concurrent_voice: 1, max_pending_vision: 2, max_pending_voice: 2 },
        active: { vision: 0, voice: 0, pending_vision: 0, pending_voice: 0 },
        counters: { dropped_frames: 0, rejected_queue: 0, cancelled_jobs: 0 },
        benchmark_note: 'No 60 FPS claim'
      },
      models_summary: {
        total_models: 6,
        installed_count: 0,
        verified_ready_count: 0,
        auto_download_enabled: false,
        cloud_fallback_used: false,
        models: []
      }
    };

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => mockStatus
      })
    );

    const status = await localBrainClient.getMultimodalStatus();
    expect(status).not.toBeNull();
    expect(status?.provider_mode).toBe('LOCAL_ONLY');
    expect(status?.cloud_fallback_used).toBe(false);
    expect(status?.auto_download_enabled).toBe(false);
    expect(status?.privacy.background_recording_allowed).toBe(false);
  });

  it('returns honest offline error on vision/reason calls without falling back to cloud (P, R)', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Connection refused')));

    const vis = await localBrainClient.analyzeVision({ image_base64: 'AAAA' });
    expect(vis.ok).toBe(false);
    expect(vis.analyzed).toBe(false);
    expect(vis.cloud_fallback_used).toBe(false);
    expect(vis.local_only).toBe(true);

    const reason = await localBrainClient.reasonMultimodal({ question: 'Describe image' });
    expect(reason.ok).toBe(false);
    expect(reason.provider_mode).toBe('LOCAL_ONLY');
    expect(reason.cloud_fallback_used).toBe(false);
    expect(reason.generated_by_local_model).toBe(false);
  });

  it('keeps existing GestureEngine intact and instantiable (S)', () => {
    const engine = new GestureEngine();
    expect(engine).toBeDefined();
    expect(typeof engine.processResults).toBe('function');
  });
});
