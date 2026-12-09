import React, { useEffect, useState } from 'react';
import { Activity } from 'lucide-react';
import { SystemHealthSnapshot, systemHealthService } from '../../services/systemHealthService';

interface SystemMonitorPanelProps {
  fps: number;
}

export const SystemMonitorPanel: React.FC<SystemMonitorPanelProps> = ({ fps }) => {
  const [health, setHealth] = useState<SystemHealthSnapshot>(() => systemHealthService.getSnapshot());

  useEffect(() => {
    const unsub = systemHealthService.subscribe(() => {
      setHealth(systemHealthService.getSnapshot());
    });
    return () => unsub();
  }, []);

  const logicalCores =
    typeof navigator !== 'undefined' && typeof navigator.hardwareConcurrency === 'number'
      ? `${navigator.hardwareConcurrency} THREADS`
      : 'HOST N/A';

  const brainMem = health.localBrainStatus?.memory;
  const browserDevMem =
    typeof navigator !== 'undefined' && typeof (navigator as { deviceMemory?: number }).deviceMemory === 'number'
      ? (navigator as { deviceMemory?: number }).deviceMemory
      : undefined;

  const ramLabel = brainMem
    ? `${(brainMem.used_mb / 1024).toFixed(1)}/${(brainMem.total_mb / 1024).toFixed(1)} GB`
    : browserDevMem
    ? `~${browserDevMem} GB EST`
    : 'BRAIN OFFLINE';

  const statusClass =
    health.overallStatus === 'READY'
      ? 'text-emerald-400'
      : health.overallStatus === 'DEGRADED'
      ? 'text-amber-400'
      : 'text-cyan-300';

  return (
    <div className="bg-[#020814]/90 border border-cyan-500/30 rounded-xl p-3 flex flex-col space-y-2.5 shadow-[0_0_20px_rgba(0,240,255,0.1)]">
      <div className="flex items-center justify-between border-b border-cyan-500/20 pb-1.5">
        <div className="flex items-center gap-1.5">
          <Activity className="w-3.5 h-3.5 text-cyan-400" />
          <span className="font-orbitron font-bold text-[11px] text-white tracking-wider">SYSTEM MONITOR</span>
        </div>
        <span className={`font-mono text-[9px] font-semibold ${statusClass}`}>
          {health.overallStatus}
        </span>
      </div>

      <div className="grid grid-cols-3 gap-2 font-mono text-[10px]">
        <div className="p-2 rounded bg-black/40 border border-cyan-500/20">
          <span className="text-cyan-400/60 block text-[8px] font-orbitron">CPU CORES</span>
          <span className="text-white font-semibold tabular-nums">{logicalCores}</span>
        </div>
        <div className="p-2 rounded bg-black/40 border border-cyan-500/20">
          <span className="text-cyan-400/60 block text-[8px] font-orbitron">HOST RAM</span>
          <span className="text-white font-semibold tabular-nums">{ramLabel}</span>
        </div>
        <div className="p-2 rounded bg-black/40 border border-cyan-500/20">
          <span className="text-cyan-400/60 block text-[8px] font-orbitron">RENDER FPS</span>
          <span className="text-white font-semibold tabular-nums">{fps} FPS</span>
        </div>
      </div>
    </div>
  );
};
