"""Phase 17 FastAPI Multi-Tenant Platform Routes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..devices.document_agent import DocumentCreationAgent, DocumentSection, DocumentSpec
from ..devices.permission_manager import DevicePermissionManager
from ..model_manager import ModelManager
from ..runtime.base import GenerationRequest
from ..platform import (
    PasswordPolicyError,
    PlatformAuthError,
    PlatformConflictError,
    PlatformForbiddenError,
    PlatformNotFoundError,
    PlatformRateLimitError,
    SlidingWindowRateLimiter,
    TenantPlatformStore,
)


class RegisterBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=80)
    device_label: str = Field(default="Web Browser", max_length=80)


class LoginBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)
    device_label: str = Field(default="Web Browser", max_length=80)


class ProfilePatchBody(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=80)
    retention_days: Optional[int] = Field(default=None, ge=1, le=3650)


class ResetRequestBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)


class ResetConfirmBody(BaseModel):
    reset_token: str = Field(..., min_length=8, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=128)


class DeleteAccountBody(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)


class ConversationCreateBody(BaseModel):
    title: str = Field(default="New Session", max_length=120)
    project_id: str = Field(default="general", max_length=64)


class PlatformChatBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    conversation_id: Optional[str] = None
    project_id: str = Field(default="general", max_length=64)
    max_tokens: int = Field(default=512, ge=32, le=4096)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)


class MemoryAddBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=8000)
    project_id: str = Field(default="general", max_length=64)
    category: str = Field(default="preference", max_length=32)
    source_type: str = Field(default="explicit_user_save", max_length=48)
    source_conversation_id: Optional[str] = None
    importance: float = Field(default=0.75, ge=0.0, le=1.0)
    replace_existing: bool = False


class MemoryPatchBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=8000)


class TaskCreateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    objective: str = Field(..., min_length=1, max_length=4000)
    requires_approval: bool = False


class DocumentGenerateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    format: str = Field(default="pdf", max_length=16)
    subtitle: str = Field(default="", max_length=240)
    sections: List[Dict[str, Any]] = Field(default_factory=list)


class DevicePairBody(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=80)
    platform: str = Field(default="web", max_length=32)
    capabilities: List[str] = Field(default_factory=list)


class DeviceVerifyBody(BaseModel):
    device_id: str
    pairing_code: str = Field(..., min_length=4, max_length=16)


class DeviceHeartbeatBody(BaseModel):
    nonce: str = Field(..., min_length=8, max_length=128)
    expected_version: Optional[int] = None


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, PlatformAuthError):
        raise HTTPException(status_code=401, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, PlatformForbiddenError):
        raise HTTPException(status_code=403, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, PlatformNotFoundError):
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, PlatformConflictError):
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, PlatformRateLimitError):
        raise HTTPException(status_code=429, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, (PasswordPolicyError, ValueError)):
        raise HTTPException(status_code=400, detail={"code": "INVALID_REQUEST", "message": str(exc)})
    raise HTTPException(status_code=500, detail={"code": "INTERNAL_ERROR", "message": str(exc)})


def create_platform_router(
    store: TenantPlatformStore,
    model_manager: ModelManager,
    auth_limiter: Optional[SlidingWindowRateLimiter] = None,
    chat_limiter: Optional[SlidingWindowRateLimiter] = None,
    prefix: str = "/api/ai/platform",
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["phase17-universal-platform"])
    a_limit = auth_limiter or SlidingWindowRateLimiter(max_requests=30, window_sec=60.0)
    c_limit = chat_limiter or SlidingWindowRateLimiter(max_requests=40, window_sec=60.0)

    def current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        try:
            return store.authenticate_token(authorization)
        except Exception as exc:
            _raise_http(exc)
            raise  # unreachable

    def require_admin(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(
                status_code=403,
                detail={"code": "ADMIN_REQUIRED", "message": "Administrator privileges are required."},
            )
        return user

    @router.get("/health")
    def platform_health() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "jarvis-platform",
            "db_backend": store.db_backend,
            "storage": store.get_storage_notice(),
            "migrations_count": len(store.get_applied_migrations()),
        }

    @router.get("/status")
    def platform_status() -> Dict[str, Any]:
        status = model_manager.get_status()
        loaded = status.get("loaded_model")
        model_ready = bool(loaded)
        return {
            "ok": True,
            "platform_mode": "FREE_DEMO" if store.storage_mode == "FREE_DEMO" else "CENTRAL_ONLINE",
            "central_model": {
                "status": "READY" if model_ready else "MODEL_UNAVAILABLE",
                "model_id": loaded.get("model_id") if loaded else os.getenv("CENTRAL_AI_MODEL", "unassigned"),
                "runtime": loaded.get("runtime_name") if loaded else status.get("configured_runtime"),
                "inference_mode": "CENTRAL_SELF_HOSTED",
                "detail": (
                    f"Central model '{loaded.get('model_id')}' is online."
                    if model_ready
                    else "AI inference model is disabled on the free gateway (no connected inference worker). No external cloud AI fallback is used."
                ),
            },
            "storage": store.get_storage_notice(),
            "device_pairing_required_for_web": False,
        }

    @router.post("/auth/register")
    def register(body: RegisterBody, request: Request) -> Dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        try:
            a_limit.check(f"reg:{client_ip}")
            return {
                "ok": True,
                "storage": store.get_storage_notice(),
                **store.register_user(body.email, body.password, body.display_name, body.device_label),
            }
        except Exception as exc:
            _raise_http(exc)

    @router.post("/auth/login")
    def login(body: LoginBody, request: Request) -> Dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        try:
            a_limit.check(f"login:{client_ip}")
            return {"ok": True, **store.login_user(body.email, body.password, body.device_label)}
        except Exception as exc:
            _raise_http(exc)

    @router.post("/auth/logout")
    def logout(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        store.logout_session(user["session_id"], user["user_id"])
        return {"ok": True, "logged_out": True}

    @router.post("/auth/revoke-all")
    def revoke_all(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        count = store.revoke_all_sessions(user["user_id"])
        return {"ok": True, "revoked_count": count}

    @router.post("/auth/password-reset/request")
    def reset_request(body: ResetRequestBody, request: Request) -> Dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        try:
            a_limit.check(f"reset:{client_ip}")
            return store.request_password_reset(body.email)
        except Exception as exc:
            _raise_http(exc)

    @router.post("/auth/password-reset/confirm")
    def reset_confirm(body: ResetConfirmBody) -> Dict[str, Any]:
        try:
            return store.confirm_password_reset(body.reset_token, body.new_password)
        except Exception as exc:
            _raise_http(exc)

    @router.get("/auth/me")
    def get_me(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "user": store.get_user_profile(user["user_id"]), "session_id": user["session_id"]}

    @router.patch("/auth/profile")
    def patch_profile(body: ProfilePatchBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {
            "ok": True,
            "user": store.update_user_profile(
                user["user_id"],
                display_name=body.display_name,
                retention_days=body.retention_days,
            ),
        }

    @router.post("/auth/delete-account")
    def delete_account(body: DeleteAccountBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return store.delete_account(user["user_id"], body.password)
        except Exception as exc:
            _raise_http(exc)

    @router.get("/conversations")
    def list_conversations(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "conversations": store.list_conversations(user["user_id"])}

    @router.post("/conversations")
    def create_conversation(body: ConversationCreateBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "conversation": store.create_conversation(user["user_id"], body.title, body.project_id)}

    @router.get("/conversations/{conversation_id}")
    def get_conversation(conversation_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, "conversation": store.get_conversation(user["user_id"], conversation_id)}
        except Exception as exc:
            _raise_http(exc)

    @router.delete("/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            store.delete_conversation(user["user_id"], conversation_id)
            return {"ok": True, "deleted": True}
        except Exception as exc:
            _raise_http(exc)

    @router.post("/chat/stream")
    def stream_platform_chat(body: PlatformChatBody, user: Dict[str, Any] = Depends(current_user)) -> StreamingResponse:
        try:
            c_limit.check(f"chat:{user['user_id']}")
        except Exception as exc:
            _raise_http(exc)

        loaded = model_manager.get_loaded_model()
        if loaded is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "MODEL_UNAVAILABLE",
                    "message": "Central AI inference is unavailable: no open-weight model or inference worker is connected.",
                },
            )

        conv_id = body.conversation_id
        if conv_id:
            try:
                conv = store.get_conversation(user["user_id"], conv_id)
            except Exception as exc:
                _raise_http(exc)
        else:
            conv = store.create_conversation(user["user_id"], title=body.message[:60], project_id=body.project_id)
            conv_id = conv["conversation_id"]

        conv = store.append_conversation_turn(user["user_id"], conv_id, "user", body.message)
        history = [{"role": m["role"], "content": m["content"]} for m in conv["messages"][-24:]]

        def event_gen():
            chunks: List[str] = []
            yield f"data: {json.dumps({'type': 'meta', 'conversation_id': conv_id, 'model': loaded.model_id})}\n\n"
            gen_req = GenerationRequest(
                messages=history,
                max_tokens=body.max_tokens,
                temperature=body.temperature,
            )
            for chunk in model_manager.stream_generate(gen_req):
                if chunk.delta:
                    chunks.append(chunk.delta)
                    yield f"data: {json.dumps({'type': 'token', 'token': chunk.delta})}\n\n"
            full_text = "".join(chunks)
            store.append_conversation_turn(user["user_id"], conv_id, "assistant", full_text)
            yield f"data: {json.dumps({'type': 'done', 'conversation_id': conv_id, 'text': full_text})}\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @router.get("/memories")
    def list_memories(
        project_id: Optional[str] = Query(default=None),
        q: Optional[str] = Query(default=None),
        user: Dict[str, Any] = Depends(current_user),
    ) -> Dict[str, Any]:
        return {"ok": True, "memories": store.list_memories(user["user_id"], project_id=project_id, query=q)}

    @router.post("/memories")
    def add_memory(body: MemoryAddBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            res = store.add_memory(
                user["user_id"],
                body.content,
                project_id=body.project_id,
                category=body.category,
                source_type=body.source_type,
                source_conversation_id=body.source_conversation_id,
                importance=body.importance,
                replace_existing=body.replace_existing,
            )
            return {"ok": True, "storage": store.get_storage_notice(), **res}
        except Exception as exc:
            _raise_http(exc)

    @router.patch("/memories/{memory_id}")
    def patch_memory(memory_id: str, body: MemoryPatchBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, "memory": store.update_memory(user["user_id"], memory_id, body.content)}
        except Exception as exc:
            _raise_http(exc)

    @router.delete("/memories/{memory_id}")
    def delete_memory(memory_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            store.delete_memory(user["user_id"], memory_id)
            return {"ok": True, "deleted": True}
        except Exception as exc:
            _raise_http(exc)

    @router.get("/memories/export")
    def export_memories(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, **store.export_memories(user["user_id"])}

    @router.get("/tasks")
    def list_tasks(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "tasks": store.list_tasks(user["user_id"])}

    @router.post("/tasks")
    def create_task(body: TaskCreateBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {
            "ok": True,
            "task": store.create_task(user["user_id"], body.title, body.objective, requires_approval=body.requires_approval),
        }

    @router.post("/tasks/{task_id}/approve")
    def approve_task(task_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, "task": store.approve_task(user["user_id"], task_id)}
        except Exception as exc:
            _raise_http(exc)

    @router.post("/tasks/{task_id}/cancel")
    def cancel_task(task_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, "task": store.cancel_task(user["user_id"], task_id)}
        except Exception as exc:
            _raise_http(exc)

    @router.get("/documents")
    def list_documents(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "files": store.list_user_files(user["user_id"])}

    @router.post("/documents/generate")
    def generate_document(body: DocumentGenerateBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        fmt = body.format.strip().lower().lstrip(".")
        mime_map = {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "csv": "text/csv; charset=utf-8",
            "html": "text/html; charset=utf-8",
            "md": "text/markdown; charset=utf-8",
            "txt": "text/plain; charset=utf-8",
        }
        with tempfile.TemporaryDirectory() as tmp:
            pm = DevicePermissionManager(approved_directories=[tmp])
            agent = DocumentCreationAgent(pm)
            out_path = Path(tmp) / f"export.{fmt}"
            sections = [
                DocumentSection(
                    heading=str(s.get("heading") or "Section"),
                    paragraphs=[str(p) for p in s.get("paragraphs", [])],
                    bullets=[str(b) for b in s.get("bullets", [])],
                    table=s.get("table"),
                )
                for s in (body.sections or [{"heading": "Summary", "paragraphs": [body.subtitle or body.title]}])
            ]
            spec = DocumentSpec(
                title=body.title,
                format=fmt,
                output_path=str(out_path),
                subtitle=body.subtitle,
                author=user["display_name"],
                sections=sections,
            )
            res = agent.generate_document(spec)
            raw_bytes = Path(res["path"]).read_bytes()
        meta = store.save_user_file(
            user["user_id"],
            f"{body.title[:48]}.{fmt}",
            fmt,
            mime_map.get(fmt, "application/octet-stream"),
            raw_bytes,
            engine_used=res["engine_used"],
        )
        return {"ok": True, "file": meta}

    @router.get("/documents/{file_id}/download")
    def download_document(file_id: str, user: Dict[str, Any] = Depends(current_user)) -> Response:
        try:
            meta, data = store.read_user_file_bytes(user["user_id"], file_id)
            return Response(
                content=data,
                media_type=meta["mime_type"],
                headers={"Content-Disposition": f'attachment; filename="{meta["filename"]}"'},
            )
        except Exception as exc:
            _raise_http(exc)

    @router.delete("/documents/{file_id}")
    def delete_document(file_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            store.delete_user_file(user["user_id"], file_id)
            return {"ok": True, "deleted": True}
        except Exception as exc:
            _raise_http(exc)

    @router.get("/devices")
    def list_devices(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "devices": store.list_devices(user["user_id"])}

    @router.post("/devices/pair")
    def pair_device(body: DevicePairBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {
            "ok": True,
            "device": store.create_device_pairing(user["user_id"], body.device_name, body.platform, body.capabilities),
        }

    @router.post("/devices/verify")
    def verify_device(body: DeviceVerifyBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, **store.verify_device_pairing(user["user_id"], body.device_id, body.pairing_code)}
        except Exception as exc:
            _raise_http(exc)

    @router.post("/devices/{device_id}/heartbeat")
    def heartbeat_device(device_id: str, body: DeviceHeartbeatBody, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {
                "ok": True,
                **store.record_device_heartbeat(
                    user["user_id"],
                    device_id,
                    body.nonce,
                    expected_version=body.expected_version,
                ),
            }
        except Exception as exc:
            _raise_http(exc)

    @router.post("/devices/{device_id}/revoke")
    def revoke_device(device_id: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        try:
            return {"ok": True, **store.revoke_device(user["user_id"], device_id)}
        except Exception as exc:
            _raise_http(exc)

    @router.get("/audit")
    def audit_logs(limit: int = Query(default=40, ge=1, le=200), user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        return {"ok": True, "logs": store.get_audit_logs(user["user_id"], limit=limit)}

    @router.get("/admin/summary")
    def admin_summary(admin_user: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
        return {"ok": True, "requested_by": admin_user["user_id"], "summary": store.get_admin_summary()}

    @router.get("/migrations")
    def list_migrations(admin_user: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
        return {
            "ok": True,
            "requested_by": admin_user["user_id"],
            "db_backend": store.db_backend,
            "migrations": store.get_applied_migrations(),
        }

    return router
