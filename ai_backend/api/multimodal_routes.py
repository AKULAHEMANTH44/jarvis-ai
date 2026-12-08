"""Phase 14 FastAPI Multimodal Intelligence routes (local-first, authenticated loopback)."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..multimodal.coordinator import MultimodalCoordinator
from ..multimodal.performance import ResourceLimitError
from ..multimodal.privacy import MediaValidationError


class SetPermissionRequest(BaseModel):
    permission: str = Field(..., pattern=r"^(microphone|camera|screenshot|wake_word)$")
    granted: bool


class TranscribeRequest(BaseModel):
    audio_base64: str = Field(..., min_length=4, max_length=21_000_000)
    language: Optional[str] = Field(default="en", max_length=16)
    require_mic_permission: bool = True
    noise_gate_rms: float = Field(default=0.005, ge=0.0, le=0.5)


class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    voice: Optional[str] = Field(default=None, max_length=64)


class InterruptRequest(BaseModel):
    reason: str = Field(default="Interrupted by user", max_length=200)


class AnalyzeVisionRequest(BaseModel):
    image_base64: str = Field(..., min_length=8, max_length=14_500_000)
    source: str = Field(default="upload", pattern=r"^(upload|screenshot|camera_frame)$")
    mode: str = Field(default="auto", pattern=r"^(auto|metadata|ocr|detect|vqa)$")
    question: str = Field(default="", max_length=1000)
    max_resolution: Optional[int] = Field(default=None, ge=256, le=2048)
    respect_frame_sampling: bool = True


class MultimodalReasonRequest(BaseModel):
    question: str = Field(default="", max_length=2000)
    session_id: Optional[str] = Field(default=None, max_length=64)
    project_id: Optional[str] = Field(default=None, max_length=64)
    image_base64: Optional[str] = Field(default=None, max_length=14_500_000)
    image_source: str = Field(default="upload", pattern=r"^(upload|screenshot|camera_frame)$")
    vision_mode: str = Field(default="auto", pattern=r"^(auto|metadata|ocr|detect|vqa)$")
    max_resolution: Optional[int] = Field(default=None, ge=256, le=2048)
    audio_base64: Optional[str] = Field(default=None, max_length=21_000_000)
    require_mic_permission: bool = True
    speak_response: bool = False
    max_tokens: int = Field(default=384, ge=16, le=2048)
    temperature: float = Field(default=0.3, ge=0.0, le=1.5)


class CancelRequest(BaseModel):
    job_id: Optional[str] = Field(default=None, max_length=64)
    modality: Optional[str] = Field(default=None, pattern=r"^(vision|voice)$")
    reason: str = Field(default="Cancelled by user", max_length=200)


def create_multimodal_router(
    coordinator: MultimodalCoordinator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/ai/multimodal",
        tags=["local-ai-multimodal"],
        dependencies=[Depends(auth_dependency)],
    )

    @router.get("/status")
    def status() -> Dict[str, Any]:
        return coordinator.get_status()

    @router.get("/models")
    def list_models(refresh: bool = False) -> Dict[str, Any]:
        if refresh:
            coordinator.registry.refresh()
        return {"ok": True, **coordinator.registry.get_summary()}

    @router.post("/models/{model_id}/health-check")
    def health_check_model(model_id: str) -> Dict[str, Any]:
        try:
            entry = coordinator.registry.run_inference_health_check(model_id)
            return {"ok": True, "model": entry, "cloud_fallback_used": False}
        except KeyError as exc:
            raise HTTPException(
                status_code=404,
                detail={"code": "MULTIMODAL_MODEL_NOT_FOUND", "message": str(exc)},
            )

    @router.get("/permissions")
    def get_permissions() -> Dict[str, Any]:
        return {"ok": True, **coordinator.privacy.get_permissions_state()}

    @router.post("/permissions")
    def set_permission(payload: SetPermissionRequest) -> Dict[str, Any]:
        state = coordinator.privacy.set_permission(payload.permission, payload.granted)
        return {"ok": True, **state}

    @router.post("/voice/transcribe")
    def transcribe(payload: TranscribeRequest) -> Dict[str, Any]:
        try:
            return coordinator.voice.transcribe(
                audio_base64=payload.audio_base64,
                language=payload.language,
                require_mic_permission=payload.require_mic_permission,
                noise_gate_rms=payload.noise_gate_rms,
            )
        except MediaValidationError as exc:
            raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message})
        except ResourceLimitError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/voice/speak")
    def speak(payload: SpeakRequest) -> Dict[str, Any]:
        try:
            return coordinator.voice.synthesize(payload.text, voice=payload.voice)
        except ResourceLimitError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/voice/interrupt")
    def interrupt(payload: Optional[InterruptRequest] = None) -> Dict[str, Any]:
        reason = payload.reason if payload else "Interrupted by user"
        return coordinator.voice.interrupt(reason=reason)

    @router.post("/vision/analyze")
    def analyze_vision(payload: AnalyzeVisionRequest) -> Dict[str, Any]:
        try:
            return coordinator.vision.analyze(
                image_base64=payload.image_base64,
                source=payload.source,
                mode=payload.mode,
                question=payload.question,
                max_resolution=payload.max_resolution,
                respect_frame_sampling=payload.respect_frame_sampling,
            )
        except MediaValidationError as exc:
            raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message})
        except ResourceLimitError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/reason")
    def reason(payload: MultimodalReasonRequest) -> Dict[str, Any]:
        try:
            return coordinator.reason(
                question=payload.question,
                session_id=payload.session_id,
                project_id=payload.project_id,
                image_base64=payload.image_base64,
                image_source=payload.image_source,
                vision_mode=payload.vision_mode,
                max_resolution=payload.max_resolution,
                audio_base64=payload.audio_base64,
                require_mic_permission=payload.require_mic_permission,
                speak_response=payload.speak_response,
                max_tokens=payload.max_tokens,
                temperature=payload.temperature,
            )
        except MediaValidationError as exc:
            raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message})
        except ResourceLimitError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/cancel")
    def cancel(payload: Optional[CancelRequest] = None) -> Dict[str, Any]:
        if payload and payload.job_id:
            cancelled = coordinator.resources.cancel_job(payload.job_id, reason=payload.reason)
            return {"ok": True, "cancelled": cancelled, "job_id": payload.job_id}
        modality = payload.modality if payload else None
        reason = payload.reason if payload else "Cancelled by user"
        count = coordinator.resources.cancel_all(modality=modality, reason=reason)
        if modality in (None, "voice"):
            coordinator.voice.interrupt(reason=reason)
        return {"ok": True, "cancelled_count": count, "modality": modality or "all"}

    @router.post("/cleanup")
    def cleanup(session_id: Optional[str] = None) -> Dict[str, Any]:
        removed_files = coordinator.privacy.temp_manager.cleanup_all()
        cleared_visuals = coordinator.clear_session_visuals(session_id)
        return {
            "ok": True,
            "removed_temp_files": removed_files,
            "cleared_session_visuals": cleared_visuals,
        }

    return router
