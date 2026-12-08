"""Phase 14 Local Multimodal Model Capability Registry.

Honest capability discovery across STT, TTS, OCR, VLM, object detection, and
wake-word engines.
- ZERO automatic model downloads.
- NEVER labels a model as ``ready: True`` until a real inference health check
  has succeeded.
"""

from __future__ import annotations

import importlib.util
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


@dataclass
class MultimodalModelEntry:
    model_id: str
    name: str
    model_type: str  # stt | tts | ocr | vision_vlm | object_detection | wake_word
    runtime: str
    installed: bool
    hardware_compatibility: str
    loading_status: str  # not_installed | installed_unloaded | loaded | error
    availability: str  # unavailable | installed_unverified | verified_ready
    inference_health_status: str = "untested"  # untested | passed | failed | unavailable
    last_health_check_at: Optional[float] = None
    last_health_error: Optional[str] = None
    model_path: Optional[str] = None
    notes: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        """Strictly False until installed AND a real inference health check passed."""
        return (
            self.installed
            and self.inference_health_status == "passed"
            and self.availability == "verified_ready"
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id,
            "name": self.name,
            "model_type": self.model_type,
            "runtime": self.runtime,
            "installed": self.installed,
            "hardware_compatibility": self.hardware_compatibility,
            "loading_status": self.loading_status,
            "availability": self.availability,
            "inference_health_status": self.inference_health_status,
            "ready": self.ready,
            "last_health_check_at": self.last_health_check_at,
            "last_health_error": self.last_health_error,
            "model_path": self.model_path,
            "notes": self.notes,
        }


def _module_exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


class MultimodalModelRegistry:
    """Discovers and tracks local multimodal runtimes & weights honestly."""

    def __init__(self, models_dir: Path) -> None:
        self.models_dir = Path(models_dir)
        self._entries: Dict[str, MultimodalModelEntry] = {}
        self.refresh()

    def _find_files(self, subdir: str, suffixes: tuple[str, ...]) -> List[Path]:
        root = self.models_dir / subdir if subdir else self.models_dir
        if not root.exists() or not root.is_dir():
            return []
        found: List[Path] = []
        for child in sorted(root.iterdir()):
            if child.is_file() and child.name.lower().endswith(suffixes):
                found.append(child)
        return found

    def refresh(self) -> List[Dict[str, Any]]:
        prev = dict(self._entries)
        discovered: Dict[str, MultimodalModelEntry] = {}

        # 1. Local STT (faster-whisper / whisper.cpp)
        has_fw = _module_exists("faster_whisper")
        whisper_cli = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
        stt_files = self._find_files("stt", (".bin", ".gguf", ".onnx"))
        stt_installed = bool((has_fw or whisper_cli) and stt_files)
        discovered["local-stt-whisper"] = MultimodalModelEntry(
            model_id="local-stt-whisper",
            name="Whisper Local STT (tiny/base/small int8)",
            model_type="stt",
            runtime="faster-whisper" if has_fw else ("whisper.cpp" if whisper_cli else "not_installed"),
            installed=stt_installed,
            hardware_compatibility="Intel i7-1185G7 CPU-only compatible (int8 recommended, ~150-500 MB RAM)",
            loading_status="installed_unloaded" if stt_installed else "not_installed",
            availability="installed_unverified" if stt_installed else "unavailable",
            inference_health_status="untested" if stt_installed else "unavailable",
            model_path=str(stt_files[0]) if stt_files else None,
            notes="Place user-approved Whisper weights in ai_backend/models/stt/ (no auto-download).",
        )

        # 2. Local TTS (piper / pyttsx3)
        piper_cli = shutil.which("piper")
        has_pyttsx3 = _module_exists("pyttsx3")
        tts_files = self._find_files("tts", (".onnx",))
        tts_installed = bool((piper_cli and tts_files) or has_pyttsx3)
        discovered["local-tts-piper"] = MultimodalModelEntry(
            model_id="local-tts-piper",
            name="Piper / OS Local TTS",
            model_type="tts",
            runtime="piper" if piper_cli else ("pyttsx3" if has_pyttsx3 else "not_installed"),
            installed=tts_installed,
            hardware_compatibility="Intel i7-1185G7 CPU-only compatible (~80-200 MB RAM)",
            loading_status="installed_unloaded" if tts_installed else "not_installed",
            availability="installed_unverified" if tts_installed else "unavailable",
            inference_health_status="untested" if tts_installed else "unavailable",
            model_path=str(tts_files[0]) if tts_files else None,
            notes="Place Piper .onnx voice in ai_backend/models/tts/ or install pyttsx3.",
        )

        # 3. Local OCR (Tesseract / RapidOCR)
        tesseract_cli = shutil.which("tesseract")
        has_pytesseract = _module_exists("pytesseract")
        has_rapidocr = _module_exists("rapidocr_onnxruntime")
        ocr_installed = bool(tesseract_cli or has_rapidocr)
        discovered["local-ocr-tesseract"] = MultimodalModelEntry(
            model_id="local-ocr-tesseract",
            name="Local OCR Engine (Tesseract / RapidOCR)",
            model_type="ocr",
            runtime="rapidocr" if has_rapidocr else ("tesseract" if tesseract_cli else "not_installed"),
            installed=ocr_installed,
            hardware_compatibility="Intel i7-1185G7 CPU-only compatible (~100-350 MB RAM)",
            loading_status="installed_unloaded" if ocr_installed else "not_installed",
            availability="installed_unverified" if ocr_installed else "unavailable",
            inference_health_status="untested" if ocr_installed else "unavailable",
            model_path=tesseract_cli or None,
            notes=(
                "pytesseract detected." if has_pytesseract else "Install Tesseract OCR or rapidocr-onnxruntime for offline text extraction."
            ),
        )

        # 4. Local Vision-Language Model (llama.cpp mmproj + VLM GGUF)
        has_llama = _module_exists("llama_cpp")
        mmproj_files = [
            p for p in self._find_files("vision", (".gguf",)) + self._find_files("", (".gguf",))
            if "mmproj" in p.name.lower() or "llava" in p.name.lower() or "vl" in p.name.lower()
        ]
        vlm_installed = bool(has_llama and mmproj_files)
        discovered["local-vlm-llamacpp"] = MultimodalModelEntry(
            model_id="local-vlm-llamacpp",
            name="Local Vision-Language Model (GGUF + mmproj)",
            model_type="vision_vlm",
            runtime="llama-cpp-python" if has_llama else "not_installed",
            installed=vlm_installed,
            hardware_compatibility="Intel i7-1185G7 16 GB RAM: use 2B-4B Q4_K_M VLM (e.g. Qwen2-VL-2B / SmolVLM)",
            loading_status="installed_unloaded" if vlm_installed else "not_installed",
            availability="installed_unverified" if vlm_installed else "unavailable",
            inference_health_status="untested" if vlm_installed else "unavailable",
            model_path=str(mmproj_files[0]) if mmproj_files else None,
            notes="Requires both a vision GGUF and matching mmproj file in ai_backend/models/vision/.",
        )

        # 5. Local Object / Scene Detection (ONNX Runtime / OpenCV DNN)
        has_ort = _module_exists("onnxruntime")
        has_cv2 = _module_exists("cv2")
        det_files = self._find_files("vision", (".onnx",))
        det_installed = bool((has_ort or has_cv2) and det_files)
        discovered["local-detector-onnx"] = MultimodalModelEntry(
            model_id="local-detector-onnx",
            name="Local Object Detector (ONNX / OpenCV DNN)",
            model_type="object_detection",
            runtime="onnxruntime" if has_ort else ("opencv-dnn" if has_cv2 else "not_installed"),
            installed=det_installed,
            hardware_compatibility="Intel i7-1185G7 CPU-only compatible (YOLOv8n/MobileNet int8)",
            loading_status="installed_unloaded" if det_installed else "not_installed",
            availability="installed_unverified" if det_installed else "unavailable",
            inference_health_status="untested" if det_installed else "unavailable",
            model_path=str(det_files[0]) if det_files else None,
            notes="Optional local object detector; does not substitute for full VLM reasoning.",
        )

        # 6. Local Wake-Word (openwakeword / vosk)
        has_oww = _module_exists("openwakeword")
        has_vosk = _module_exists("vosk")
        ww_installed = bool(has_oww or has_vosk)
        discovered["local-wakeword"] = MultimodalModelEntry(
            model_id="local-wakeword",
            name="Local Wake-Word Detector (openWakeWord / Vosk)",
            model_type="wake_word",
            runtime="openwakeword" if has_oww else ("vosk" if has_vosk else "not_installed"),
            installed=ww_installed,
            hardware_compatibility="Intel i7-1185G7 CPU-only compatible (<100 MB RAM)",
            loading_status="installed_unloaded" if ww_installed else "not_installed",
            availability="installed_unverified" if ww_installed else "unavailable",
            inference_health_status="untested" if ww_installed else "unavailable",
            notes="Explicit opt-in only; disabled by default to prevent background listening.",
        )

        # Preserve prior verified health check states if still installed.
        for mid, entry in discovered.items():
            old = prev.get(mid)
            if old and entry.installed and old.installed and old.inference_health_status in ("passed", "failed"):
                entry.inference_health_status = old.inference_health_status
                entry.last_health_check_at = old.last_health_check_at
                entry.last_health_error = old.last_health_error
                if old.inference_health_status == "passed":
                    entry.availability = "verified_ready"
                    entry.loading_status = "loaded"

        self._entries = discovered
        return self.list_models()

    def register_model(self, entry: MultimodalModelEntry) -> None:
        """Register a custom or injected local model entry (still unverified until health check)."""
        self._entries[entry.model_id] = entry

    def get_model(self, model_id: str) -> Optional[MultimodalModelEntry]:
        return self._entries.get(model_id)

    def list_models(self) -> List[Dict[str, Any]]:
        return [e.to_dict() for e in self._entries.values()]

    def run_inference_health_check(
        self,
        model_id: str,
        *,
        probe_fn: Optional[Callable[[MultimodalModelEntry], bool]] = None,
    ) -> Dict[str, Any]:
        """Run or record an actual inference health check before marking a model ready."""
        entry = self._entries.get(model_id)
        if entry is None:
            raise KeyError(f"Unknown multimodal model '{model_id}'.")

        now = time.time()
        entry.last_health_check_at = now

        if not entry.installed:
            entry.inference_health_status = "unavailable"
            entry.availability = "unavailable"
            entry.loading_status = "not_installed"
            entry.last_health_error = (
                f"Model '{model_id}' is not installed locally. Auto-download is disabled."
            )
            return entry.to_dict()

        if probe_fn is None:
            entry.inference_health_status = "failed"
            entry.availability = "installed_unverified"
            entry.last_health_error = (
                "No live local runtime inference probe attached; model remains unverified."
            )
            return entry.to_dict()

        try:
            ok = bool(probe_fn(entry))
            if ok:
                entry.inference_health_status = "passed"
                entry.availability = "verified_ready"
                entry.loading_status = "loaded"
                entry.last_health_error = None
            else:
                entry.inference_health_status = "failed"
                entry.availability = "installed_unverified"
                entry.loading_status = "error"
                entry.last_health_error = "Inference health check returned False."
        except Exception as exc:
            entry.inference_health_status = "failed"
            entry.availability = "installed_unverified"
            entry.loading_status = "error"
            entry.last_health_error = str(exc)

        return entry.to_dict()

    def get_summary(self) -> Dict[str, Any]:
        entries = list(self._entries.values())
        return {
            "total_models": len(entries),
            "installed_count": sum(1 for e in entries if e.installed),
            "verified_ready_count": sum(1 for e in entries if e.ready),
            "auto_download_enabled": False,
            "cloud_fallback_used": False,
            "models": [e.to_dict() for e in entries],
        }
