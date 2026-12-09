"""Phase 15 FastAPI Cross-Device Ecosystem routes (pairing, secure sessions, tasks, versioned sync, audit trails)."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from ..devices.ecosystem import DeviceAuthError, DeviceConflictError, DeviceEcosystemManager


class PairingChallengeRequest(BaseModel):
    platform: str = Field(..., pattern=r"^(windows|macos|linux|android|ios|ipados)$")
    device_name: str = Field(..., min_length=1, max_length=100)


class VerifyPairingRequest(BaseModel):
    challenge_id: str = Field(..., min_length=1, max_length=64)
    pairing_code: str = Field(..., min_length=6, max_length=6)
    device_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=100)
    platform: str = Field(..., pattern=r"^(windows|macos|linux|android|ios|ipados)$")
    os_version: str = Field(default="", max_length=100)
    capabilities: Optional[List[str]] = Field(default=None, max_length=32)


class CreateCrossDeviceTaskRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    originating_device_id: str = Field(..., min_length=1, max_length=64)
    execution_device_id: str = Field(..., min_length=1, max_length=64)
    payload: Dict[str, Any] = Field(default_factory=dict)
    approval_token: Optional[str] = Field(default=None, max_length=128)


class UpdateTaskStatusRequest(BaseModel):
    status: str = Field(..., pattern=r"^(queued|executing|paused|completed|failed|cancelled)$")
    result: Optional[Dict[str, Any]] = None


class PutSyncRecordRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=120)
    scope: str = Field(..., pattern=r"^(project|memory|device_status|document|shared_file)$")
    scope_id: str = Field(..., min_length=1, max_length=64)
    data: Dict[str, Any]
    device_id: str = Field(default="local-host", max_length=64)
    expected_version: Optional[int] = Field(default=None, ge=1)


def create_ecosystem_router(
    ecosystem: DeviceEcosystemManager,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/ai/ecosystem",
        tags=["local-ai-ecosystem"],
        dependencies=[Depends(auth_dependency)],
    )

    def _authenticate_companion_if_required(
        acting_device_id: Optional[str],
        x_device_id: Optional[str],
        x_device_token: Optional[str],
        x_device_timestamp: Optional[str],
        x_device_nonce: Optional[str],
    ) -> None:
        has_headers = any(v is not None for v in (x_device_id, x_device_token, x_device_timestamp, x_device_nonce))
        is_remote = bool(acting_device_id and acting_device_id != "local-host")
        if not has_headers and not is_remote:
            return
        dev_id = (x_device_id or acting_device_id or "").strip()
        if not dev_id or not x_device_token or not x_device_timestamp or not x_device_nonce:
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "DEVICE_UNAUTHORIZED",
                    "message": "Companion authentication headers (X-Device-Id, X-Device-Token, X-Device-Timestamp, X-Device-Nonce) are required.",
                },
            )
        try:
            ts = float(x_device_timestamp)
        except ValueError:
            raise HTTPException(
                status_code=401,
                detail={"code": "DEVICE_UNAUTHORIZED", "message": "Invalid X-Device-Timestamp header."},
            )
        try:
            ecosystem.authenticate_request(dev_id, x_device_token, ts, x_device_nonce)
        except DeviceAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/pairing/challenge")
    def create_pairing_challenge(payload: PairingChallengeRequest) -> Dict[str, Any]:
        return ecosystem.create_pairing_challenge(payload.platform, payload.device_name)

    @router.post("/pairing/verify")
    def verify_pairing(payload: VerifyPairingRequest) -> Dict[str, Any]:
        try:
            return ecosystem.verify_pairing_and_register(
                challenge_id=payload.challenge_id,
                pairing_code=payload.pairing_code,
                device_id=payload.device_id,
                name=payload.name,
                platform_str=payload.platform,
                os_version=payload.os_version,
                capabilities=payload.capabilities,
            )
        except DeviceAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.get("/devices")
    def list_devices() -> Dict[str, Any]:
        health = ecosystem.check_health_statuses()
        return {"ok": True, "devices": health, "count": len(health)}

    @router.get("/devices/{device_id}/capabilities")
    def device_capabilities(device_id: str) -> Dict[str, Any]:
        try:
            return {"ok": True, **ecosystem.get_device_capabilities(device_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"code": "DEVICE_NOT_FOUND", "message": str(exc)})

    @router.post("/devices/{device_id}/heartbeat")
    def device_heartbeat(
        device_id: str,
        x_device_id: Optional[str] = Header(default=None),
        x_device_token: Optional[str] = Header(default=None),
        x_device_timestamp: Optional[str] = Header(default=None),
        x_device_nonce: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _authenticate_companion_if_required(device_id, x_device_id, x_device_token, x_device_timestamp, x_device_nonce)
        try:
            dev = ecosystem.record_heartbeat(device_id)
            return {"ok": True, "device": dev.to_dict()}
        except DeviceAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.post("/devices/{device_id}/revoke")
    def revoke_device(device_id: str) -> Dict[str, Any]:
        try:
            revoked = ecosystem.revoke_device(device_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_DEVICE_ACTION", "message": str(exc)})
        if not revoked:
            raise HTTPException(
                status_code=404,
                detail={"code": "DEVICE_NOT_FOUND", "message": f"Device '{device_id}' not found."},
            )
        return {"ok": True, "revoked": True, "device_id": device_id}

    @router.get("/health")
    def health_check() -> Dict[str, Any]:
        statuses = ecosystem.check_health_statuses()
        return {"ok": True, "devices": statuses}

    @router.post("/cleanup")
    def cleanup_expired() -> Dict[str, Any]:
        return {"ok": True, **ecosystem.cleanup_expired_state()}

    @router.post("/tasks")
    def create_task(
        payload: CreateCrossDeviceTaskRequest,
        x_device_id: Optional[str] = Header(default=None),
        x_device_token: Optional[str] = Header(default=None),
        x_device_timestamp: Optional[str] = Header(default=None),
        x_device_nonce: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _authenticate_companion_if_required(
            payload.originating_device_id,
            x_device_id,
            x_device_token,
            x_device_timestamp,
            x_device_nonce,
        )
        try:
            task = ecosystem.create_cross_device_task(
                title=payload.title,
                originating_device_id=payload.originating_device_id,
                execution_device_id=payload.execution_device_id,
                payload=payload.payload,
                approval_token=payload.approval_token,
            )
            return {"ok": True, "task": task.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_TASK_REQUEST", "message": str(exc)})

    @router.get("/tasks")
    def list_tasks(device_id: Optional[str] = None, limit: int = Query(default=50, ge=1, le=200)) -> Dict[str, Any]:
        tasks = ecosystem.list_tasks(device_id=device_id, limit=limit)
        return {"ok": True, "tasks": tasks, "count": len(tasks)}

    @router.post("/tasks/{task_id}/status")
    def update_task(
        task_id: str,
        payload: UpdateTaskStatusRequest,
        x_device_id: Optional[str] = Header(default=None),
        x_device_token: Optional[str] = Header(default=None),
        x_device_timestamp: Optional[str] = Header(default=None),
        x_device_nonce: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _authenticate_companion_if_required(None, x_device_id, x_device_token, x_device_timestamp, x_device_nonce)
        try:
            task = ecosystem.update_task_status(task_id, payload.status, payload.result)
            return {"ok": True, "task": task.to_dict()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"code": "TASK_NOT_FOUND", "message": str(exc)})

    @router.get("/sync")
    def list_sync(scope: Optional[str] = None, scope_id: Optional[str] = None) -> Dict[str, Any]:
        records = ecosystem.list_sync_records(scope=scope, scope_id=scope_id)
        return {"ok": True, "records": records, "count": len(records)}

    @router.post("/sync")
    def put_sync(
        payload: PutSyncRecordRequest,
        x_device_id: Optional[str] = Header(default=None),
        x_device_token: Optional[str] = Header(default=None),
        x_device_timestamp: Optional[str] = Header(default=None),
        x_device_nonce: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _authenticate_companion_if_required(
            payload.device_id,
            x_device_id,
            x_device_token,
            x_device_timestamp,
            x_device_nonce,
        )
        try:
            rec = ecosystem.put_sync_record(
                key=payload.key,
                scope=payload.scope,
                scope_id=payload.scope_id,
                data=payload.data,
                device_id=payload.device_id,
                expected_version=payload.expected_version,
            )
            return {"ok": True, "record": rec.to_dict()}
        except DeviceConflictError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.get("/audit")
    def audit_trail(limit: int = Query(default=50, ge=1, le=200)) -> Dict[str, Any]:
        trail = ecosystem.get_audit_trail(limit=limit)
        return {"ok": True, "audit_trail": trail, "count": len(trail)}

    return router
