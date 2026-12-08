"""Cross-platform RAM and CPU telemetry for local model loading decisions.

Uses ``psutil`` when installed; falls back cleanly to ``/proc/meminfo`` on Linux
or ``GlobalMemoryStatusEx`` via ``ctypes`` on Windows so memory monitoring works
without external cloud or OS-specific shells.
"""

from __future__ import annotations

import ctypes
import os
import platform
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - verified via fallback path too
    psutil = None  # type: ignore

BYTES_PER_MB = 1024 * 1024
BYTES_PER_GB = 1024 * 1024 * 1024


@dataclass(frozen=True)
class MemorySnapshot:
    total_mb: float
    available_mb: float
    used_mb: float
    percent_used: float
    process_rss_mb: Optional[float]
    cpu_count_logical: int
    platform: str
    source: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _read_linux_meminfo() -> Optional[MemorySnapshot]:
    meminfo_path = Path("/proc/meminfo")
    if not meminfo_path.exists():
        return None
    values_kb: Dict[str, int] = {}
    try:
        for line in meminfo_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                values_kb[key.strip()] = int(parts[0])
    except OSError:
        return None

    total_kb = values_kb.get("MemTotal", 0)
    avail_kb = values_kb.get("MemAvailable", values_kb.get("MemFree", 0))
    if total_kb <= 0:
        return None

    total_mb = round(total_kb / 1024.0, 1)
    avail_mb = round(avail_kb / 1024.0, 1)
    used_mb = round(max(0.0, total_mb - avail_mb), 1)
    pct = round((used_mb / total_mb) * 100.0, 1)

    rss_mb: Optional[float] = None
    status_path = Path("/proc/self/status")
    if status_path.exists():
        try:
            for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        rss_mb = round(int(parts[1]) / 1024.0, 1)
                        break
        except OSError:
            pass

    return MemorySnapshot(
        total_mb=total_mb,
        available_mb=avail_mb,
        used_mb=used_mb,
        percent_used=pct,
        process_rss_mb=rss_mb,
        cpu_count_logical=os.cpu_count() or 1,
        platform=platform.system(),
        source="procfs",
    )


def _read_windows_memory() -> Optional[MemorySnapshot]:
    if platform.system() != "Windows":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    kernel32 = getattr(ctypes, "windll", None)
    if kernel32 is None:
        return None
    if not kernel32.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return None

    total_mb = round(stat.ullTotalPhys / BYTES_PER_MB, 1)
    avail_mb = round(stat.ullAvailPhys / BYTES_PER_MB, 1)
    used_mb = round(max(0.0, total_mb - avail_mb), 1)
    return MemorySnapshot(
        total_mb=total_mb,
        available_mb=avail_mb,
        used_mb=used_mb,
        percent_used=float(stat.dwMemoryLoad),
        process_rss_mb=None,
        cpu_count_logical=os.cpu_count() or 1,
        platform="Windows",
        source="win32",
    )


def get_memory_snapshot() -> MemorySnapshot:
    """Return a current snapshot of host RAM and process RSS memory."""
    if psutil is not None:
        vm = psutil.virtual_memory()
        try:
            rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / BYTES_PER_MB, 1)
        except Exception:
            rss_mb = None
        return MemorySnapshot(
            total_mb=round(vm.total / BYTES_PER_MB, 1),
            available_mb=round(vm.available / BYTES_PER_MB, 1),
            used_mb=round(vm.used / BYTES_PER_MB, 1),
            percent_used=round(float(vm.percent), 1),
            process_rss_mb=rss_mb,
            cpu_count_logical=os.cpu_count() or 1,
            platform=platform.system(),
            source="psutil",
        )

    linux_snap = _read_linux_meminfo()
    if linux_snap is not None:
        return linux_snap

    win_snap = _read_windows_memory()
    if win_snap is not None:
        return win_snap

    return MemorySnapshot(
        total_mb=0.0,
        available_mb=0.0,
        used_mb=0.0,
        percent_used=0.0,
        process_rss_mb=None,
        cpu_count_logical=os.cpu_count() or 1,
        platform=platform.system(),
        source="unavailable",
    )


def estimate_model_ram_mb(file_size_bytes: int, n_ctx: int = 4096) -> float:
    """Estimate RAM needed for a quantized GGUF model + KV cache + runtime overhead.

    Heuristic: ``weights * 1.22 + kv_cache_estimate(n_ctx) + 256 MB runtime overhead``.
    Actual RSS varies with model architecture (GQA vs MHA) and mmap behavior.
    """
    weights_mb = max(0.0, file_size_bytes / BYTES_PER_MB)
    kv_cache_mb = (max(512, n_ctx) / 4096.0) * 320.0
    runtime_overhead_mb = 256.0
    return round(weights_mb * 1.22 + kv_cache_mb + runtime_overhead_mb, 1)
