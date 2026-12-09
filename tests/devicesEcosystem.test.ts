import { describe, it, expect, vi, afterEach } from 'vitest';
import { localBrainClient } from '../src/services/localBrainClient';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Phase 15 — Universal Device Ecosystem & Devices Center Frontend Tests', () => {
  it('fetches ecosystem devices honestly from backend API', async () => {
    const mockDevices = [
      {
        device_id: 'local-host',
        name: 'JARVIS Windows Core Host',
        platform: 'windows',
        os_version: 'Windows 11',
        status: 'online',
        paired_at: 1000,
        last_health_check_at: 2000,
        revoked: false,
        capabilities: ['filesystem'],
        metadata: {}
      }
    ];

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ ok: true, devices: mockDevices, count: 1 })
      })
    );

    const devs = await localBrainClient.getEcosystemDevices();
    expect(devs).toHaveLength(1);
    expect(devs[0].device_id).toBe('local-host');
    expect(devs[0].status).toBe('online');
  });

  it('handles pairing challenge creation successfully', async () => {
    const mockChallenge = {
      ok: true,
      challenge_id: 'pch-123456',
      pairing_code: '482910',
      expires_at: 9999999999
    };

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => mockChallenge
      })
    );

    const res = await localBrainClient.createPairingChallenge('android', 'Test Pixel');
    expect(res.ok).toBe(true);
    expect(res.pairing_code).toBe('482910');
  });
});
