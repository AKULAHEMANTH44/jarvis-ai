"""Phase 13 FastAPI Memory Center routes (local-first, authenticated loopback)."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.intelligence_orchestrator import IntelligenceOrchestrator
from ..core.memory_store import MemoryConflictError


class CreateMemoryRequest(BaseModel):
    category: str = Field(default="general", min_length=1, max_length=40)
    key: str = Field(..., min_length=1, max_length=120)
    value: str = Field(..., min_length=1, max_length=2000)
    project_id: Optional[str] = Field(default=None, max_length=64)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    tags: Optional[List[str]] = Field(default=None, max_length=16)
    expires_at: Optional[float] = None
    user_approved: bool = Field(default=False, description="Must be explicitly true to persist.")
    confirm_overwrite: bool = False
    strict_conflict: bool = False
    source: str = Field(default="user_approved", max_length=64)


class CorrectMemoryRequest(BaseModel):
    value: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    category: Optional[str] = Field(default=None, min_length=1, max_length=40)
    importance: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    tags: Optional[List[str]] = Field(default=None, max_length=16)
    status: Optional[str] = Field(default=None, max_length=24)
    expires_at: Optional[float] = None
    user_approved: bool = Field(default=False, description="Must be explicitly true to save correction.")


class SearchMemoryRequest(BaseModel):
    query: str = Field(default="", max_length=1000)
    project_id: Optional[str] = Field(default=None, max_length=64)
    include_global_preferences: bool = True
    categories: Optional[List[str]] = None
    limit: int = Field(default=8, ge=1, le=50)
    token_budget: int = Field(default=600, ge=32, le=4096)


class ResolveConflictRequest(BaseModel):
    resolution: str = Field(..., pattern=r"^(keep_existing|accept_proposed|merge)$")
    merged_value: Optional[str] = Field(default=None, max_length=2000)
    note: str = Field(default="", max_length=300)
    user_approved: bool = Field(default=False)


class LifecycleMaintenanceRequest(BaseModel):
    stale_days: float = Field(default=90.0, ge=1.0, le=3650.0)
    similarity_threshold: float = Field(default=0.82, ge=0.5, le=1.0)
    mark_outdated: bool = True
    project_id: Optional[str] = Field(default=None, max_length=64)


class SaveProjectRequest(BaseModel):
    project_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(..., min_length=1, max_length=120)
    objective: str = Field(default="", max_length=1000)
    architecture: str = Field(default="", max_length=2000)
    tech_stack: Optional[List[str]] = Field(default=None, max_length=32)
    status: str = Field(default="active", max_length=48)
    decisions: Optional[List[str]] = Field(default=None, max_length=50)
    known_bugs: Optional[List[str]] = Field(default=None, max_length=50)
    pending_work: Optional[List[str]] = Field(default=None, max_length=50)
    verified_milestones: Optional[List[str]] = Field(default=None, max_length=50)
    workspace_path: str = Field(default="", max_length=400)
    user_approved: bool = Field(default=False)


class SaveSummaryRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=64)
    summary_text: str = Field(..., min_length=1, max_length=2400)
    turn_count: int = Field(default=0, ge=0, le=10000)
    project_id: Optional[str] = Field(default=None, max_length=64)
    key_topics: Optional[List[str]] = Field(default=None, max_length=12)


def create_memory_router(
    orchestrator: IntelligenceOrchestrator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/ai/memory-center",
        tags=["local-ai-memory-center"],
        dependencies=[Depends(auth_dependency)],
    )

    @router.get("/overview")
    def overview() -> Dict[str, Any]:
        return {
            "ok": True,
            "health": orchestrator.memory_store.get_health_status(),
            "embedding": orchestrator.embedding_provider.get_status(),
            "pending_conflicts": orchestrator.memory_store.list_conflicts(status="pending"),
            "unfinished_tasks": orchestrator.continuity_manager.list_unfinished_tasks(limit=10),
        }

    @router.get("/memories")
    def list_memories(
        category: Optional[str] = None,
        project_id: Optional[str] = None,
        include_global: bool = False,
        status: str = "active",
        limit: int = Query(default=100, ge=1, le=500),
    ) -> Dict[str, Any]:
        items = orchestrator.memory_store.list_memories(
            category=category,
            project_id=project_id,
            include_global=include_global,
            status=status,
            limit=limit,
        )
        return {"ok": True, "memories": items, "count": len(items)}

    @router.post("/memories")
    def create_memory(payload: CreateMemoryRequest) -> Dict[str, Any]:
        try:
            entry = orchestrator.memory_store.save_memory(
                category=payload.category,
                key=payload.key,
                value=payload.value,
                user_approved=payload.user_approved,
                source=payload.source,
                project_id=payload.project_id,
                importance=payload.importance,
                confidence=payload.confidence,
                tags=payload.tags,
                expires_at=payload.expires_at,
                confirm_overwrite=payload.confirm_overwrite,
                strict_conflict=payload.strict_conflict,
            )
            orchestrator.memory_retrieval.index_memory_embedding(entry["id"])
            return {"ok": True, "memory": entry}
        except MemoryConflictError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "MEMORY_CONFLICT",
                    "message": str(exc),
                    "conflict": exc.conflict,
                },
            )

    @router.post("/memories/search")
    def search_memories(payload: SearchMemoryRequest) -> Dict[str, Any]:
        result = orchestrator.memory_retrieval.retrieve(
            payload.query,
            project_id=payload.project_id,
            include_global_preferences=payload.include_global_preferences,
            categories=payload.categories,
            limit=payload.limit,
            token_budget=payload.token_budget,
            record_audit=True,
        )
        return {"ok": True, **result}

    @router.get("/memories/{memory_id}")
    def get_memory(memory_id: str) -> Dict[str, Any]:
        item = orchestrator.memory_store.get_memory(memory_id)
        if item is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "MEMORY_NOT_FOUND", "message": "Memory record not found."},
            )
        return {"ok": True, "memory": item}

    @router.post("/memories/{memory_id}/correct")
    def correct_memory(memory_id: str, payload: CorrectMemoryRequest) -> Dict[str, Any]:
        try:
            updated = orchestrator.memory_store.update_memory_correction(
                memory_id,
                value=payload.value,
                category=payload.category,
                importance=payload.importance,
                tags=payload.tags,
                status=payload.status,
                expires_at=payload.expires_at,
                user_approved=payload.user_approved,
            )
            orchestrator.memory_retrieval.index_memory_embedding(updated["id"])
            return {"ok": True, "memory": updated}
        except KeyError as exc:
            raise HTTPException(
                status_code=404,
                detail={"code": "MEMORY_NOT_FOUND", "message": str(exc)},
            )

    @router.post("/memories/{memory_id}/archive")
    def archive_memory(memory_id: str, user_approved: bool = True) -> Dict[str, Any]:
        archived = orchestrator.memory_store.archive_memory(memory_id, user_approved=user_approved)
        if not archived:
            raise HTTPException(
                status_code=404,
                detail={"code": "MEMORY_NOT_FOUND", "message": "Memory record not found."},
            )
        return {"ok": True, "archived": True, "memory_id": memory_id}

    @router.post("/memories/{memory_id}/restore")
    def restore_memory(memory_id: str, user_approved: bool = True) -> Dict[str, Any]:
        restored = orchestrator.memory_store.restore_memory(memory_id, user_approved=user_approved)
        if not restored:
            raise HTTPException(
                status_code=404,
                detail={"code": "MEMORY_NOT_FOUND", "message": "Memory record not found."},
            )
        return {"ok": True, "restored": True, "memory_id": memory_id}

    @router.get("/summarize")
    def summarize_memories(
        project_id: Optional[str] = None,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            **orchestrator.memory_retrieval.summarize_memories(project_id=project_id, limit=limit),
        }

    @router.delete("/memories/{memory_id}")
    def delete_memory(memory_id: str) -> Dict[str, Any]:
        deleted = orchestrator.memory_store.delete_memory(memory_id)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail={"code": "MEMORY_NOT_FOUND", "message": "Memory record not found."},
            )
        return {"ok": True, "deleted": True, "memory_id": memory_id}

    @router.get("/export")
    def export_memories(
        project_id: Optional[str] = None,
        include_inactive: bool = False,
    ) -> Dict[str, Any]:
        bundle = orchestrator.memory_store.export_memories(
            project_id=project_id,
            include_inactive=include_inactive,
        )
        return {"ok": True, "export": bundle}

    @router.get("/conflicts")
    def list_conflicts(
        status: str = "pending",
        project_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            "conflicts": orchestrator.memory_store.list_conflicts(status=status, project_id=project_id),
        }

    @router.post("/conflicts/{conflict_id}/resolve")
    def resolve_conflict(conflict_id: str, payload: ResolveConflictRequest) -> Dict[str, Any]:
        try:
            resolved = orchestrator.memory_store.resolve_conflict(
                conflict_id,
                resolution=payload.resolution,
                user_approved=payload.user_approved,
                merged_value=payload.merged_value,
                note=payload.note,
            )
            return {"ok": True, "conflict": resolved}
        except KeyError as exc:
            raise HTTPException(
                status_code=404,
                detail={"code": "CONFLICT_NOT_FOUND", "message": str(exc)},
            )

    @router.post("/lifecycle/run")
    def run_lifecycle(payload: LifecycleMaintenanceRequest) -> Dict[str, Any]:
        report = orchestrator.memory_lifecycle.run_maintenance(
            stale_days=payload.stale_days,
            similarity_threshold=payload.similarity_threshold,
            mark_outdated=payload.mark_outdated,
            project_id=payload.project_id,
        )
        return {"ok": True, "maintenance": report}

    @router.get("/projects")
    def list_projects() -> Dict[str, Any]:
        return {"ok": True, "projects": orchestrator.memory_store.list_projects()}

    @router.post("/projects")
    def save_project(payload: SaveProjectRequest) -> Dict[str, Any]:
        project = orchestrator.memory_store.save_project(
            project_id=payload.project_id,
            name=payload.name,
            objective=payload.objective,
            architecture=payload.architecture,
            tech_stack=payload.tech_stack,
            status=payload.status,
            decisions=payload.decisions,
            known_bugs=payload.known_bugs,
            pending_work=payload.pending_work,
            verified_milestones=payload.verified_milestones,
            workspace_path=payload.workspace_path,
            user_approved=payload.user_approved,
        )
        return {"ok": True, "project": project}

    @router.get("/projects/{project_id}")
    def get_project(project_id: str) -> Dict[str, Any]:
        proj = orchestrator.memory_store.get_project(project_id)
        if proj is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "PROJECT_NOT_FOUND", "message": "Project space not found."},
            )
        mems = orchestrator.memory_store.list_memories(project_id=project_id, include_global=False)
        return {"ok": True, "project": proj, "memories": mems}

    @router.delete("/projects/{project_id}")
    def delete_project(project_id: str, delete_memories: bool = False) -> Dict[str, Any]:
        deleted = orchestrator.memory_store.delete_project(project_id, delete_memories=delete_memories)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail={"code": "PROJECT_NOT_FOUND", "message": "Project space not found."},
            )
        return {"ok": True, "deleted": True, "project_id": project_id}

    @router.get("/summaries")
    def list_summaries(
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        limit: int = Query(default=30, ge=1, le=200),
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            "summaries": orchestrator.memory_store.list_conversation_summaries(
                session_id=session_id,
                project_id=project_id,
                limit=limit,
            ),
        }

    @router.post("/summaries")
    def save_summary(payload: SaveSummaryRequest) -> Dict[str, Any]:
        entry = orchestrator.memory_store.save_conversation_summary(
            session_id=payload.session_id,
            summary_text=payload.summary_text,
            turn_count=payload.turn_count,
            project_id=payload.project_id,
            key_topics=payload.key_topics,
        )
        return {"ok": True, "summary": entry}

    @router.get("/retrievals")
    def list_retrievals(
        project_id: Optional[str] = None,
        limit: int = Query(default=40, ge=1, le=200),
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            "retrievals": orchestrator.memory_store.list_retrieval_history(
                limit=limit,
                project_id=project_id,
            ),
        }

    @router.get("/continuity")
    def list_unfinished(
        session_id: Optional[str] = None,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            "unfinished_tasks": orchestrator.continuity_manager.list_unfinished_tasks(
                session_id=session_id,
                limit=limit,
            ),
        }

    @router.get("/continuity/{plan_id}")
    def get_restoration_brief(plan_id: str) -> Dict[str, Any]:
        brief = orchestrator.continuity_manager.build_restoration_brief(plan_id)
        if brief is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "CHECKPOINT_NOT_FOUND", "message": "Task checkpoint not found."},
            )
        return {"ok": True, "brief": brief}

    return router
