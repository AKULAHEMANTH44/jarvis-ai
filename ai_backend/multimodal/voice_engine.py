"""Phase 14 Local Voice Intelligence Engine (STT, TTS, streaming speech, wake-word, interruption).

- 100% local-first: zero mandatory external speech APIs, zero cloud fallback.
- Enforces explicit microphone permission before accepting voice capture.
- Wake-word requires explicit opt-in activation.
- Supports pure-Python WAV PCM RMS noise/silence estimation.
- Supports clean interruption and cancellation.
"""

from __future__ import annotations

import math
import re
import struct
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from .model_registry import MultimodalModelRegistry
from .performance import CancellationToken, MultimodalResourceController, OperationCancelledError
from .privacy import (
    MediaPrivacyGuard,
    MultimodalPermissionError,
    decode_base64_payload,
    validate_audio_bytes,
)

VOICE_STATES = ("IDLE", "LISTENING", "PROCESSING", "SPEAKING", "CANCELLED", "ERROR")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

STTBackendFn = Callable[[bytes, str, Optional[str], CancellationToken], Dict[str, Any]]
TTSBackendFn = Callable[[str, Optional[str], CancellationToken], Dict[str, Any]]


def analyze_wav_pcm_energy(raw_wav: bytes, *, silence_threshold_rms: float = 0.01) -> Dict[str, Any]:
    """Pure-Python 16-bit PCM WAV RMS energy check for basic noise/silence gating."""
    if len(raw_wav) < 46 or raw_wav[:4] != b"RIFF" or raw_wav[8:12] != b"WAVE":
        return {"analyzed": False, "is_silence": False, "rms": None, "noise_floor_note": "Non-WAV format"}

    bits_per_sample = struct.unpack("<H", raw_wav[34:36])[0]
    if bits_per_sample != 16:
        return {
            "analyzed": False,
            "is_silence": False,
            "rms": None,
            "noise_floor_note": f"Unsupported PCM bit depth ({bits_per_sample})",
        }

    pcm = raw_wav[44:]
    sample_count = len(pcm) // 2
    if sample_count == 0:
        return {"analyzed": True, "is_silence": True, "rms": 0.0, "noise_floor_note": "Empty PCM buffer"}

    # Subsample deterministically on long buffers to stay fast on CPU.
    step = max(1, sample_count // 4000)
    sum_sq = 0.0
    counted = 0
    for i in range(0, sample_count * 2 - 1, step * 2):
        sample = struct.unpack_from("<h", pcm, i)[0] / 32768.0
        sum_sq += sample * sample
        counted += 1
    rms = math.sqrt(sum_sq / max(1, counted))
    return {
        "analyzed": True,
        "is_silence": rms < silence_threshold_rms,
        "rms": round(rms, 5),
        "threshold": silence_threshold_rms,
    }


def split_speech_chunks(text: str, *, max_chunk_chars: int = 180) -> List[str]:
    """Split assistant response into natural sentence chunks for streaming TTS."""
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return []
    sentences = _SENTENCE_SPLIT_RE.split(clean)
    chunks: List[str] = []
    for sent in sentences:
        s = sent.strip()
        if not s:
            continue
        while len(s) > max_chunk_chars:
            cut = s.rfind(" ", 0, max_chunk_chars)
            if cut < 30:
                cut = max_chunk_chars
            chunks.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            chunks.append(s)
    return chunks


class LocalVoiceEngine:
    """Manages local speech-to-text, text-to-speech, wake-word, and voice lifecycle."""

    def __init__(
        self,
        *,
        privacy: MediaPrivacyGuard,
        resources: MultimodalResourceController,
        registry: MultimodalModelRegistry,
        stt_backend: Optional[STTBackendFn] = None,
        tts_backend: Optional[TTSBackendFn] = None,
        wake_word: str = "jarvis",
    ) -> None:
        self.privacy = privacy
        self.resources = resources
        self.registry = registry
        self._stt_backend = stt_backend
        self._tts_backend = tts_backend
        self.wake_word = wake_word.strip().lower() or "jarvis"
        self._lock = threading.Lock()
        self._state: str = "IDLE"
        self._last_error: Optional[str] = None
        self._epoch: int = 0
        self._active_token: Optional[CancellationToken] = None
        self._last_activity_at: float = time.time()

    def _set_state(self, state: str, error: Optional[str] = None) -> None:
        with self._lock:
            self._state = state
            self._last_error = error
            self._last_activity_at = time.time()

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def detect_wake_word(self, transcript: str) -> Dict[str, Any]:
        """Check wake-word only when explicitly enabled via permission gate."""
        if not self.privacy.is_granted("wake_word"):
            return {
                "enabled": False,
                "detected": False,
                "wake_word": self.wake_word,
                "reason": "Wake-word requires explicit user activation.",
            }
        pattern = re.compile(rf"\b{re.escape(self.wake_word)}\b", re.IGNORECASE)
        match = pattern.search(transcript or "")
        stripped = pattern.sub("", transcript or "", count=1).strip(" ,:;-") if match else transcript
        return {
            "enabled": True,
            "detected": bool(match),
            "wake_word": self.wake_word,
            "command_after_wake": stripped,
        }

    def interrupt(self, reason: str = "Interrupted by user") -> Dict[str, Any]:
        """Immediately interrupt active listening/processing/speaking turn."""
        with self._lock:
            self._epoch += 1
            prev_state = self._state
            tok = self._active_token
            self._active_token = None
            self._state = "IDLE"
            self._last_error = None
            self._last_activity_at = time.time()
        cancelled = False
        if tok is not None:
            tok.cancel(reason)
            cancelled = True
        cancelled_count = self.resources.cancel_all(modality="voice", reason=reason)
        self.privacy.set_recording_indicator("microphone", False)
        return {
            "ok": True,
            "interrupted": True,
            "previous_state": prev_state,
            "state": "IDLE",
            "cancelled_active": cancelled or cancelled_count > 0,
            "epoch": self._epoch,
            "reason": reason,
        }

    def transcribe(
        self,
        *,
        audio_base64: Optional[str] = None,
        audio_bytes: Optional[bytes] = None,
        language: Optional[str] = "en",
        require_mic_permission: bool = True,
        noise_gate_rms: float = 0.005,
        keep_temp: bool = False,
    ) -> Dict[str, Any]:
        """Transcribe local audio bytes with explicit permission, noise gating, and cleanup."""
        if require_mic_permission:
            try:
                self.privacy.require_permission("microphone", "transcribing microphone speech")
            except MultimodalPermissionError as exc:
                self._set_state("ERROR", exc.message)
                return {
                    "ok": False,
                    "error_code": exc.code,
                    "error": exc.message,
                    "transcript": "",
                    "state": "ERROR",
                    "local_only": True,
                    "cloud_fallback_used": False,
                }

        raw = audio_bytes if audio_bytes is not None else decode_base64_payload(
            audio_base64 or "", max_bytes=15 * 1024 * 1024
        )
        validated = validate_audio_bytes(raw)
        energy = analyze_wav_pcm_energy(raw, silence_threshold_rms=noise_gate_rms)

        token = self.resources.acquire_slot("voice")
        media_id: Optional[str] = None
        started = time.perf_counter()
        try:
            with self._lock:
                self._active_token = token
                my_epoch = self._epoch
            if require_mic_permission:
                self.privacy.set_recording_indicator("microphone", True)
            self._set_state("PROCESSING")

            token.raise_if_cancelled()

            if energy.get("analyzed") and energy.get("is_silence"):
                self._set_state("IDLE")
                return {
                    "ok": True,
                    "transcript": "",
                    "is_silence": True,
                    "energy": energy,
                    "audio_metadata": validated.metadata_dict(),
                    "runtime": "noise_gate",
                    "generated_by_local_model": False,
                    "local_only": True,
                    "cloud_fallback_used": False,
                    "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
                }

            media_id, _tmp_path = self.privacy.temp_manager.write_ephemeral(raw, validated.fmt)

            if self._stt_backend is None:
                self._set_state("IDLE")
                return {
                    "ok": False,
                    "error_code": "STT_MODEL_UNAVAILABLE",
                    "error": (
                        "No local speech-to-text model is installed or loaded. "
                        "Place Whisper weights in ai_backend/models/stt/ (no cloud fallback used)."
                    ),
                    "transcript": "",
                    "audio_metadata": validated.metadata_dict(),
                    "energy": energy,
                    "local_only": True,
                    "cloud_fallback_used": False,
                    "generated_by_local_model": False,
                }

            result = self._stt_backend(raw, validated.fmt, language, token)
            token.raise_if_cancelled()
            with self._lock:
                if my_epoch != self._epoch:
                    raise OperationCancelledError("Voice transcription interrupted.")

            transcript = str(result.get("transcript", "")).strip()
            wake_info = self.detect_wake_word(transcript)
            self._set_state("IDLE")
            return {
                "ok": True,
                "transcript": transcript,
                "language": result.get("language", language),
                "confidence": result.get("confidence"),
                "runtime": result.get("runtime", "local_stt"),
                "model_id": result.get("model_id", "local-stt-whisper"),
                "wake_word": wake_info,
                "energy": energy,
                "audio_metadata": validated.metadata_dict(),
                "is_silence": False,
                "generated_by_local_model": True,
                "local_only": True,
                "cloud_fallback_used": False,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
        except OperationCancelledError as exc:
            self._set_state("IDLE")
            return {
                "ok": False,
                "cancelled": True,
                "error_code": "VOICE_CANCELLED",
                "error": str(exc),
                "transcript": "",
                "local_only": True,
                "cloud_fallback_used": False,
            }
        except Exception as exc:
            self._set_state("ERROR", str(exc))
            return {
                "ok": False,
                "error_code": "STT_INFERENCE_FAILED",
                "error": str(exc),
                "transcript": "",
                "local_only": True,
                "cloud_fallback_used": False,
            }
        finally:
            if media_id and not keep_temp:
                self.privacy.temp_manager.cleanup_item(media_id)
            self.privacy.set_recording_indicator("microphone", False)
            with self._lock:
                if self._active_token is token:
                    self._active_token = None
            self.resources.release_slot(token)

    def synthesize(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Synthesize natural local speech output or return honest unavailable status."""
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Speech synthesis text must not be empty.")
        if len(clean) > 4000:
            raise ValueError("Speech synthesis text exceeds 4000 characters.")

        chunks = split_speech_chunks(clean)
        token = self.resources.acquire_slot("voice")
        started = time.perf_counter()
        try:
            with self._lock:
                self._active_token = token
                my_epoch = self._epoch
            self._set_state("SPEAKING")
            token.raise_if_cancelled()

            if self._tts_backend is None:
                self._set_state("IDLE")
                return {
                    "ok": False,
                    "error_code": "TTS_MODEL_UNAVAILABLE",
                    "error": (
                        "No local Python TTS runtime is installed (piper / pyttsx3). "
                        "Browser local Web Speech synthesis may be used in the UI; no cloud API called."
                    ),
                    "chunks": chunks,
                    "local_only": True,
                    "cloud_fallback_used": False,
                    "generated_by_local_model": False,
                }

            res = self._tts_backend(clean, voice, token)
            token.raise_if_cancelled()
            with self._lock:
                if my_epoch != self._epoch:
                    raise OperationCancelledError("Speech synthesis interrupted.")

            self._set_state("IDLE")
            return {
                "ok": True,
                "text": clean,
                "chunks": chunks,
                "audio_base64": res.get("audio_base64"),
                "mime_type": res.get("mime_type", "audio/wav"),
                "runtime": res.get("runtime", "local_tts"),
                "model_id": res.get("model_id", "local-tts-piper"),
                "generated_by_local_model": True,
                "local_only": True,
                "cloud_fallback_used": False,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
        except OperationCancelledError as exc:
            self._set_state("IDLE")
            return {
                "ok": False,
                "cancelled": True,
                "error_code": "TTS_CANCELLED",
                "error": str(exc),
                "chunks": [],
                "local_only": True,
                "cloud_fallback_used": False,
            }
        except Exception as exc:
            self._set_state("ERROR", str(exc))
            return {
                "ok": False,
                "error_code": "TTS_INFERENCE_FAILED",
                "error": str(exc),
                "chunks": chunks,
                "local_only": True,
                "cloud_fallback_used": False,
            }
        finally:
            with self._lock:
                if self._active_token is token:
                    self._active_token = None
            self.resources.release_slot(token)

    def stream_speech_chunks(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Yield sentence-level speech chunks with cooperative interruption checks."""
        chunks = split_speech_chunks(text)
        with self._lock:
            start_epoch = self._epoch
        self._set_state("SPEAKING")
        try:
            for idx, chunk in enumerate(chunks):
                with self._lock:
                    if self._epoch != start_epoch:
                        yield {
                            "index": idx,
                            "total": len(chunks),
                            "text": chunk,
                            "cancelled": True,
                            "local_only": True,
                            "cloud_fallback_used": False,
                        }
                        return
                audio_b64 = None
                runtime = "text_chunks_only"
                if self._tts_backend is not None:
                    tok = self.resources.create_token("voice")
                    try:
                        out = self._tts_backend(chunk, voice, tok)
                        audio_b64 = out.get("audio_base64")
                        runtime = out.get("runtime", "local_tts")
                    finally:
                        self.resources.release_token(tok.job_id)
                yield {
                    "index": idx,
                    "total": len(chunks),
                    "text": chunk,
                    "audio_base64": audio_b64,
                    "runtime": runtime,
                    "cancelled": False,
                    "local_only": True,
                    "cloud_fallback_used": False,
                }
        finally:
            self._set_state("IDLE")

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "last_error": self._last_error,
                "epoch": self._epoch,
                "wake_word": self.wake_word,
                "wake_word_enabled": self.privacy.is_granted("wake_word"),
                "microphone_permission": self.privacy.is_granted("microphone"),
                "stt_backend_attached": self._stt_backend is not None,
                "tts_backend_attached": self._tts_backend is not None,
                "last_activity_at": self._last_activity_at,
                "local_only": True,
                "cloud_fallback_used": False,
            }
