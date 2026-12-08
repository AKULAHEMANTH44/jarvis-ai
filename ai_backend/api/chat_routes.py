"""Modular FastAPI orchestrated chat, SSE streaming, cancellation & supporting memory routes."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..core.intelligence_orchestrator import IntelligenceOrchestrator


class BrainChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=32000)
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
    )
    system_prompt: Optional[str] = Field(default=None, max_length=8000)
    context_blocks: Optional[List[str]] = Field(default=None, max_length=12)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=4096)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    top_p: Optional[float] = Field(default=None, ge=0.05, le=1.0)
    stop: Optional[List[str]] = Field(default=None, max_length=8)
    timeout_sec: Optional[float] = Field(default=None, ge=1.0, le=600.0)
    enable_tools: bool = True
    use_memory: bool = True
    project_id: Optional[str] = Field(default=None, max_length=64)
    memory_token_budget: Optional[int] = Field(default=None, ge=32, le=4096)
    approval_token: Optional[str] = None


class SaveMemoryRequest(BaseModel):
    category: str = Field(default="general", min_length=1, max_length=40)
    key: str = Field(..., min_length=1, max_length=120)
    value: str = Field(..., min_length=1, max_length=2000)
    user_approved: bool = Field(default=False, description="Must be explicitly true to persist.")


def create_chat_router(
    orchestrator: IntelligenceOrchestrator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/ai/brain", tags=["local-ai-brain-chat"], dependencies=[Depends(auth_dependency)])

    @router.post("/chat")
    def brain_chat(payload: BrainChatRequest) -> Dict[str, Any]:
        res = orchestrator.run_turn(
            message=payload.message,
            session_id=payload.session_id,
            system_prompt=payload.system_prompt,
            context_blocks=payload.context_blocks,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
            top_p=payload.top_p,
            stop=payload.stop,
            timeout_sec=payload.timeout_sec,
            enable_tools=payload.enable_tools,
            use_memory=payload.use_memory,
            project_id=payload.project_id,
            memory_token_budget=payload.memory_token_budget,
            approval_token=payload.approval_token,
        )
        return {"ok": True, **res}

    @router.post("/chat/stream")
    def brain_chat_stream(payload: BrainChatRequest) -> StreamingResponse:
        # Pre-check loaded model so missing-model errors return clean HTTP 503 JSON.
        if orchestrator.model_manager.get_loaded_model() is None:
            orchestrator.model_manager._require_loaded_runtime()
        gen = orchestrator.stream_turn_sse(
            message=payload.message,
            session_id=payload.session_id,
            system_prompt=payload.system_prompt,
            context_blocks=payload.context_blocks,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
            top_p=payload.top_p,
            stop=payload.stop,
            timeout_sec=payload.timeout_sec,
            use_memory=payload.use_memory,
            project_id=payload.project_id,
            memory_token_budget=payload.memory_token_budget,
        )
        return StreamingResponse(
            gen,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/chat/cancel")
    def brain_chat_cancel(request_id: Optional[str] = None) -> Dict[str, Any]:
        if request_id:
            cancelled = orchestrator.streaming_manager.cancel_request(request_id)
            return {"ok": True, "cancelled": cancelled, "request_id": request_id}
        count = orchestrator.streaming_manager.cancel_all()
        return {"ok": True, "cancelled": count > 0, "cancelled_count": count}

    @router.get("/memories")
    def list_memories(category: Optional[str] = None) -> Dict[str, Any]:
        return {"ok": True, "memories": orchestrator.memory_store.list_memories(category=category)}

    @router.post("/memories")
    def save_memory(payload: SaveMemoryRequest) -> Dict[str, Any]:
        entry = orchestrator.memory_store.save_memory(
            category=payload.category,
            key=payload.key,
            value=payload.value,
            user_approved=payload.user_approved,
        )
        return {"ok": True, "memory": entry}

    @router.delete("/memories/{memory_id}")
    def delete_memory(memory_id: str) -> Dict[str, Any]:
        deleted = orchestrator.memory_store.delete_memory(memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail={"code": "MEMORY_NOT_FOUND", "message": "Memory entry not found."})
        return {"ok": True, "deleted": True, "memory_id": memory_id}

    return router
