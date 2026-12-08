"""Modular FastAPI health & offline-mode status routes (Phase 10)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from fastapi import APIRouter, Depends

from ..core.intelligence_orchestrator import IntelligenceOrchestrator


def create_health_router(
    orchestrator: IntelligenceOrchestrator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/ai/brain", tags=["local-ai-brain-health"])

    @router.get("/health")
    def brain_health() -> Dict[str, Any]:
        status = orchestrator.get_offline_status()
        return {
            "ok": True,
            "offline_mode": status["mode"],
            "offline_first": True,
            "cloud_fallback_allowed": False,
            "model_loaded": status["loaded_model"] is not None,
            "loaded_model_id": status["loaded_model"]["model_id"] if status["loaded_model"] else None,
        }

    @router.get("/status", dependencies=[Depends(auth_dependency)])
    def brain_status() -> Dict[str, Any]:
        return {"ok": True, **orchestrator.get_offline_status()}

    return router
