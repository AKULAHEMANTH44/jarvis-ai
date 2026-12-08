"""Phase 14 resource, concurrency, frame-sampling, and cancellation controls.

Tuned specifically for Intel Core i7-1185G7 (4C/8T), 16 GB RAM, CPU-only.
Never promises 60 FPS vision inference without hardware benchmarks.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from ..memory_monitor import MemorySnapshot, get_memory_snapshot


class ResourceLimitError(RuntimeError):
    """Raised when a queue, concurrency, sampling, or RAM limit is exceeded."""

    def __init__(self, code: str, message: str, status_code: int = 429) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class OperationCancelledError(RuntimeError):
    """Raised when an active multimodal operation is cancelled by the user."""


@dataclass
class CancellationToken:
    job_id: str
    modality: str
    created_at: float = field(default_factory=time.time)
    _event: threading.Event = field(default_factory=threading.Event)
    reason: str = ""

    def cancel(self, reason: str = "Cancelled by user") -> None:
        self.reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise OperationCancelledError(self.reason or f"Job {self.job_id} was cancelled.")


class MultimodalResourceController:
    """Bounded queues, concurrency limits, frame sampling, and RAM checks."""

    def __init__(
        self,
        *,
        max_concurrent_vision: int = 1,
        max_concurrent_voice: int = 1,
        max_pending_vision: int = 2,
        max_pending_voice: int = 2,
        default_max_image_dim: int = 1024,
        min_frame_interval_ms: float = 1000.0,
        min_free_ram_mb: float = 1024.0,
        memory_provider: Optional[Callable[[], MemorySnapshot]] = None,
    ) -> None:
        self.max_concurrent_vision = max(1, int(max_concurrent_vision))
        self.max_concurrent_voice = max(1, int(max_concurrent_voice))
        self.max_pending_vision = max(1, int(max_pending_vision))
        self.max_pending_voice = max(1, int(max_pending_voice))
        self.default_max_image_dim = max(256, min(2048, int(default_max_image_dim)))
        self.min_frame_interval_ms = max(100.0, float(min_frame_interval_ms))
        self.min_free_ram_mb = max(256.0, float(min_free_ram_mb))
        self.memory_provider = memory_provider or get_memory_snapshot

        self._lock = threading.Lock()
        self._vision_sem = threading.BoundedSemaphore(self.max_concurrent_vision)
        self._voice_sem = threading.BoundedSemaphore(self.max_concurrent_voice)
        self._pending_vision = 0
        self._pending_voice = 0
        self._active_vision = 0
        self._active_voice = 0
        self._last_frame_ts: float = 0.0
        self._tokens: Dict[str, CancellationToken] = {}
        self._dropped_frames = 0
        self._rejected_queue = 0
        self._cancelled_jobs = 0

    def clamp_image_resolution(self, requested: Optional[int]) -> int:
        if requested is None:
            return self.default_max_image_dim
        return max(256, min(2048, int(requested)))

    def check_ram_headroom(self, *, required_mb: Optional[float] = None) -> MemorySnapshot:
        snap = self.memory_provider()
        threshold = self.min_free_ram_mb if required_mb is None else float(required_mb)
        if snap.available_mb > 0 and snap.available_mb < threshold:
            raise ResourceLimitError(
                "INSUFFICIENT_RAM",
                (
                    f"Available RAM ({snap.available_mb:.0f} MB) is below the safety threshold "
                    f"({threshold:.0f} MB) for CPU-only multimodal inference."
                ),
                status_code=503,
            )
        return snap

    def should_sample_camera_frame(self, now_monotonic: Optional[float] = None) -> bool:
        """Throttle continuous camera frame processing to protect CPU cores."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        with self._lock:
            elapsed_ms = (now - self._last_frame_ts) * 1000.0
            if self._last_frame_ts > 0 and elapsed_ms < self.min_frame_interval_ms:
                self._dropped_frames += 1
                return False
            self._last_frame_ts = now
            return True

    def create_token(self, modality: str, job_id: Optional[str] = None) -> CancellationToken:
        jid = job_id or f"{modality}-{uuid.uuid4().hex[:10]}"
        token = CancellationToken(job_id=jid, modality=modality)
        with self._lock:
            self._tokens[jid] = token
        return token

    def cancel_job(self, job_id: str, reason: str = "Cancelled by user") -> bool:
        with self._lock:
            token = self._tokens.get(job_id)
            if token is None:
                return False
            token.cancel(reason)
            self._cancelled_jobs += 1
            return True

    def cancel_all(self, modality: Optional[str] = None, reason: str = "Cancelled by user") -> int:
        count = 0
        with self._lock:
            for token in list(self._tokens.values()):
                if modality is None or token.modality == modality:
                    if not token.is_cancelled:
                        token.cancel(reason)
                        count += 1
            self._cancelled_jobs += count
        return count

    def release_token(self, job_id: str) -> None:
        with self._lock:
            self._tokens.pop(job_id, None)

    def acquire_slot(self, modality: str, *, timeout_sec: float = 0.05) -> CancellationToken:
        if modality not in ("vision", "voice"):
            raise ValueError(f"Unsupported modality '{modality}'.")

        with self._lock:
            if modality == "vision":
                if self._pending_vision >= self.max_pending_vision:
                    self._rejected_queue += 1
                    raise ResourceLimitError(
                        "VISION_QUEUE_FULL",
                        f"Vision processing queue is full (max {self.max_pending_vision} pending).",
                        status_code=429,
                    )
                self._pending_vision += 1
                sem = self._vision_sem
            else:
                if self._pending_voice >= self.max_pending_voice:
                    self._rejected_queue += 1
                    raise ResourceLimitError(
                        "VOICE_QUEUE_FULL",
                        f"Voice processing queue is full (max {self.max_pending_voice} pending).",
                        status_code=429,
                    )
                self._pending_voice += 1
                sem = self._voice_sem

        acquired = sem.acquire(timeout=timeout_sec)
        with self._lock:
            if modality == "vision":
                self._pending_vision = max(0, self._pending_vision - 1)
                if acquired:
                    self._active_vision += 1
            else:
                self._pending_voice = max(0, self._pending_voice - 1)
                if acquired:
                    self._active_voice += 1

        if not acquired:
            with self._lock:
                self._rejected_queue += 1
            raise ResourceLimitError(
                f"{modality.upper()}_BUSY",
                f"Another {modality} inference task is already running on CPU.",
                status_code=429,
            )

        return self.create_token(modality)

    def release_slot(self, token: CancellationToken) -> None:
        self.release_token(token.job_id)
        with self._lock:
            if token.modality == "vision":
                self._active_vision = max(0, self._active_vision - 1)
                self._vision_sem.release()
            elif token.modality == "voice":
                self._active_voice = max(0, self._active_voice - 1)
                self._voice_sem.release()

    def get_status(self) -> Dict[str, Any]:
        snap = self.memory_provider()
        with self._lock:
            return {
                "hardware_profile": "Intel Core i7-1185G7 / 16 GB RAM (CPU-only tuned)",
                "default_max_image_dim": self.default_max_image_dim,
                "min_frame_interval_ms": self.min_frame_interval_ms,
                "target_camera_sample_hz": round(1000.0 / self.min_frame_interval_ms, 2),
                "min_free_ram_mb": self.min_free_ram_mb,
                "available_ram_mb": round(snap.available_mb, 1),
                "limits": {
                    "max_concurrent_vision": self.max_concurrent_vision,
                    "max_concurrent_voice": self.max_concurrent_voice,
                    "max_pending_vision": self.max_pending_vision,
                    "max_pending_voice": self.max_pending_voice,
                },
                "active": {
                    "vision": self._active_vision,
                    "voice": self._active_voice,
                    "pending_vision": self._pending_vision,
                    "pending_voice": self._pending_voice,
                    "tracked_jobs": len(self._tokens),
                },
                "counters": {
                    "dropped_frames": self._dropped_frames,
                    "rejected_queue": self._rejected_queue,
                    "cancelled_jobs": self._cancelled_jobs,
                },
                "benchmark_note": "No 60 FPS vision inference claim; real throughput depends on installed local models.",
            }
