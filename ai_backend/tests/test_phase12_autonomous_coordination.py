"""Phase 12 Automated Test Suite — Advanced Reasoning, Planning & Autonomous Coordination.

Covers ALL 20 required test categories (A–T) AND ALL 6 End-to-End Scenarios (1–6)
inside isolated temporary workspaces using a deterministic mocked local LLM adapter
paired with REAL Phase 9 device agents and REAL SQLite WAL checkpoint persistence.

NOTE: Real GGUF local-model reasoning is verified separately in
``test_phase12_real_model.py`` and remains PENDING when ``llama-cpp-python`` or
``.gguf`` weights are not installed.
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
from ai_backend.core.agent_coordinator import AgentDelegationError, MAX_MESSAGES_PER_PLAN
from ai_backend.core.checkpoint_store import TaskCheckpointStore
from ai_backend.core.intelligence_orchestrator import IntelligenceOrchestrator
from ai_backend.core.memory_store import SupportingMemoryStore
from ai_backend.core.task_planner import PlanValidationError, paths_conflict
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


def _write_gguf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF\x03\x00\x00\x00" + b"\x00" * 16 + b"\x00" * 64)


class MockReasoningRuntime(ModelRuntime):
    name = "llama_cpp"

    def __init__(self, responses: Optional[List[str]] = None) -> None:
        self._responses = list(responses or ["OK"])
        self._state: Optional[LoadedModelState] = None
        self.calls: List[GenerationRequest] = []

    def check_availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(name=self.name, available=True, version="mock-12")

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
            load_duration_ms=3.0,
        )
        return self._state

    def unload_model(self) -> bool:
        was = self._state is not None
        self._state = None
        return was

    def generate(self, request: GenerationRequest) -> GenerationResult:
        txt = "".join(c.delta for c in self.stream_generate(request))
        return GenerationResult(text=txt, finish_reason="stop", prompt_tokens=10, completion_tokens=10, total_tokens=20, duration_ms=4.0)

    def stream_generate(
        self,
        request: GenerationRequest,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[StreamChunk]:
        self.calls.append(request)
        txt = self._responses.pop(0) if self._responses else "OK"
        yield StreamChunk(delta=txt, finish_reason="stop", prompt_tokens=10, completion_tokens=10, total_tokens=20)


def _mem_snapshot(avail_mb: float = 8192.0) -> MemorySnapshot:
    return MemorySnapshot(
        total_mb=16384.0,
        available_mb=avail_mb,
        used_mb=16384.0 - avail_mb,
        percent_used=round(((16384.0 - avail_mb) / 16384.0) * 100.0, 1),
        process_rss_mb=220.0,
        cpu_count_logical=8,
        platform="Windows",
        source="mock",
    )


class Phase12AutonomousCoordinationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.docs = self.workspace / "Documents"
        self.docs.mkdir(parents=True, exist_ok=True)
        self.models_dir = self.root / "models"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_db = self.root / "checkpoints.db"
        self.memory_db = self.root / "memory.db"
        self.cfg = BackendConfig(models_dir=self.models_dir)
        self._stores_to_close: List[Any] = []

    def tearDown(self) -> None:
        for st in self._stores_to_close:
            try:
                st.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def _build_orchestrator(
        self,
        *,
        responses: Optional[List[str]] = None,
        load_model: bool = False,
        avail_ram_mb: float = 8192.0,
    ) -> tuple[IntelligenceOrchestrator, MockReasoningRuntime]:
        rt = MockReasoningRuntime(responses=responses)
        mm = ModelManager(
            self.cfg,
            registry=ModelRegistry(self.models_dir),
            runtimes={rt.name: rt},
            memory_provider=lambda: _mem_snapshot(avail_ram_mb),
        )
        cm = ConversationContextManager(default_system_prompt=self.cfg.system_prompt)
        te = TaskExecutionEngine(approved_roots=[self.workspace])
        ms = SupportingMemoryStore(self.memory_db)
        cs = TaskCheckpointStore(self.checkpoint_db)
        self._stores_to_close.extend([ms, cs])
        orch = IntelligenceOrchestrator(
            self.cfg,
            model_manager=mm,
            context_manager=cm,
            task_engine=te,
            memory_store=ms,
            checkpoint_store=cs,
        )
        if load_model:
            _write_gguf(self.models_dir / "qwen2.5-3b-instruct-q4_k_m.gguf")
            orch.load_model_managed("qwen2.5-3b-instruct-q4_k_m.gguf", runtime=rt.name)
        return orch, rt

    # A & B: Complex request decomposition, follow-up correction & missing info clarification
    def test_ab_deep_understanding_and_follow_up_correction(self) -> None:
        llm_intent = json.dumps(
            {
                "objective": "Create a project suite with Python app and PDF docs",
                "required_outputs": ["folder structure", "python app", "pdf doc"],
                "constraints_and_preferences": ["offline only"],
                "target_device": "local-host",
                "target_workspace": str(self.workspace),
                "required_tools": ["create_directory_tree", "create_project", "generate_document", "fake_nonexistent_tool"],
                "dependencies": [{"from": "create_directory_tree", "to": "create_project"}],
                "missing_information": [],
                "clarification_questions": [],
                "potential_risks": [{"risk": "Creates files on disk", "level": "moderate"}],
                "is_multi_part": True,
            }
        )
        orch, _ = self._build_orchestrator(responses=[f"<think>hidden</think><intent>{llm_intent}</intent>"], load_model=True)
        intent = orch.understand_request(
            user_request="Create a project folder structure, Python app, and PDF doc",
            session_id="s-int",
        )
        self.assertEqual(intent.source, "local_llm")
        self.assertTrue(intent.is_multi_part)
        # Unregistered tool hallucinated by LLM must be stripped out!
        self.assertNotIn("fake_nonexistent_tool", intent.required_tools)
        self.assertIn("create_project", intent.required_tools)

        # Follow-up correction offline
        corr = orch.understand_request(
            user_request="Actually put it in Documents",
            session_id="s-int",
            use_llm=False,
        )
        self.assertTrue(corr.is_follow_up_correction)
        self.assertEqual(corr.source, "deterministic_offline")

        # Missing essential info triggers concise clarification
        vague_intent = orch.understand_request(
            user_request="Create a project folder",
            session_id="s-missing",
            use_llm=False,
        )
        self.assertIn("target_workspace", vague_intent.missing_information)
        self.assertTrue(len(vague_intent.clarification_questions) >= 1)

    # C, D, H, I: Dependency ordering, cycle detection, parallel read-only, conflicting task serialization
    def test_cdhi_dependencies_cycles_parallel_and_conflict_prevention(self) -> None:
        orch, _ = self._build_orchestrator(avail_ram_mb=8192.0)

        # D: Cycle detection
        with self.assertRaises(PlanValidationError):
            orch.task_planner.build_plan_from_specs(
                user_request="cycle",
                raw_steps=[
                    {"step_id": "s1", "tool_id": "discover_applications", "args": {}, "depends_on": ["s2"]},
                    {"step_id": "s2", "tool_id": "discover_applications", "args": {}, "depends_on": ["s1"]},
                ],
            )

        # I: Conflicting path helper + automatic serialization
        self.assertTrue(paths_conflict([str(self.workspace)], [str(self.workspace / "sub" / "a.txt")]))
        self.assertFalse(paths_conflict([str(self.workspace / "a.txt")], [str(self.workspace / "b.txt")]))

        conflict_plan = orch.task_planner.build_plan_from_specs(
            user_request="overlapping mutations",
            session_id="s-conf",
            raw_steps=[
                {"step_id": "m1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "shared")}},
                {"step_id": "m2", "tool_id": "summarize_folder", "args": {"folder_path": str(self.workspace / "shared")}},
            ],
        )
        self.assertFalse(conflict_plan.steps[1].parallel_safe)
        self.assertTrue(any("path conflict" in fp.lower() for fp in conflict_plan.potential_failure_points))

        # C & H: Independent parallel read-only tasks execute safely before dependent step
        (self.workspace / "note.txt").write_text("hello", encoding="utf-8")
        dag = orch.task_planner.build_plan_from_specs(
            user_request="parallel reads then write",
            session_id="s-par",
            raw_steps=[
                {"step_id": "r1", "tool_id": "summarize_folder", "args": {"folder_path": str(self.workspace)}},
                {"step_id": "r2", "tool_id": "find_duplicates", "args": {"folder_path": str(self.workspace)}},
                {"step_id": "w1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "DoneDir")}, "depends_on": ["r1", "r2"]},
            ],
        )
        self.assertTrue(dag.resource_estimate["parallel_allowed"])
        out = orch.task_planner.execute_plan(dag.plan_id)
        self.assertEqual(out.status, "completed")
        self.assertIsNotNone(out.final_verification_report)
        self.assertTrue(out.final_verification_report["verified"])  # type: ignore[index]

    # E, F, G: Agent selection, structured inter-agent messages, loop guard, tool availability & arg validation
    def test_efg_agent_messages_loop_guard_availability_and_validation(self) -> None:
        orch, _ = self._build_orchestrator()
        agents = orch.agent_coordinator.list_agents()
        self.assertEqual(len(agents), 8)
        for ag in agents:
            self.assertIn("input_schema", ag)
            self.assertIn("output_schema", ag)

        # Structured inter-agent message & loop guard
        for i in range(MAX_MESSAGES_PER_PLAN):
            orch.agent_coordinator.send_message(
                sender_role="planning",
                receiver_role="filesystem",
                plan_id="loop-test",
                intent="delegate",
                summary=f"msg {i}",
            )
        with self.assertRaises(AgentDelegationError):
            orch.agent_coordinator.send_message(
                sender_role="planning",
                receiver_role="filesystem",
                plan_id="loop-test",
                intent="delegate",
                summary="overflow",
            )

        # Unavailable tool rejected
        _, _, err = orch.tool_registry.validate_call("mobile_queue_action", {"device_id": "m1", "action": "ping", "payload": {}})
        self.assertIn("unavailable", (err or "").lower())

        # Invalid shell/approval arguments rejected
        _, _, err2 = orch.tool_registry.validate_call("create_folder", {"folder_path": str(self.workspace / "x"), "auto_approve": True})
        self.assertIn("forbidden", (err2 or "").lower())

    # J, K, L: Pause/resume, cancellation, retry limits (destructive NEVER auto-retried!)
    def test_jkl_pause_cancel_and_no_destructive_auto_retry(self) -> None:
        orch, _ = self._build_orchestrator()
        target = self.workspace / "never_retry.txt"
        target.write_text("important", encoding="utf-8")

        # Even when max_retries=2 is requested on delete_path, planner forces max_retries=0!
        del_plan = orch.task_planner.build_plan_from_specs(
            user_request="delete with retry attempt",
            session_id="s-destr",
            raw_steps=[{"step_id": "d1", "tool_id": "delete_path", "args": {"target_path": str(target)}, "max_retries": 2}],
        )
        self.assertEqual(del_plan.steps[0].max_retries, 0)

        # Pause & resume
        pr_plan = orch.task_planner.build_plan_from_specs(
            user_request="pause test",
            session_id="s-pr",
            raw_steps=[{"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "Resumed")}}],
        )
        orch.task_planner.pause_plan(pr_plan.plan_id)
        self.assertEqual(orch.task_planner.execute_plan(pr_plan.plan_id).status, "paused")
        self.assertEqual(orch.task_planner.resume_plan(pr_plan.plan_id).status, "completed")
        self.assertTrue((self.workspace / "Resumed").is_dir())

        # Cancel
        c_plan = orch.task_planner.build_plan_from_specs(
            user_request="cancel test",
            session_id="s-c",
            raw_steps=[{"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(self.workspace / "Cancelled")}}],
        )
        self.assertEqual(orch.task_planner.cancel_plan(c_plan.plan_id).status, "cancelled")
        self.assertFalse((self.workspace / "Cancelled").exists())

    # N & O: Checkpoint persistence & simulated backend restart recovery (without repeating completed steps!)
    def test_no_checkpoint_persistence_and_backend_restart_recovery(self) -> None:
        orch1, _ = self._build_orchestrator()
        dir_a = self.workspace / "StepA"
        dir_b = self.workspace / "StepB"
        plan = orch1.task_planner.build_plan_from_specs(
            user_request="multi-stage restart test",
            session_id="s-restart",
            raw_steps=[
                {"step_id": "a", "tool_id": "create_folder", "args": {"folder_path": str(dir_a)}},
                {"step_id": "b", "tool_id": "create_folder", "args": {"folder_path": str(dir_b)}, "depends_on": ["a"]},
            ],
        )
        # Simulate step 'a' completed and step 'b' interrupted mid-flight (`running`) when server crashed
        plan.steps[0].status = "completed"
        dir_a.mkdir(parents=True, exist_ok=True)
        plan.steps[1].status = "running"
        plan.status = "running"
        orch1.checkpoint_store.save_plan(plan.to_dict())
        orch1.checkpoint_store.record_fingerprint("s-restart", plan.steps[0].fingerprint)

        # Fresh orchestrator pointing at same SQLite checkpoint DB (simulates full backend restart!)
        orch2, _ = self._build_orchestrator()
        recovered = orch2.task_planner.get_plan(plan.plan_id)
        self.assertIsNotNone(recovered)
        assert recovered is not None
        self.assertTrue(recovered.recovered_from_checkpoint)
        self.assertEqual(recovered.status, "paused")
        self.assertEqual(recovered.steps[0].status, "completed")
        self.assertEqual(recovered.steps[1].status, "paused")

        # Resume completes only step 'b'
        resumed = orch2.task_planner.resume_plan(plan.plan_id)
        self.assertEqual(resumed.status, "completed")
        self.assertTrue(dir_b.is_dir())
        self.assertGreaterEqual(len(orch2.task_planner.list_history(session_id="s-restart")), 1)

    # S & T: Resource limits (low RAM disables parallel execution) & offline behavior without API keys
    def test_st_resource_aware_scheduling_and_offline_mode(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in {"GEMINI_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY"}}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            orch_low, _ = self._build_orchestrator(avail_ram_mb=512.0, load_model=False)
            p = orch_low.task_planner.build_plan_from_specs(
                user_request="low ram read",
                session_id="s-ram",
                raw_steps=[
                    {"step_id": "r1", "tool_id": "summarize_folder", "args": {"folder_path": str(self.workspace)}},
                    {"step_id": "r2", "tool_id": "find_duplicates", "args": {"folder_path": str(self.workspace)}},
                ],
            )
            self.assertFalse(p.resource_estimate["parallel_allowed"])
            self.assertEqual(p.resource_estimate["max_parallel_workers"], 1)
            done = orch_low.task_planner.execute_plan(p.plan_id)
            self.assertEqual(done.status, "completed")
            self.assertFalse(done.llm_planning_available)

    # ==================================================================
    # END-TO-END SCENARIOS 1–6 (Isolated Temporary Workspaces Only)
    # ==================================================================

    # Scenario 1: Folder structure + Python application + documentation + full verification
    def test_scenario_1_project_folder_python_app_and_documentation(self) -> None:
        orch, _ = self._build_orchestrator()
        plan = orch.plan_unified_task(
            user_request="Create a project folder structure, generate a Python application, create PDF documentation and verify all outputs",
            session_id="scen-1",
            destination=str(self.workspace),
            use_llm=False,
        )
        tool_seq = [s.tool_id for s in plan.steps]
        self.assertEqual(tool_seq, ["create_directory_tree", "preview_project", "create_project", "generate_document"])
        done = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(done.status, "completed")
        self.assertTrue(done.final_verification_report["verified"])  # type: ignore[index]
        self.assertTrue((self.workspace / "ProjectSuite" / "docs" / "project_documentation.pdf").is_file())
        self.assertGreater(len(orch.agent_coordinator.get_messages(plan_id=plan.plan_id)), 0)

    # Scenario 2: Website project + scaffold files + honest approved test step
    def test_scenario_2_website_project_and_files(self) -> None:
        orch, _ = self._build_orchestrator()
        plan = orch.plan_unified_task(
            user_request="Create a website project and generate its files",
            session_id="scen-2",
            destination=str(self.workspace),
            use_llm=False,
        )
        done = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(done.status, "completed")
        self.assertTrue(any("index.html" in p for p in done.created_artifacts))
        # Also verify Python app approved test execution returns exit_code=0
        py_plan = orch.plan_unified_task(
            user_request="Create a Python student management application with tests",
            session_id="scen-2-py",
            destination=str(self.workspace),
            use_llm=False,
        )
        paused = orch.task_planner.execute_plan(py_plan.plan_id)
        self.assertEqual(paused.status, "awaiting_approval")
        req_id = paused.pending_approvals[0]["request_id"]
        tok = orch.task_engine.permissions.approve_request(req_id).approval_token or ""
        finished = orch.task_planner.execute_plan(py_plan.plan_id, approval_tokens={"step-test": tok})
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.steps[2].output["exit_code"], 0)  # type: ignore[index]

    # Scenario 3: Organize collection of files via preview -> approval -> before/after inventory
    def test_scenario_3_organize_files_preview_and_approval(self) -> None:
        orch, _ = self._build_orchestrator()
        messy = self.workspace / "messy"
        messy.mkdir()
        (messy / "report.txt").write_text("notes", encoding="utf-8")
        (messy / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")

        plan = orch.plan_unified_task(
            user_request="Organize files by type",
            session_id="scen-3",
            destination=str(messy),
            use_llm=False,
        )
        paused = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(paused.steps[0].status, "completed")  # preview completed non-destructively
        self.assertEqual(paused.status, "awaiting_approval")
        req_id = paused.pending_approvals[0]["request_id"]
        tok = orch.task_engine.permissions.approve_request(req_id).approval_token or ""
        done = orch.task_planner.execute_plan(plan.plan_id, approval_tokens={"step-apply": tok})
        self.assertEqual(done.status, "completed")
        self.assertTrue(done.steps[1].verification["verified"])  # type: ignore[index]

    # Scenario 4: Missing folder or unavailable mobile tool asks user for clarification
    def test_scenario_4_missing_folder_and_unavailable_tool_clarification(self) -> None:
        orch, _ = self._build_orchestrator()
        p_missing = orch.plan_unified_task(user_request="Create a project folder", session_id="scen-4", use_llm=False)
        self.assertEqual(p_missing.status, "awaiting_clarification")
        self.assertIsNotNone(p_missing.clarification_question)

        p_mobile = orch.plan_unified_task(user_request="Share report to my iPhone", session_id="scen-4m", use_llm=False)
        self.assertEqual(p_mobile.status, "not_available")
        self.assertIsNotNone(p_mobile.clarification_question)

    # Scenario 5 (also covers M, Q, R): Recover from failed non-destructive task via replan without repeating completed steps
    def test_scenario_5_recover_failed_non_destructive_without_repeating_completed(self) -> None:
        orch, _ = self._build_orchestrator()
        keep_dir = self.workspace / "AlreadyDone"
        missing_file = self.workspace / "ghost_notes.txt"
        (self.workspace / "ghost_notes_backup.txt").write_text("found me", encoding="utf-8")

        plan = orch.task_planner.build_plan_from_specs(
            user_request="create folder then read missing file",
            session_id="scen-5",
            raw_steps=[
                {"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(keep_dir)}},
                {"step_id": "s2", "tool_id": "read_document", "args": {"file_path": str(missing_file)}, "depends_on": ["s1"]},
            ],
        )
        partial = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(partial.status, "partially_completed")
        self.assertEqual(partial.steps[0].status, "completed")
        self.assertEqual(partial.steps[1].status, "failed")
        self.assertTrue(partial.steps[1].reflection["safe_to_replan"])  # type: ignore[index]

        # Replan adds non-destructive search_files step; s1 stays completed & is NOT re-run
        replanned = orch.task_planner.replan_failed_step(plan.plan_id)
        self.assertEqual(replanned.replan_count, 1)
        recovered = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(recovered.status, "completed")
        self.assertEqual(recovered.steps[0].status, "completed")
        self.assertFalse(recovered.steps[0].skipped_duplicate)
        self.assertTrue(recovered.final_verification_report["verified"])  # type: ignore[index]

        # Identical second plan in same session prevents duplicate execution (Q)
        dup_plan = orch.task_planner.build_plan_from_specs(
            user_request="repeat create folder",
            session_id="scen-5",
            raw_steps=[{"step_id": "s1", "tool_id": "create_folder", "args": {"folder_path": str(keep_dir)}}],
        )
        dup_done = orch.task_planner.execute_plan(dup_plan.plan_id)
        self.assertTrue(dup_done.steps[0].skipped_duplicate)

    # Scenario 6 (also covers P): Pause for approval, reject request, verify zero unauthorized mutation
    def test_scenario_6_pause_for_approval_reject_and_verify_safe(self) -> None:
        orch, _ = self._build_orchestrator()
        protected = self.workspace / "do_not_delete.txt"
        protected.write_text("vital record", encoding="utf-8")

        plan = orch.task_planner.build_plan_from_specs(
            user_request="delete vital record",
            session_id="scen-6",
            raw_steps=[{"step_id": "del", "tool_id": "delete_path", "args": {"target_path": str(protected)}}],
        )
        paused = orch.task_planner.execute_plan(plan.plan_id)
        self.assertEqual(paused.status, "awaiting_approval")
        req_id = paused.pending_approvals[0]["request_id"]

        orch.task_engine.permissions.deny_request(req_id, reason="Rejected by user")
        orch.task_planner.handle_approval_denied(req_id, reason="Rejected by user")
        self.assertEqual(plan.status, "cancelled")
        self.assertEqual(len(plan.pending_approvals), 0)
        self.assertTrue(protected.is_file())
        self.assertEqual(protected.read_text(encoding="utf-8"), "vital record")


if __name__ == "__main__":
    unittest.main()
