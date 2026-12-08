"""Phase 14 Local Computer Vision Engine.

Supports:
- Image upload inspection
- Screenshot analysis (with explicit permission)
- Camera frame processing (with explicit permission + frame sampling)
- Image metadata inspection (explicitly labeled ``metadata_only``)
- Local OCR (Tesseract CLI with shell=False or pluggable local backend)
- Local object/scene detection (pluggable local detector)
- Local Vision-Language Model visual question answering (pluggable local VLM)

NEVER pretends an image was analyzed when processing failed, and NEVER claims
advanced visual understanding from metadata or object detection alone.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .model_registry import MultimodalModelRegistry
from .performance import CancellationToken, MultimodalResourceController, OperationCancelledError
from .privacy import (
    MediaPrivacyGuard,
    MultimodalPermissionError,
    decode_base64_payload,
    detect_sensitive_text,
    validate_image_bytes,
)

OCRBackendFn = Callable[[Path, CancellationToken], Dict[str, Any]]
DetectorBackendFn = Callable[[Path, CancellationToken], Dict[str, Any]]
VLMBackendFn = Callable[[Path, str, int, CancellationToken], Dict[str, Any]]

IMAGE_SOURCES = ("upload", "screenshot", "camera_frame")
VISION_MODES = ("auto", "metadata", "ocr", "detect", "vqa")


def _default_tesseract_ocr(image_path: Path, token: CancellationToken) -> Dict[str, Any]:
    """Run local tesseract CLI strictly without shell=True when installed."""
    exe = shutil.which("tesseract")
    if not exe:
        raise FileNotFoundError("tesseract executable is not installed.")
    token.raise_if_cancelled()
    proc = subprocess.run(
        [exe, str(image_path), "stdout", "--oem", "1"],
        capture_output=True,
        text=True,
        timeout=30,
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"tesseract exited with code {proc.returncode}")
    return {
        "text": (proc.stdout or "").strip(),
        "runtime": "tesseract_cli",
        "model_id": "local-ocr-tesseract",
    }


class LocalVisionEngine:
    """Modular, CPU-friendly local computer vision pipeline."""

    def __init__(
        self,
        *,
        privacy: MediaPrivacyGuard,
        resources: MultimodalResourceController,
        registry: MultimodalModelRegistry,
        ocr_backend: Optional[OCRBackendFn] = None,
        detector_backend: Optional[DetectorBackendFn] = None,
        vlm_backend: Optional[VLMBackendFn] = None,
        auto_detect_tesseract: bool = True,
    ) -> None:
        self.privacy = privacy
        self.resources = resources
        self.registry = registry
        self._ocr_backend = ocr_backend
        if self._ocr_backend is None and auto_detect_tesseract and shutil.which("tesseract"):
            self._ocr_backend = _default_tesseract_ocr
        self._detector_backend = detector_backend
        self._vlm_backend = vlm_backend
        self._last_status: str = "IDLE"
        self._last_error: Optional[str] = None

    def analyze(
        self,
        *,
        image_base64: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        source: str = "upload",
        mode: str = "auto",
        question: str = "",
        max_resolution: Optional[int] = None,
        keep_temp: bool = False,
        respect_frame_sampling: bool = True,
    ) -> Dict[str, Any]:
        """Validate, process, and clean up a local image with honest capability reporting."""
        if source not in IMAGE_SOURCES:
            raise ValueError(f"Unsupported image source '{source}'. Valid: {list(IMAGE_SOURCES)}")
        if mode not in VISION_MODES:
            raise ValueError(f"Unsupported vision mode '{mode}'. Valid: {list(VISION_MODES)}")

        # Explicit permission gates for camera frames & screenshots.
        if source == "camera_frame":
            try:
                self.privacy.require_permission("camera", "analyzing a camera frame")
            except MultimodalPermissionError as exc:
                self._last_status = "ERROR"
                self._last_error = exc.message
                return {
                    "ok": False,
                    "analyzed": False,
                    "error_code": exc.code,
                    "error": exc.message,
                    "source": source,
                    "local_only": True,
                    "cloud_fallback_used": False,
                }
            if respect_frame_sampling and not self.resources.should_sample_camera_frame():
                return {
                    "ok": True,
                    "analyzed": False,
                    "skipped_frame_sampling": True,
                    "source": source,
                    "capability_level": "skipped_throttled",
                    "note": (
                        f"Frame skipped by CPU sampler (min interval "
                        f"{self.resources.min_frame_interval_ms:.0f} ms)."
                    ),
                    "local_only": True,
                    "cloud_fallback_used": False,
                }
        elif source == "screenshot":
            try:
                self.privacy.require_permission("screenshot", "analyzing a screenshot")
            except MultimodalPermissionError as exc:
                self._last_status = "ERROR"
                self._last_error = exc.message
                return {
                    "ok": False,
                    "analyzed": False,
                    "error_code": exc.code,
                    "error": exc.message,
                    "source": source,
                    "local_only": True,
                    "cloud_fallback_used": False,
                }

        raw = image_bytes if image_bytes is not None else decode_base64_payload(
            image_base64 or "", max_bytes=10 * 1024 * 1024
        )
        validated = validate_image_bytes(raw)
        target_res = self.resources.clamp_image_resolution(max_resolution)
        self.resources.check_ram_headroom()

        token = self.resources.acquire_slot("vision")
        media_id: Optional[str] = None
        started = time.perf_counter()
        self._last_status = "ANALYZING"
        self._last_error = None

        try:
            if source == "camera_frame":
                self.privacy.set_recording_indicator("camera", True)

            token.raise_if_cancelled()
            media_id, tmp_path = self.privacy.temp_manager.write_ephemeral(raw, validated.fmt)

            metadata = validated.metadata_dict()
            metadata["target_max_resolution"] = target_res
            metadata["downscale_recommended"] = max(validated.width, validated.height) > target_res

            ocr_text = ""
            ocr_runtime: Optional[str] = None
            ocr_error: Optional[str] = None
            detections: List[Dict[str, Any]] = []
            scene_labels: List[str] = []
            detector_error: Optional[str] = None
            vlm_answer: Optional[str] = None
            vlm_runtime: Optional[str] = None
            vlm_model_id: Optional[str] = None
            vlm_error: Optional[str] = None
            generated_by_local_model = False

            # Run OCR if requested or in auto mode.
            if mode in ("auto", "ocr"):
                if self._ocr_backend is not None:
                    token.raise_if_cancelled()
                    try:
                        ocr_out = self._ocr_backend(tmp_path, token)
                        ocr_text = str(ocr_out.get("text", "")).strip()
                        ocr_runtime = str(ocr_out.get("runtime", "local_ocr"))
                    except OperationCancelledError:
                        raise
                    except Exception as exc:
                        ocr_error = str(exc)
                        if mode == "ocr":
                            self._last_status = "ERROR"
                            self._last_error = ocr_error
                            return {
                                "ok": False,
                                "analyzed": False,
                                "error_code": "OCR_INFERENCE_FAILED",
                                "error": ocr_error,
                                "metadata": metadata,
                                "source": source,
                                "local_only": True,
                                "cloud_fallback_used": False,
                            }
                elif mode == "ocr":
                    return {
                        "ok": False,
                        "analyzed": False,
                        "error_code": "OCR_MODEL_UNAVAILABLE",
                        "error": "No local OCR runtime is installed (install Tesseract OCR or rapidocr-onnxruntime).",
                        "metadata": metadata,
                        "source": source,
                        "local_only": True,
                        "cloud_fallback_used": False,
                    }

            # Run object/scene detector if requested or in auto mode.
            if mode in ("auto", "detect"):
                if self._detector_backend is not None:
                    token.raise_if_cancelled()
                    try:
                        det_out = self._detector_backend(tmp_path, token)
                        detections = list(det_out.get("objects", []))
                        scene_labels = list(det_out.get("scenes", []))
                    except OperationCancelledError:
                        raise
                    except Exception as exc:
                        detector_error = str(exc)
                        if mode == "detect":
                            self._last_status = "ERROR"
                            self._last_error = detector_error
                            return {
                                "ok": False,
                                "analyzed": False,
                                "error_code": "DETECTOR_INFERENCE_FAILED",
                                "error": detector_error,
                                "metadata": metadata,
                                "source": source,
                                "local_only": True,
                                "cloud_fallback_used": False,
                            }
                elif mode == "detect":
                    return {
                        "ok": False,
                        "analyzed": False,
                        "error_code": "DETECTOR_MODEL_UNAVAILABLE",
                        "error": "No local object detection model is installed in ai_backend/models/vision/.",
                        "metadata": metadata,
                        "source": source,
                        "local_only": True,
                        "cloud_fallback_used": False,
                    }

            # Run VLM if requested or in auto mode when available.
            if mode in ("auto", "vqa"):
                if self._vlm_backend is not None:
                    token.raise_if_cancelled()
                    try:
                        prompt = question.strip() or "Describe what is clearly visible in this image."
                        vlm_out = self._vlm_backend(tmp_path, prompt, target_res, token)
                        vlm_answer = str(vlm_out.get("answer", "")).strip()
                        vlm_runtime = str(vlm_out.get("runtime", "local_vlm"))
                        vlm_model_id = str(vlm_out.get("model_id", "local-vlm-llamacpp"))
                        generated_by_local_model = True
                    except OperationCancelledError:
                        raise
                    except Exception as exc:
                        vlm_error = str(exc)
                        self._last_status = "ERROR"
                        self._last_error = vlm_error
                        return {
                            "ok": False,
                            "analyzed": False,
                            "error_code": "VISION_INFERENCE_FAILED",
                            "error": f"Local vision model inference failed: {vlm_error}",
                            "metadata": metadata,
                            "source": source,
                            "local_only": True,
                            "cloud_fallback_used": False,
                            "generated_by_local_model": False,
                        }
                elif mode == "vqa":
                    self._last_status = "IDLE"
                    return {
                        "ok": False,
                        "analyzed": False,
                        "error_code": "VISION_MODEL_UNAVAILABLE",
                        "error": (
                            "No local vision-language model (GGUF + mmproj) is installed. "
                            "Cannot perform visual question answering without a local VLM."
                        ),
                        "metadata": metadata,
                        "source": source,
                        "local_only": True,
                        "cloud_fallback_used": False,
                        "generated_by_local_model": False,
                    }

            # Sensitive document & secret redaction on extracted OCR text.
            sensitive_flag, sensitive_reasons, safe_ocr_text = detect_sensitive_text(ocr_text)

            # Determine honest capability level — NEVER overclaim visual understanding.
            if vlm_answer is not None:
                capability_level = "local_vlm"
                limitation_note = None
            elif ocr_runtime and detections:
                capability_level = "ocr_and_detection"
                limitation_note = (
                    "Derived from local OCR and object detection only — no vision-language model ran."
                )
            elif ocr_runtime:
                capability_level = "ocr_only"
                limitation_note = (
                    "Derived from local OCR text extraction only — visual scene layout was not interpreted by a VLM."
                )
            elif detections or scene_labels:
                capability_level = "object_detection_only"
                limitation_note = (
                    "Derived from local object/scene labels only — detailed visual understanding requires a VLM."
                )
            else:
                capability_level = "metadata_only"
                limitation_note = (
                    "Only image file metadata (format, dimensions, size) was inspected. "
                    "No local vision-language, OCR, or object detection model is installed; "
                    "JARVIS cannot claim to see the contents of this image."
                )

            self._last_status = "IDLE"
            return {
                "ok": True,
                "analyzed": True,
                "source": source,
                "mode": mode,
                "capability_level": capability_level,
                "visual_understanding_available": vlm_answer is not None,
                "limitation_note": limitation_note,
                "metadata": metadata,
                "ocr": {
                    "available": self._ocr_backend is not None,
                    "runtime": ocr_runtime,
                    "text": safe_ocr_text,
                    "error": ocr_error,
                },
                "detection": {
                    "available": self._detector_backend is not None,
                    "objects": detections,
                    "scenes": scene_labels,
                    "error": detector_error,
                },
                "vlm": {
                    "available": self._vlm_backend is not None,
                    "runtime": vlm_runtime,
                    "model_id": vlm_model_id,
                    "answer": vlm_answer,
                    "error": vlm_error,
                },
                "privacy": {
                    "sensitive_content_detected": sensitive_flag,
                    "sensitive_reasons": sensitive_reasons,
                    "allow_auto_memory_save": not sensitive_flag,
                    "temp_cleaned": not keep_temp,
                    "media_id": media_id if keep_temp else None,
                },
                "generated_by_local_model": generated_by_local_model,
                "local_only": True,
                "cloud_fallback_used": False,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
        except OperationCancelledError as exc:
            self._last_status = "IDLE"
            return {
                "ok": False,
                "analyzed": False,
                "cancelled": True,
                "error_code": "VISION_CANCELLED",
                "error": str(exc),
                "source": source,
                "local_only": True,
                "cloud_fallback_used": False,
            }
        finally:
            if media_id and not keep_temp:
                self.privacy.temp_manager.cleanup_item(media_id)
            if source == "camera_frame":
                self.privacy.set_recording_indicator("camera", False)
            self.resources.release_slot(token)

    def get_status(self) -> Dict[str, Any]:
        return {
            "status": self._last_status,
            "last_error": self._last_error,
            "ocr_available": self._ocr_backend is not None,
            "detector_available": self._detector_backend is not None,
            "vlm_available": self._vlm_backend is not None,
            "camera_permission": self.privacy.is_granted("camera"),
            "screenshot_permission": self.privacy.is_granted("screenshot"),
            "local_only": True,
            "cloud_fallback_used": False,
        }
