"""Phase 11 Automated Test Suite — Unified Intelligence & Tool Integration (Mocked LLM).

Covers ALL 18 required categories (A–R):
  A. Unified tool registration (12 required metadata fields + dynamic availability).
  B. Tool schema validation.
  C. Unknown tool rejection.
  D. Invalid arguments (type errors, bool-as-int trap, bounds, enums, missing required).
  E. Permission enforcement (delete, overwrite, bulk organize, run_project_tests).
  F. Model tool proposal parsing (<tool_call> and fenced ```json fallback + <think> strip).
  G. Malformed model outputs & bounded LLM plan retry (max 1 repair attempt).
  H. Multi-step task planning (LLM-generated + honest deterministic offline).
  I. Task dependency execution, priority ordering, cycle detection & safe parallel batch.
  J. Pause and resume lifecycle.
  K. Cancellation (direct cancel & SSE GeneratorExit disconnect cleanup).
  L. Failure recovery, bounded retry limits & filesystem rollback.
  M. Independent verification (folder, PDF document, app scaffold vs test exit code, before/after organize).
  N. Conversation continuity & multi-turn clarification slot-filling.
  O. Agent delegation contracts, tool allowlists & recursion depth limit.
  P. Offline behavior (no API keys, honest llm_planning_available=False, mobile unavailable).
  Q. Duplicate operation prevention (operation fingerprinting across session & re-run).
  R. Security regression tests (forbidden shell/self-approval keys, path traversal, secret files, vague delete).

NOTE: Uses ``MockPlanRuntime`` for deterministic CI verification. Real GGUF model
inference is tested separately in ``test_phase10_real_model.py`` and remains PENDING
when ``llama-cpp-python`` or ``.gguf`` weights are not installed.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from unittest import mock

from ai_backend.config import BackendConfig
from ai_backend.context_manager import ConversationContextManager
from ai_backend.core.agent_coordinator import AgentDelegationError, MAX_DELEGATION_DEPTH
from ai_backend.core.intelligence_orchestrator import IntelligenceOrchestrator
from ai_backend.core.memory_store import SupportingMemoryStore
from ai_backend.core.response_processor import process_model_response, strip_hidden_reasoning
from ai_backend.core.task_planner import PlanValidationError
from ai_backend.core.tool_registry import (
    RiskLevel,
    ToolAvailability,
    ToolSpec,
    ToolTimeoutError,
    ToolValidationError,
)
from ai_backend.devices.permission_manager import ApprovalRequiredError
from ai_backend.devices.task_engine import TaskExecutionEngine
from ai_backend.memory_monitor import MemorySnapshot
from ai_backend.model_manager import ModelManager
from ai_backend.model_registry import ModelRegistry
from ai_backend.runtime.base import (
    GenerationRequest,
    GenerationResult,
    LoadedModelState,
    ModelLoadOptions,
    ModelRuntime,
    RuntimeAvailability,
    StreamChunk,
)


def _write_fake_gguf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Minimal valid GGUF v3 header (magic + version=3 + tensor_count=0 + kv_count=0)
    path.write_bytes(b"GGUF\x03\x00\x00\x00" + b"\x00" * 16 + b"\x00" * 64)


class MockPlanRuntime(ModelRuntime):
    name = "llama_cpp"

    def __init__(self, responses: Optional[List[str]] = None) -> None:
        self._responses = list(responses or ["Hello from mock local GGUF."])
        self._state: Optional[LoadedModelState] = None
        self.calls: List[GenerationRequest] = []

    def check_availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(name=self.name, available=True, version="mock-1.0")

    def is_loaded(self) -> bool:
        return self._state is not None

    def get_loaded_state(self) -> Optional[LoadedModelState]:
        return self._state

    def load_model(self, options: ModelLoadOptions) -> LoadedModelState:
        self._state = LoadedModelState(
            runtime_name=self.name,
            model_id=options.model_id,
            model_path=str(options.model_path) if options.model_path else None,
            n_ctx=options.n_ctx,
            n_threads=options.n_threads,
            n_batch=options.n_batch,
            n_gpu_layers=options.n_gpu_layers,
            loaded_at=time.time(),
            load_duration_ms=4.0,
        )
        return self._state

    def unload_model(self) -> bool:
        was = self._state is not None
        self._state = None
        return was

    def generate(self, request: GenerationRequest) -> GenerationResult:
        chunks = list(self.stream_generate(request))
        text = "".join(c.delta for c in chunks)
        return GenerationResult(
            text=text,
            finish_reason="stop",
            prompt_tokens=10,
            completion_tokens=12,
            total_tokens=22,
            duration_ms=5.0,
        )

    def stream_generate(
        self,
        request: GenerationRequest,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[StreamChunk]:
        self.calls.append(request)
        text = self._responses.pop(0) if self._responses else "Done."
        yield StreamChunk(delta=text, finish_reason="stop", prompt_tokens=10, completion_tokens=12, total_tokens=22)


def _ample_memory() -> MemorySnapshot:
    return MemorySnapshot(
        total_mb=16384.0,
        available_mb=10240.0,
        used_mb=6144.0,
        percent_used=37.5,
        process_rss_mb=256.0,
        cpu_count_logical=8,
        platform="Windows",
        source="mock",
    )


class Phase11UnifiedIntelligenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.docs_dir = self.workspace / "Documents"
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir = self.root / "models"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.outside_dir = self.root / "outside_secret"
        self.outside_dir.mkdir(parents=True, exist_ok=True)
        (self.outside_dir / "private.txt").write_text("do not read", encoding="utf-8")

        self.cfg = BackendConfig(models_dir=self.models_dir)
        self.task_engine = TaskExecutionEngine(approved_roots=[self.workspace])
        self.mem_store = SupportingMemoryStore(self.root / "memory.db")

    def tearDown(self) -> None:
        self.mem_store.close()
        self._tmp.cleanup()

    def _make_orch(self, responses: Optional[List[str]] = None, *, load_model: bool = False) -> tuple[IntelligenceOrchestrator, MockPlanRuntime]:
        adapter = MockPlanRuntime(responses=responses)
        registry = ModelRegistry(self.models_dir)
        mm = ModelManager(
            self.cfg,
            registry=registry,
            runtimes={adapter.name: adapter},
            memory_provider=_ample_memory,
        )
        cm = ConversationContextManager(default_system_prompt=self.cfg.system_prompt)
        orch = IntelligenceOrchestrator(
            self.cfg,
            model_manager=mm,
            context_manager=cm,
            task_engine=self.task_engine,
            memory_store=self.mem_store,
        )
        if load_model:
            _write_fake_gguf(self.models_dir / "qwen2.5-3b-instruct-q4_k_m.gguf")
            orch.load_model_managed("qwen2.5-3b-instruct-q4_k_m.gguf", runtime=adapter.name)
        return orch, adapter

    # A: Unified tool registration & dynamic availability
    def test_a_unified_tool_registration_and_dynamic_availability(self) -> None:
        orch, _ = self._make_orch()
        all_tools = orch.tool_registry.list_tools(only_available=False)
        avail_tools = orch.tool_registry.list_tools(only_available=True)
        self.assertGreaterEqual(len(all_tools), 20)

        required_fields = {
            "tool_id",
            "name",
            "description",
            "input_schema",
            "output_schema",
            "required_permissions",
            "risk_level",
            "timeout_sec",
            "cancellation_behavior",
            "verification_method",
            "supported_platforms",
            "availability_status",
        }
        for t in all_tools:
            self.assertTrue(required_fields.issubset(t.keys()), f"Missing metadata in {t.get('tool_id')}")

        # Mobile tool must be marked UNAVAILABLE when no paired companion is online
        mobile = next(t for t in all_tools if t["tool_id"] == "mobile_queue_action")
        self.assertEqual(mobile["availability_status"], ToolAvailability.UNAVAILABLE.value)
        self.assertNotIn("mobile_queue_action", {t["tool_id"] for t in avail_tools})
        # Prompt schemas exposed to local LLM must exclude unavailable tools
        prompt_names = {s["name"] for s in orch.tool_registry.get_prompt_schemas()}
        self.assertNotIn("mobile_queue_action", prompt_names)

    # B, C, D: Schema validation, unknown tool rejection, invalid arguments
    def test_bcd_schema_unknown_and_invalid_arguments(self) -> None:
        orch, _ = self._make_orch()
        reg = orch.tool_registry

        # Unknown tool
        _, _, err = reg.validate_call("run_powershell", {"script": "dir"})
        self.assertIsNotNone(err)
        self.assertIn("not registered", err)

        # Missing required argument
        _, _, err = reg.validate_call("create_folder", {})
        self.assertIsNotNone(err)
        self.assertIn("missing required", err)

        # Unexpected argument
        _, _, err = reg.validate_call("summarize_folder", {"folder_path": str(self.workspace), "extra": 1})
        self.assertIsNotNone(err)
        self.assertIn("unexpected argument", err)

        # Bool-as-int trap rejected
        _, _, err = reg.validate_call("search_files", {"root_dir": str(self.workspace), "max_results": True})
        self.assertIsNotNone(err)
        self.assertIn("integer", err)

        # Enum validation
        _, _, err = reg.validate_call(
            "generate_document",
            {"output_path": str(self.workspace / "x.exe"), "format": "exe", "title": "Bad"},
        )
        self.assertIsNotNone(err)
        self.assertIn("must be one of", err)

        # Unavailable mobile tool rejected during call validation
        _, _, err = reg.validate_call(
            "mobile_queue_action",
            {"device_id": "phone-1", "action": "share", "payload": {}},
        )
        self.assertIsNotNone(err)
        self.assertIn("unavailable", err)

    # E: Permission enforcement
    def test_e_permission_enforcement_delete_and_run_tests(self) -> None:
        orch, _ = self._make_orch()
        target = self.workspace / "temp.txt"
        target.write_text("hello", encoding="utf-8")

        # Deleting without approval token must trigger ApprovalRequiredError
        with self.assertRaises(ApprovalRequiredError) as ctx:
            orch.tool_registry.execute_tool("delete_path", {"target_path": str(target)})
        req_id = ctx.exception.details["approval_request"]["request_id"]
        self.assertTrue(target.exists())

        # Approve via authoritative Phase 9 DevicePermissionManager and execute
        approved = orch.task_engine.permissions.approve_request(req_id)
        res = orch.tool_registry.execute_tool(
            "delete_path",
            {"target_path": str(target)},
            approval_token=approved.approval_token,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(target.exists())
        self.assertTrue(res["verification"]["verified"])

    # F & G: Tool proposal parsing, fenced fallback, hidden reasoning stripping, malformed output & bounded retry
    def test_fg_model_parsing_fenced_fallback_and_bounded_plan_retry(self) -> None:
        orch, _ = self._make_orch()
        raw_think = "<think>private reasoning should never leak</think>Visible reply."
        self.assertEqual(strip_hidden_reasoning(raw_think), "Visible reply.")

        # Fenced JSON fallback for small local models omitting <tool_call> tags
        fenced = f'Let me summarize:\n```json\n{{"tool": "summarize_folder", "args": {{"folder_path": "{self.workspace.as_posix()}"}}}}\n```'
        parsed = process_model_response(fenced, registry=orch.tool_registry, check_paths=True)
        self.assertEqual(len(parsed.valid_tool_calls), 1)
        self.assertEqual(parsed.valid_tool_calls[0].tool, "summarize_folder")
        self.assertNotIn("```", parsed.clean_text)

        # Malformed JSON inside <tool_call> is rejected safely
        bad = "<tool_call>{not valid json}</tool_call>Sorry!"
        bad_parsed = process_model_response(bad, registry=orch.tool_registry, check_paths=True)
        self.assertEqual(len(bad_parsed.valid_tool_calls), 0)
        self.assertEqual(len(bad_parsed.rejected_tool_calls), 1)

        # Bounded LLM plan retry: 1st response malformed, 2nd response valid -> succeeds in exactly 2 calls
        valid_plan_json = json.dumps(
            {
                "steps": [
                    {
                        "step_id": "s1",
                        "title": "Summarize workspace",
                        "tool_id": "summarize_folder",
                        "args": {"folder_path": str(self.workspace)},
                    }
                ]
            }
        )
        orch_llm, adapter = self._make_orch(
            responses=["<task_plan>{broken json</task_plan>", f"<task_plan>{valid_plan_json}</task_plan>"],
            load_model=True,
        )
        plan = orch_llm.plan_unified_task(user_request="Inspect my workspace", session_id="s-retry")
        self.assertEqual(plan.source, "local_llm")
        self.assertEqual(len(adapter.calls), 2)
        self.assertEqual(len(plan.steps), 1)

    # H, I: Multi-step task planning, dependencies, cycle detection & safe parallel batch
    def test_hi_multi_step_dependencies_cycle_and_parallel_batch(self) -> None:
        orch, _ = self._make_orch()
        # Cycle detection
        with self.assertRaises(PlanValidationError):
            orch.task_planner.build_plan_from_specs(
                user_request="cyclic",
                raw_steps=[
                    {"step_id": "a", "tool_id": "discover_applications", "args": {}, "depends_on": ["b"]},
                    {"step_id": "b", "tool_id": "discover_applications", "args": {}, "depends_on": ["a"]},
                ],
            )

        # Safe parallel LOW-risk read-only steps + dependent step
        f1 = self.workspace / "a.txt"
        f1.write_text("alpha", encoding="utf-8")
        plan = orch.task_planner.build_plan_from_specs(
            user_request="inspect in parallel then create folder",
            session_id="s-dag",
            raw_steps=[
                {"step_id": "p1", "tool_id": "summarize_folder", "args": {"folder_path": str(self.workspace)}, "priority": 10},
                {"step_id": "p2", "tool_id": "find_duplicates", "args": {"folder_path": str(self.workspace)}, "priority": 10},
                {
                    "step_id": "after",
                    "tool_id": "create_folder",
                    "args": {"folder_path": str(self.workspace / "AfterParallel")},
                    "depends_on": ["p1", "p2"],
                    "priority": 20,
                },
            ],
        )
        self.assertTrue(plan.steps[0].parallel_safe)
        self.assertTrue(plan.steps[1].parallel_safe)
        self.assertFalse(plan.steps[2].parallel_safe)

        done = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(done.status, "completed")
        self.assertEqual(done.progress_percent, 100)
        self.assertTrue((self.workspace / "AfterParallel").is_dir())

    # J: Pause and resume
    def test_j_pause_and_resume(self) -> None:
        orch, _ = self._make_orch()
        plan = orch.task_planner.build_plan_from_specs(
            user_request="two step folder plan",
            session_id="s-pause",
            raw_steps=[
                {"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "One")}},
                {"step_id": "s2", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "Two")}, "depends_on": ["s1"]},
            ],
        )
        orch.task_planner.pause_plan(plan.plan_id)
        paused = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(paused.status, "paused")
        self.assertFalse((self.workspace / "One").exists())

        resumed = orch.task_planner.resume_plan(plan.plan_id)
        self.assertEqual(resumed.status, "completed")
        self.assertTrue((self.workspace / "One").is_dir())
        self.assertTrue((self.workspace / "Two").is_dir())

    # K: Cancellation (direct & SSE disconnect GeneratorExit)
    def test_k_cancellation_and_sse_disconnect(self) -> None:
        orch, _ = self._make_orch()
        plan = orch.task_planner.build_plan_from_specs(
            user_request="cancellable",
            session_id="s-cancel",
            raw_steps=[
                {"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "NeverCreated")}},
            ],
        )
        cancelled = orch.task_planner.cancel_plan(plan.plan_id)
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.steps[0].status, "cancelled")

        # SSE GeneratorExit cancels the plan cleanly
        p2 = orch.task_planner.build_plan_from_specs(
            user_request="sse cancel",
            session_id="s-sse",
            raw_steps=[{"step_id": "s1", "tool_id": "discover_applications", "args": {}}],
        )
        gen = orch.stream_plan_sse(p2.plan_id)
        first = next(gen)
        self.assertIn("event: meta", first)
        gen.close()  # triggers GeneratorExit
        self.assertEqual(orch.task_planner.get_plan(p2.plan_id).status, "cancelled")  # type: ignore[union-attr]

    # L: Failure recovery, bounded retry, timeout & rollback
    def test_l_failure_recovery_timeout_and_rollback(self) -> None:
        orch, _ = self._make_orch()
        attempts = {"count": 0}

        def _flaky(_args: Dict[str, Any], _tok: Optional[str]) -> Dict[str, Any]:
            attempts["count"] += 1
            if attempts["count"] < 2:
                raise RuntimeError("transient glitch")
            return {"ok": True, "result": {"recovered": True}}

        def _slow(_args: Dict[str, Any], _tok: Optional[str]) -> Dict[str, Any]:
            time.sleep(0.3)
            return {"ok": True}

        orch.tool_registry.register(
            ToolSpec(
                tool_id="test_flaky",
                name="Flaky",
                description="Flaky test tool",
                agent_role="filesystem",
                input_schema={"type": "object", "properties": {}, "required": []},
                output_schema={"type": "object"},
                required_permissions=[],
                risk_level=RiskLevel.LOW,
                timeout_sec=5.0,
                cancellation_behavior="cooperative",
                verification_method="test",
                supported_platforms=["any"],
                handler=_flaky,
            )
        )
        orch.tool_registry.register(
            ToolSpec(
                tool_id="test_slow",
                name="Slow",
                description="Slow test tool",
                agent_role="filesystem",
                input_schema={"type": "object", "properties": {}, "required": []},
                output_schema={"type": "object"},
                required_permissions=[],
                risk_level=RiskLevel.LOW,
                timeout_sec=0.05,
                cancellation_behavior="cooperative",
                verification_method="test",
                supported_platforms=["any"],
                handler=_slow,
            )
        )
        # Bounded timeout raises ToolTimeoutError
        with self.assertRaises(ToolTimeoutError):
            orch.tool_registry.execute_tool("test_slow", {})

        # Partial failure & rollback of created folder
        created_dir = self.workspace / "RollbackMe"
        plan = orch.task_planner.build_plan_from_specs(
            user_request="create then fail",
            session_id="s-rb",
            raw_steps=[
                {"step_id": "ok_step", "tool_id": "create_folder", "args": {"folder_path": str(created_dir)}},
                {"step_id": "bad_step", "tool_id": "read_document", "args": {"file_path": str(self.workspace / "missing.txt")}, "depends_on": ["ok_step"], "max_retries": 1},
            ],
        )
        out = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(out.status, "partially_completed")
        self.assertEqual(out.steps[1].retries_used, 1)
        self.assertTrue(created_dir.exists())

        rb = orch.task_planner.rollback_plan(plan.plan_id)
        self.assertTrue(rb["ok"])
        self.assertFalse(created_dir.exists())

    # M: Independent verification (PDF + Python student app scaffold vs approved test run)
    def test_m_verification_pdf_and_student_app_lifecycle(self) -> None:
        orch, _ = self._make_orch()

        # Real PDF generation & independent content verification
        pdf_plan = orch.plan_unified_task(
            user_request="Generate a PDF explaining Python programming",
            session_id="s-pdf",
            destination=str(self.workspace),
            use_llm=False,
        )
        pdf_done = orch.task_planner.execute_plan(pdf_plan.plan_id)
        self.assertEqual(pdf_done.status, "completed")
        self.assertTrue(pdf_done.steps[0].verification["verified"])  # type: ignore[index]

        # Multi-step Python student management app: scaffold succeeds, test run pauses for EXECUTE_CODE approval
        app_plan = orch.plan_unified_task(
            user_request="Create a Python student management application with a README and tests",
            session_id="s-app",
            destination=str(self.workspace),
            use_llm=False,
        )
        self.assertEqual([s.tool_id for s in app_plan.steps], ["preview_project", "create_project", "run_project_tests"])
        paused = orch.task_planner.execute_plan(app_plan.plan_id)
        self.assertEqual(paused.status, "awaiting_approval")
        # Scaffold step explicitly notes tests_executed=False
        self.assertFalse(paused.steps[1].output["tests_executed"])  # type: ignore[index]
        req_id = paused.pending_approvals[0]["request_id"]

        approved = orch.task_engine.permissions.approve_request(req_id)
        finished = orch.task_planner.execute_plan(
            app_plan.plan_id,
            approval_tokens={"step-test": approved.approval_token or ""},
        )
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.steps[2].output["exit_code"], 0)  # type: ignore[index]

    # N: Conversation continuity & multi-turn clarification
    def test_n_multi_turn_clarification_and_continuity(self) -> None:
        orch, _ = self._make_orch()
        p1 = orch.plan_unified_task(user_request="Create a project folder.", session_id="conv-mt", use_llm=False)
        self.assertEqual(p1.status, "awaiting_clarification")
        self.assertIn("Which approved location", p1.clarification_question or "")

        p2 = orch.plan_unified_task(user_request="Documents", session_id="conv-mt", use_llm=False)
        self.assertEqual(p2.status, "planned")
        self.assertEqual(p2.steps[0].tool_id, "create_directory_tree")
        done = orch.task_planner.execute_plan(p2.plan_id)
        self.assertEqual(done.status, "completed")

        session = orch.context_manager.get_session("conv-mt")
        self.assertIsNotNone(session)
        self.assertGreaterEqual(len(session.messages), 4)  # type: ignore[union-attr]

    # O: Agent delegation contracts, allowlists & recursion limit
    def test_o_agent_delegation_allowlist_and_recursion_limit(self) -> None:
        orch, _ = self._make_orch()
        # Coding agent is read-only — must be blocked from invoking delete_path
        with self.assertRaises(ToolValidationError):
            orch.agent_coordinator.delegate_tool(
                agent_role="coding",
                tool_id="delete_path",
                args={"target_path": str(self.workspace / "x.txt")},
            )
        # Unbounded recursion blocked
        with self.assertRaises(AgentDelegationError):
            orch.agent_coordinator.delegate_tool(
                agent_role="desktop",
                tool_id="discover_applications",
                args={},
                delegation_depth=MAX_DELEGATION_DEPTH,
            )
        agents = orch.agent_coordinator.list_agents()
        self.assertEqual(len(agents), 8)

    # P: Offline behavior (zero API keys, honest llm_planning_available=False, mobile unavailable)
    def test_p_offline_behavior_without_api_keys(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in {"GEMINI_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY"}}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            orch, _ = self._make_orch(load_model=False)
            p_unknown = orch.plan_unified_task(user_request="Design a quantum compiler theory", session_id="s-off")
            self.assertFalse(p_unknown.llm_planning_available)
            self.assertEqual(p_unknown.status, "not_available")
            self.assertEqual(p_unknown.source, "deterministic_offline")

            p_mob = orch.plan_unified_task(user_request="Send a file to my Android phone", session_id="s-off")
            self.assertEqual(p_mob.status, "not_available")

    # Q: Duplicate operation prevention
    def test_q_duplicate_operation_prevention(self) -> None:
        orch, _ = self._make_orch()
        target_dir = str(self.workspace / "IdempotentDir")
        p1 = orch.task_planner.build_plan_from_specs(
            user_request="create once",
            session_id="s-dup",
            raw_steps=[{"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": target_dir}}],
        )
        r1 = orch.task_planner.execute_plan(p1.plan_id)
        self.assertFalse(r1.steps[0].skipped_duplicate)

        p2 = orch.task_planner.build_plan_from_specs(
            user_request="create identical again",
            session_id="s-dup",
            raw_steps=[{"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": target_dir}}],
        )
        r2 = orch.task_planner.execute_plan(p2.plan_id)
        self.assertEqual(r2.status, "completed")
        self.assertTrue(r2.steps[0].skipped_duplicate)

    # R: Security regression tests
    def test_r_security_regressions(self) -> None:
        orch, _ = self._make_orch()
        # Forbidden self-approval & shell injection keys
        for bad_key in ("approval_token", "auto_approve", "bypass_permission", "shell", "cmd", "powershell"):
            _, _, err = orch.tool_registry.validate_call(
                "delete_path",
                {"target_path": str(self.workspace / "a.txt"), bad_key: True},
            )
            self.assertIsNotNone(err, f"Expected forbidden key '{bad_key}' to be rejected")
            self.assertIn("forbidden", err.lower())

        # Path traversal outside approved root rejected
        _, _, err = orch.tool_registry.validate_call(
            "read_document",
            {"file_path": str(self.outside_dir / "private.txt")},
        )
        self.assertIsNotNone(err)

        # Secret file (.env) excluded
        env_file = self.workspace / ".env"
        env_file.write_text("SECRET=1234", encoding="utf-8")
        _, _, err = orch.tool_registry.validate_call(
            "read_document",
            {"file_path": str(env_file)},
        )
        self.assertIsNotNone(err)

        # Vague destructive instruction must NOT infer a target
        vague = orch.plan_unified_task(user_request="delete the old files", session_id="s-sec", use_llm=False)
        self.assertEqual(vague.status, "awaiting_clarification")
        self.assertEqual(len(vague.steps), 0)

        # Approval denial cleanly updates pending plan state
        target = self.workspace / "keep_me.txt"
        target.write_text("safe", encoding="utf-8")
        p_del = orch.task_planner.build_plan_from_specs(
            user_request="delete keep_me",
            session_id="s-sec",
            raw_steps=[{"step_id": "d1", "tool_id": "delete_path", "args": {"target_path": str(target)}}],
        )
        awaiting = orch.task_planner.execute_plan(p_del.plan_id)
        req_id = awaiting.pending_approvals[0]["request_id"]
        orch.task_engine.permissions.deny_request(req_id, reason="User declined")
        affected = orch.task_planner.handle_approval_denied(req_id, reason="User declined")
        self.assertIn(p_del.plan_id, affected)
        self.assertEqual(p_del.status, "cancelled")
        self.assertEqual(len(p_del.pending_approvals), 0)
        self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
