"""FastAPI application for the JARVIS Independent Local Python AI Backend.

Run locally on localhost loopback:
    uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
or:
    python -m ai_backend
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __service_name__, __version__
from .api import (
    create_chat_router,
    create_ecosystem_router,
    create_health_router,
    create_memory_router,
    create_model_router,
    create_multimodal_router,
    create_platform_router,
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
from .platform import SlidingWindowRateLimiter, TenantPlatformStore
from .runtime.base import GenerationRequest, LocalAIBackendError
from .schemas import ChatRequest, CreateConversationRequest, LoadModelRequest
from .security import check_bearer_auth, redact_secrets
from .service import LocalAIService

logger = logging.getLogger("jarvis.ai_backend")


class _OpenAIChatMessage(BaseModel):
    role: str = Field(..., min_length=1, max_length=32)
    content: str = Field(default="", max_length=64000)


class _OpenAIChatCompletionsRequest(BaseModel):
    model: Optional[str] = Field(default=None, max_length=128)
    messages: List[_OpenAIChatMessage] = Field(..., min_length=1, max_length=64)
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int = Field(default=768, ge=16, le=4096)
    stream: bool = True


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

        def _do_autoload() -> None:
            try:
                if cfg.runtime == "central":
                    loaded = service.model_manager.load_model(cfg.central_ai_model, runtime="central")
                else:
                    loaded = service.model_manager.load_model(cfg.default_model)
                _app.state.autoload_status = "ready"
                logger.info(
                    "Autoloaded model '%s' via runtime '%s' (n_ctx=%s).",
                    loaded.model_id,
                    loaded.runtime_name,
                    loaded.n_ctx,
                )
            except LocalAIBackendError as exc:
                _app.state.autoload_status = f"skipped:{exc.code}"
                logger.warning("Autoload skipped (%s): %s", exc.code, redact_secrets(exc.message))
            except Exception as exc:
                _app.state.autoload_status = "error"
                logger.warning("Autoload failed unexpectedly: %s", redact_secrets(str(exc)))

        if cfg.runtime == "central" and not cfg.central_ai_endpoint:
            _app.state.autoload_status = "disabled_free_gateway"
            logger.info(
                "Central AI gateway started in no-model mode (no inference worker configured; skipping GGUF scan)."
            )
        elif (cfg.autoload_default or cfg.runtime == "central") and (cfg.default_model or cfg.central_ai_model):
            if cfg.background_autoload:
                _app.state.autoload_status = "loading"
                threading.Thread(target=_do_autoload, name="jarvis-model-autoload", daemon=True).start()
            else:
                _do_autoload()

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
        title="JARVIS Central & Local AI Backend",
        description=(
            "Self-hosted JARVIS FastAPI intelligence gateway and GGUF inference service. "
            "No external cloud AI API keys required."
        ),
        version=__version__,
        lifespan=lifespan,
    )

    app.state.config = cfg
    app.state.ai_service = service
    app.state.autoload_status = "idle"

    @app.middleware("http")
    async def enforce_production_guards(request: Request, call_next):
        path = request.url.path
        raw_len = request.headers.get("content-length")
        if raw_len:
            try:
                if int(raw_len) > cfg.max_request_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "ok": False,
                            "error": {
                                "code": "PAYLOAD_TOO_LARGE",
                                "message": f"Request exceeds maximum allowed size of {cfg.max_request_bytes} bytes.",
                            },
                        },
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": {"code": "INVALID_CONTENT_LENGTH", "message": "Invalid Content-Length header."}},
                )

        if cfg.require_https and path not in ("/api/ai/health", "/api/v1/health"):
            forwarded_proto = request.headers.get("x-forwarded-proto", "").strip().lower()
            if forwarded_proto == "http":
                return JSONResponse(
                    status_code=426,
                    content={
                        "ok": False,
                        "error": {
                            "code": "HTTPS_REQUIRED",
                            "message": "Plain HTTP requests are rejected in production; use HTTPS.",
                        },
                    },
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-XSS-Protection", "0")
        if "/auth/" in path:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # Explicit non-wildcard CORS allowlist.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept", "X-Requested-With"],
    )

    def require_auth(authorization: Optional[str] = Header(default=None)) -> None:
        allow_empty = cfg.environment != "production" and cfg.host in ("127.0.0.1", "localhost", "::1")
        expected = cfg.auth_token or cfg.central_ai_auth_token
        authorized, err_code = check_bearer_auth(
            expected_token=expected,
            authorization_header=authorization,
            allow_empty_token=allow_empty,
        )
        if not authorized:
            msg = (
                "Server auth token is not configured for remote or production binding."
                if err_code == "AUTH_NOT_CONFIGURED"
                else "Invalid or missing bearer token."
            )
            raise HTTPException(
                status_code=401,
                detail={"code": err_code, "message": msg},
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
    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        loaded = service.model_manager.get_loaded_model()
        ai_ready = loaded is not None
        if cfg.runtime == "central" and not cfg.central_ai_endpoint:
            ai_ready = False
        return {
            "ok": True,
            "service": __service_name__,
            "version": __version__,
            "environment": cfg.environment,
            "gateway_status": "ONLINE",
            "ai_readiness": "READY" if ai_ready else "MODEL_UNAVAILABLE",
            "autoload_status": app.state.autoload_status,
            "offline_independent": cfg.runtime != "central",
            "model_loaded": ai_ready,
            "loaded_model_id": loaded.model_id if loaded else None,
            "storage_mode": cfg.storage_mode,
            "persistent_storage": cfg.storage_persistent,
            "free_demo_mode": cfg.free_demo_mode,
        }

    @app.get("/health")
    def central_inference_health() -> JSONResponse:
        """Honest readiness check for CENTRAL_AI_ENDPOINT consumers (HTTP 200 only when inference worker / model ready)."""
        if cfg.runtime == "central":
            central_rt = service.model_manager._runtimes.get("central")
            if central_rt and cfg.central_ai_endpoint:
                avail = central_rt.check_availability()
                if avail.available:
                    return JSONResponse(
                        status_code=200,
                        content={
                            "ok": True,
                            "status": "READY",
                            "model": central_rt._state.model_id if central_rt.is_loaded() else central_rt.default_model,
                            "version": __version__,
                            "model_loaded": True,
                            "inference_worker_reachable": True,
                        },
                    )
                return JSONResponse(
                    status_code=503,
                    content={
                        "ok": False,
                        "code": "MODEL_UNAVAILABLE",
                        "status": "MODEL_UNAVAILABLE",
                        "gateway_online": True,
                        "model_loaded": False,
                        "detail": avail.reason or "Central inference worker is unreachable.",
                    },
                )
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "code": "MODEL_UNAVAILABLE",
                    "status": "MODEL_UNAVAILABLE",
                    "gateway_online": True,
                    "model_loaded": False,
                    "detail": "Central AI inference is disabled or no worker is configured. No external cloud AI fallback is used.",
                },
            )
        loaded = service.model_manager.get_loaded_model()
        if loaded is None:
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "code": "MODEL_UNAVAILABLE",
                    "status": "MODEL_UNAVAILABLE",
                    "gateway_online": True,
                    "model_loaded": False,
                    "autoload_status": app.state.autoload_status,
                    "detail": "No central open-weight or GGUF model is loaded yet.",
                },
            )
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "status": "READY",
                "model": loaded.model_id,
                "version": __version__,
                "model_loaded": True,
            },
        )

    @app.get("/v1/models", dependencies=[Depends(require_auth)])
    def openai_list_models() -> Dict[str, Any]:
        loaded = service.model_manager.get_loaded_model()
        models = service.model_manager.list_local_models()
        data = [{"id": m.model_id, "object": "model", "owned_by": "jarvis-self-hosted"} for m in models]
        if loaded and all(d["id"] != loaded.model_id for d in data):
            data.insert(0, {"id": loaded.model_id, "object": "model", "owned_by": "jarvis-self-hosted"})
        return {"object": "list", "data": data}

    @app.post("/v1/chat/completions", dependencies=[Depends(require_auth)])
    def openai_chat_completions(payload: _OpenAIChatCompletionsRequest):
        loaded = service.model_manager._require_loaded_runtime()
        req_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        messages = [{"role": m.role, "content": m.content} for m in payload.messages]
        gen_req = GenerationRequest(
            messages=messages,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
        )
        if payload.stream:
            def _sse_stream():
                created = int(time.time())
                for chunk in service.model_manager.stream_generate(gen_req):
                    if chunk.delta:
                        frame = {
                            "id": req_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": loaded.model_id,
                            "choices": [{"index": 0, "delta": {"content": chunk.delta}, "finish_reason": None}],
                        }
                        yield f"data: {json.dumps(frame)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(
                _sse_stream(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )

        result = service.model_manager.generate(gen_req)
        return {
            "id": req_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": loaded.model_id,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": result.text},
                    "finish_reason": result.finish_reason or "stop",
                }
            ],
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

    data_base_dir = cfg.object_storage_dir.parent if cfg.free_demo_mode else (cfg.models_dir.parent / "data")
    memory_db_path = data_base_dir / "jarvis_memory.db"
    checkpoint_db_path = data_base_dir / "jarvis_checkpoints.db"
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

    platform_store = TenantPlatformStore(
        db_path_or_url=cfg.database_url,
        object_storage_dir=cfg.object_storage_dir,
        admin_emails=cfg.admin_emails,
        storage_mode=cfg.storage_mode,
        storage_persistent=cfg.storage_persistent,
    )
    app.state.platform_store = platform_store
    shared_auth_limiter = SlidingWindowRateLimiter(max_requests=30, window_sec=60.0)
    shared_chat_limiter = SlidingWindowRateLimiter(max_requests=40, window_sec=60.0)
    app.include_router(
        create_platform_router(
            platform_store,
            service.model_manager,
            auth_limiter=shared_auth_limiter,
            chat_limiter=shared_chat_limiter,
            prefix="/api/ai/platform",
        )
    )
    app.include_router(
        create_platform_router(
            platform_store,
            service.model_manager,
            auth_limiter=shared_auth_limiter,
            chat_limiter=shared_chat_limiter,
            prefix="/api/v1/platform",
        )
    )

    return app


app = create_app()
