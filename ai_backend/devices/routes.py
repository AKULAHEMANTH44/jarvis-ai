"""FastAPI router exposing all Phase 9 Universal Personal Device Assistant endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .document_agent import DocumentSection, DocumentSpec
from .models import DevicePlatform, DeviceStatus
from .task_engine import TaskExecutionEngine


class AddRootRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=500)


class PlanTaskRequest(BaseModel):
    request: str = Field(..., min_length=1, max_length=4000)
    target_device_id: str = Field(default="local-host", min_length=1, max_length=64)
    destination: Optional[str] = Field(default=None, max_length=500)
    auto_execute: bool = Field(default=False)


class ExecuteTaskRequest(BaseModel):
    approval_tokens: Optional[Dict[str, str]] = None


class PairingRequest(BaseModel):
    platform: str = Field(..., pattern=r"^(android|ios|ipados)$")
    device_label: str = Field(default="Personal Mobile Device", min_length=1, max_length=100)


class DocumentSectionIn(BaseModel):
    heading: str = Field(..., min_length=1, max_length=200)
    paragraphs: List[str] = Field(default_factory=list)
    bullets: List[str] = Field(default_factory=list)
    table: Optional[List[List[str]]] = None


class GenerateDocumentRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    format: str = Field(..., pattern=r"^(pdf|docx|xlsx|pptx|txt|md|csv|html)$")
    output_path: str = Field(..., min_length=1, max_length=500)
    subtitle: str = ""
    author: str = "JARVIS Local Assistant"
    target_pages: Optional[int] = Field(default=None, ge=1, le=50)
    overwrite: bool = False
    approval_token: Optional[str] = None
    sections: List[DocumentSectionIn] = Field(default_factory=list)


class CreateProjectRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=120)
    project_type: str = Field(..., min_length=1, max_length=32)
    parent_dir: str = Field(..., min_length=1, max_length=500)
    description: str = ""
    overwrite: bool = False
    approval_token: Optional[str] = None


def create_devices_router(
    engine: TaskExecutionEngine,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/ai", tags=["universal-device-assistant"], dependencies=[Depends(auth_dependency)])

    @router.get("/devices")
    def list_devices() -> Dict[str, Any]:
        return {
            "ok": True,
            "devices": [d.to_dict() for d in engine.discovery.list_devices()],
            "approved_roots": [str(r) for r in engine.permissions.get_approved_roots()],
            "document_engines": engine.doc_agent.get_available_engines(),
        }

    @router.post("/devices/roots")
    def add_approved_root(payload: AddRootRequest) -> Dict[str, Any]:
        root = engine.permissions.add_approved_root(Path(payload.path))
        return {"ok": True, "approved_root": str(root), "approved_roots": [str(r) for r in engine.permissions.get_approved_roots()]}

    @router.post("/devices/pairing")
    def create_mobile_pairing(payload: PairingRequest) -> Dict[str, Any]:
        return engine.mobile_agent.create_pairing_challenge(payload.platform, payload.device_label)

    @router.get("/apps")
    def discover_apps() -> Dict[str, Any]:
        return {"ok": True, "applications": engine.desktop_agent.discover_applications()}

    @router.get("/apps/{app_id}/install-proposal")
    def propose_app_install(app_id: str) -> Dict[str, Any]:
        return engine.desktop_agent.propose_installation(app_id)

    @router.post("/documents/generate")
    def generate_document(payload: GenerateDocumentRequest) -> Dict[str, Any]:
        spec = DocumentSpec(
            title=payload.title,
            format=payload.format,
            output_path=payload.output_path,
            subtitle=payload.subtitle,
            author=payload.author,
            target_pages=payload.target_pages,
            overwrite=payload.overwrite,
            sections=[DocumentSection(**s.model_dump()) for s in payload.sections],
        )
        res = engine.doc_agent.generate_document(spec, approval_token=payload.approval_token)
        verification = engine.verifier.verify_document(res["path"], expected_text=spec.title, min_pages=spec.target_pages or 1)
        return {"ok": res["ok"] and verification.verified, "document": res, "verification": verification.to_dict()}

    @router.post("/projects/create")
    def create_project(payload: CreateProjectRequest) -> Dict[str, Any]:
        res = engine.app_builder.create_project(
            project_name=payload.project_name,
            project_type=payload.project_type,
            parent_dir=payload.parent_dir,
            description=payload.description,
            overwrite=payload.overwrite,
            approval_token=payload.approval_token,
        )
        return {"ok": res["ok"], "project": res}

    @router.get("/tasks")
    def list_tasks() -> Dict[str, Any]:
        return {"ok": True, "tasks": engine.list_tasks()}

    @router.post("/tasks")
    def create_task(payload: PlanTaskRequest) -> Dict[str, Any]:
        rec = engine.plan_task(
            user_request=payload.request,
            target_device_id=payload.target_device_id,
            destination=payload.destination,
        )
        if payload.auto_execute and rec.status == "planned":
            rec = engine.execute_task(rec.task_id)
        return {"ok": True, "task": rec.to_dict()}

    @router.post("/tasks/{task_id}/execute")
    def execute_task(task_id: str, payload: ExecuteTaskRequest) -> Dict[str, Any]:
        rec = engine.execute_task(task_id, approval_tokens=payload.approval_tokens)
        return {"ok": True, "task": rec.to_dict()}

    @router.post("/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> Dict[str, Any]:
        rec = engine.cancel_task(task_id)
        return {"ok": True, "task": rec.to_dict()}

    @router.post("/tasks/{task_id}/rollback")
    def rollback_task(task_id: str) -> Dict[str, Any]:
        return engine.rollback_task(task_id)

    @router.get("/permissions/requests")
    def list_approval_requests(status: Optional[str] = None) -> Dict[str, Any]:
        return {"ok": True, "requests": engine.permissions.list_requests(status=status)}

    @router.post("/permissions/requests/{request_id}/approve")
    def approve_request(request_id: str) -> Dict[str, Any]:
        req = engine.permissions.approve_request(request_id)
        return {"ok": True, "request": req.to_dict(include_token=True)}

    @router.post("/permissions/requests/{request_id}/deny")
    def deny_request(request_id: str) -> Dict[str, Any]:
        req = engine.permissions.deny_request(request_id)
        affected_tasks = engine.handle_approval_denied(request_id)
        return {"ok": True, "request": req.to_dict(include_token=False), "affected_tasks": affected_tasks}

    @router.get("/permissions/audit")
    def get_audit_log(limit: int = 100) -> Dict[str, Any]:
        return {"ok": True, "entries": engine.permissions.get_audit_log(limit=min(max(1, limit), 500))}

    return router
