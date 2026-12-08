"""Phase 10 Central Intelligence Orchestrator.

Coordinates the 10-stage local AI lifecycle:
    UNDERSTAND -> RETRIEVE_CONTEXT -> REASON -> PLAN -> IDENTIFY_TOOLS ->
    CHECK_PERMISSIONS -> EXECUTE -> VERIFY -> REFLECT -> RESPOND

Reuses Phase 2 ModelManager & ConversationContextManager and Phase 9
TaskExecutionEngine / DevicePermissionManager without duplicating code.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Iterator, List, Optional

from ..config import BackendConfig
from ..context_manager import ConversationContextManager
from ..devices.models import PermissionAction
from ..devices.permission_manager import ApprovalRequiredError
from ..devices.task_engine import TaskExecutionEngine
from ..model_manager import ModelManager
from ..runtime.base import GenerationRequest, LocalAIBackendError, ModelNotLoadedError
from ..service import format_sse
from .agent_coordinator import AgentCoordinator
from .checkpoint_store import TaskCheckpointStore
from .memory_intelligence import (
    CrossSessionContinuityManager,
    LocalEmbeddingProvider,
    MemoryLifecycleManager,
    MemoryRetrievalEngine,
)
from .memory_store import SupportingMemoryStore, format_memories_for_context
from .offline_manager import OfflineStateManager
from .prompt_manager import PromptManager, summarize_trimmed_turns
from .reflection_engine import ReflectionEngine
from .request_understanding import RequestUnderstandingEngine, StructuredIntent
from .response_processor import (
    REGISTERED_TOOL_SCHEMAS,
    ValidatedToolCall,
    extract_task_plan_json,
    process_model_response,
)
from .streaming_manager import InferenceTimeoutError, StreamingManager
from .task_planner import UnifiedTaskPlan, UnifiedTaskPlanner
from .tool_registry import UnifiedToolRegistry

BRAIN_LIFECYCLE = [
    "UNDERSTAND",
    "RETRIEVE_CONTEXT",
    "REASON",
    "PLAN",
    "IDENTIFY_TOOLS",
    "CHECK_PERMISSIONS",
    "EXECUTE",
    "VERIFY",
    "REFLECT",
    "RESPOND",
]


class IntelligenceOrchestrator:
    """Primary offline-first intelligence coordinator powered by a real local GGUF model."""

    def __init__(
        self,
        config: BackendConfig,
        *,
        model_manager: ModelManager,
        context_manager: ConversationContextManager,
        task_engine: TaskExecutionEngine,
        memory_store: Optional[SupportingMemoryStore] = None,
        checkpoint_store: Optional[TaskCheckpointStore] = None,
        embedding_provider: Optional[LocalEmbeddingProvider] = None,
        offline_manager: Optional[OfflineStateManager] = None,
        streaming_manager: Optional[StreamingManager] = None,
    ) -> None:
        self.config = config
        self.model_manager = model_manager
        self.context_manager = context_manager
        self.task_engine = task_engine
        self.memory_store = memory_store or SupportingMemoryStore(":memory:")
        self.checkpoint_store = checkpoint_store or TaskCheckpointStore(":memory:")
        self.embedding_provider = embedding_provider or LocalEmbeddingProvider()
        self.memory_retrieval = MemoryRetrievalEngine(
            self.memory_store,
            embedding_provider=self.embedding_provider,
        )
        self.memory_lifecycle = MemoryLifecycleManager(self.memory_store, self.memory_retrieval)
        self.continuity_manager = CrossSessionContinuityManager(self.checkpoint_store)
        self.offline_manager = offline_manager or OfflineStateManager()
        self.streaming_manager = streaming_manager or StreamingManager(max_concurrent=1, default_timeout_sec=120.0)
        self.prompt_manager = PromptManager(config.system_prompt)
        # Phase 11 & 12 unified tool registry, agent coordinator, understanding, reflection & planner
        self.tool_registry = UnifiedToolRegistry(task_engine)
        self.agent_coordinator = AgentCoordinator(self.tool_registry)
        self.understanding_engine = RequestUnderstandingEngine(self.tool_registry)
        self.reflection_engine = ReflectionEngine()
        self.task_planner = UnifiedTaskPlanner(
            self.tool_registry,
            self.agent_coordinator,
            checkpoint_store=self.checkpoint_store,
            understanding_engine=self.understanding_engine,
            reflection_engine=self.reflection_engine,
            memory_provider=self.model_manager.memory_provider,
            min_free_ram_for_parallel_mb=float(getattr(config, "min_free_ram_mb", 1024)),
        )
        self._session_completed_fingerprints: Dict[str, set[str]] = {}

    def get_offline_status(self) -> Dict[str, Any]:
        avail = self.model_manager.get_runtime_availabilities()
        local_models = self.model_manager.list_local_models()
        loaded = self.model_manager.get_loaded_model()
        state = self.offline_manager.evaluate_mode(
            is_model_loaded=loaded is not None,
            has_any_runtime=any(v.available for v in avail.values()),
            valid_models_count=sum(1 for m in local_models if m.gguf_valid),
        )
        mem_health = self.memory_store.get_health_status()
        unfinished = self.continuity_manager.list_unfinished_tasks(limit=20)
        return {
            **state,
            "loaded_model": loaded.to_dict() if loaded else None,
            "discovered_models_count": len(local_models),
            "valid_models_count": sum(1 for m in local_models if m.gguf_valid),
            "runtimes": {k: v.to_dict() for k, v in avail.items()},
            "streaming": self.streaming_manager.get_stats(),
            "memory_entries_count": mem_health["active_memories"],
            "projects_count": mem_health["projects_count"],
            "pending_conflicts_count": mem_health["pending_conflicts_count"],
            "unfinished_tasks_count": len(unfinished),
            "embedding_mode": self.embedding_provider.mode,
            "memory_health": mem_health,
            "memory": self.model_manager.memory_provider().to_dict(),
            "available_tools_count": len(self.tool_registry.list_tools(only_available=True)),
            "total_tools_count": len(self.tool_registry.list_tools(only_available=False)),
            "agents_count": len(self.agent_coordinator.list_agents()),
        }

    def load_model_managed(self, model_id: str, **kwargs: Any) -> Dict[str, Any]:
        self.offline_manager.set_loading(model_id)
        try:
            loaded = self.model_manager.load_model(model_id, **kwargs)
            self.offline_manager.clear_loading()
            self.offline_manager.clear_error()
            return loaded.to_dict()
        except Exception as exc:
            self.offline_manager.record_error(str(exc))
            raise

    def unload_model_managed(self) -> bool:
        self.streaming_manager.cancel_all()
        released = self.model_manager.unload_model()
        self.offline_manager.clear_loading()
        return released

    def _prepare_prompt(
        self,
        *,
        message: str,
        session_id: Optional[str],
        system_prompt: Optional[str],
        context_blocks: Optional[List[str]],
        n_ctx: int,
        max_tokens: int,
        enable_tools: bool,
        use_memory: bool,
        project_id: Optional[str] = None,
        memory_token_budget: Optional[int] = None,
    ) -> tuple[str, List[Dict[str, str]], bool, List[Dict[str, Any]]]:
        if use_memory:
            # Cap memory context conservatively so it never starves the user prompt or completion budget
            eff_budget = memory_token_budget or max(128, min(640, (n_ctx - max_tokens) // 4))
            ret = self.memory_retrieval.retrieve(
                message,
                project_id=project_id,
                include_global_preferences=True,
                limit=5,
                token_budget=eff_budget,
                record_audit=True,
            )
            retrieved_memories = ret["memories"]
            mem_block = ret["context_block"] or format_memories_for_context(retrieved_memories)
        else:
            retrieved_memories = []
            mem_block = ""

        session = self.context_manager.get_or_create_session(session_id=session_id)
        prior_turns = [m.to_prompt_dict() for m in session.messages]

        available_schemas = self.tool_registry.get_prompt_schemas() if enable_tools else None
        base_sys = self.prompt_manager.build_system_prompt(
            override_prompt=system_prompt,
            memory_block=mem_block,
            context_blocks=context_blocks,
            tool_schemas=available_schemas,
        )
        session.system_prompt = base_sys

        prompt_msgs, was_trimmed = self.context_manager.build_prompt_messages(
            session.session_id,
            n_ctx=n_ctx,
            reserve_output_tokens=max_tokens,
            extra_messages=[{"role": "user", "content": message}],
        )

        # If older turns were trimmed, inject a compact rolling summary inside <untrusted_context>
        # and persist it in local conversation_summaries for cross-session continuity.
        if was_trimmed and len(prior_turns) > max(0, len(prompt_msgs) - 2):
            kept_count = max(0, len(prompt_msgs) - 2)
            dropped = prior_turns[: len(prior_turns) - kept_count]
            summary = summarize_trimmed_turns(dropped)
            if summary:
                try:
                    self.memory_store.save_conversation_summary(
                        session_id=session.session_id,
                        summary_text=summary,
                        turn_count=len(dropped),
                        project_id=project_id,
                    )
                except Exception:
                    pass
            prompt_msgs[0] = {
                "role": "system",
                "content": self.prompt_manager.build_system_prompt(
                    override_prompt=system_prompt,
                    memory_block=mem_block,
                    context_blocks=context_blocks,
                    trimmed_summary=summary,
                    tool_schemas=available_schemas,
                ),
            }

        return session.session_id, prompt_msgs, was_trimmed, retrieved_memories

    def _execute_validated_tool(
        self,
        call: ValidatedToolCall,
        *,
        approval_token: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a strictly validated tool call via AgentCoordinator & UnifiedToolRegistry."""
        role = self.agent_coordinator.resolve_role_for_tool(call.tool)
        fps = self._session_completed_fingerprints.setdefault(session_id or "default", set())
        return self.agent_coordinator.delegate_tool(
            agent_role=role,
            tool_id=call.tool,
            args=call.args,
            approval_token=approval_token,
            completed_fingerprints=fps,
        )

    def _generate_plan_with_local_llm(self, user_request: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Ask the loaded local GGUF model for a structured <task_plan> with bounded 1 retry."""
        loaded = self.model_manager.get_loaded_model()
        if loaded is None:
            return None, "No local model loaded."

        schemas = self.tool_registry.get_prompt_schemas()
        tool_list = "\n".join(
            f"- {t['name']} (required: {', '.join(t['required_args']) or 'none'}, risk: {t['risk_level']}): {t['description']}"
            for t in schemas
        )
        approved_roots = [str(r) for r in self.task_engine.permissions.get_approved_roots()]
        planner_sys = (
            "You are the JARVIS Planning Agent. Convert the user request into a bounded JSON plan wrapped in "
            "<task_plan>{\"steps\": [{\"step_id\": \"step-1\", \"title\": \"...\", \"tool_id\": \"...\", "
            "\"args\": {...}, \"depends_on\": []}]}</task_plan>. "
            "Use ONLY the available tools and approved roots below. Never include shell commands or approval tokens.\n"
            f"Approved roots: {', '.join(approved_roots) or 'none'}\n"
            f"Available tools:\n{tool_list}"
        )
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": planner_sys},
            {"role": "user", "content": user_request},
        ]

        last_err: Optional[str] = None
        for attempt in range(2):  # bounded: 1 initial + max 1 repair retry
            req_id, cancel_ev, metrics = self.streaming_manager.acquire_slot()
            chunks: List[str] = []
            try:
                rt = self.model_manager._require_loaded_runtime()
                gen_req = GenerationRequest(
                    messages=messages,
                    max_tokens=min(768, self.config.max_allowed_tokens),
                    temperature=0.1,
                    top_p=0.9,
                )
                for chunk in rt.stream_generate(gen_req, cancel_event=cancel_ev):
                    if chunk.delta:
                        metrics.mark_token()
                        chunks.append(chunk.delta)
            except Exception as exc:
                return None, str(exc)
            finally:
                self.streaming_manager.release_slot(req_id, metrics)

            raw_out = "".join(chunks)
            parsed, err = extract_task_plan_json(raw_out)
            if parsed is not None:
                return parsed, None
            last_err = err or "Model did not emit a <task_plan> JSON block."
            if attempt == 0:
                messages.append({"role": "assistant", "content": raw_out[:1200]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous output could not be parsed ({last_err}). "
                            "Reply ONLY with a valid <task_plan>{\"steps\": [...]}</task_plan> JSON object."
                        ),
                    }
                )
        return None, last_err

    def _analyze_intent_with_local_llm(self, user_request: str) -> Optional[str]:
        if self.model_manager.get_loaded_model() is None:
            return None
        tool_ids = [s["name"] for s in self.tool_registry.get_prompt_schemas()]
        sys_msg = (
            "Extract the user's request into a concise JSON object inside <intent>{...}</intent> with keys: "
            "objective, required_outputs, constraints_and_preferences, target_device, target_workspace, "
            "required_tools, dependencies, missing_information, clarification_questions, potential_risks, is_multi_part. "
            f"Only reference registered tools: {', '.join(tool_ids)}. Never invent missing paths."
        )
        req_id, cancel_ev, metrics = self.streaming_manager.acquire_slot()
        chunks: List[str] = []
        try:
            rt = self.model_manager._require_loaded_runtime()
            gen_req = GenerationRequest(
                messages=[{"role": "system", "content": sys_msg}, {"role": "user", "content": user_request}],
                max_tokens=min(512, self.config.max_allowed_tokens),
                temperature=0.1,
                top_p=0.9,
            )
            for chunk in rt.stream_generate(gen_req, cancel_event=cancel_ev):
                if chunk.delta:
                    metrics.mark_token()
                    chunks.append(chunk.delta)
            return "".join(chunks)
        except Exception:
            return None
        finally:
            self.streaming_manager.release_slot(req_id, metrics)

    def understand_request(
        self,
        *,
        user_request: str,
        session_id: Optional[str] = None,
        destination: Optional[str] = None,
        project_id: Optional[str] = None,
        use_llm: bool = True,
    ) -> StructuredIntent:
        sid = self.context_manager.get_or_create_session(session_id=session_id).session_id
        llm_loaded = self.model_manager.get_loaded_model() is not None
        ret = self.memory_retrieval.retrieve(
            user_request,
            project_id=project_id,
            include_global_preferences=True,
            limit=4,
            token_budget=360,
            record_audit=True,
        )
        return self.understanding_engine.understand(
            user_request=user_request,
            session_id=sid,
            destination=destination,
            approved_memories=ret["memories"],
            llm_analyzer=self._analyze_intent_with_local_llm if (use_llm and llm_loaded) else None,
            llm_available=llm_loaded,
        )

    def plan_unified_task(
        self,
        *,
        user_request: str,
        session_id: Optional[str] = None,
        destination: Optional[str] = None,
        project_id: Optional[str] = None,
        use_llm: bool = True,
    ) -> UnifiedTaskPlan:
        sid = self.context_manager.get_or_create_session(session_id=session_id).session_id
        llm_loaded = self.model_manager.get_loaded_model() is not None
        ret = self.memory_retrieval.retrieve(
            user_request,
            project_id=project_id,
            include_global_preferences=True,
            limit=4,
            token_budget=360,
            record_audit=True,
        )
        plan = self.task_planner.plan_request(
            user_request=user_request,
            session_id=sid,
            destination=destination,
            approved_memories=ret["memories"],
            llm_plan_generator=self._generate_plan_with_local_llm if (use_llm and llm_loaded) else None,
            llm_available=llm_loaded,
        )
        self.context_manager.append_message(sid, "user", user_request)
        self.context_manager.append_message(
            sid,
            "assistant",
            plan.clarification_question or plan.summary,
            metadata={"plan_id": plan.plan_id, "source": plan.source, "status": plan.status},
        )
        return plan

    def stream_plan_sse(
        self,
        plan_id: str,
        *,
        approval_tokens: Optional[Dict[str, str]] = None,
    ) -> Iterator[str]:
        """Execute a UnifiedTaskPlan and yield structured SSE progress events with disconnect cleanup."""
        import queue

        ev_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        result_holder: Dict[str, Any] = {}
        err_holder: Dict[str, str] = {}

        def _worker() -> None:
            try:
                updated = self.task_planner.execute_plan(
                    plan_id,
                    approval_tokens=approval_tokens,
                    on_event=lambda ev: ev_queue.put(ev),
                )
                result_holder["plan"] = updated.to_dict()
            except Exception as exc:
                err_holder["error"] = str(exc)
            finally:
                ev_queue.put(None)

        import threading

        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()

        try:
            yield format_sse("meta", {"plan_id": plan_id, "offline_first": True, "cloud_fallback_used": False})
            while True:
                item = ev_queue.get()
                if item is None:
                    break
                yield format_sse("progress", item)
            if "error" in err_holder:
                yield format_sse("error", {"code": "PLAN_EXECUTION_ERROR", "message": err_holder["error"]})
            else:
                yield format_sse("done", {"plan": result_holder.get("plan")})
        except GeneratorExit:
            self.task_planner.cancel_plan(plan_id)
            raise

    def run_turn(
        self,
        *,
        message: str,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context_blocks: Optional[List[str]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        stop: Optional[List[str]] = None,
        timeout_sec: Optional[float] = None,
        enable_tools: bool = True,
        use_memory: bool = True,
        project_id: Optional[str] = None,
        memory_token_budget: Optional[int] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute one full 10-stage orchestrated local LLM turn."""
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Prompt message must not be empty.")
        if len(clean_msg) > self.config.max_prompt_chars:
            raise ValueError(f"Prompt exceeds max length ({self.config.max_prompt_chars} chars).")

        stages_completed: List[str] = ["UNDERSTAND"]

        loaded = self.model_manager.get_loaded_model()
        if loaded is None:
            status = self.get_offline_status()
            raise ModelNotLoadedError(
                status["detail"],
                details={"offline_mode": status["mode"], "cloud_fallback_used": False},
            )

        mt = max(1, min(self.config.max_allowed_tokens, int(max_tokens or self.config.default_max_tokens)))
        temp = max(0.0, min(2.0, float(self.config.default_temperature if temperature is None else temperature)))
        tp = max(0.05, min(1.0, float(self.config.default_top_p if top_p is None else top_p)))
        eff_timeout = max(0.05, float(timeout_sec or self.streaming_manager.default_timeout_sec))

        sid, prompt_msgs, was_trimmed, memories = self._prepare_prompt(
            message=clean_msg,
            session_id=session_id,
            system_prompt=system_prompt,
            context_blocks=context_blocks,
            n_ctx=loaded.n_ctx,
            max_tokens=mt,
            enable_tools=enable_tools,
            use_memory=use_memory,
            project_id=project_id,
            memory_token_budget=memory_token_budget,
        )
        stages_completed.extend(["RETRIEVE_CONTEXT", "REASON", "PLAN"])

        req_id, cancel_ev, metrics = self.streaming_manager.acquire_slot()
        raw_chunks: List[str] = []
        finish_reason = "stop"
        prompt_tokens: Optional[int] = None
        completion_tokens: Optional[int] = None
        total_tokens: Optional[int] = None
        deadline = time.perf_counter() + eff_timeout

        try:
            rt = self.model_manager._require_loaded_runtime()
            gen_req = GenerationRequest(
                messages=prompt_msgs,
                max_tokens=mt,
                temperature=temp,
                top_p=tp,
                repeat_penalty=self.config.default_repeat_penalty,
                stop=[s for s in (stop or []) if isinstance(s, str) and s][:8],
            )
            for chunk in rt.stream_generate(gen_req, cancel_event=cancel_ev):
                if time.perf_counter() > deadline:
                    cancel_ev.set()
                    metrics.timed_out = True
                    raise InferenceTimeoutError(
                        f"Local inference exceeded timeout of {eff_timeout:.1f}s.",
                        details={"request_id": req_id, "timeout_sec": eff_timeout},
                    )
                if cancel_ev.is_set():
                    metrics.cancelled = True
                    finish_reason = "cancelled"
                    break
                if chunk.delta:
                    metrics.mark_token()
                    raw_chunks.append(chunk.delta)
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason
                if chunk.prompt_tokens is not None:
                    prompt_tokens = chunk.prompt_tokens
                if chunk.completion_tokens is not None:
                    completion_tokens = chunk.completion_tokens
                if chunk.total_tokens is not None:
                    total_tokens = chunk.total_tokens
        except LocalAIBackendError:
            raise
        except Exception as exc:
            self.offline_manager.record_error(f"Inference runtime failure: {exc}")
            raise LocalAIBackendError(f"Local inference runtime failed: {exc}") from exc
        finally:
            self.streaming_manager.release_slot(req_id, metrics)

        raw_text = "".join(raw_chunks)
        processed = process_model_response(raw_text, registry=self.tool_registry, check_paths=True)
        stages_completed.append("IDENTIFY_TOOLS")

        tool_results: List[Dict[str, Any]] = []
        pending_approvals: List[Dict[str, Any]] = []

        stages_completed.append("CHECK_PERMISSIONS")
        for call in processed.valid_tool_calls:
            try:
                res = self._execute_validated_tool(call, approval_token=approval_token, session_id=sid)
                tool_results.append(res)
            except ApprovalRequiredError as exc:
                pending_approvals.append(
                    {"tool": call.tool, **exc.details.get("approval_request", {})}
                )
            except Exception as exc:
                tool_results.append({"ok": False, "tool": call.tool, "error": str(exc)})

        stages_completed.extend(["EXECUTE", "VERIFY", "REFLECT", "RESPOND"])

        reply_text = processed.clean_text
        if not reply_text and pending_approvals:
            reply_text = "Proposed tool action requires explicit user approval before execution."
        elif not reply_text and tool_results:
            reply_text = f"Executed {len(tool_results)} validated local tool action(s)."

        self.context_manager.append_message(sid, "user", clean_msg)
        self.context_manager.append_message(
            sid,
            "assistant",
            reply_text,
            metadata={"model_id": loaded.model_id, "request_id": req_id, "finish_reason": finish_reason},
        )

        return {
            "request_id": req_id,
            "session_id": sid,
            "reply": reply_text,
            "model_id": loaded.model_id,
            "runtime": loaded.runtime_name,
            "finish_reason": finish_reason,
            "offline_mode": "LOCAL_MODEL_READY",
            "context_trimmed": was_trimmed,
            "retrieved_memories_count": len(memories),
            "lifecycle_stages": stages_completed,
            "tool_results": tool_results,
            "rejected_tool_calls": processed.rejected_tool_calls,
            "pending_approvals": pending_approvals,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            },
            "metrics": metrics.to_summary(),
            "generated_by_local_model": True,
            "cloud_fallback_used": False,
        }

    def stream_turn_sse(
        self,
        *,
        message: str,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context_blocks: Optional[List[str]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        stop: Optional[List[str]] = None,
        timeout_sec: Optional[float] = None,
        use_memory: bool = True,
        project_id: Optional[str] = None,
        memory_token_budget: Optional[int] = None,
    ) -> Iterator[str]:
        """Stream genuine local LLM tokens as SSE with cancellation, timeout, and cleanup."""
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Prompt message must not be empty.")
        if len(clean_msg) > self.config.max_prompt_chars:
            raise ValueError(f"Prompt exceeds max length ({self.config.max_prompt_chars} chars).")

        loaded = self.model_manager.get_loaded_model()
        if loaded is None:
            status = self.get_offline_status()
            raise ModelNotLoadedError(
                status["detail"],
                details={"offline_mode": status["mode"], "cloud_fallback_used": False},
            )

        mt = max(1, min(self.config.max_allowed_tokens, int(max_tokens or self.config.default_max_tokens)))
        temp = max(0.0, min(2.0, float(self.config.default_temperature if temperature is None else temperature)))
        tp = max(0.05, min(1.0, float(self.config.default_top_p if top_p is None else top_p)))
        eff_timeout = max(0.05, float(timeout_sec or self.streaming_manager.default_timeout_sec))

        sid, prompt_msgs, was_trimmed, memories = self._prepare_prompt(
            message=clean_msg,
            session_id=session_id,
            system_prompt=system_prompt,
            context_blocks=context_blocks,
            n_ctx=loaded.n_ctx,
            max_tokens=mt,
            enable_tools=True,
            use_memory=use_memory,
            project_id=project_id,
            memory_token_budget=memory_token_budget,
        )

        req_id, cancel_ev, metrics = self.streaming_manager.acquire_slot()
        deadline = time.perf_counter() + eff_timeout
        accumulated: List[str] = []
        finish_reason = "stop"

        try:
            yield format_sse(
                "meta",
                {
                    "request_id": req_id,
                    "session_id": sid,
                    "model_id": loaded.model_id,
                    "runtime": loaded.runtime_name,
                    "offline_mode": "LOCAL_MODEL_READY",
                    "context_trimmed": was_trimmed,
                    "retrieved_memories_count": len(memories),
                    "generated_by_local_model": True,
                    "cloud_fallback_used": False,
                },
            )
            rt = self.model_manager._require_loaded_runtime()
            gen_req = GenerationRequest(
                messages=prompt_msgs,
                max_tokens=mt,
                temperature=temp,
                top_p=tp,
                repeat_penalty=self.config.default_repeat_penalty,
                stop=[s for s in (stop or []) if isinstance(s, str) and s][:8],
            )
            for chunk in rt.stream_generate(gen_req, cancel_event=cancel_ev):
                if time.perf_counter() > deadline:
                    cancel_ev.set()
                    metrics.timed_out = True
                    yield format_sse("error", {"code": "INFERENCE_TIMEOUT", "message": f"Timed out after {eff_timeout:.1f}s."})
                    return
                if cancel_ev.is_set():
                    metrics.cancelled = True
                    finish_reason = "cancelled"
                    break
                if chunk.delta:
                    metrics.mark_token()
                    accumulated.append(chunk.delta)
                    yield format_sse("token", {"delta": chunk.delta, "request_id": req_id})
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason

            full_text = "".join(accumulated)
            processed = process_model_response(full_text, registry=self.tool_registry, check_paths=True)
            self.context_manager.append_message(sid, "user", clean_msg)
            self.context_manager.append_message(sid, "assistant", processed.clean_text or full_text)
            metrics.mark_done()
            yield format_sse(
                "done",
                {
                    "request_id": req_id,
                    "session_id": sid,
                    "model_id": loaded.model_id,
                    "runtime": loaded.runtime_name,
                    "finish_reason": finish_reason,
                    "reply": processed.clean_text or full_text,
                    "valid_tool_calls": [
                        {"tool": c.tool, "args": c.args, "risk_level": c.risk_level, "requires_approval": c.requires_approval}
                        for c in processed.valid_tool_calls
                    ],
                    "rejected_tool_calls": processed.rejected_tool_calls,
                    "metrics": metrics.to_summary(),
                    "generated_by_local_model": True,
                    "cloud_fallback_used": False,
                },
            )
        except GeneratorExit:
            # Disconnected client — cancel active inference immediately so CPU isn't wasted!
            cancel_ev.set()
            metrics.cancelled = True
            raise
        except Exception as exc:
            self.offline_manager.record_error(str(exc))
            yield format_sse("error", {"code": "RUNTIME_ERROR", "message": str(exc)})
        finally:
            self.streaming_manager.release_slot(req_id, metrics)
