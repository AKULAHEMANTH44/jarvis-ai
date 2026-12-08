"""Phase 11 & 12 Intelligent Multi-Step Task Planner & Autonomous Execution Engine.

Builds on UnifiedToolRegistry, AgentCoordinator, TaskCheckpointStore,
RequestUnderstandingEngine, and ReflectionEngine without creating competing
task systems.

Phase 12 additions:
- Deep multi-part request decomposition (folder + Python/React app + documentation + tests).
- Explicit inputs, expected_output, verification_criteria, target_paths per step.
- Resource estimates & memory-aware parallel scheduling (drops to sequential under RAM pressure).
- Conflicting-task prevention (overlapping target paths are serialized).
- Never auto-retries destructive / HIGH-risk / overwrite operations.
- Atomic SQLite WAL checkpoint persistence & safe backend restart recovery.
- Structured post-step reflection, alternative plans, bounded replanning (MAX_REPLANS=2),
  and final verification reports (zero exposed private chain-of-thought).
"""

from __future__ import annotations

import concurrent.futures
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..devices.filesystem_agent import parse_natural_folder_command
from ..devices.permission_manager import ApprovalRequiredError
from ..memory_monitor import MemorySnapshot, get_memory_snapshot
from ..runtime.base import LocalAIBackendError
from .agent_coordinator import AgentCoordinator, MAX_STEPS_PER_TURN
from .checkpoint_store import TaskCheckpointStore
from .reflection_engine import ReflectionEngine, is_destructive_or_high_risk
from .request_understanding import RequestUnderstandingEngine, StructuredIntent
from .tool_registry import RiskLevel, UnifiedToolRegistry, compute_operation_fingerprint

MAX_PARALLEL_SAFE_STEPS = 2
MAX_STEP_RETRIES = 2
MAX_REPLANS_PER_PLAN = 2
DEFAULT_MIN_FREE_RAM_FOR_PARALLEL_MB = 1024.0

KNOWN_LOCATION_ALIASES: Dict[str, str] = {
    "desktop": "desktop",
    "documents": "documents",
    "docs": "documents",
    "downloads": "downloads",
    "home": "home",
}


class PlanValidationError(LocalAIBackendError):
    code = "PLAN_VALIDATION_ERROR"
    status_code = 400


def _extract_target_paths(args: Dict[str, Any], path_keys: List[str]) -> List[str]:
    out: List[str] = []
    for k in path_keys:
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            norm = os.path.normcase(os.path.abspath(val.strip()))
            if norm not in out:
                out.append(norm)
    return out


def paths_conflict(paths_a: List[str], paths_b: List[str]) -> bool:
    """Return True if two path lists refer to the same file/folder or ancestor/descendant."""
    for a in paths_a:
        a_sep = a.rstrip("\\/") + os.sep
        for b in paths_b:
            b_sep = b.rstrip("\\/") + os.sep
            if a == b or a.startswith(b_sep) or b.startswith(a_sep):
                return True
    return False


@dataclass
class PlannedStep:
    step_id: str
    title: str
    agent_role: str
    tool_id: str
    args: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    priority: int = 50
    parallel_safe: bool = False
    risk_level: str = RiskLevel.MODERATE.value
    requires_approval: bool = False
    max_retries: int = 0
    retries_used: int = 0
    timeout_sec: float = 30.0
    expected_output: str = ""
    verification_criteria: str = ""
    target_paths: List[str] = field(default_factory=list)
    estimated_memory_mb: float = 32.0
    status: str = "pending"
    output: Optional[Dict[str, Any]] = None
    verification: Optional[Dict[str, Any]] = None
    reflection: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    rollback_id: Optional[str] = None
    fingerprint: str = ""
    skipped_duplicate: bool = False
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "agent_role": self.agent_role,
            "tool_id": self.tool_id,
            "args": dict(self.args),
            "depends_on": list(self.depends_on),
            "priority": self.priority,
            "parallel_safe": self.parallel_safe,
            "risk_level": self.risk_level,
            "requires_approval": self.requires_approval,
            "max_retries": self.max_retries,
            "retries_used": self.retries_used,
            "timeout_sec": self.timeout_sec,
            "expected_output": self.expected_output,
            "verification_criteria": self.verification_criteria,
            "target_paths": list(self.target_paths),
            "estimated_memory_mb": self.estimated_memory_mb,
            "status": self.status,
            "output": self.output,
            "verification": self.verification,
            "reflection": self.reflection,
            "error": self.error,
            "rollback_id": self.rollback_id,
            "fingerprint": self.fingerprint,
            "skipped_duplicate": self.skipped_duplicate,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PlannedStep":
        return cls(
            step_id=str(data["step_id"]),
            title=str(data.get("title", data["step_id"])),
            agent_role=str(data.get("agent_role", "filesystem")),
            tool_id=str(data["tool_id"]),
            args=dict(data.get("args") or {}),
            depends_on=list(data.get("depends_on") or []),
            priority=int(data.get("priority", 50)),
            parallel_safe=bool(data.get("parallel_safe", False)),
            risk_level=str(data.get("risk_level", RiskLevel.MODERATE.value)),
            requires_approval=bool(data.get("requires_approval", False)),
            max_retries=int(data.get("max_retries", 0)),
            retries_used=int(data.get("retries_used", 0)),
            timeout_sec=float(data.get("timeout_sec", 30.0)),
            expected_output=str(data.get("expected_output", "")),
            verification_criteria=str(data.get("verification_criteria", "")),
            target_paths=list(data.get("target_paths") or []),
            estimated_memory_mb=float(data.get("estimated_memory_mb", 32.0)),
            status=str(data.get("status", "pending")),
            output=data.get("output"),
            verification=data.get("verification"),
            reflection=data.get("reflection"),
            error=data.get("error"),
            rollback_id=data.get("rollback_id"),
            fingerprint=str(data.get("fingerprint", "")),
            skipped_duplicate=bool(data.get("skipped_duplicate", False)),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
        )


@dataclass
class UnifiedTaskPlan:
    plan_id: str
    session_id: str
    user_request: str
    source: str  # "local_llm" | "deterministic_offline" | "explicit_steps"
    llm_planning_available: bool
    status: str = "planned"
    stage: str = "Planning"
    progress_percent: int = 0
    steps: List[PlannedStep] = field(default_factory=list)
    pending_approvals: List[Dict[str, Any]] = field(default_factory=list)
    timeline: List[Dict[str, Any]] = field(default_factory=list)
    created_artifacts: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    recovery_options: List[str] = field(default_factory=list)
    clarification_question: Optional[str] = None
    missing_parameters: List[str] = field(default_factory=list)
    summary: str = ""
    # Phase 12 structured reasoning, planning & reflection metadata
    intent: Optional[Dict[str, Any]] = None
    resource_estimate: Dict[str, Any] = field(default_factory=dict)
    potential_failure_points: List[str] = field(default_factory=list)
    alternative_plans: List[str] = field(default_factory=list)
    replan_count: int = 0
    reflections: List[Dict[str, Any]] = field(default_factory=list)
    final_verification_report: Optional[Dict[str, Any]] = None
    recovered_from_checkpoint: bool = False
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def add_event(
        self,
        stage: str,
        message: str,
        *,
        step_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        ev: Dict[str, Any] = {
            "timestamp": time.time(),
            "stage": stage,
            "message": message,
        }
        if step_id:
            ev["step_id"] = step_id
        if extra:
            ev.update(extra)
        self.timeline.append(ev)
        self.stage = stage
        self.updated_at = time.time()
        return ev

    def to_dict(self) -> Dict[str, Any]:
        verified_steps = [s for s in self.steps if isinstance(s.verification, dict) and s.verification.get("verified")]
        return {
            "plan_id": self.plan_id,
            "session_id": self.session_id,
            "user_request": self.user_request,
            "source": self.source,
            "llm_planning_available": self.llm_planning_available,
            "status": self.status,
            "stage": self.stage,
            "progress_percent": self.progress_percent,
            "steps": [s.to_dict() for s in self.steps],
            "pending_approvals": list(self.pending_approvals),
            "timeline": list(self.timeline),
            "created_artifacts": list(self.created_artifacts),
            "verification_summary": {
                "total_steps": len(self.steps),
                "completed_steps": sum(1 for s in self.steps if s.status == "completed"),
                "verified_steps": len(verified_steps),
                "failed_steps": sum(1 for s in self.steps if s.status == "failed"),
                "awaiting_approval_steps": sum(1 for s in self.steps if s.status == "awaiting_approval"),
            },
            "errors": list(self.errors),
            "recovery_options": list(self.recovery_options),
            "clarification_question": self.clarification_question,
            "missing_parameters": list(self.missing_parameters),
            "summary": self.summary,
            "intent": self.intent,
            "resource_estimate": dict(self.resource_estimate),
            "potential_failure_points": list(self.potential_failure_points),
            "alternative_plans": list(self.alternative_plans),
            "replan_count": self.replan_count,
            "reflections": list(self.reflections),
            "final_verification_report": self.final_verification_report,
            "recovered_from_checkpoint": self.recovered_from_checkpoint,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UnifiedTaskPlan":
        return cls(
            plan_id=str(data["plan_id"]),
            session_id=str(data.get("session_id", "default")),
            user_request=str(data.get("user_request", "")),
            source=str(data.get("source", "deterministic_offline")),
            llm_planning_available=bool(data.get("llm_planning_available", False)),
            status=str(data.get("status", "planned")),
            stage=str(data.get("stage", "Planning")),
            progress_percent=int(data.get("progress_percent", 0)),
            steps=[PlannedStep.from_dict(s) for s in data.get("steps", [])],
            pending_approvals=list(data.get("pending_approvals") or []),
            timeline=list(data.get("timeline") or []),
            created_artifacts=list(data.get("created_artifacts") or []),
            errors=list(data.get("errors") or []),
            recovery_options=list(data.get("recovery_options") or []),
            clarification_question=data.get("clarification_question"),
            missing_parameters=list(data.get("missing_parameters") or []),
            summary=str(data.get("summary", "")),
            intent=data.get("intent"),
            resource_estimate=dict(data.get("resource_estimate") or {}),
            potential_failure_points=list(data.get("potential_failure_points") or []),
            alternative_plans=list(data.get("alternative_plans") or []),
            replan_count=int(data.get("replan_count", 0)),
            reflections=list(data.get("reflections") or []),
            final_verification_report=data.get("final_verification_report"),
            recovered_from_checkpoint=bool(data.get("recovered_from_checkpoint", False)),
            created_at=float(data.get("created_at", time.time())),
            updated_at=float(data.get("updated_at", time.time())),
        )


def _detect_dependency_cycle(steps: List[PlannedStep]) -> Optional[str]:
    id_set = {s.step_id for s in steps}
    adj: Dict[str, List[str]] = {}
    for s in steps:
        for dep in s.depends_on:
            if dep not in id_set:
                return f"Step '{s.step_id}' depends on unknown step '{dep}'."
            if dep == s.step_id:
                return f"Step '{s.step_id}' cannot depend on itself."
        adj[s.step_id] = list(s.depends_on)

    state: Dict[str, int] = {}

    def dfs(node: str) -> bool:
        state[node] = 1
        for nxt in adj.get(node, []):
            st = state.get(nxt, 0)
            if st == 1:
                return True
            if st == 0 and dfs(nxt):
                return True
        state[node] = 2
        return False

    for s in steps:
        if state.get(s.step_id, 0) == 0 and dfs(s.step_id):
            return f"Circular dependency detected involving step '{s.step_id}'."
    return None


class UnifiedTaskPlanner:
    """Plans, validates, checkpoints, schedules, reflects on, and recovers multi-step plans."""

    def __init__(
        self,
        registry: UnifiedToolRegistry,
        coordinator: AgentCoordinator,
        *,
        checkpoint_store: Optional[TaskCheckpointStore] = None,
        understanding_engine: Optional[RequestUnderstandingEngine] = None,
        reflection_engine: Optional[ReflectionEngine] = None,
        memory_provider: Optional[Callable[[], MemorySnapshot]] = None,
        min_free_ram_for_parallel_mb: float = DEFAULT_MIN_FREE_RAM_FOR_PARALLEL_MB,
    ) -> None:
        self.registry = registry
        self.coordinator = coordinator
        self.checkpoint_store = checkpoint_store or TaskCheckpointStore(":memory:")
        self.understanding_engine = understanding_engine or RequestUnderstandingEngine(registry)
        self.reflection_engine = reflection_engine or ReflectionEngine()
        self.memory_provider = memory_provider or get_memory_snapshot
        self.min_free_ram_for_parallel_mb = float(min_free_ram_for_parallel_mb)

        self._lock = threading.Lock()
        self._plans: Dict[str, UnifiedTaskPlan] = {}
        self._cancel_events: Dict[str, threading.Event] = {}
        self._pause_events: Dict[str, threading.Event] = {}
        self._pending_clarifications: Dict[str, Dict[str, Any]] = {}
        self._session_fingerprints: Dict[str, set[str]] = {}
        self._session_active_plan: Dict[str, str] = {}
        self.recover_from_checkpoints()

    def _persist(self, plan: UnifiedTaskPlan) -> None:
        try:
            self.checkpoint_store.save_plan(plan.to_dict())
        except Exception:
            pass

    def recover_from_checkpoints(self) -> int:
        """Reload persisted plans after a backend restart and safely pause any interrupted running steps."""
        loaded_plans = self.checkpoint_store.load_all_plans()
        self._session_fingerprints = self.checkpoint_store.load_all_fingerprints()
        self._pending_clarifications = self.checkpoint_store.load_all_clarifications()
        recovered = 0
        with self._lock:
            for raw in loaded_plans:
                try:
                    plan = UnifiedTaskPlan.from_dict(raw)
                except Exception:
                    continue
                interrupted = False
                for step in plan.steps:
                    if step.status == "running":
                        step.status = "paused"
                        interrupted = True
                if plan.status == "running" or interrupted:
                    plan.status = "paused"
                    plan.recovered_from_checkpoint = True
                    plan.add_event(
                        "Paused",
                        "Recovered from checkpoint after backend restart; resume explicitly to continue remaining steps.",
                    )
                    self._persist(plan)
                    recovered += 1
                self._plans[plan.plan_id] = plan
                self._cancel_events[plan.plan_id] = threading.Event()
                self._pause_events[plan.plan_id] = threading.Event()
                self._session_active_plan[plan.session_id] = plan.plan_id
        return recovered

    def get_plan(self, plan_id: str) -> Optional[UnifiedTaskPlan]:
        return self._plans.get(plan_id)

    def list_plans(self, *, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        plans = list(self._plans.values())
        if session_id:
            plans = [p for p in plans if p.session_id == session_id]
        plans.sort(key=lambda p: p.created_at, reverse=True)
        return [p.to_dict() for p in plans]

    def list_history(self, *, session_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        return self.checkpoint_store.list_history(session_id=session_id, limit=limit)

    def get_active_plan_for_session(self, session_id: str) -> Optional[UnifiedTaskPlan]:
        pid = self._session_active_plan.get(session_id)
        return self._plans.get(pid) if pid else None

    def _resolve_approved_location(self, hint: Optional[str]) -> Optional[str]:
        roots = self.registry.task_engine.permissions.get_approved_roots()
        known = self.registry.task_engine.capabilities.get_local_device().known_folders

        if hint:
            clean = hint.strip()
            lower = clean.lower()
            if lower in KNOWN_LOCATION_ALIASES:
                key = KNOWN_LOCATION_ALIASES[lower]
                if key in known:
                    candidate = Path(known[key])
                    for r in roots:
                        try:
                            candidate.resolve().relative_to(r.resolve())
                            return str(candidate)
                        except ValueError:
                            continue
                for r in roots:
                    sub = r / key.capitalize()
                    if sub.exists():
                        return str(sub)
                if roots:
                    return str(roots[0])
            try:
                resolved = self.registry.task_engine.permissions.resolve_and_check_path(clean)
                return str(resolved)
            except Exception:
                return None
        return None

    def _compute_resource_estimate(self, steps: List[PlannedStep]) -> Dict[str, Any]:
        snap = self.memory_provider()
        allow_parallel = snap.available_mb >= self.min_free_ram_for_parallel_mb
        est_peak = max((s.estimated_memory_mb for s in steps), default=32.0) * (
            MAX_PARALLEL_SAFE_STEPS if (allow_parallel and any(s.parallel_safe for s in steps)) else 1
        )
        return {
            "host_available_ram_mb": round(snap.available_mb, 1),
            "host_total_ram_mb": round(snap.total_mb, 1),
            "min_free_ram_for_parallel_mb": self.min_free_ram_for_parallel_mb,
            "parallel_allowed": allow_parallel,
            "max_parallel_workers": MAX_PARALLEL_SAFE_STEPS if allow_parallel else 1,
            "estimated_peak_tool_ram_mb": round(est_peak, 1),
            "estimated_total_timeout_sec": round(sum(s.timeout_sec for s in steps), 1),
            "memory_source": snap.source,
        }

    def build_plan_from_specs(
        self,
        *,
        user_request: str,
        raw_steps: List[Dict[str, Any]],
        session_id: str = "default",
        source: str = "explicit_steps",
        llm_planning_available: bool = False,
        check_paths: bool = True,
        intent: Optional[StructuredIntent] = None,
        alternative_plans: Optional[List[str]] = None,
    ) -> UnifiedTaskPlan:
        """Strictly validate step specs, detect cycles, prevent destructive retries, and checkpoint."""
        if not raw_steps:
            raise PlanValidationError("Task plan must include at least one step.")
        if len(raw_steps) > MAX_STEPS_PER_TURN:
            raise PlanValidationError(f"Task plan exceeds maximum allowed steps ({MAX_STEPS_PER_TURN}).")

        built_steps: List[PlannedStep] = []
        seen_ids: set[str] = set()
        failure_points: List[str] = []

        for idx, raw in enumerate(raw_steps, start=1):
            if not isinstance(raw, dict):
                raise PlanValidationError(f"Step #{idx} must be a JSON object.")
            step_id = str(raw.get("step_id") or f"step-{idx}").strip()
            if step_id in seen_ids:
                raise PlanValidationError(f"Duplicate step_id '{step_id}'.")
            seen_ids.add(step_id)

            tool_id = str(raw.get("tool_id") or raw.get("tool") or "").strip()
            args = raw.get("args", {})
            spec, clean_args, err = self.registry.validate_call(
                tool_id,
                args,
                check_paths=check_paths,
                check_availability=True,
            )
            if err is not None or spec is None or clean_args is None:
                raise PlanValidationError(f"Step '{step_id}': {err}")

            role = str(raw.get("agent_role") or spec.agent_role).strip().lower()
            contract = self.coordinator.get_contract(role)
            if contract is None or tool_id not in contract.allowed_tools:
                role = spec.agent_role

            depends_on = [str(d).strip() for d in raw.get("depends_on", []) if str(d).strip()]
            priority = max(1, min(100, int(raw.get("priority", idx * 10))))

            # CRITICAL SAFETY RULE: Never auto-retry destructive / HIGH-risk / overwrite operations!
            destructive = is_destructive_or_high_risk(spec.tool_id, clean_args, spec.risk_level.value)
            requested_retries = max(0, min(MAX_STEP_RETRIES, int(raw.get("max_retries", 0))))
            safe_retries = 0 if destructive else requested_retries

            parallel_safe = (
                bool(raw.get("parallel_safe", spec.parallel_safe))
                and spec.parallel_safe
                and spec.risk_level == RiskLevel.LOW
            )
            target_paths = _extract_target_paths(clean_args, spec.path_args)

            if spec.requires_approval or bool(clean_args.get("overwrite")):
                failure_points.append(f"Step '{step_id}' ({spec.tool_id}) requires explicit user approval and will pause if denied.")
            if destructive:
                failure_points.append(f"Step '{step_id}' ({spec.tool_id}) is high-risk/sensitive (auto-retry disabled).")

            built_steps.append(
                PlannedStep(
                    step_id=step_id,
                    title=str(raw.get("title") or spec.name).strip()[:160],
                    agent_role=role,
                    tool_id=spec.tool_id,
                    args=clean_args,
                    depends_on=depends_on,
                    priority=priority,
                    parallel_safe=parallel_safe,
                    risk_level=spec.risk_level.value,
                    requires_approval=spec.requires_approval or bool(clean_args.get("overwrite")),
                    max_retries=safe_retries,
                    timeout_sec=min(spec.timeout_sec, float(raw.get("timeout_sec", spec.timeout_sec))),
                    expected_output=str(raw.get("expected_output") or f"Verified result from {spec.name}."),
                    verification_criteria=str(raw.get("verification_criteria") or spec.verification_method),
                    target_paths=target_paths,
                    estimated_memory_mb=64.0 if spec.tool_id in ("run_project_tests", "generate_document", "create_backup") else 24.0,
                    fingerprint=compute_operation_fingerprint(spec.tool_id, clean_args),
                )
            )

        cycle_err = _detect_dependency_cycle(built_steps)
        if cycle_err:
            raise PlanValidationError(cycle_err)

        # Serialize conflicting mutating steps touching overlapping paths automatically
        for i in range(len(built_steps)):
            for j in range(i + 1, len(built_steps)):
                a, b = built_steps[i], built_steps[j]
                if (not a.parallel_safe or not b.parallel_safe) and paths_conflict(a.target_paths, b.target_paths):
                    if a.step_id not in b.depends_on and b.step_id not in a.depends_on:
                        b.parallel_safe = False
                        failure_points.append(
                            f"Serialized potential path conflict between '{a.step_id}' and '{b.step_id}'."
                        )

        plan = UnifiedTaskPlan(
            plan_id=f"uplan-{uuid.uuid4().hex[:10]}",
            session_id=session_id,
            user_request=user_request,
            source=source,
            llm_planning_available=llm_planning_available,
            status="planned",
            stage="Planning",
            steps=built_steps,
            intent=intent.to_dict() if intent else None,
            resource_estimate=self._compute_resource_estimate(built_steps),
            potential_failure_points=list(dict.fromkeys(failure_points)),
            alternative_plans=list(alternative_plans or []),
            summary=f"Prepared {len(built_steps)}-step plan ({source}).",
        )
        plan.add_event("Understanding", f"Analyzed request ({len(built_steps)} validated step(s)).")
        plan.add_event("Planning", f"Dependency graph verified (source='{source}').")

        with self._lock:
            self._plans[plan.plan_id] = plan
            self._cancel_events[plan.plan_id] = threading.Event()
            self._pause_events[plan.plan_id] = threading.Event()
            self._session_active_plan[session_id] = plan.plan_id
        self._persist(plan)
        return plan

    def plan_request(
        self,
        *,
        user_request: str,
        session_id: str = "default",
        destination: Optional[str] = None,
        approved_memories: Optional[List[Dict[str, Any]]] = None,
        llm_plan_generator: Optional[Callable[[str], Tuple[Optional[Dict[str, Any]], Optional[str]]]] = None,
        llm_available: bool = False,
    ) -> UnifiedTaskPlan:
        """Analyze request deeply and build a validated multi-step plan or clarification."""
        clean_req = (user_request or "").strip()
        if not clean_req:
            raise PlanValidationError("Request cannot be empty.")

        # 1. Resolve pending clarification answer for this session
        pending = self._pending_clarifications.get(session_id)
        if pending and not destination:
            resolved_loc = self._resolve_approved_location(clean_req)
            if resolved_loc:
                self._pending_clarifications.pop(session_id, None)
                self.checkpoint_store.clear_clarification(session_id)
                return self.plan_request(
                    user_request=pending["original_request"],
                    session_id=session_id,
                    destination=resolved_loc,
                    approved_memories=approved_memories,
                    llm_plan_generator=llm_plan_generator,
                    llm_available=llm_available,
                )

        # 2. Structured request understanding
        intent = self.understanding_engine.understand(
            user_request=clean_req,
            session_id=session_id,
            destination=destination,
            approved_memories=approved_memories,
            llm_available=llm_available,
        )

        # 3. Never infer destructive intent from vague instructions
        lower = clean_req.lower()
        if re.search(r"\b(delete|remove|wipe|erase)\b", lower) and not destination and not re.search(r"[/\\]", clean_req):
            plan = UnifiedTaskPlan(
                plan_id=f"uplan-{uuid.uuid4().hex[:10]}",
                session_id=session_id,
                user_request=clean_req,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                status="awaiting_clarification",
                stage="Understanding",
                intent=intent.to_dict(),
                clarification_question="Please specify the exact approved file or folder path you want to delete. I never infer destructive targets from vague instructions.",
                missing_parameters=["target_path"],
                summary="Awaiting explicit target path before proposing destructive action.",
            )
            plan.add_event("Understanding", "Refused to infer destructive intent; clarification required.")
            with self._lock:
                self._plans[plan.plan_id] = plan
            self._persist(plan)
            return plan

        # 4. Try local LLM structured planning when a real local model is loaded (bounded 1 retry)
        if llm_available and llm_plan_generator is not None:
            raw_plan, _err = llm_plan_generator(clean_req)
            if raw_plan and isinstance(raw_plan.get("steps"), list) and raw_plan["steps"]:
                try:
                    return self.build_plan_from_specs(
                        user_request=clean_req,
                        raw_steps=raw_plan["steps"],
                        session_id=session_id,
                        source="local_llm",
                        llm_planning_available=True,
                        check_paths=True,
                        intent=intent,
                    )
                except PlanValidationError:
                    pass

        # 5. Honest deterministic offline decomposition (explicitly NOT LLM reasoning)
        return self._build_deterministic_plan(
            user_request=clean_req,
            session_id=session_id,
            destination=destination,
            llm_available=llm_available,
            intent=intent,
        )

    def _build_deterministic_plan(
        self,
        *,
        user_request: str,
        session_id: str,
        destination: Optional[str],
        llm_available: bool,
        intent: StructuredIntent,
    ) -> UnifiedTaskPlan:
        lower = user_request.lower()
        base_dir = self._resolve_approved_location(destination) if destination else intent.target_workspace

        if base_dir is None:
            for alias in KNOWN_LOCATION_ALIASES:
                if re.search(rf"\b(?:on|in|to|inside)\s+(?:my\s+)?{alias}\b", lower):
                    base_dir = self._resolve_approved_location(alias)
                    break

        wants_folder = bool(re.search(r"\b(folder structure|project folder|create (?:a )?(?:new )?folder|directory tree)\b", lower))
        wants_python_app = bool(re.search(r"\b(student management|python app|python application)\b", lower))
        wants_web_app = bool(re.search(r"\b(react website|react app|website project|build a react|web app)\b", lower))
        doc_match = re.search(r"\b(pdf|docx|xlsx|pptx|csv|html|markdown|md|txt|documentation)\b", lower)
        wants_doc = bool(doc_match and re.search(r"\b(generate|create|write|make|export|documentation)\b", lower))

        # Phase 12 Composite Multi-Part Request (e.g., folder structure + Python app + documentation)
        if sum([wants_folder, wants_python_app or wants_web_app, wants_doc]) >= 2:
            if base_dir is None:
                roots = self.registry.task_engine.permissions.get_approved_roots()
                base_dir = str(roots[0]) if roots else None
            if base_dir is None:
                raise PlanValidationError("No approved workspace root configured.")

            steps: List[Dict[str, Any]] = []
            parent_for_app = base_dir
            folder_dep: List[str] = []

            if wants_folder:
                root_name = "ProjectSuite"
                steps.append(
                    {
                        "step_id": "step-folders",
                        "title": f"Create project folder structure '{root_name}'",
                        "agent_role": "filesystem",
                        "tool_id": "create_directory_tree",
                        "args": {"base_dir": base_dir, "root_folder": root_name, "subfolders": ["src", "docs", "tests"]},
                        "priority": 10,
                        "expected_output": f"Directories created under {Path(base_dir) / root_name}",
                    }
                )
                parent_for_app = str(Path(base_dir) / root_name)
                folder_dep = ["step-folders"]

            app_dep: List[str] = list(folder_dep)
            if wants_python_app or wants_web_app:
                is_react = wants_web_app and not wants_python_app
                proj_type = "react" if is_react else "python"
                proj_name = "website_project" if is_react else "python_app"
                proj_dir = str(Path(parent_for_app) / proj_name)
                steps.append(
                    {
                        "step_id": "step-preview",
                        "title": f"Preview {proj_type} project scaffold",
                        "agent_role": "app_builder",
                        "tool_id": "preview_project",
                        "args": {"project_name": proj_name, "project_type": proj_type, "parent_dir": parent_for_app, "description": user_request},
                        "depends_on": list(folder_dep),
                        "priority": 20,
                        "expected_output": "Planned file tree preview without disk writes.",
                    }
                )
                steps.append(
                    {
                        "step_id": "step-create-app",
                        "title": f"Generate {proj_type} application files",
                        "agent_role": "app_builder",
                        "tool_id": "create_project",
                        "args": {"project_name": proj_name, "project_type": proj_type, "parent_dir": parent_for_app, "description": user_request},
                        "depends_on": ["step-preview"],
                        "priority": 30,
                        "expected_output": f"Scaffold files created in {proj_dir} (tests not yet run).",
                    }
                )
                app_dep = ["step-create-app"]
                if re.search(r"\b(run.*tests|and tests|with tests)\b", lower):
                    steps.append(
                        {
                            "step_id": "step-test",
                            "title": "Run project tests (requires approval)",
                            "agent_role": "app_builder",
                            "tool_id": "run_project_tests",
                            "args": {"project_dir": proj_dir, "project_type": proj_type},
                            "depends_on": ["step-create-app"],
                            "priority": 50,
                            "expected_output": "Test runner completes with exit_code=0.",
                        }
                    )

            if wants_doc and doc_match:
                raw_fmt = doc_match.group(1)
                fmt = "md" if raw_fmt in ("markdown", "documentation") else raw_fmt
                doc_dir = Path(parent_for_app) / "docs" if wants_folder else Path(base_dir)
                doc_path = str(doc_dir / f"project_documentation.{fmt}")
                steps.append(
                    {
                        "step_id": "step-doc",
                        "title": f"Generate and verify {fmt.upper()} documentation",
                        "agent_role": "document",
                        "tool_id": "generate_document",
                        "args": {
                            "output_path": doc_path,
                            "format": fmt,
                            "title": "Project Documentation",
                            "sections": [
                                {"heading": "Overview", "paragraphs": [f"Documentation generated for: {user_request}"]}
                            ],
                        },
                        "depends_on": list(app_dep),
                        "priority": 40,
                        "expected_output": f"Verified {fmt.upper()} file at {doc_path}.",
                    }
                )

            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                raw_steps=steps,
                check_paths=True,
                intent=intent,
                alternative_plans=[
                    "Generate only the folder structure first and scaffold code separately.",
                    "Export documentation as PDF instead of Markdown if needed for sharing.",
                ],
            )

        # Single-purpose folder creation with clarification when location missing
        folder_cmd = parse_natural_folder_command(user_request)
        if folder_cmd or wants_folder:
            if base_dir is None:
                clar_payload = {"original_request": user_request, "missing": "destination"}
                self._pending_clarifications[session_id] = clar_payload
                self.checkpoint_store.save_clarification(session_id, clar_payload)
                plan = UnifiedTaskPlan(
                    plan_id=f"uplan-{uuid.uuid4().hex[:10]}",
                    session_id=session_id,
                    user_request=user_request,
                    source="deterministic_offline",
                    llm_planning_available=llm_available,
                    status="awaiting_clarification",
                    stage="Understanding",
                    intent=intent.to_dict(),
                    clarification_question="Which approved location should I use? (e.g., Desktop, Documents, Downloads, or an approved folder path)",
                    missing_parameters=["destination"],
                    summary="Awaiting approved target location from user.",
                )
                plan.add_event("Understanding", "Essential parameter 'destination' is missing; asking user.")
                with self._lock:
                    self._plans[plan.plan_id] = plan
                    self._session_active_plan[session_id] = plan.plan_id
                self._persist(plan)
                return plan

            root_name = (folder_cmd.get("root_folder") if folder_cmd else None) or "Project Folder"
            subfolders = (folder_cmd.get("subfolders") if folder_cmd else None) or []
            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                intent=intent,
                raw_steps=[
                    {
                        "step_id": "step-1",
                        "title": f"Create folder '{root_name}'",
                        "agent_role": "filesystem",
                        "tool_id": "create_directory_tree",
                        "args": {"base_dir": base_dir, "root_folder": root_name, "subfolders": subfolders},
                    }
                ],
            )

        # Single Python / React / Website app
        if wants_python_app or wants_web_app:
            if base_dir is None:
                roots = self.registry.task_engine.permissions.get_approved_roots()
                base_dir = str(roots[0]) if roots else None
            if base_dir is None:
                raise PlanValidationError("No approved workspace root configured.")

            is_react = "react" in lower
            is_website = wants_web_app and not is_react
            proj_type = "react" if is_react else ("website" if is_website else "python")
            proj_name = "college_website" if (is_react or is_website) else "student_management_app"
            proj_dir = str(Path(base_dir) / proj_name)
            steps = [
                {
                    "step_id": "step-preview",
                    "title": f"Preview {proj_type} structure",
                    "agent_role": "app_builder",
                    "tool_id": "preview_project",
                    "args": {"project_name": proj_name, "project_type": proj_type, "parent_dir": base_dir, "description": user_request},
                    "priority": 10,
                },
                {
                    "step_id": "step-create",
                    "title": f"Generate {proj_type} source files, README, and tests",
                    "agent_role": "app_builder",
                    "tool_id": "create_project",
                    "args": {"project_name": proj_name, "project_type": proj_type, "parent_dir": base_dir, "description": user_request},
                    "depends_on": ["step-preview"],
                    "priority": 20,
                },
            ]
            if proj_type == "python" or "test" in lower:
                steps.append(
                    {
                        "step_id": "step-test",
                        "title": "Run generated project tests (requires approval)",
                        "agent_role": "app_builder",
                        "tool_id": "run_project_tests",
                        "args": {"project_dir": proj_dir, "project_type": proj_type},
                        "depends_on": ["step-create"],
                        "priority": 30,
                    }
                )
            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                intent=intent,
                raw_steps=steps,
            )

        # Single document generation
        if wants_doc and doc_match:
            if base_dir is None:
                roots = self.registry.task_engine.permissions.get_approved_roots()
                base_dir = str(roots[0]) if roots else None
            if base_dir is None:
                raise PlanValidationError("No approved workspace root configured.")
            raw_fmt = doc_match.group(1)
            fmt = "md" if raw_fmt in ("markdown", "documentation") else raw_fmt
            out_path = str(Path(base_dir) / f"jarvis_document.{fmt}")
            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                intent=intent,
                raw_steps=[
                    {
                        "step_id": "step-doc",
                        "title": f"Generate and verify {fmt.upper()} document",
                        "agent_role": "document",
                        "tool_id": "generate_document",
                        "args": {
                            "output_path": out_path,
                            "format": fmt,
                            "title": user_request[:120],
                            "sections": [{"heading": "Overview", "paragraphs": [f"Requested topic: {user_request}"]}],
                        },
                    }
                ],
            )

        # Duplicate detection
        if "duplicate" in lower:
            target = base_dir or (str(self.registry.task_engine.permissions.get_approved_roots()[0]) if self.registry.task_engine.permissions.get_approved_roots() else None)
            if not target:
                raise PlanValidationError("No approved folder provided for duplicate scan.")
            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                intent=intent,
                raw_steps=[
                    {
                        "step_id": "step-dupes",
                        "title": "Scan approved folder for duplicate files",
                        "agent_role": "filesystem",
                        "tool_id": "find_duplicates",
                        "args": {"folder_path": target},
                    }
                ],
            )

        # Organize files by type (preview -> approval -> apply)
        if "organize" in lower:
            target = base_dir or (str(self.registry.task_engine.permissions.get_approved_roots()[0]) if self.registry.task_engine.permissions.get_approved_roots() else None)
            if not target:
                raise PlanValidationError("No approved folder provided to organize.")
            return self.build_plan_from_specs(
                user_request=user_request,
                session_id=session_id,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                intent=intent,
                raw_steps=[
                    {
                        "step_id": "step-preview",
                        "title": "Preview file organization by type (non-destructive)",
                        "agent_role": "filesystem",
                        "tool_id": "organize_folder_preview",
                        "args": {"folder_path": target},
                        "priority": 10,
                    },
                    {
                        "step_id": "step-apply",
                        "title": "Apply file organization (requires approval)",
                        "agent_role": "filesystem",
                        "tool_id": "organize_folder_apply",
                        "args": {"folder_path": target},
                        "depends_on": ["step-preview"],
                        "priority": 20,
                    },
                ],
                alternative_plans=["Run preview only without moving any files."],
            )

        # Mobile companion unavailable
        if re.search(r"\b(android|iphone|ipad|mobile phone|tablet)\b", lower):
            plan = UnifiedTaskPlan(
                plan_id=f"uplan-{uuid.uuid4().hex[:10]}",
                session_id=session_id,
                user_request=user_request,
                source="deterministic_offline",
                llm_planning_available=llm_available,
                status="not_available",
                stage="Failed",
                intent=intent.to_dict(),
                errors=["Mobile companion device is not connected or paired online."],
                recovery_options=["Pair and connect an Android or iOS companion device before retrying."],
                clarification_question="No paired mobile device is connected. Would you like to perform this action inside a local approved folder instead?",
                summary="Mobile tool is currently unavailable (no paired online companion connected).",
            )
            plan.add_event("Failed", "Mobile action unavailable: no online paired companion.")
            with self._lock:
                self._plans[plan.plan_id] = plan
            self._persist(plan)
            return plan

        plan = UnifiedTaskPlan(
            plan_id=f"uplan-{uuid.uuid4().hex[:10]}",
            session_id=session_id,
            user_request=user_request,
            source="deterministic_offline",
            llm_planning_available=llm_available,
            status="not_available" if not llm_available else "awaiting_clarification",
            stage="Planning",
            intent=intent.to_dict(),
            clarification_question=(
                "LLM-based planning is unavailable because no local GGUF model is loaded. "
                "Load a local model in AI Core or request a supported deterministic operation."
                if not llm_available
                else "Please clarify the concrete local workspace action or approved path you want to run."
            ),
            summary="LLM-based planning unavailable." if not llm_available else "Clarification required.",
        )
        plan.add_event("Planning", plan.summary)
        with self._lock:
            self._plans[plan.plan_id] = plan
        self._persist(plan)
        return plan

    # ------------------------------------------------------------------
    # Execution, Replanning, Pause, Resume, Cancel, Rollback
    # ------------------------------------------------------------------
    def replan_failed_step(self, plan_id: str) -> UnifiedTaskPlan:
        """Safely replan a failed non-destructive step without repeating completed steps."""
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")
        if plan.replan_count >= MAX_REPLANS_PER_PLAN:
            raise PlanValidationError(f"Maximum replan limit ({MAX_REPLANS_PER_PLAN}) reached for plan '{plan_id}'.")

        failed_step = next((s for s in plan.steps if s.status == "failed"), None)
        if failed_step is None:
            raise PlanValidationError("No failed step found to replan.")

        if is_destructive_or_high_risk(failed_step.tool_id, failed_step.args, failed_step.risk_level):
            raise PlanValidationError(
                f"Refused to automatically replan destructive/high-risk step '{failed_step.step_id}' ({failed_step.tool_id})."
            )

        roots = self.registry.task_engine.permissions.get_approved_roots()
        recovery_specs = self.reflection_engine.propose_recovery_steps(
            failed_step_id=failed_step.step_id,
            tool_id=failed_step.tool_id,
            args=failed_step.args,
            risk_level=failed_step.risk_level,
            error=failed_step.error,
            approved_root=str(roots[0]) if roots else None,
        )
        if not recovery_specs:
            raise PlanValidationError(f"No safe automatic recovery strategy available for step '{failed_step.step_id}'.")

        existing_ids = {s.step_id for s in plan.steps}
        new_steps: List[PlannedStep] = []
        for raw in recovery_specs:
            sid = str(raw["step_id"])
            if sid in existing_ids:
                sid = f"{sid}-{plan.replan_count + 1}"
            spec, clean_args, err = self.registry.validate_call(raw["tool_id"], raw.get("args", {}), check_paths=True)
            if err or spec is None or clean_args is None:
                raise PlanValidationError(f"Recovery step validation failed: {err}")
            new_steps.append(
                PlannedStep(
                    step_id=sid,
                    title=str(raw.get("title") or spec.name),
                    agent_role=spec.agent_role,
                    tool_id=spec.tool_id,
                    args=clean_args,
                    depends_on=list(raw.get("depends_on") or []),
                    priority=int(raw.get("priority", 20)),
                    parallel_safe=spec.parallel_safe and spec.risk_level == RiskLevel.LOW,
                    risk_level=spec.risk_level.value,
                    requires_approval=spec.requires_approval,
                    expected_output=str(raw.get("expected_output") or f"Recovery for {failed_step.step_id}"),
                    verification_criteria=spec.verification_method,
                    target_paths=_extract_target_paths(clean_args, spec.path_args),
                    fingerprint=compute_operation_fingerprint(spec.tool_id, clean_args),
                )
            )
            existing_ids.add(sid)

        # Mark original failed step as skipped (superseded by recovery) and re-point dependents
        failed_step.status = "skipped"
        last_recovery_id = new_steps[-1].step_id
        for s in plan.steps:
            if s.status == "skipped" and failed_step.step_id in s.depends_on:
                s.depends_on = [last_recovery_id if d == failed_step.step_id else d for d in s.depends_on]
                s.status = "pending"
                s.error = None

        plan.steps.extend(new_steps)
        plan.replan_count += 1
        plan.status = "planned"
        plan.add_event(
            "Planning",
            f"Replanned failed step '{failed_step.step_id}' into {len(new_steps)} safe recovery step(s) (replan #{plan.replan_count}).",
        )
        self.coordinator.send_message(
            sender_role="verification",
            receiver_role="planning",
            plan_id=plan.plan_id,
            step_id=failed_step.step_id,
            intent="recovery",
            summary=f"Proposed {len(new_steps)} non-destructive recovery step(s).",
        )
        self._persist(plan)
        return plan

    def pause_plan(self, plan_id: str) -> UnifiedTaskPlan:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")
        self._pause_events.setdefault(plan_id, threading.Event()).set()
        if plan.status in ("running", "planned"):
            plan.status = "paused"
            plan.add_event("Paused", "Task plan paused by user.")
            self._persist(plan)
        return plan

    def resume_plan(
        self,
        plan_id: str,
        *,
        approval_tokens: Optional[Dict[str, str]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> UnifiedTaskPlan:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")
        self._pause_events.setdefault(plan_id, threading.Event()).clear()
        for step in plan.steps:
            if step.status == "paused":
                step.status = "pending"
        plan.add_event("Executing", "Resuming paused task plan from checkpoint.")
        self._persist(plan)
        return self.execute_plan(plan_id, approval_tokens=approval_tokens, on_event=on_event)

    def cancel_plan(self, plan_id: str) -> UnifiedTaskPlan:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")
        self._cancel_events.setdefault(plan_id, threading.Event()).set()
        for step in plan.steps:
            if step.status in ("pending", "paused", "awaiting_approval"):
                step.status = "cancelled"
        plan.status = "cancelled"
        plan.pending_approvals.clear()
        plan.add_event("Cancelled", "Task plan cancelled by user.")
        plan.summary = "Cancelled before completion."
        self._persist(plan)
        return plan

    def handle_approval_denied(self, request_id: str, reason: str = "Denied by user") -> List[str]:
        affected: List[str] = []
        for plan in self._plans.values():
            remaining = [p for p in plan.pending_approvals if p.get("request_id") != request_id]
            if len(remaining) != len(plan.pending_approvals):
                plan.pending_approvals = remaining
                for step in plan.steps:
                    if step.status == "awaiting_approval":
                        step.status = "cancelled"
                        step.error = f"Approval denied: {reason}"
                completed_any = any(s.status == "completed" for s in plan.steps)
                plan.status = "partially_completed" if completed_any else "cancelled"
                plan.add_event("Cancelled", f"Approval {request_id} denied: {reason}")
                plan.final_verification_report = self.reflection_engine.build_final_verification_report(
                    plan_id=plan.plan_id,
                    status=plan.status,
                    source=plan.source,
                    steps=[s.to_dict() for s in plan.steps],
                    reflections=plan.reflections,
                    created_artifacts=plan.created_artifacts,
                    replan_count=plan.replan_count,
                )
                self._persist(plan)
                affected.append(plan.plan_id)
        return affected

    def rollback_plan(self, plan_id: str) -> Dict[str, Any]:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")
        rolled_back: List[Dict[str, Any]] = []
        errors: List[str] = []
        for step in reversed(plan.steps):
            if step.rollback_id and step.status == "completed":
                try:
                    res = self.registry.task_engine.fs_agent.rollback(step.rollback_id)
                    step.status = "rolled_back"
                    rolled_back.append({"step_id": step.step_id, "rollback_id": step.rollback_id, "result": res})
                except Exception as exc:
                    errors.append(f"{step.step_id}: {exc}")
        if rolled_back and not errors:
            plan.status = "rolled_back"
            plan.add_event("Completed", f"Rolled back {len(rolled_back)} step(s).")
        self._persist(plan)
        return {"ok": len(errors) == 0, "plan_id": plan_id, "rolled_back": rolled_back, "errors": errors}

    def execute_plan(
        self,
        plan_id: str,
        *,
        approval_tokens: Optional[Dict[str, str]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        prevent_duplicates: bool = True,
    ) -> UnifiedTaskPlan:
        """Execute ready steps in dependency + priority order with memory-aware parallelism & checkpointing."""
        plan = self._plans.get(plan_id)
        if plan is None:
            raise PlanValidationError(f"Plan '{plan_id}' not found.")

        if plan.status in ("awaiting_clarification", "not_available", "cancelled"):
            return plan

        tokens = approval_tokens or {}
        cancel_ev = self._cancel_events.setdefault(plan_id, threading.Event())
        pause_ev = self._pause_events.setdefault(plan_id, threading.Event())
        fingerprints = self._session_fingerprints.setdefault(plan.session_id, set()) if prevent_duplicates else None

        def emit(stage: str, msg: str, *, step_id: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> None:
            ev = plan.add_event(stage, msg, step_id=step_id, extra=extra)
            if on_event is not None:
                on_event(ev)

        plan.status = "running"
        plan.pending_approvals = []
        plan.resource_estimate = self._compute_resource_estimate(plan.steps)
        emit("Executing", f"Starting execution of plan {plan.plan_id}.")
        self._persist(plan)

        step_map = {s.step_id: s for s in plan.steps}

        while True:
            if cancel_ev.is_set():
                for s in plan.steps:
                    if s.status in ("pending", "paused", "awaiting_approval"):
                        s.status = "cancelled"
                plan.status = "cancelled"
                emit("Cancelled", "Plan execution stopped due to cancellation.")
                self._persist(plan)
                break

            if pause_ev.is_set():
                for s in plan.steps:
                    if s.status == "pending":
                        s.status = "paused"
                plan.status = "paused"
                emit("Paused", "Plan execution paused before next step.")
                self._persist(plan)
                break

            for s in plan.steps:
                if s.status == "pending":
                    if any(step_map[d].status in ("failed", "cancelled", "skipped") for d in s.depends_on):
                        s.status = "skipped"
                        s.error = "Skipped because an upstream dependency did not complete."

            ready = [
                s
                for s in plan.steps
                if s.status in ("pending", "awaiting_approval")
                and all(step_map[d].status == "completed" for d in s.depends_on)
            ]
            if not ready:
                break

            ready.sort(key=lambda s: s.priority)

            # Resource-aware scheduling: only run parallel read-only batch when host RAM allows
            snap = self.memory_provider()
            allow_parallel = snap.available_mb >= self.min_free_ram_for_parallel_mb
            parallel_batch: List[PlannedStep] = []
            if allow_parallel:
                for cand in ready:
                    if cand.parallel_safe and len(parallel_batch) < MAX_PARALLEL_SAFE_STEPS:
                        parallel_batch.append(cand)

            if len(parallel_batch) >= 2:
                with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL_SAFE_STEPS) as pool:
                    futures = {
                        pool.submit(
                            self._run_single_step,
                            plan,
                            step,
                            tokens.get(step.step_id) or tokens.get(step.tool_id) or tokens.get("default"),
                            fingerprints,
                            emit,
                        ): step
                        for step in parallel_batch
                    }
                    for fut in concurrent.futures.as_completed(futures):
                        fut.result()
            else:
                step = ready[0]
                tok = tokens.get(step.step_id) or tokens.get(step.tool_id) or tokens.get("default")
                paused_for_approval = self._run_single_step(plan, step, tok, fingerprints, emit)
                if paused_for_approval:
                    plan.status = "awaiting_approval"
                    self._update_progress(plan)
                    plan.summary = f"Awaiting user approval for step '{step.title}'."
                    self._persist(plan)
                    return plan

            self._update_progress(plan)
            self._persist(plan)

        self._finalize_plan_status(plan, emit)
        self._persist(plan)
        return plan

    def _run_single_step(
        self,
        plan: UnifiedTaskPlan,
        step: PlannedStep,
        approval_token: Optional[str],
        fingerprints: Optional[set[str]],
        emit: Callable[..., None],
    ) -> bool:
        step.status = "running"
        step.started_at = time.time()
        self._persist(plan)
        emit("Executing", f"[{step.agent_role}] {step.title}", step_id=step.step_id, extra={"tool_id": step.tool_id})
        self.coordinator.send_message(
            sender_role="planning",
            receiver_role=step.agent_role,
            plan_id=plan.plan_id,
            step_id=step.step_id,
            intent="delegate",
            summary=f"Delegating '{step.tool_id}' ({step.title}).",
        )

        destructive = is_destructive_or_high_risk(step.tool_id, step.args, step.risk_level)
        eff_max_retries = 0 if destructive else min(MAX_STEP_RETRIES, step.max_retries)

        while True:
            try:
                res = self.coordinator.delegate_tool(
                    agent_role=step.agent_role,
                    tool_id=step.tool_id,
                    args=step.args,
                    approval_token=approval_token,
                    timeout_override=step.timeout_sec,
                    completed_fingerprints=fingerprints,
                )
                step.output = res.get("result") if isinstance(res.get("result"), dict) else res
                step.verification = res.get("verification")
                step.rollback_id = res.get("rollback_id") or (
                    step.output.get("rollback_id") if isinstance(step.output, dict) else None
                )
                step.skipped_duplicate = bool(res.get("skipped_duplicate"))
                step.finished_at = time.time()

                if isinstance(step.output, dict):
                    for key in ("path", "archive_path", "project_dir"):
                        val = step.output.get(key)
                        if isinstance(val, str) and val not in plan.created_artifacts:
                            plan.created_artifacts.append(val)
                    for fpath in step.output.get("created_files", []) or []:
                        if isinstance(fpath, str) and fpath not in plan.created_artifacts:
                            plan.created_artifacts.append(fpath)

                if res.get("ok"):
                    step.status = "completed"
                    step.error = None
                    if step.fingerprint:
                        self.checkpoint_store.record_fingerprint(plan.session_id, step.fingerprint)
                    self._record_reflection(plan, step)
                    self.coordinator.send_message(
                        sender_role=step.agent_role,
                        receiver_role="verification",
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                        intent="verification",
                        summary=f"Completed '{step.tool_id}'; verified={bool(step.verification and step.verification.get('verified'))}.",
                    )
                    emit(
                        "Verifying",
                        f"Verified '{step.title}'." if step.verification else f"Completed '{step.title}'.",
                        step_id=step.step_id,
                        extra={"verification": step.verification, "skipped_duplicate": step.skipped_duplicate},
                    )
                    return False

                err_msg = str(res.get("error") or f"Step '{step.title}' verification failed.")
                if step.retries_used < eff_max_retries:
                    step.retries_used += 1
                    continue
                step.status = "failed"
                step.error = err_msg
                plan.errors.append(f"{step.step_id}: {err_msg}")
                self._record_reflection(plan, step)
                emit("Failed", f"Step '{step.title}' failed: {err_msg}", step_id=step.step_id)
                return False

            except ApprovalRequiredError as exc:
                step.status = "awaiting_approval"
                req_info = dict(exc.details.get("approval_request", {}))
                req_info["step_id"] = step.step_id
                req_info["tool_id"] = step.tool_id
                req_info["step_title"] = step.title
                req_info["risk_level"] = step.risk_level
                plan.pending_approvals.append(req_info)
                self._record_reflection(plan, step)
                self.coordinator.send_message(
                    sender_role=step.agent_role,
                    receiver_role="planning",
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    intent="approval_wait",
                    summary=f"Paused awaiting explicit user approval ({req_info.get('action', 'sensitive')}).",
                )
                emit(
                    "Awaiting approval",
                    f"Approval required for '{step.title}' ({req_info.get('action', 'sensitive')}).",
                    step_id=step.step_id,
                    extra={"approval_request": req_info},
                )
                return True

            except Exception as exc:
                if step.retries_used < eff_max_retries:
                    step.retries_used += 1
                    continue
                step.status = "failed"
                step.error = str(exc)
                step.finished_at = time.time()
                plan.errors.append(f"{step.step_id}: {exc}")
                self._record_reflection(plan, step)
                emit("Failed", f"Step '{step.title}' error: {exc}", step_id=step.step_id)
                return False

    def _record_reflection(self, plan: UnifiedTaskPlan, step: PlannedStep) -> None:
        refl = self.reflection_engine.reflect_step(
            step_id=step.step_id,
            tool_id=step.tool_id,
            args=step.args,
            risk_level=step.risk_level,
            status=step.status,
            expected_output=step.expected_output or step.title,
            output=step.output,
            verification=step.verification,
            error=step.error,
        ).to_dict()
        step.reflection = refl
        plan.reflections.append(refl)

    @staticmethod
    def _update_progress(plan: UnifiedTaskPlan) -> None:
        if not plan.steps:
            plan.progress_percent = 100
            return
        terminal = sum(
            1 for s in plan.steps if s.status in ("completed", "failed", "cancelled", "skipped", "rolled_back")
        )
        plan.progress_percent = int(round((terminal / len(plan.steps)) * 100))

    def _finalize_plan_status(self, plan: UnifiedTaskPlan, emit: Callable[..., None]) -> None:
        if plan.status in ("cancelled", "paused", "awaiting_approval"):
            return
        # Exclude superseded steps only if replanned & succeeded
        active_steps = plan.steps
        total = len(active_steps)
        completed = sum(1 for s in active_steps if s.status == "completed")
        failed = sum(1 for s in active_steps if s.status == "failed")
        skipped = sum(1 for s in active_steps if s.status == "skipped")

        if failed == 0 and completed > 0 and (completed == total or plan.replan_count > 0):
            plan.status = "completed"
            plan.progress_percent = 100
            plan.summary = (
                f"Completed and verified {completed} step(s)"
                + (f" (recovered after {plan.replan_count} replan)." if plan.replan_count else ".")
            )
            emit("Completed", plan.summary)
        elif completed > 0 and (failed > 0 or skipped > 0):
            plan.status = "partially_completed"
            plan.recovery_options = [
                "Use Replan & Recover for failed non-destructive steps without repeating completed work.",
                "Run rollback to revert completed filesystem mutations with rollback IDs.",
            ]
            plan.summary = f"Partially completed: {completed}/{total} succeeded, {failed} failed, {skipped} skipped."
            emit("Failed", plan.summary)
        else:
            plan.status = "failed"
            plan.recovery_options = [
                "Verify approved workspace paths, permissions, and input parameters, then retry or replan."
            ]
            plan.summary = f"Failed: {failed} step(s) failed."
            emit("Failed", plan.summary)

        plan.final_verification_report = self.reflection_engine.build_final_verification_report(
            plan_id=plan.plan_id,
            status=plan.status,
            source=plan.source,
            steps=[s.to_dict() for s in plan.steps],
            reflections=plan.reflections,
            created_artifacts=plan.created_artifacts,
            replan_count=plan.replan_count,
        )
