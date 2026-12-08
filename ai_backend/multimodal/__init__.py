"""JARVIS Phase 14 Local-First Multimodal Intelligence Subsystem."""

from .coordinator import MultimodalCoordinator
from .model_registry import MultimodalModelEntry, MultimodalModelRegistry
from .performance import (
    CancellationToken,
    MultimodalResourceController,
    OperationCancelledError,
    ResourceLimitError,
)
from .privacy import (
    MediaPrivacyGuard,
    MediaValidationError,
    MultimodalPermissionError,
    TempMediaManager,
    decode_base64_payload,
    detect_sensitive_text,
    validate_audio_bytes,
    validate_image_bytes,
)
from .vision_engine import LocalVisionEngine
from .voice_engine import LocalVoiceEngine, analyze_wav_pcm_energy, split_speech_chunks

__all__ = [
    "CancellationToken",
    "LocalVisionEngine",
    "LocalVoiceEngine",
    "MediaPrivacyGuard",
    "MediaValidationError",
    "MultimodalCoordinator",
    "MultimodalModelEntry",
    "MultimodalModelRegistry",
    "MultimodalPermissionError",
    "MultimodalResourceController",
    "OperationCancelledError",
    "ResourceLimitError",
    "TempMediaManager",
    "analyze_wav_pcm_energy",
    "decode_base64_payload",
    "detect_sensitive_text",
    "split_speech_chunks",
    "validate_audio_bytes",
    "validate_image_bytes",
]
