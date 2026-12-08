"""Phase 11 FastAPI routes for unified tool registry, agent coordination, and multi-step plans."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..core.intelligence_orchestrator import IntelligenceOrchestrator


class CreateUnifiedPlanRequest(BaseModel):
    request: str = Field(..., min_length=1, max_length=16000)
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
    )
    destination: Optional[str] = Field(default=None, max_length=1024)
    use_llm: bool = True


class ExecuteUnifiedPlanRequest(BaseModel):
    approval_tokens: Optional[Dict[str, str]] = None


class DenyApprovalRequest(BaseModel):
    reason: str = Field(default="Denied by user", max_length=300)


def create_unified_router(
    orchestrator: IntelligenceOrchestrator,
    auth_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/ai/unified",
        tags=["unified-intelligence"],
        dependencies=[Depends(auth_dependency)],
    )

    @router.get("/tools")
    def list_tools(only_available: bool = False) -> Dict[str, Any]:
        tools = orchestrator.tool_registry.list_tools(only_available=only_available)
        return {
            "ok": True,
            "count": len(tools),
            "only_available": only_available,
            "tools": tools,
        }

    @router.get("/agents")
    def list_agents(activity_limit: int = 30) -> Dict[str, Any]:
        return {
            "ok": True,
            "agents": orchestrator.agent_coordinator.list_agents(),
            "recent_activity": orchestrator.agent_coordinator.get_activity_summary(
                limit=max(1, min(200, activity_limit))
            ),
        }

    @router.post("/plan")
    def create_plan(payload: CreateUnifiedPlanRequest) -> Dict[str, Any]:
        plan = orchestrator.plan_unified_task(
            user_request=payload.request,
            session_id=payload.session_id,
            destination=payload.destination,
            use_llm=payload.use_llm,
        )
        return {"ok": True, "plan": plan.to_dict()}

    @router.get("/plans")
    def list_plans(session_id: Optional[str] = None) -> Dict[str, Any]:
        return {"ok": True, "plans": orchestrator.task_planner.list_plans(session_id=session_id)}

    @router.get("/plans/{plan_id}")
    def get_plan(plan_id: str) -> Dict[str, Any]:
        plan = orchestrator.task_planner.get_plan(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail={"code": "PLAN_NOT_FOUND", "message": "Plan not found."})
        return {"ok": True, "plan": plan.to_dict()}

    @router.post("/plans/{plan_id}/execute")
    def execute_plan(plan_id: str, payload: ExecuteUnifiedPlanRequest) -> Dict[str, Any]:
        plan = orchestrator.task_planner.execute_plan(
            plan_id,
            approval_tokens=payload.approval_tokens,
        )
        return {"ok": True, "plan": plan.to_dict()}

    @router.post("/plans/{plan_id}/execute/stream")
    def execute_plan_stream(plan_id: str, payload: ExecuteUnifiedPlanRequest) -> StreamingResponse:
        if orchestrator.task_planner.get_plan(plan_id) is None:
            raise HTTPException(status_code=404, detail={"code": "PLAN_NOT_FOUND", "message": "Plan not found."})
        return StreamingResponse(
            orchestrator.stream_plan_sse(plan_id, approval_tokens=payload.approval_tokens),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/plans/{plan_id}/pause")
    def pause_plan(plan_id: str) -> Dict[str, Any]:
        plan = orchestrator.task_planner.pause_plan(plan_id)
        return {"ok": True, "plan": plan.to_dict()}

    @router.post("/plans/{plan_id}/resume")
    def resume_plan(plan_id: str, payload: ExecuteUnifiedPlanRequest) -> Dict[str, Any]:
        plan = orchestrator.task_planner.resume_plan(plan_id, approval_tokens=payload.approval_tokens)
        return {"ok": True, "plan": plan.to_dict()}

    @router.post("/plans/{plan_id}/cancel")
    def cancel_plan(plan_id: str) -> Dict[str, Any]:
        plan = orchestrator.task_planner.cancel_plan(plan_id)
        return {"ok": True, "plan": plan.to_dict()}

    @router.post("/plans/{plan_id}/rollback")
    def rollback_plan(plan_id: str) -> Dict[str, Any]:
        return orchestrator.task_planner.rollback_plan(plan_id)

    @router.post("/understand")
    def understand_request(payload: CreateUnifiedPlanRequest) -> Dict[str, Any]:
        intent = orchestrator.understand_request(
            user_request=payload.request,
            session_id=payload.session_id,
            destination=payload.destination,
            use_llm=payload.use_llm,
        )
        return {"ok": True, "intent": intent.to_dict()}

    @router.post("/plans/{plan_id}/replan")
    def replan_failed(plan_id: str) -> Dict[str, Any]:
        plan = orchestrator.task_planner.replan_failed_step(plan_id)
        return {"ok": True, "plan": plan.to_dict()}

    @router.get("/plans/{plan_id}/reflection")
    def get_plan_reflection(plan_id: str) -> Dict[str, Any]:
        plan = orchestrator.task_planner.get_plan(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail={"code": "PLAN_NOT_FOUND", "message": "Plan not found."})
        return {
            "ok": True,
            "plan_id": plan_id,
            "replan_count": plan.replan_count,
            "reflections": plan.reflections,
            "final_verification_report": plan.final_verification_report,
            "messages": orchestrator.agent_coordinator.get_messages(plan_id=plan_id, limit=80),
        }

    @router.get("/history")
    def list_history(session_id: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
        return {
            "ok": True,
            "history": orchestrator.task_planner.list_history(
                session_id=session_id,
                limit=max(1, min(200, limit)),
            ),
        }

    @router.get("/messages")
    def list_messages(plan_id: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
        return {
            "ok": True,
            "messages": orchestrator.agent_coordinator.get_messages(
                plan_id=plan_id,
                limit=max(1, min(200, limit)),
            ),
        }

    @router.post("/approvals/{request_id}/approve")
    def approve_request(request_id: str) -> Dict[str, Any]:
        req = orchestrator.task_engine.permissions.approve_request(request_id)
        return {"ok": True, "approval": req.to_dict(include_token=True)}

    @router.post("/approvals/{request_id}/deny")
    def deny_request(request_id: str, payload: Optional[DenyApprovalRequest] = None) -> Dict[str, Any]:
        reason = payload.reason if payload else "Denied by user"
        req = orchestrator.task_engine.permissions.deny_request(request_id, reason=reason)
        affected_plans = orchestrator.task_planner.handle_approval_denied(request_id, reason=reason)
        affected_tasks = orchestrator.task_engine.handle_approval_denied(request_id, reason=reason)
        return {
            "ok": True,
            "approval": req.to_dict(include_token=False),
            "affected_plans": affected_plans,
            "affected_tasks": affected_tasks,
        }

    return router
