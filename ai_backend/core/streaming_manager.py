"""Concurrency-safe inference & streaming manager with timeout and latency metrics."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional

from ..runtime.base import LocalAIBackendError


class ConcurrencyLimitError(LocalAIBackendError):
    code = "CONCURRENCY_LIMIT_EXCEEDED"
    status_code = 429


class InferenceTimeoutError(LocalAIBackendError):
    code = "INFERENCE_TIMEOUT"
    status_code = 504


@dataclass
class StreamMetrics:
    request_id: str
    started_at: float = field(default_factory=time.perf_counter)
    first_token_at: Optional[float] = None
    finished_at: Optional[float] = None
    token_chunks: int = 0
    cancelled: bool = False
    timed_out: bool = False

    def mark_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = time.perf_counter()
        self.token_chunks += 1

    def mark_done(self) -> None:
        self.finished_at = time.perf_counter()

    def to_summary(self) -> Dict[str, Any]:
        end = self.finished_at or time.perf_counter()
        total_ms = round((end - self.started_at) * 1000.0, 1)
        ttft_ms = (
            round((self.first_token_at - self.started_at) * 1000.0, 1)
            if self.first_token_at is not None
            else None
        )
        tps = round(self.token_chunks / (total_ms / 1000.0), 2) if total_ms > 0 and self.token_chunks > 0 else None
        return {
            "request_id": self.request_id,
            "first_token_latency_ms": ttft_ms,
            "duration_ms": total_ms,
            "token_chunks": self.token_chunks,
            "tokens_per_second": tps,
            "cancelled": self.cancelled,
            "timed_out": self.timed_out,
        }


class StreamingManager:
    """Bounds concurrent CPU inferences to protect RAM/CPU on laptops."""

    def __init__(self, max_concurrent: int = 1, default_timeout_sec: float = 120.0) -> None:
        self.max_concurrent = max(1, int(max_concurrent))
        self.default_timeout_sec = max(1.0, float(default_timeout_sec))
        self._sem = threading.BoundedSemaphore(self.max_concurrent)
        self._lock = threading.RLock()
        self._active: Dict[str, threading.Event] = {}
        self._last_metrics: Optional[Dict[str, Any]] = None
        self._total_requests: int = 0
        self._rejected_concurrent: int = 0

    def acquire_slot(self, *, request_id: Optional[str] = None) -> tuple[str, threading.Event, StreamMetrics]:
        acquired = self._sem.acquire(blocking=False)
        if not acquired:
            with self._lock:
                self._rejected_concurrent += 1
            raise ConcurrencyLimitError(
                f"Local CPU inference is busy (max_concurrent={self.max_concurrent}). "
                "Wait for the active generation to finish or cancel it.",
                details={"max_concurrent": self.max_concurrent, "active_count": self.active_count()},
            )
        rid = request_id or f"req-{uuid.uuid4().hex[:10]}"
        cancel_ev = threading.Event()
        metrics = StreamMetrics(request_id=rid)
        with self._lock:
            self._active[rid] = cancel_ev
            self._total_requests += 1
        return rid, cancel_ev, metrics

    def release_slot(self, request_id: str, metrics: Optional[StreamMetrics] = None) -> None:
        with self._lock:
            self._active.pop(request_id, None)
            if metrics is not None:
                metrics.mark_done()
                self._last_metrics = metrics.to_summary()
        try:
            self._sem.release()
        except ValueError:
            pass

    def cancel_request(self, request_id: str) -> bool:
        with self._lock:
            ev = self._active.get(request_id)
            if ev is not None:
                ev.set()
                return True
        return False

    def cancel_all(self) -> int:
        with self._lock:
            for ev in self._active.values():
                ev.set()
            return len(self._active)

    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "max_concurrent": self.max_concurrent,
                "active_requests": len(self._active),
                "total_requests": self._total_requests,
                "rejected_concurrent": self._rejected_concurrent,
                "default_timeout_sec": self.default_timeout_sec,
                "last_metrics": dict(self._last_metrics) if self._last_metrics else None,
            }
