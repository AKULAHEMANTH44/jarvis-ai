"""Phase 12 Deep Request Understanding Layer.

Analyzes natural-language requests (including multi-part requests and follow-up
corrections) into a structured ``StructuredIntent`` contract containing:
- User objective
- Required outputs
- Explicit constraints & preferences (never invented)
- Target device & approved workspace (never fabricated)
- Required tools & agent roles
- Dependencies between sub-tasks
- Missing information & concise clarification questions
- Potential risks
- Actions requiring explicit user approval

Strictly distinguishes ``source="local_llm"`` (genuine local GGUF analysis) from
``source="deterministic_offline"`` (explicit rule extraction when no model is loaded).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .response_processor import strip_hidden_reasoning
from .tool_registry import UnifiedToolRegistry

_INTENT_TAG_RE = re.compile(r"<intent>\s*(\{.*?\})\s*</intent>", re.DOTALL | re.IGNORECASE)
_CORRECTION_PREFIX_RE = re.compile(r"^\s*(?:actually|instead|change|make it|use|put it in|switch to)\b", re.IGNORECASE)


@dataclass
class StructuredIntent:
    objective: str
    raw_request: str
    source: str  # "local_llm" | "deterministic_offline"
    llm_reasoning_available: bool
    required_outputs: List[str] = field(default_factory=list)
    constraints_and_preferences: List[str] = field(default_factory=list)
    target_device: str = "local-host"
    target_workspace: Optional[str] = None
    required_tools: List[str] = field(default_factory=list)
    required_agents: List[str] = field(default_factory=list)
    dependencies: List[Dict[str, str]] = field(default_factory=list)
    missing_information: List[str] = field(default_factory=list)
    clarification_questions: List[str] = field(default_factory=list)
    potential_risks: List[Dict[str, str]] = field(default_factory=list)
    actions_requiring_approval: List[str] = field(default_factory=list)
    is_multi_part: bool = False
    is_follow_up_correction: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class RequestUnderstandingEngine:
    """Extracts validated StructuredIntent records without inventing missing paths or preferences."""

    def __init__(self, registry: UnifiedToolRegistry) -> None:
        self.registry = registry
        self._last_intent_by_session: Dict[str, StructuredIntent] = {}

    def get_last_intent(self, session_id: str) -> Optional[StructuredIntent]:
        return self._last_intent_by_session.get(session_id)

    def _resolve_workspace_hint(self, text: str, explicit_dest: Optional[str]) -> Optional[str]:
        pm = self.registry.task_engine.permissions
        roots = pm.get_approved_roots()
        known = self.registry.task_engine.capabilities.get_local_device().known_folders

        if explicit_dest:
            clean = explicit_dest.strip()
            lower_d = clean.lower()
            if lower_d in ("desktop", "documents", "docs", "downloads", "home"):
                key = "documents" if lower_d == "docs" else lower_d
                if key in known:
                    cand = Path(known[key])
                    for r in roots:
                        try:
                            cand.resolve().relative_to(r.resolve())
                            return str(cand)
                        except ValueError:
                            continue
                for r in roots:
                    sub = r / key.capitalize()
                    if sub.exists():
                        return str(sub)
                return str(roots[0]) if roots else None
            try:
                return str(pm.resolve_and_check_path(clean))
            except Exception:
                return None

        lower = text.lower()
        for alias, key in (("desktop", "desktop"), ("documents", "documents"), ("downloads", "downloads")):
            if re.search(rf"\b(?:on|in|to|inside)\s+(?:my\s+)?{alias}\b", lower):
                if key in known:
                    cand = Path(known[key])
                    for r in roots:
                        try:
                            cand.resolve().relative_to(r.resolve())
                            return str(cand)
                        except ValueError:
                            continue
                for r in roots:
                    sub = r / key.capitalize()
                    if sub.exists():
                        return str(sub)
                return str(roots[0]) if roots else None
        return None

    def understand(
        self,
        *,
        user_request: str,
        session_id: str = "default",
        destination: Optional[str] = None,
        approved_memories: Optional[List[Dict[str, Any]]] = None,
        llm_analyzer: Optional[Callable[[str], Optional[str]]] = None,
        llm_available: bool = False,
    ) -> StructuredIntent:
        clean_req = (user_request or "").strip()
        prev = self._last_intent_by_session.get(session_id)
        is_correction = bool(prev is not None and _CORRECTION_PREFIX_RE.search(clean_req))

        # 1. Genuine local LLM understanding when loaded & analyzer callback supplied
        if llm_available and llm_analyzer is not None:
            raw_out = llm_analyzer(clean_req)
            if raw_out:
                parsed = self._parse_llm_intent(raw_out, clean_req, destination)
                if parsed is not None:
                    parsed.is_follow_up_correction = is_correction
                    self._last_intent_by_session[session_id] = parsed
                    return parsed

        # 2. Honest deterministic offline extraction (explicitly NOT represented as LLM reasoning)
        effective_req = clean_req
        if is_correction and prev is not None:
            effective_req = f"{prev.raw_request}. Follow-up correction: {clean_req}"

        intent = self._deterministic_extract(
            raw_request=clean_req,
            effective_request=effective_req,
            destination=destination,
            approved_memories=approved_memories or [],
            llm_available=llm_available,
            is_correction=is_correction,
        )
        self._last_intent_by_session[session_id] = intent
        return intent

    def _parse_llm_intent(
        self,
        raw_out: str,
        user_request: str,
        destination: Optional[str],
    ) -> Optional[StructuredIntent]:
        cleaned = strip_hidden_reasoning(raw_out)
        match = _INTENT_TAG_RE.search(cleaned)
        snippet = match.group(1) if match else cleaned
        try:
            data = json.loads(snippet)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("objective"), str):
            return None

        # Only accept tool IDs that are actually registered & verify workspace hint independently!
        raw_tools = [str(t).strip() for t in data.get("required_tools", []) if isinstance(t, str)]
        valid_tools = [t for t in raw_tools if self.registry.get(t) is not None]
        resolved_ws = self._resolve_workspace_hint(user_request, destination or data.get("target_workspace"))
        approvals = [
            t for t in valid_tools if (spec := self.registry.get(t)) is not None and spec.requires_approval
        ]

        return StructuredIntent(
            objective=data["objective"].strip()[:300],
            raw_request=user_request,
            source="local_llm",
            llm_reasoning_available=True,
            required_outputs=[str(x)[:160] for x in data.get("required_outputs", []) if isinstance(x, str)],
            constraints_and_preferences=[str(x)[:160] for x in data.get("constraints_and_preferences", []) if isinstance(x, str)],
            target_device=str(data.get("target_device") or "local-host")[:60],
            target_workspace=resolved_ws,
            required_tools=valid_tools,
            required_agents=list(
                dict.fromkeys(
                    spec.agent_role for t in valid_tools if (spec := self.registry.get(t)) is not None
                )
            ),
            dependencies=[
                {"from": str(d.get("from", "")), "to": str(d.get("to", ""))}
                for d in data.get("dependencies", [])
                if isinstance(d, dict) and d.get("from") and d.get("to")
            ],
            missing_information=[str(x)[:120] for x in data.get("missing_information", []) if isinstance(x, str)],
            clarification_questions=[str(x)[:200] for x in data.get("clarification_questions", []) if isinstance(x, str)],
            potential_risks=[
                {"risk": str(r.get("risk", "")), "level": str(r.get("level", "low"))}
                for r in data.get("potential_risks", [])
                if isinstance(r, dict) and r.get("risk")
            ],
            actions_requiring_approval=approvals,
            is_multi_part=len(valid_tools) > 1 or bool(data.get("is_multi_part")),
        )

    def _deterministic_extract(
        self,
        *,
        raw_request: str,
        effective_request: str,
        destination: Optional[str],
        approved_memories: List[Dict[str, Any]],
        llm_available: bool,
        is_correction: bool,
    ) -> StructuredIntent:
        lower = effective_request.lower()
        workspace = self._resolve_workspace_hint(effective_request, destination)

        outputs: List[str] = []
        tools: List[str] = []
        agents: List[str] = []
        deps: List[Dict[str, str]] = []
        missing: List[str] = []
        questions: List[str] = []
        risks: List[Dict[str, str]] = []
        approvals: List[str] = []
        constraints: List[str] = []
        target_device = "local-host"

        # Carry explicit approved memory constraints only (never invented)
        for mem in approved_memories[:3]:
            constraints.append(f"memory[{mem.get('category', 'general')}]: {mem.get('key', '')}={mem.get('value', '')}")

        wants_folder = bool(re.search(r"\b(folder structure|project folder|create (?:a )?(?:new )?folder|directory tree|subfolders?)\b", lower))
        wants_python_app = bool(re.search(r"\b(python app|python application|student management)\b", lower))
        wants_web_app = bool(re.search(r"\b(react website|react app|website project|build a react|web app)\b", lower))
        wants_doc = bool(re.search(r"\b(pdf|docx|xlsx|pptx|csv|html|markdown|documentation)\b", lower) and re.search(r"\b(generate|create|write|make|export|documentation)\b", lower))
        wants_tests = bool(re.search(r"\b(run (?:approved )?tests|with tests|and tests|verify.*tests)\b", lower))
        wants_dupes = "duplicate" in lower
        wants_organize = "organize" in lower
        wants_delete = bool(re.search(r"\b(delete|remove|wipe|erase)\b", lower))
        wants_mobile = bool(re.search(r"\b(android|iphone|ipad|mobile phone|tablet)\b", lower))
        wants_verify = bool(re.search(r"\b(verify|check|inspect|report)\b", lower))

        if wants_folder:
            outputs.append("Project folder structure")
            tools.append("create_directory_tree")
            agents.append("filesystem")
            risks.append({"risk": "Creates new directories inside approved workspace", "level": "moderate"})

        if wants_python_app:
            outputs.append("Python application scaffold (source, README, tests)")
            tools.extend(["preview_project", "create_project"])
            agents.append("app_builder")
            if wants_folder:
                deps.append({"from": "create_directory_tree", "to": "create_project"})
            deps.append({"from": "preview_project", "to": "create_project"})
            risks.append({"risk": "Generates new source files on disk", "level": "moderate"})

        if wants_web_app:
            outputs.append("Website / React project scaffold")
            tools.extend(["preview_project", "create_project"])
            agents.append("app_builder")
            if wants_folder:
                deps.append({"from": "create_directory_tree", "to": "create_project"})
            deps.append({"from": "preview_project", "to": "create_project"})

        if wants_doc:
            outputs.append("Verified documentation artifact")
            tools.append("generate_document")
            agents.append("document")
            if wants_python_app or wants_web_app:
                deps.append({"from": "create_project", "to": "generate_document"})
            elif wants_folder:
                deps.append({"from": "create_directory_tree", "to": "generate_document"})

        if wants_tests and (wants_python_app or wants_web_app):
            outputs.append("Project test execution report (exit code)")
            tools.append("run_project_tests")
            agents.append("app_builder")
            deps.append({"from": "create_project", "to": "run_project_tests"})
            approvals.append("run_project_tests (EXECUTE_CODE)")
            risks.append({"risk": "Executes generated project test suite", "level": "moderate"})

        if wants_dupes:
            outputs.append("Duplicate files inventory")
            tools.append("find_duplicates")
            agents.append("filesystem")

        if wants_organize:
            outputs.append("Non-destructive organization preview & approved file grouping")
            tools.extend(["organize_folder_preview", "organize_folder_apply"])
            agents.append("filesystem")
            deps.append({"from": "organize_folder_preview", "to": "organize_folder_apply"})
            approvals.append("organize_folder_apply (BULK_MOVE)")
            risks.append({"risk": "Bulk moves files into category subfolders", "level": "high"})

        if wants_delete:
            tools.append("delete_path")
            agents.append("filesystem")
            approvals.append("delete_path (FILE_DELETE)")
            risks.append({"risk": "Irreversible or backup-dependent deletion of files", "level": "high"})
            if not destination and not re.search(r"[/\\]", effective_request):
                missing.append("target_path")
                questions.append("Which exact approved file or folder path should be deleted?")

        if wants_mobile:
            target_device = "mobile-companion"
            tools.append("mobile_queue_action")
            agents.append("desktop")
            approvals.append("mobile_queue_action (MOBILE_ACTION)")
            spec = self.registry.get("mobile_queue_action")
            if spec is not None:
                avail, reason = spec.check_availability()
                if avail.value != "available":
                    missing.append("online_mobile_companion")
                    questions.append(f"Mobile companion is unavailable ({reason}). Pair and connect your device or choose a local workspace instead?")

        if wants_verify and tools:
            agents.append("verification")

        # Require explicit destination if only a vague folder creation was requested without location
        if wants_folder and not (wants_python_app or wants_web_app or wants_doc) and workspace is None:
            missing.append("target_workspace")
            questions.append("Which approved location should I use? (e.g., Desktop, Documents, Downloads, or an approved folder path)")

        # Deduplicate while preserving order
        dedup_tools = list(dict.fromkeys(tools))
        dedup_agents = list(dict.fromkeys(agents))
        if not dedup_agents:
            dedup_agents = ["planning"]

        part_count = sum(
            [wants_folder, wants_python_app, wants_web_app, wants_doc, wants_dupes, wants_organize, wants_delete]
        )
        return StructuredIntent(
            objective=raw_request[:240],
            raw_request=raw_request,
            source="deterministic_offline",
            llm_reasoning_available=llm_available,
            required_outputs=outputs,
            constraints_and_preferences=constraints,
            target_device=target_device,
            target_workspace=workspace,
            required_tools=dedup_tools,
            required_agents=dedup_agents,
            dependencies=deps,
            missing_information=missing,
            clarification_questions=questions,
            potential_risks=risks,
            actions_requiring_approval=approvals,
            is_multi_part=part_count > 1 or len(dedup_tools) > 1,
            is_follow_up_correction=is_correction,
        )
