"""Modular FastAPI model management routes with explicit loading/error state (Phase 10)."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, Query

from ..core.intelligence_orchestrator import IntelligenceOrchestrator
from ..memory_monitor import get_memory_snapshot
from ..model_registry import ModelRegistry
from ..schemas import LoadModelRequest


def create_model_router(
    orchestrator: IntelligenceOrchestrator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/ai/brain/models", tags=["local-ai-brain-models"], dependencies=[Depends(auth_dependency)])

    @router.get("")
    def list_brain_models(n_ctx: Optional[int] = Query(default=None, ge=512, le=16384)) -> Dict[str, Any]:
        models = orchestrator.model_manager.list_local_models(n_ctx=n_ctx)
        loaded = orchestrator.model_manager.get_loaded_model()
        status = orchestrator.get_offline_status()
        return {
            "ok": True,
            "offline_mode": status["mode"],
            "models_dir": str(orchestrator.config.models_dir),
            "loaded_model_id": loaded.model_id if loaded else None,
            "models": [m.to_dict() for m in models],
            "recommended_models": ModelRegistry.get_recommendations(),
            "auto_download_enabled": False,
        }

    @router.post("/load")
    def load_brain_model(payload: LoadModelRequest) -> Dict[str, Any]:
        loaded = orchestrator.load_model_managed(
            payload.model_id,
            runtime=payload.runtime,
            n_ctx=payload.n_ctx,
            n_threads=payload.n_threads,
            n_batch=payload.n_batch,
            n_gpu_layers=payload.n_gpu_layers,
            chat_format=payload.chat_format,
            force=payload.force,
        )
        return {
            "ok": True,
            "offline_mode": "LOCAL_MODEL_READY",
            "loaded_model": loaded,
            "memory": get_memory_snapshot().to_dict(),
        }

    @router.post("/unload")
    def unload_brain_model() -> Dict[str, Any]:
        unloaded = orchestrator.unload_model_managed()
        return {
            "ok": True,
            "unloaded": unloaded,
            "offline_mode": orchestrator.get_offline_status()["mode"],
            "memory": get_memory_snapshot().to_dict(),
        }

    return router
