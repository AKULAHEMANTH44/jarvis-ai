"""Response post-processing and strict tool-call / task-plan schema validation.

The local LLM may PROPOSE tool calls via ``<tool_call>{...}</tool_call>`` (or a
fenced JSON block for smaller models that omit XML tags) and multi-step plans via
``<task_plan>{...}</task_plan>``.

Python strictly validates every call against registered schemas (using
``UnifiedToolRegistry`` when provided, or the default Phase 10 ``REGISTERED_TOOL_SCHEMAS``),
blocks self-approval / shell injection fields, strips hidden ``<think>...</think>``
blocks, and never executes unvalidated text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from .tool_registry import UnifiedToolRegistry

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_TASK_PLAN_RE = re.compile(r"<task_plan>\s*(\{.*?\})\s*</task_plan>", re.DOTALL | re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

_FORBIDDEN_MODEL_ARG_KEYS = frozenset(
    {
        "approval_token",
        "auto_approve",
        "bypass_permission",
        "force_approve",
        "shell",
        "command",
        "cmd",
        "powershell",
        "pwsh",
        "bash",
        "exec",
        "eval",
    }
)

# Retained for backwards compatibility with Phase 10 callers & unit tests.
REGISTERED_TOOL_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "discover_applications": {
        "name": "discover_applications",
        "description": "List known applications and whether they are installed locally.",
        "required_args": [],
        "allowed_args": [],
        "requires_approval": False,
    },
    "summarize_folder": {
        "name": "summarize_folder",
        "description": "Summarize file counts, sizes, and extensions inside an approved folder.",
        "required_args": ["folder_path"],
        "allowed_args": ["folder_path"],
        "requires_approval": False,
    },
    "search_files": {
        "name": "search_files",
        "description": "Search filenames or text content inside an approved directory.",
        "required_args": ["root_dir"],
        "allowed_args": ["root_dir", "name_pattern", "contains_text", "max_results"],
        "requires_approval": False,
    },
    "create_directory_tree": {
        "name": "create_directory_tree",
        "description": "Create a folder and nested subfolders inside an approved directory.",
        "required_args": ["base_dir", "root_folder"],
        "allowed_args": ["base_dir", "root_folder", "subfolders"],
        "requires_approval": False,
    },
    "propose_installation": {
        "name": "propose_installation",
        "description": "Propose a trusted OS package manager installation (never installs silently).",
        "required_args": ["app_id"],
        "allowed_args": ["app_id"],
        "requires_approval": True,
    },
    "delete_path": {
        "name": "delete_path",
        "description": "Delete a file or directory inside an approved root (requires explicit user approval).",
        "required_args": ["target_path"],
        "allowed_args": ["target_path"],
        "requires_approval": True,
    },
}


@dataclass(frozen=True)
class ValidatedToolCall:
    tool: str
    args: Dict[str, Any]
    requires_approval: bool
    risk_level: str = "moderate"
    agent_role: str = "filesystem"


@dataclass
class ProcessedResponse:
    clean_text: str
    valid_tool_calls: List[ValidatedToolCall] = field(default_factory=list)
    rejected_tool_calls: List[Dict[str, str]] = field(default_factory=list)
    raw_task_plan: Optional[Dict[str, Any]] = None
    malformed_plan_error: Optional[str] = None


def strip_hidden_reasoning(text: str) -> str:
    """Remove private <think>...</think> blocks so internal chain-of-thought is never leaked."""
    return _THINK_TAG_RE.sub("", text or "").strip()


def validate_tool_call_payload(
    payload: Any,
    *,
    registry: Optional["UnifiedToolRegistry"] = None,
    check_paths: bool = False,
) -> Tuple[Optional[ValidatedToolCall], Optional[str]]:
    if not isinstance(payload, dict):
        return None, "Tool call payload must be a JSON object."

    tool_name = payload.get("tool") or payload.get("tool_id")
    if not isinstance(tool_name, str) or not tool_name.strip():
        return None, "Tool call is missing a valid string 'tool' name."

    clean_name = tool_name.strip()
    raw_args = payload.get("args", {})

    if registry is not None:
        spec, clean_args, err = registry.validate_call(
            clean_name,
            raw_args,
            check_paths=check_paths,
            check_availability=True,
        )
        if err is not None or spec is None or clean_args is None:
            return None, err or "Invalid tool call."
        return (
            ValidatedToolCall(
                tool=spec.tool_id,
                args=clean_args,
                requires_approval=spec.requires_approval,
                risk_level=spec.risk_level.value,
                agent_role=spec.agent_role,
            ),
            None,
        )

    schema = REGISTERED_TOOL_SCHEMAS.get(clean_name)
    if schema is None:
        return None, f"Tool '{clean_name}' is not in the registered tool schema allowlist."

    if not isinstance(raw_args, dict):
        return None, f"Tool '{clean_name}' args must be a JSON object."

    for key in raw_args.keys():
        if str(key).strip().lower() in _FORBIDDEN_MODEL_ARG_KEYS:
            return None, f"Rejected forbidden argument '{key}': model cannot self-approve or execute shell commands."

    allowed = set(schema.get("allowed_args", []))
    unknown = [k for k in raw_args.keys() if k not in allowed]
    if unknown:
        return None, f"Tool '{clean_name}' received unexpected argument(s): {', '.join(unknown)}."

    missing = [k for k in schema.get("required_args", []) if k not in raw_args or raw_args[k] in (None, "")]
    if missing:
        return None, f"Tool '{clean_name}' is missing required argument(s): {', '.join(missing)}."

    return (
        ValidatedToolCall(
            tool=clean_name,
            args=dict(raw_args),
            requires_approval=bool(schema.get("requires_approval", False)),
        ),
        None,
    )


def extract_task_plan_json(raw_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Extract a structured JSON plan from <task_plan>{...}</task_plan> or a fenced JSON block."""
    cleaned = strip_hidden_reasoning(raw_text)
    match = _TASK_PLAN_RE.search(cleaned)
    snippet = match.group(1) if match else None

    if snippet is None:
        fenced = _FENCED_JSON_RE.search(cleaned)
        if fenced:
            snippet = fenced.group(1)
    if snippet is None:
        return None, None

    try:
        parsed = json.loads(snippet)
    except json.JSONDecodeError as exc:
        return None, f"Malformed task plan JSON: {exc}"

    if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), list):
        return None, "Task plan JSON must be an object containing a 'steps' array."
    return parsed, None


def process_model_response(
    raw_text: str,
    *,
    registry: Optional["UnifiedToolRegistry"] = None,
    check_paths: bool = False,
    allow_fenced_fallback: bool = True,
) -> ProcessedResponse:
    """Extract & validate ``<tool_call>`` and ``<task_plan>`` tags and sanitize display text."""
    text = strip_hidden_reasoning(raw_text or "")
    valid: List[ValidatedToolCall] = []
    rejected: List[Dict[str, str]] = []

    tag_matches = list(_TOOL_CALL_RE.finditer(text))
    for match in tag_matches:
        snippet = match.group(1)
        try:
            parsed = json.loads(snippet)
        except json.JSONDecodeError as exc:
            rejected.append({"raw": snippet[:200], "reason": f"Invalid JSON: {exc}"})
            continue
        call, err = validate_tool_call_payload(parsed, registry=registry, check_paths=check_paths)
        if err is not None or call is None:
            rejected.append({"raw": snippet[:200], "reason": err or "Invalid tool call"})
        else:
            valid.append(call)

    # Structured-output fallback for small local models that emit ```json {"tool": ...} ```
    fenced_to_strip: List[Tuple[int, int]] = []
    if allow_fenced_fallback and not tag_matches:
        for match in _FENCED_JSON_RE.finditer(text):
            snippet = match.group(1)
            try:
                parsed = json.loads(snippet)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and ("tool" in parsed or "tool_id" in parsed):
                fenced_to_strip.append(match.span())
                call, err = validate_tool_call_payload(parsed, registry=registry, check_paths=check_paths)
                if err is not None or call is None:
                    rejected.append({"raw": snippet[:200], "reason": err or "Invalid tool call"})
                else:
                    valid.append(call)

    raw_plan: Optional[Dict[str, Any]] = None
    plan_err: Optional[str] = None
    plan_match = _TASK_PLAN_RE.search(text)
    if plan_match:
        try:
            parsed_plan = json.loads(plan_match.group(1))
            if isinstance(parsed_plan, dict) and isinstance(parsed_plan.get("steps"), list):
                raw_plan = parsed_plan
            else:
                plan_err = "Task plan must be a JSON object with a 'steps' array."
        except json.JSONDecodeError as exc:
            plan_err = f"Invalid task plan JSON: {exc}"

    clean = text
    for start, end in reversed(fenced_to_strip):
        clean = clean[:start] + clean[end:]
    clean = _TOOL_CALL_RE.sub("", clean)
    clean = _TASK_PLAN_RE.sub("", clean).strip()

    return ProcessedResponse(
        clean_text=clean,
        valid_tool_calls=valid,
        rejected_tool_calls=rejected,
        raw_task_plan=raw_plan,
        malformed_plan_error=plan_err,
    )
