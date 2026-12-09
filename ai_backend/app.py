"""FastAPI application for the JARVIS Independent Local Python AI Backend.

Run locally on localhost loopback:
    uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
or:
    python -m ai_backend
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from . import __service_name__, __version__
from .api import (
    create_chat_router,
    create_ecosystem_router,
    create_health_router,
    create_memory_router,
    create_model_router,
    create_multimodal_router,
    create_system_router,
    create_unified_router,
)
from .config import BackendConfig
from .core.checkpoint_store import TaskCheckpointStore
from .core.diagnostics_backup import SystemDiagnosticsAndBackupService
from .core.intelligence_orchestrator import IntelligenceOrchestrator
from .core.memory_store import SupportingMemoryStore
from .devices.ecosystem import DeviceEcosystemManager
from .devices.routes import create_devices_router
from .devices.task_engine import TaskExecutionEngine
from .memory_monitor import get_memory_snapshot
from .model_registry import ModelRegistry
from .multimodal.coordinator import MultimodalCoordinator
from .runtime.base import LocalAIBackendError
from .schemas import ChatRequest, CreateConversationRequest, LoadModelRequest
from .security import redact_secrets, verify_optional_bearer_token
from .service import LocalAIService

logger = logging.getLogger("jarvis.ai_backend")


def create_app(config: Optional[BackendConfig] = None) -> FastAPI:
    cfg = config or BackendConfig.from_env()
    service = LocalAIService(cfg)
    service.model_manager.registry.ensure_directory()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            diag_svc = getattr(_app.state, "diagnostics_backup", None)
            if diag_svc is not None:
                diag_svc.run_stale_state_cleanup()
        except Exception:
            pass
        if cfg.autoload_default and cfg.default_model:
            try:
                loaded = service.model_manager.load_model(cfg.default_model)
                logger.info(
                    "Autoloaded local model '%s' via runtime '%s' (n_ctx=%s).",
                    loaded.model_id,
                    loaded.runtime_name,
                    loaded.n_ctx,
                )
            except LocalAIBackendError as exc:
                logger.warning("Autoload skipped (%s): %s", exc.code, redact_secrets(exc.message))
        yield
        try:
            service.model_manager.unload_model()
        except Exception:
            pass
        try:
            diag_svc = getattr(_app.state, "diagnostics_backup", None)
            if diag_svc is not None:
                diag_svc.run_stale_state_cleanup()
        except Exception:
            pass
        try:
            mm = getattr(_app.state, "multimodal", None)
            if mm is not None:
                mm.privacy.temp_manager.cleanup_all()
        except Exception:
            pass

    app = FastAPI(
        title="JARVIS Local AI Backend",
        description=(
            "Independent, offline-first local language model inference service powered by "
            "llama.cpp (GGUF). No external cloud AI API keys or internet access required."
        ),
        version=__version__,
        lifespan=lifespan,
    )

    app.state.config = cfg
    app.state.ai_service = service

    # Explicit localhost CORS allowlist — never wildcard '*'.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept"],
    )

    def require_auth(authorization: Optional[str] = Header(default=None)) -> None:
        if not verify_optional_bearer_token(cfg.auth_token, authorization):
            raise HTTPException(
                status_code=401,
                detail={"code": "UNAUTHORIZED", "message": "Invalid or missing bearer token."},
            )

    @app.exception_handler(LocalAIBackendError)
    async def handle_local_ai_error(_request: Request, exc: LocalAIBackendError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
                "cloud_fallback_used": False,
            },
        )

    @app.exception_handler(ValueError)
    async def handle_value_error(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": str(exc),
                },
            },
        )

    @app.get("/api/ai/health")
    def health() -> Dict[str, Any]:
        loaded = service.model_manager.get_loaded_model()
        return {
            "ok": True,
            "service": __service_name__,
            "version": __version__,
            "offline_independent": True,
            "model_loaded": loaded is not None,
            "loaded_model_id": loaded.model_id if loaded else None,
        }

    @app.get("/api/ai/status", dependencies=[Depends(require_auth)])
    def status() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": __service_name__,
            "version": __version__,
            **service.model_manager.get_status(),
        }

    @app.get("/api/ai/memory", dependencies=[Depends(require_auth)])
    def memory_status() -> Dict[str, Any]:
        loaded = service.model_manager.get_loaded_model()
        return {
            "ok": True,
            "memory": get_memory_snapshot().to_dict(),
            "min_free_ram_mb": cfg.min_free_ram_mb,
            "loaded_model": loaded.to_dict() if loaded else None,
        }

    @app.get("/api/ai/models", dependencies=[Depends(require_auth)])
    def list_models(
        n_ctx: Optional[int] = Query(default=None, ge=512, le=16384),
    ) -> Dict[str, Any]:
        models = service.model_manager.list_local_models(n_ctx=n_ctx)
        loaded = service.model_manager.get_loaded_model()
        return {
            "ok": True,
            "models_dir": str(cfg.models_dir),
            "loaded_model_id": loaded.model_id if loaded else None,
            "models": [m.to_dict() for m in models],
            "recommended_models": ModelRegistry.get_recommendations(),
            "auto_download_enabled": False,
        }

    @app.post("/api/ai/models/load", dependencies=[Depends(require_auth)])
    def load_model(payload: LoadModelRequest) -> Dict[str, Any]:
        loaded = service.model_manager.load_model(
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
            "loaded_model": loaded.to_dict(),
            "memory": get_memory_snapshot().to_dict(),
        }

    @app.post("/api/ai/models/unload", dependencies=[Depends(require_auth)])
    def unload_model() -> Dict[str, Any]:
        unloaded = service.model_manager.unload_model()
        return {
            "ok": True,
            "unloaded": unloaded,
            "memory": get_memory_snapshot().to_dict(),
        }

    @app.post("/api/ai/chat", dependencies=[Depends(require_auth)])
    def chat(payload: ChatRequest) -> Dict[str, Any]:
        result = service.chat(
            message=payload.message,
            session_id=payload.session_id,
            system_prompt=payload.system_prompt,
            context_blocks=payload.context_blocks,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
            top_p=payload.top_p,
            repeat_penalty=payload.repeat_penalty,
            stop=payload.stop,
            seed=payload.seed,
            save_to_session=payload.save_to_session,
        )
        return {"ok": True, **result}

    @app.post("/api/ai/chat/stream", dependencies=[Depends(require_auth)])
    def chat_stream(payload: ChatRequest) -> StreamingResponse:
        # Pre-check that a model is loaded so missing-model errors return clean HTTP 503 JSON.
        service.model_manager._require_loaded_runtime()
        generator = service.stream_chat_sse(
            message=payload.message,
            session_id=payload.session_id,
            system_prompt=payload.system_prompt,
            context_blocks=payload.context_blocks,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
            top_p=payload.top_p,
            repeat_penalty=payload.repeat_penalty,
            stop=payload.stop,
            seed=payload.seed,
            save_to_session=payload.save_to_session,
        )
        return StreamingResponse(
            generator,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/ai/chat/cancel", dependencies=[Depends(require_auth)])
    def cancel_generation() -> Dict[str, Any]:
        cancelled = service.model_manager.cancel_active_generation()
        return {"ok": True, "cancelled": cancelled}

    @app.get("/api/ai/conversations", dependencies=[Depends(require_auth)])
    def list_conversations() -> Dict[str, Any]:
        return {
            "ok": True,
            "sessions": service.context_manager.list_sessions(),
        }

    @app.post("/api/ai/conversations", dependencies=[Depends(require_auth)])
    def create_conversation(payload: CreateConversationRequest) -> Dict[str, Any]:
        session = service.context_manager.create_session(
            session_id=payload.session_id,
            system_prompt=payload.system_prompt,
        )
        return {
            "ok": True,
            "session": session.summary(),
        }

    @app.get("/api/ai/conversations/{session_id}", dependencies=[Depends(require_auth)])
    def get_conversation(session_id: str) -> Dict[str, Any]:
        session = service.context_manager.get_session(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "SESSION_NOT_FOUND", "message": f"Session '{session_id}' not found."},
            )
        return {
            "ok": True,
            "session": session.summary(),
            "system_prompt": session.system_prompt,
            "messages": [m.to_dict() for m in session.messages],
        }

    @app.delete("/api/ai/conversations/{session_id}", dependencies=[Depends(require_auth)])
    def delete_conversation(session_id: str) -> Dict[str, Any]:
        deleted = service.context_manager.delete_session(session_id)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail={"code": "SESSION_NOT_FOUND", "message": f"Session '{session_id}' not found."},
            )
        return {"ok": True, "deleted": True, "session_id": session_id}

    task_engine = TaskExecutionEngine()
    app.state.task_engine = task_engine
    app.include_router(create_devices_router(task_engine, require_auth))

    memory_db_path = cfg.models_dir.parent / "data" / "jarvis_memory.db"
    checkpoint_db_path = cfg.models_dir.parent / "data" / "jarvis_checkpoints.db"
    memory_store = SupportingMemoryStore(memory_db_path)
    checkpoint_store = TaskCheckpointStore(checkpoint_db_path)
    orchestrator = IntelligenceOrchestrator(
        cfg,
        model_manager=service.model_manager,
        context_manager=service.context_manager,
        task_engine=task_engine,
        memory_store=memory_store,
        checkpoint_store=checkpoint_store,
    )
    app.state.orchestrator = orchestrator
    app.include_router(create_health_router(orchestrator, require_auth))
    app.include_router(create_model_router(orchestrator, require_auth))
    app.include_router(create_chat_router(orchestrator, require_auth))
    app.include_router(create_unified_router(orchestrator, require_auth))
    app.include_router(create_memory_router(orchestrator, require_auth))

    multimodal = MultimodalCoordinator(orchestrator)
    app.state.multimodal = multimodal
    app.include_router(create_multimodal_router(multimodal, require_auth))

    ecosystem = DeviceEcosystemManager()
    app.state.ecosystem = ecosystem
    app.include_router(create_ecosystem_router(ecosystem, require_auth))

    diagnostics_backup = SystemDiagnosticsAndBackupService(
        orchestrator,
        ecosystem=ecosystem,
        multimodal=multimodal,
    )
    app.state.diagnostics_backup = diagnostics_backup
    app.include_router(create_system_router(diagnostics_backup, require_auth))

    return app


app = create_app()
