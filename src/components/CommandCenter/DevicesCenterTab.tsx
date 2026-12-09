import React, { useCallback, useEffect, useState } from 'react';
import {
  Smartphone,
  Laptop,
  Tablet,
  Shield,
  ShieldAlert,
  RefreshCw,
  Plus,
  Trash2,
  CheckCircle2,
  AlertTriangle,
  Send,
  Lock,
  Activity
} from 'lucide-react';
import { localBrainClient, EcosystemDeviceRecord, EcosystemTaskRecord, EcosystemSyncRecord } from '../../services/localBrainClient';

interface DevicesCenterTabProps {
  backendReachable: boolean;
}

export const DevicesCenterTab: React.FC<DevicesCenterTabProps> = ({ backendReachable }) => {
  const [devices, setDevices] = useState<EcosystemDeviceRecord[]>([]);
  const [tasks, setTasks] = useState<EcosystemTaskRecord[]>([]);
  const [syncRecords, setSyncRecords] = useState<EcosystemSyncRecord[]>([]);
  const [auditTrail, setAuditTrail] = useState<Array<{ timestamp: number; action: string; device_id: string; details: string }>>([]);
  const [loading, setLoading] = useState(false);

  // Pairing state
  const [showPairModal, setShowPairModal] = useState(false);
  const [pairPlatform, setPairPlatform] = useState<'android' | 'ios' | 'ipados' | 'windows' | 'macos'>('android');
  const [pairName, setPairName] = useState('My Mobile Companion');
  const [challengeData, setChallengeData] = useState<{ challenge_id: string; pairing_code: string; expires_at: number } | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!backendReachable) return;
    setLoading(true);
    try {
      const [devs, tsk, syncs, audit] = await Promise.all([
        localBrainClient.getEcosystemDevices(),
        localBrainClient.listEcosystemTasks(),
        localBrainClient.listEcosystemSync(),
        localBrainClient.getEcosystemAudit(30)
      ]);
      setDevices(devs || []);
      setTasks(tsk || []);
      setSyncRecords(syncs || []);
      setAuditTrail(audit || []);
    } finally {
      setLoading(false);
    }
  }, [backendReachable]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleCreateChallenge = async () => {
    setErrorMsg(null);
    const res = await localBrainClient.createPairingChallenge(pairPlatform, pairName);
    if (!res.ok || !res.challenge_id) {
      setErrorMsg(res.error || 'Failed to generate secure pairing challenge.');
      return;
    }
    setChallengeData({
      challenge_id: res.challenge_id || '',
      pairing_code: res.pairing_code || '',
      expires_at: res.expires_at || Date.now()
    });
  };

  const handleRevoke = async (deviceId: string) => {
    if (deviceId === 'local-host') return;
    const ok = await localBrainClient.revokeEcosystemDevice(deviceId);
    if (ok) {
      setSuccessMsg(`Device '${deviceId}' successfully revoked.`);
      window.setTimeout(() => setSuccessMsg(null), 3000);
      void refresh();
    } else {
      setErrorMsg('Failed to revoke device.');
    }
  };

  return (
    <div className="space-y-4 text-[11px] font-mono text-cyan-100">
      {/* Header & Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl bg-[#04101f]/90 border border-cyan-500/30">
        <div>
          <h3 className="font-orbitron text-xs font-bold text-white flex items-center gap-2">
            <Smartphone className="w-4 h-4 text-cyan-400" /> UNIVERSAL DEVICE ECOSYSTEM & DEVICES CENTER
          </h3>
          <p className="text-[10px] text-cyan-300/75">
            Cross-device identities, secure pairing challenge-response, versioned sync, and audit trails.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setChallengeData(null);
              setShowPairModal(true);
            }}
            className="px-2.5 py-1 rounded bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold flex items-center gap-1 text-[10px]"
          >
            <Plus className="w-3 h-3" /> Pair New Device
          </button>
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={loading || !backendReachable}
            className="p-1.5 rounded border border-cyan-500/30 hover:bg-cyan-500/15 text-cyan-200"
            title="Refresh devices ecosystem"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-400/40 text-rose-200 flex items-start gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
          <span>{errorMsg}</span>
        </div>
      )}

      {successMsg && (
        <div className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-400/40 text-emerald-200">
          {successMsg}
        </div>
      )}

      {/* Registered Devices Grid */}
      <div className="space-y-2">
        <h4 className="font-orbitron text-[10px] tracking-widest text-cyan-300">REGISTERED DEVICES ({devices.length})</h4>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {devices.map((dev) => (
            <div key={dev.device_id} className="p-3 rounded-xl bg-black/50 border border-cyan-500/25 space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-bold text-white flex items-center gap-1.5">
                  {dev.platform === 'android' ? <Smartphone className="w-3.5 h-3.5 text-emerald-400" /> : dev.platform.includes('ios') ? <Tablet className="w-3.5 h-3.5 text-cyan-400" /> : <Laptop className="w-3.5 h-3.5 text-cyan-300" />}
                  {dev.name}
                </span>
                <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase ${
                  dev.status === 'online' ? 'bg-emerald-500/20 border border-emerald-400/50 text-emerald-300' : 'bg-zinc-800 text-zinc-400 border border-zinc-700'
                }`}>
                  {dev.status}
                </span>
              </div>
              <div className="text-[10px] text-cyan-400/70 space-y-0.5">
                <div>ID: {dev.device_id}</div>
                <div>Platform: {dev.platform.toUpperCase()}</div>
                <div>OS: {dev.os_version || 'Unknown'}</div>
                <div>Capabilities: {dev.capabilities.join(', ') || 'None'}</div>
                <div>
                  Last Health Check:{' '}
                  {dev.last_health_check_at
                    ? new Date(dev.last_health_check_at * 1000).toLocaleTimeString()
                    : 'Never'}
                </div>
              </div>
              {dev.device_id !== 'local-host' && !dev.revoked && (
                <div className="pt-2 border-t border-cyan-500/15 flex justify-end">
                  <button
                    type="button"
                    onClick={() => void handleRevoke(dev.device_id)}
                    className="px-2 py-0.5 rounded border border-rose-500/40 bg-rose-950/30 text-rose-200 hover:bg-rose-900/40 text-[9px]"
                  >
                    Revoke Device
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Cross-Device Tasks & Sync Store */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="p-3 rounded-xl bg-black/45 border border-cyan-500/25 space-y-2">
          <h4 className="font-orbitron text-[10px] tracking-widest text-cyan-300 flex items-center gap-1">
            <Activity className="w-3.5 h-3.5" /> CROSS-DEVICE TASKS ({tasks.length})
          </h4>
          <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
            {tasks.length === 0 ? (
              <div className="text-cyan-400/60 py-4 text-center">No cross-device tasks queued.</div>
            ) : (
              tasks.map((t) => (
                <div key={t.task_id} className="p-2 rounded bg-black/60 border border-cyan-500/20 text-[10px] flex items-center justify-between">
                  <div>
                    <div className="font-bold text-white">{t.title}</div>
                    <div className="text-cyan-400/70">From: {t.originating_device_id} → Exec: {t.execution_device_id}</div>
                  </div>
                  <span className="px-1.5 py-0.5 rounded bg-cyan-950 border border-cyan-500/40 text-cyan-300 uppercase font-bold text-[9px]">
                    {t.status}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="p-3 rounded-xl bg-black/45 border border-cyan-500/25 space-y-2">
          <h4 className="font-orbitron text-[10px] tracking-widest text-cyan-300 flex items-center gap-1">
            <Lock className="w-3.5 h-3.5" /> VERSIONED SYNC STORE ({syncRecords.length})
          </h4>
          <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
            {syncRecords.length === 0 ? (
              <div className="text-cyan-400/60 py-4 text-center">No synchronized records found.</div>
            ) : (
              syncRecords.map((s, idx) => (
                <div key={idx} className="p-2 rounded bg-black/60 border border-cyan-500/20 text-[10px] flex items-center justify-between">
                  <div>
                    <div className="font-bold text-white">{s.scope}:{s.scope_id} / {s.key}</div>
                    <div className="text-cyan-400/70">Device: {s.device_id}</div>
                  </div>
                  <span className="text-emerald-400 font-bold">v{s.version}</span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Security Audit Trail */}
      <div className="p-3 rounded-xl bg-black/45 border border-cyan-500/25 space-y-2">
        <h4 className="font-orbitron text-[10px] tracking-widest text-cyan-300">SECURITY AUDIT TRAIL</h4>
        <div className="max-h-36 overflow-y-auto space-y-1 pr-1 text-[10px]">
          {auditTrail.map((a, i) => (
            <div key={i} className="text-cyan-300/80 flex items-center gap-2 border-b border-cyan-500/10 pb-1">
              <span className="text-cyan-500">{new Date(a.timestamp * 1000).toLocaleTimeString()}</span>
              <span className="text-white font-bold uppercase">[{a.action}]</span>
              <span className="text-cyan-400/70">Device: {a.device_id}</span>
              <span className="truncate">{a.details}</span>
            </div>
          ))}
        </div>
      </div>

      {/* Pairing Modal */}
      {showPairModal && (
        <div className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4">
          <div className="w-full max-w-md p-4 rounded-xl bg-[#04101f] border border-cyan-500/40 space-y-3">
            <h3 className="font-orbitron text-xs font-bold text-white">SECURE DEVICE PAIRING CHALLENGE</h3>
            {!challengeData ? (
              <div className="space-y-3 text-[11px]">
                <label className="block text-cyan-300">
                  Target Platform
                  <select
                    value={pairPlatform}
                    onChange={(e) => setPairPlatform(e.target.value as any)}
                    className="mt-1 w-full bg-black/70 border border-cyan-500/30 rounded p-1.5 text-white"
                  >
                    <option value="android">Android Companion</option>
                    <option value="ios">iOS / iPhone</option>
                    <option value="ipados">iPadOS</option>
                    <option value="windows">Windows Desktop</option>
                    <option value="macos">macOS</option>
                  </select>
                </label>
                <label className="block text-cyan-300">
                  Device Label
                  <input
                    type="text"
                    value={pairName}
                    onChange={(e) => setPairName(e.target.value)}
                    className="mt-1 w-full bg-black/70 border border-cyan-500/30 rounded p-1.5 text-white"
                  />
                </label>
                <div className="flex justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setShowPairModal(false)}
                    className="px-3 py-1 rounded bg-zinc-800 text-zinc-300 text-[10px]"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleCreateChallenge()}
                    className="px-3 py-1 rounded bg-cyan-500 text-slate-950 font-bold text-[10px]"
                  >
                    Generate Challenge
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-center py-2">
                <div className="text-[10px] text-cyan-300/80">Enter this pairing code on your device:</div>
                <div className="font-orbitron text-2xl font-bold tracking-[0.2em] text-emerald-400 bg-black/70 py-3 rounded border border-emerald-500/30">
                  {challengeData.pairing_code}
                </div>
                <div className="text-[9px] text-cyan-400/75">
                  Challenge ID: {challengeData.challenge_id} · Verify via companion POST /api/ai/ecosystem/pairing/verify
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setShowPairModal(false);
                    void refresh();
                  }}
                  className="w-full mt-2 py-1.5 rounded bg-cyan-500 text-slate-950 font-bold text-[10px]"
                >
                  Done
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
