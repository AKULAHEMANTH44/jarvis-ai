"""Phase 11 Central Agent Coordinator.

Coordinates specialized agent roles wrapping existing Phase 9 device agents and
the Phase 10 local LLM without creating redundant re-implementations. The central
orchestrator always retains authority over task lifecycles, delegation depth,
allowed tool allowlists, and permission approvals.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..runtime.base import LocalAIBackendError
from ..security import redact_secrets
from .tool_registry import ToolValidationError, UnifiedToolRegistry

MAX_DELEGATION_DEPTH = 3
MAX_STEPS_PER_TURN = 12
MAX_MESSAGES_PER_PLAN = 80


class AgentDelegationError(LocalAIBackendError):
    code = "AGENT_DELEGATION_ERROR"
    status_code = 400


@dataclass(frozen=True)
class AgentContract:
    role: str
    name: str
    responsibility: str
    backing_component: str
    allowed_tools: List[str]
    max_steps: int
    verification_responsibility: str
    can_use_local_llm: bool = False
    limitations: str = ""
    input_schema: Dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "required": ["tool_id", "args"],
            "properties": {"tool_id": {"type": "string"}, "args": {"type": "object"}},
        }
    )
    output_schema: Dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "required": ["ok", "tool", "agent_role"],
            "properties": {
                "ok": {"type": "boolean"},
                "tool": {"type": "string"},
                "agent_role": {"type": "string"},
                "verification": {"type": "object"},
            },
        }
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "name": self.name,
            "responsibility": self.responsibility,
            "backing_component": self.backing_component,
            "allowed_tools": list(self.allowed_tools),
            "max_steps": self.max_steps,
            "verification_responsibility": self.verification_responsibility,
            "can_use_local_llm": self.can_use_local_llm,
            "limitations": self.limitations,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
        }


@dataclass(frozen=True)
class AgentMessage:
    """Structured message exchanged between coordinated agent roles (bounded per plan)."""

    message_id: str
    sender_role: str
    receiver_role: str
    plan_id: str
    intent: str  # delegate | result | verification | recovery | approval_wait
    summary: str
    step_id: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "message_id": self.message_id,
            "sender_role": self.sender_role,
            "receiver_role": self.receiver_role,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "intent": self.intent,
            "summary": self.summary,
            "payload": dict(self.payload),
            "timestamp": self.timestamp,
        }


@dataclass
class AgentActivityRecord:
    role: str
    tool_id: str
    status: str  # completed | awaiting_approval | failed | rejected | skipped_duplicate
    duration_ms: float
    timestamp: float = field(default_factory=time.time)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "tool_id": self.tool_id,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "timestamp": self.timestamp,
            "summary": self.summary,
        }


class AgentCoordinator:
    """Enforces agent contracts, tool allowlists, delegation depth, and activity tracking."""

    def __init__(self, registry: UnifiedToolRegistry) -> None:
        self.registry = registry
        self._lock = threading.Lock()
        self._activity: List[AgentActivityRecord] = []
        self._messages: List[AgentMessage] = []
        self._plan_message_counts: Dict[str, int] = {}
        self._contracts: Dict[str, AgentContract] = self._build_contracts()

    @staticmethod
    def _build_contracts() -> Dict[str, AgentContract]:
        contracts = [
            AgentContract(
                role="planning",
                name="Planning Agent",
                responsibility="Decompose multi-step requests into dependency-ordered, bounded task plans and request missing clarifications.",
                backing_component="UnifiedTaskPlanner + local GGUF model (when loaded)",
                allowed_tools=[],
                max_steps=MAX_STEPS_PER_TURN,
                verification_responsibility="Validate DAG acyclicity, tool IDs, and schema completeness before execution.",
                can_use_local_llm=True,
                limitations="When no local GGUF model is loaded, LLM-based planning is unavailable; only explicit deterministic offline templates run.",
            ),
            AgentContract(
                role="filesystem",
                name="Filesystem Agent",
                responsibility="Create, read, search, deduplicate, preview-organize, copy, move, backup, delete, and rollback files in approved roots.",
                backing_component="ai_backend.devices.filesystem_agent.FileSystemAgent",
                allowed_tools=[
                    "create_folder",
                    "create_directory_tree",
                    "create_file",
                    "read_document",
                    "summarize_folder",
                    "search_files",
                    "find_duplicates",
                    "organize_folder_preview",
                    "organize_folder_apply",
                    "copy_path",
                    "move_path",
                    "rename_path",
                    "delete_path",
                    "create_backup",
                    "rollback_operation",
                ],
                max_steps=MAX_STEPS_PER_TURN,
                verification_responsibility="Verify folder/file existence, absence after delete, or before/after inventory counts.",
            ),
            AgentContract(
                role="document",
                name="Document Agent",
                responsibility="Generate real PDF, DOCX, XLSX, PPTX, CSV, HTML, Markdown, and TXT documents inside approved roots.",
                backing_component="ai_backend.devices.document_agent.DocumentCreationAgent",
                allowed_tools=["generate_document", "read_document"],
                max_steps=6,
                verification_responsibility="Verify document format integrity and expected title/content via ResultVerificationEngine.",
            ),
            AgentContract(
                role="app_builder",
                name="Application Builder Agent",
                responsibility="Preview and scaffold Python/React/Node projects and execute approved project test suites.",
                backing_component="ai_backend.devices.app_builder_agent.ApplicationBuilderAgent",
                allowed_tools=["preview_project", "create_project", "run_project_tests", "summarize_folder", "read_document"],
                max_steps=8,
                verification_responsibility="Distinguish scaffold file generation from executed test pass/fail exit codes.",
            ),
            AgentContract(
                role="desktop",
                name="Desktop & Browser Agent",
                responsibility="Discover local applications, propose trusted software installations, open approved URLs, and queue paired mobile actions.",
                backing_component="DesktopControlAgent + BrowserControlAgent + MobileIntegrationAgent",
                allowed_tools=[
                    "discover_applications",
                    "propose_installation",
                    "propose_open_url",
                    "open_url",
                    "mobile_queue_action",
                ],
                max_steps=6,
                verification_responsibility="Confirm initiation only; never install silently or claim webpage content was read.",
                limitations="Mobile actions are unavailable unless an online paired companion device is connected.",
            ),
            AgentContract(
                role="coding",
                name="Coding Agent",
                responsibility="Inspect approved project code and explain errors or design structures using the local LLM.",
                backing_component="Local GGUF model + read-only FileSystemAgent inspection tools",
                allowed_tools=["read_document", "search_files", "summarize_folder"],
                max_steps=6,
                verification_responsibility="Reference actual read files; do not claim untested patches pass.",
                can_use_local_llm=True,
                limitations="Read-only tool scope; writes must be delegated through Filesystem or Application Builder agents.",
            ),
            AgentContract(
                role="research",
                name="Research Agent",
                responsibility="Answer questions using the local GGUF model, approved local SQLite memories, and approved local file searches.",
                backing_component="Local GGUF model + SupportingMemoryStore + FileSystemAgent search",
                allowed_tools=["search_files", "read_document", "summarize_folder"],
                max_steps=6,
                verification_responsibility="Distinguish verified local file snippets from offline model knowledge.",
                can_use_local_llm=True,
                limitations="Strictly offline: cannot browse or retrieve live internet pages.",
            ),
            AgentContract(
                role="verification",
                name="Verification Agent",
                responsibility="Independently inspect generated files, folders, documents, inventories, and test results.",
                backing_component="ai_backend.devices.verification_engine.ResultVerificationEngine",
                allowed_tools=["summarize_folder", "read_document"],
                max_steps=8,
                verification_responsibility="Emit explicit pass/fail verification checks and distinguish completed vs partially_completed vs failed.",
            ),
        ]
        return {c.role: c for c in contracts}

    def get_contract(self, role: str) -> Optional[AgentContract]:
        return self._contracts.get((role or "").strip().lower())

    def resolve_role_for_tool(self, tool_id: str) -> str:
        spec = self.registry.get(tool_id)
        if spec is not None and spec.agent_role in self._contracts:
            return spec.agent_role
        return "filesystem"

    def list_agents(self) -> List[Dict[str, Any]]:
        with self._lock:
            counts: Dict[str, Dict[str, int]] = {}
            for rec in self._activity:
                bucket = counts.setdefault(rec.role, {"total": 0, "completed": 0, "failed": 0, "awaiting_approval": 0})
                bucket["total"] += 1
                if rec.status in bucket:
                    bucket[rec.status] += 1
        out: List[Dict[str, Any]] = []
        for contract in self._contracts.values():
            available_tools = [
                t["tool_id"]
                for t in self.registry.list_tools(only_available=True)
                if t["tool_id"] in contract.allowed_tools
            ]
            out.append(
                {
                    **contract.to_dict(),
                    "currently_available_tools": available_tools,
                    "activity_counts": counts.get(
                        contract.role,
                        {"total": 0, "completed": 0, "failed": 0, "awaiting_approval": 0},
                    ),
                }
            )
        return out

    def get_activity_summary(self, *, limit: int = 40) -> List[Dict[str, Any]]:
        with self._lock:
            return [r.to_dict() for r in self._activity[-max(1, limit) :]]

    def record_activity(self, record: AgentActivityRecord) -> None:
        with self._lock:
            self._activity.append(record)
            if len(self._activity) > 500:
                self._activity = self._activity[-500:]
        try:
            self.registry.task_engine.permissions.record_audit(
                f"agent:{record.role}:{record.tool_id}",
                record.tool_id,
                record.status,
                redact_secrets(record.summary)[:180],
            )
        except Exception:
            pass

    def send_message(
        self,
        *,
        sender_role: str,
        receiver_role: str,
        plan_id: str,
        intent: str,
        summary: str,
        step_id: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> AgentMessage:
        """Emit a validated, loop-guarded structured message between two registered agent roles."""
        s_role = (sender_role or "").strip().lower()
        r_role = (receiver_role or "").strip().lower()
        if s_role not in self._contracts:
            raise AgentDelegationError(f"Unknown sender agent role '{sender_role}'.")
        if r_role not in self._contracts:
            raise AgentDelegationError(f"Unknown receiver agent role '{receiver_role}'.")
        with self._lock:
            count = self._plan_message_counts.get(plan_id, 0)
            if count >= MAX_MESSAGES_PER_PLAN:
                raise AgentDelegationError(
                    f"Message loop guard triggered for plan '{plan_id}' (limit={MAX_MESSAGES_PER_PLAN})."
                )
            self._plan_message_counts[plan_id] = count + 1
            msg = AgentMessage(
                message_id=f"amsg-{uuid.uuid4().hex[:10]}",
                sender_role=s_role,
                receiver_role=r_role,
                plan_id=plan_id,
                step_id=step_id,
                intent=intent,
                summary=redact_secrets(summary)[:260],
                payload=dict(payload or {}),
            )
            self._messages.append(msg)
            if len(self._messages) > 600:
                self._messages = self._messages[-600:]
            return msg

    def get_messages(self, *, plan_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            items = self._messages if not plan_id else [m for m in self._messages if m.plan_id == plan_id]
            return [m.to_dict() for m in items[-max(1, limit) :]]

    def delegate_tool(
        self,
        *,
        agent_role: str,
        tool_id: str,
        args: Dict[str, Any],
        approval_token: Optional[str] = None,
        timeout_override: Optional[float] = None,
        completed_fingerprints: Optional[set[str]] = None,
        delegation_depth: int = 0,
    ) -> Dict[str, Any]:
        """Delegate a tool call through an agent role after enforcing contract & depth rules."""
        if delegation_depth >= MAX_DELEGATION_DEPTH:
            raise AgentDelegationError(
                f"Delegation depth limit ({MAX_DELEGATION_DEPTH}) reached; refusing unbounded recursion."
            )

        clean_role = (agent_role or "").strip().lower()
        contract = self._contracts.get(clean_role)
        if contract is None:
            raise AgentDelegationError(f"Unknown agent role '{agent_role}'.")

        if tool_id not in contract.allowed_tools:
            self.record_activity(
                AgentActivityRecord(
                    role=clean_role,
                    tool_id=tool_id,
                    status="rejected",
                    duration_ms=0.0,
                    summary=f"Tool '{tool_id}' is outside allowed scope for agent '{clean_role}'.",
                )
            )
            raise ToolValidationError(
                f"Agent role '{clean_role}' is not permitted to invoke tool '{tool_id}'."
            )

        started = time.perf_counter()
        try:
            res = self.registry.execute_tool(
                tool_id,
                args,
                approval_token=approval_token,
                timeout_override=timeout_override,
                completed_fingerprints=completed_fingerprints,
            )
            status = "skipped_duplicate" if res.get("skipped_duplicate") else ("completed" if res.get("ok") else "failed")
            self.record_activity(
                AgentActivityRecord(
                    role=clean_role,
                    tool_id=tool_id,
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    summary=f"Executed {tool_id} ({status}).",
                )
            )
            return res
        except Exception as exc:
            is_approval = exc.__class__.__name__ == "ApprovalRequiredError"
            self.record_activity(
                AgentActivityRecord(
                    role=clean_role,
                    tool_id=tool_id,
                    status="awaiting_approval" if is_approval else "failed",
                    duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    summary=str(exc)[:180],
                )
            )
            raise
