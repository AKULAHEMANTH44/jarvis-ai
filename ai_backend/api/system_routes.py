"""Phase 16 FastAPI System Diagnostics, Backup, Recovery & Maintenance routes."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.diagnostics_backup import SystemDiagnosticsAndBackupService
from ..devices.permission_manager import PathViolationError


class ExportBackupRequest(BaseModel):
    include_memories: bool = True
    include_checkpoints: bool = True
    include_config: bool = True
    project_id: Optional[str] = Field(default=None, max_length=64)
    write_to_approved_dir: Optional[str] = Field(default=None, max_length=300)


class RestoreBackupRequest(BaseModel):
    bundle: Dict[str, Any]
    user_approved: bool = True
    dry_run: bool = True
    confirm_overwrite: bool = False


def create_system_router(
    diag_service: SystemDiagnosticsAndBackupService,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/ai/system",
        tags=["local-ai-system-diagnostics"],
        dependencies=[Depends(auth_dependency)],
    )

    @router.get("/diagnostics")
    def get_diagnostics() -> Dict[str, Any]:
        return diag_service.generate_diagnostic_report()

    @router.get("/config-backup")
    def get_secret_free_config() -> Dict[str, Any]:
        return {"ok": True, "config": diag_service.build_secret_free_config_backup()}

    @router.post("/backup/export")
    def export_backup(payload: ExportBackupRequest) -> Dict[str, Any]:
        try:
            return diag_service.create_backup_bundle(
                include_memories=payload.include_memories,
                include_checkpoints=payload.include_checkpoints,
                include_config=payload.include_config,
                project_id=payload.project_id,
                write_to_approved_dir=payload.write_to_approved_dir,
            )
        except PathViolationError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "BACKUP_ERROR", "message": str(exc)})

    @router.post("/backup/restore")
    def restore_backup(payload: RestoreBackupRequest) -> Dict[str, Any]:
        try:
            res = diag_service.preview_or_restore_backup(
                payload.bundle,
                user_approved=payload.user_approved,
                dry_run=payload.dry_run,
                confirm_overwrite=payload.confirm_overwrite,
            )
            if not res.get("ok") and res.get("conflicts_detected"):
                raise HTTPException(status_code=409, detail=res)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "RESTORE_ERROR", "message": str(exc)})

    @router.get("/recovery")
    def get_recovery_briefs(limit: int = Query(default=30, ge=1, le=100)) -> Dict[str, Any]:
        return diag_service.recover_checkpoints(limit=limit)

    @router.post("/cleanup")
    def run_cleanup() -> Dict[str, Any]:
        return diag_service.run_stale_state_cleanup()

    return router
