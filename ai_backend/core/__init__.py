"""Phase 10 modular core package (re-exporting Phase 2 components without duplication)."""

from ..context_manager import ConversationContextManager
from ..model_manager import ModelManager
from ..model_registry import ModelRegistry
from ..runtime.base import ModelRuntime
from .intelligence_orchestrator import BRAIN_LIFECYCLE, IntelligenceOrchestrator
from .memory_intelligence import (
    CrossSessionContinuityManager,
    LocalEmbeddingProvider,
    MemoryLifecycleManager,
    MemoryRetrievalEngine,
    estimate_tokens,
)
from .memory_store import (
    MEMORY_CATEGORIES,
    MemoryConflictError,
    SupportingMemoryStore,
    compute_content_hash,
    contains_secret,
    redact_all_secrets,
    sanitize_untrusted_memory_text,
)
from .offline_manager import OfflineBrainMode, OfflineStateManager
from .prompt_manager import PromptManager, summarize_trimmed_turns
from .response_processor import (
    REGISTERED_TOOL_SCHEMAS,
    ProcessedResponse,
    ValidatedToolCall,
    process_model_response,
    validate_tool_call_payload,
)
from .agent_coordinator import AgentContract, AgentCoordinator, AgentDelegationError, AgentMessage
from .checkpoint_store import TaskCheckpointStore
from .reflection_engine import ReflectionEngine, StepReflection, is_destructive_or_high_risk
from .request_understanding import RequestUnderstandingEngine, StructuredIntent
from .streaming_manager import (
    ConcurrencyLimitError,
    InferenceTimeoutError,
    StreamingManager,
    StreamMetrics,
)
from .task_planner import PlannedStep, PlanValidationError, UnifiedTaskPlan, UnifiedTaskPlanner, paths_conflict
from .tool_registry import (
    RiskLevel,
    ToolAvailability,
    ToolSpec,
    ToolTimeoutError,
    ToolUnavailableError,
    ToolValidationError,
    UnifiedToolRegistry,
)

__all__ = [
    "AgentContract",
    "AgentCoordinator",
    "AgentDelegationError",
    "AgentMessage",
    "BRAIN_LIFECYCLE",
    "ConcurrencyLimitError",
    "ConversationContextManager",
    "CrossSessionContinuityManager",
    "InferenceTimeoutError",
    "IntelligenceOrchestrator",
    "LocalEmbeddingProvider",
    "MEMORY_CATEGORIES",
    "MemoryConflictError",
    "MemoryLifecycleManager",
    "MemoryRetrievalEngine",
    "ModelManager",
    "ModelRegistry",
    "ModelRuntime",
    "OfflineBrainMode",
    "OfflineStateManager",
    "PlanValidationError",
    "PlannedStep",
    "ProcessedResponse",
    "PromptManager",
    "REGISTERED_TOOL_SCHEMAS",
    "ReflectionEngine",
    "RequestUnderstandingEngine",
    "RiskLevel",
    "StepReflection",
    "StreamMetrics",
    "StreamingManager",
    "StructuredIntent",
    "SupportingMemoryStore",
    "TaskCheckpointStore",
    "ToolAvailability",
    "ToolSpec",
    "ToolTimeoutError",
    "ToolUnavailableError",
    "ToolValidationError",
    "UnifiedTaskPlan",
    "UnifiedTaskPlanner",
    "UnifiedToolRegistry",
    "ValidatedToolCall",
    "compute_content_hash",
    "contains_secret",
    "estimate_tokens",
    "is_destructive_or_high_risk",
    "paths_conflict",
    "process_model_response",
    "redact_all_secrets",
    "sanitize_untrusted_memory_text",
    "summarize_trimmed_turns",
    "validate_tool_call_payload",
]
