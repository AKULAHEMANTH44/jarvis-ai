"""Phase 11 Unified Tool Registry and Phase 9 Agent Adapters.

Provides a single, authoritative catalog of local tools wrapping existing Phase 9
device agents (FileSystemAgent, DocumentCreationAgent, ApplicationBuilderAgent,
DesktopControlAgent, BrowserControlAgent, MobileIntegrationAgent) without
duplicating filesystem, document, or permission logic.

Every tool call is independently validated in Python across:
1. Tool ID registration
2. Live tool & device availability (e.g. mobile companion online check)
3. Strict JSON input schema (no unexpected keys, forbidden shell/approval keys blocked)
4. Exact argument types, bounds, string lengths, and enum checks
5. Required argument presence
6. Approved path / traversal / secret-file checks via DevicePermissionManager
7. Risk classification (LOW / MODERATE / HIGH)
8. Required permission declarations
9. Bounded execution timeout & duplicate-operation fingerprinting
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import platform
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..devices.document_agent import DocumentSection, DocumentSpec
from ..devices.models import DeviceStatus, PermissionAction
from ..devices.permission_manager import ApprovalRequiredError
from ..devices.task_engine import TaskExecutionEngine
from ..runtime.base import LocalAIBackendError
from ..security import redact_secrets

FORBIDDEN_MODEL_ARG_KEYS = frozenset(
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

MAX_STRING_ARG_CHARS = 100_000
MAX_ARRAY_ITEMS = 200
MAX_CONCURRENT_TOOL_WORKERS = 2


class RiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class ToolAvailability(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DEGRADED = "degraded"


class ToolValidationError(LocalAIBackendError):
    code = "TOOL_VALIDATION_ERROR"
    status_code = 400


class ToolTimeoutError(LocalAIBackendError):
    code = "TOOL_TIMEOUT"
    status_code = 504


class ToolUnavailableError(LocalAIBackendError):
    code = "TOOL_UNAVAILABLE"
    status_code = 503


@dataclass
class ToolSpec:
    tool_id: str
    name: str
    description: str
    agent_role: str
    input_schema: Dict[str, Any]
    output_schema: Dict[str, Any]
    required_permissions: List[PermissionAction]
    risk_level: RiskLevel
    timeout_sec: float
    cancellation_behavior: str  # cooperative | abort_before_commit | non_interruptible_step
    verification_method: str
    supported_platforms: List[str]
    requires_approval: bool = False
    path_args: List[str] = field(default_factory=list)
    parallel_safe: bool = False
    handler: Optional[Callable[[Dict[str, Any], Optional[str]], Dict[str, Any]]] = None
    availability_check: Optional[Callable[[], Tuple[ToolAvailability, str]]] = None

    def check_availability(self) -> Tuple[ToolAvailability, str]:
        current_os = platform.system().lower()
        normalized_os = "macos" if current_os == "darwin" else current_os
        if self.supported_platforms and normalized_os not in self.supported_platforms and "any" not in self.supported_platforms:
            return ToolAvailability.UNAVAILABLE, f"Unsupported platform '{normalized_os}'."
        if self.availability_check is not None:
            return self.availability_check()
        return ToolAvailability.AVAILABLE, "Ready on local device."

    def to_metadata(self) -> Dict[str, Any]:
        avail, reason = self.check_availability()
        return {
            "tool_id": self.tool_id,
            "name": self.name,
            "description": self.description,
            "agent_role": self.agent_role,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "required_permissions": [p.value for p in self.required_permissions],
            "risk_level": self.risk_level.value,
            "requires_approval": self.requires_approval,
            "timeout_sec": self.timeout_sec,
            "cancellation_behavior": self.cancellation_behavior,
            "verification_method": self.verification_method,
            "supported_platforms": list(self.supported_platforms),
            "parallel_safe": self.parallel_safe,
            "availability_status": avail.value,
            "availability_reason": reason,
        }

    def to_prompt_schema(self) -> Dict[str, Any]:
        props = self.input_schema.get("properties", {})
        return {
            "name": self.tool_id,
            "description": self.description,
            "required_args": list(self.input_schema.get("required", [])),
            "allowed_args": list(props.keys()),
            "risk_level": self.risk_level.value,
            "requires_approval": self.requires_approval,
        }


def compute_operation_fingerprint(tool_id: str, args: Dict[str, Any]) -> str:
    """Stable content fingerprint used to prevent duplicate execution of identical steps."""
    canonical = json.dumps({"tool": tool_id, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _check_json_type(value: Any, prop_schema: Dict[str, Any], field_name: str) -> Optional[str]:
    expected = prop_schema.get("type")
    if expected == "string":
        if not isinstance(value, str):
            return f"Argument '{field_name}' must be a string."
        min_len = prop_schema.get("minLength")
        max_len = prop_schema.get("maxLength", MAX_STRING_ARG_CHARS)
        if min_len is not None and len(value.strip()) < min_len:
            return f"Argument '{field_name}' must not be empty."
        if len(value) > max_len:
            return f"Argument '{field_name}' exceeds max length ({max_len})."
        enum_vals = prop_schema.get("enum")
        if enum_vals is not None and value not in enum_vals:
            return f"Argument '{field_name}' must be one of: {', '.join(map(str, enum_vals))}."
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"Argument '{field_name}' must be an integer."
        if "minimum" in prop_schema and value < prop_schema["minimum"]:
            return f"Argument '{field_name}' must be >= {prop_schema['minimum']}."
        if "maximum" in prop_schema and value > prop_schema["maximum"]:
            return f"Argument '{field_name}' must be <= {prop_schema['maximum']}."
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"Argument '{field_name}' must be a number."
    elif expected == "boolean":
        if not isinstance(value, bool):
            return f"Argument '{field_name}' must be a boolean."
    elif expected == "array":
        if not isinstance(value, list):
            return f"Argument '{field_name}' must be an array."
        if len(value) > prop_schema.get("maxItems", MAX_ARRAY_ITEMS):
            return f"Argument '{field_name}' exceeds max items."
        item_schema = prop_schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                err = _check_json_type(item, item_schema, f"{field_name}[{idx}]")
                if err:
                    return err
    elif expected == "object":
        if not isinstance(value, dict):
            return f"Argument '{field_name}' must be an object."
    return None


class UnifiedToolRegistry:
    """Authoritative registry of validated local tools backed by Phase 9 agents."""

    def __init__(self, task_engine: TaskExecutionEngine) -> None:
        self.task_engine = task_engine
        self._tools: Dict[str, ToolSpec] = {}
        self._register_phase9_tools()

    def register(self, spec: ToolSpec) -> None:
        if not spec.tool_id or not spec.tool_id.replace("_", "").isalnum():
            raise ValueError(f"Invalid tool_id '{spec.tool_id}'.")
        self._tools[spec.tool_id] = spec

    def get(self, tool_id: str) -> Optional[ToolSpec]:
        return self._tools.get((tool_id or "").strip())

    def list_tools(self, *, only_available: bool = False) -> List[Dict[str, Any]]:
        items = [spec.to_metadata() for spec in self._tools.values()]
        if only_available:
            items = [i for i in items if i["availability_status"] == ToolAvailability.AVAILABLE.value]
        return items

    def get_prompt_schemas(self, *, allowed_tool_ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Expose ONLY currently available tools to the local LLM prompt."""
        out: List[Dict[str, Any]] = []
        allowed_set = set(allowed_tool_ids) if allowed_tool_ids is not None else None
        for spec in self._tools.values():
            if allowed_set is not None and spec.tool_id not in allowed_set:
                continue
            avail, _ = spec.check_availability()
            if avail == ToolAvailability.AVAILABLE:
                out.append(spec.to_prompt_schema())
        return out

    def validate_call(
        self,
        tool_id: str,
        raw_args: Any,
        *,
        check_paths: bool = True,
        check_availability: bool = True,
    ) -> Tuple[Optional[ToolSpec], Optional[Dict[str, Any]], Optional[str]]:
        """9-point independent Python validation for any tool call proposal."""
        if not isinstance(tool_id, str) or not tool_id.strip():
            return None, None, "Tool call is missing a valid string 'tool' ID."
        clean_id = tool_id.strip()
        spec = self._tools.get(clean_id)
        if spec is None:
            return None, None, f"Tool '{clean_id}' is not registered in the UnifiedToolRegistry."

        if check_availability:
            avail, reason = spec.check_availability()
            if avail == ToolAvailability.UNAVAILABLE:
                return None, None, f"Tool '{clean_id}' is currently unavailable: {reason}"

        if not isinstance(raw_args, dict):
            return None, None, f"Tool '{clean_id}' arguments must be a JSON object."

        # Block forbidden self-approval and shell execution keys anywhere in top-level args.
        for key in raw_args.keys():
            if str(key).strip().lower() in FORBIDDEN_MODEL_ARG_KEYS:
                return (
                    None,
                    None,
                    f"Rejected forbidden argument '{key}': model cannot self-approve or execute shell commands.",
                )

        props: Dict[str, Any] = spec.input_schema.get("properties", {})
        unknown = [k for k in raw_args.keys() if k not in props]
        if unknown:
            return None, None, f"Tool '{clean_id}' received unexpected argument(s): {', '.join(unknown)}."

        required = spec.input_schema.get("required", [])
        missing = [k for k in required if k not in raw_args or raw_args[k] in (None, "")]
        if missing:
            return None, None, f"Tool '{clean_id}' is missing required argument(s): {', '.join(missing)}."

        for key, val in raw_args.items():
            if val is None and key not in required:
                continue
            err = _check_json_type(val, props[key], key)
            if err:
                return None, None, f"Tool '{clean_id}': {err}"

        # Independent path boundary, traversal, and secret-file validation via Phase 9 PermissionManager.
        if check_paths and spec.path_args:
            pm = self.task_engine.permissions
            for parg in spec.path_args:
                if parg in raw_args and raw_args[parg]:
                    try:
                        pm.resolve_and_check_path(str(raw_args[parg]))
                    except Exception as exc:
                        return None, None, f"Tool '{clean_id}' path check failed for '{parg}': {exc}"

        return spec, dict(raw_args), None

    def execute_tool(
        self,
        tool_id: str,
        raw_args: Dict[str, Any],
        *,
        approval_token: Optional[str] = None,
        timeout_override: Optional[float] = None,
        completed_fingerprints: Optional[set[str]] = None,
    ) -> Dict[str, Any]:
        """Validate, check idempotency, execute with bounded timeout, and return structured result."""
        spec, clean_args, err = self.validate_call(tool_id, raw_args, check_paths=True, check_availability=True)
        if err is not None or spec is None or clean_args is None:
            raise ToolValidationError(err or "Tool validation failed.")

        fp = compute_operation_fingerprint(spec.tool_id, clean_args)
        if completed_fingerprints is not None and fp in completed_fingerprints:
            return {
                "ok": True,
                "tool": spec.tool_id,
                "agent_role": spec.agent_role,
                "risk_level": spec.risk_level.value,
                "status": "completed",
                "skipped_duplicate": True,
                "fingerprint": fp,
                "message": "Skipped duplicate execution: identical operation already completed.",
            }

        if spec.handler is None:
            raise ToolUnavailableError(f"Tool '{spec.tool_id}' has no executable handler.")

        eff_timeout = min(spec.timeout_sec, float(timeout_override)) if timeout_override else spec.timeout_sec
        started = time.perf_counter()

        def _invoke() -> Dict[str, Any]:
            assert spec.handler is not None
            return spec.handler(clean_args, approval_token)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_invoke)
            try:
                result = future.result(timeout=max(0.05, eff_timeout))
            except concurrent.futures.TimeoutError as exc:
                future.cancel()
                raise ToolTimeoutError(
                    f"Tool '{spec.tool_id}' exceeded bounded timeout ({eff_timeout:.1f}s).",
                    details={"tool": spec.tool_id, "timeout_sec": eff_timeout},
                ) from exc
            except ApprovalRequiredError:
                raise
            except LocalAIBackendError:
                raise
            except Exception as exc:
                raise LocalAIBackendError(
                    f"Tool '{spec.tool_id}' execution error: {redact_secrets(str(exc))}"
                ) from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if completed_fingerprints is not None and result.get("ok", False):
            completed_fingerprints.add(fp)

        return {
            "ok": bool(result.get("ok", True)),
            "tool": spec.tool_id,
            "agent_role": spec.agent_role,
            "risk_level": spec.risk_level.value,
            "fingerprint": fp,
            "duration_ms": elapsed_ms,
            "skipped_duplicate": False,
            **result,
        }

    # ------------------------------------------------------------------
    # Phase 9 Tool Adapters (reusing existing agent instances directly)
    # ------------------------------------------------------------------
    def _has_online_mobile_companion(self) -> Tuple[ToolAvailability, str]:
        devices = self.task_engine.capabilities.discovery.list_devices()
        online_mobile = [
            d for d in devices if not d.is_local and d.status == DeviceStatus.ONLINE
        ]
        if online_mobile:
            return ToolAvailability.AVAILABLE, f"{len(online_mobile)} paired mobile companion(s) online."
        return (
            ToolAvailability.UNAVAILABLE,
            "No paired online mobile companion device connected.",
        )

    def _register_phase9_tools(self) -> None:
        fs = self.task_engine.fs_agent
        doc = self.task_engine.doc_agent
        app_b = self.task_engine.app_builder
        desk = self.task_engine.desktop_agent
        browser = self.task_engine.browser_agent
        mobile = self.task_engine.mobile_agent
        verifier = self.task_engine.verifier
        all_desktop = ["windows", "linux", "macos"]

        # --- Filesystem tools ---
        self.register(
            ToolSpec(
                tool_id="create_folder",
                name="Create Folder",
                description="Create a single folder inside an approved directory and verify it exists.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"folder_path": {"type": "string", "minLength": 1}},
                    "required": ["folder_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "path": {"type": "string"}}},
                required_permissions=[PermissionAction.FILE_CREATE_FOLDER],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=10.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_directories",
                supported_platforms=all_desktop,
                path_args=["folder_path"],
                handler=lambda a, _tok: self._run_create_folder(fs, verifier, a),
            )
        )

        self.register(
            ToolSpec(
                tool_id="create_directory_tree",
                name="Create Directory Tree",
                description="Create a root folder and optional nested subfolders inside an approved directory.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "base_dir": {"type": "string", "minLength": 1},
                        "root_folder": {"type": "string", "minLength": 1, "maxLength": 180},
                        "subfolders": {"type": "array", "items": {"type": "string", "minLength": 1}},
                    },
                    "required": ["base_dir", "root_folder"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "directories": {"type": "array"}}},
                required_permissions=[PermissionAction.FILE_CREATE_FOLDER],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=15.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_directories",
                supported_platforms=all_desktop,
                path_args=["base_dir"],
                handler=lambda a, _tok: self._run_create_tree(fs, verifier, a),
            )
        )

        self.register(
            ToolSpec(
                tool_id="create_file",
                name="Create Text File",
                description="Create a text file inside an approved directory (overwriting requires explicit approval).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "file_path": {"type": "string", "minLength": 1},
                        "content": {"type": "string"},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["file_path", "content"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "path": {"type": "string"}}},
                required_permissions=[PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=15.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_files_exist",
                supported_platforms=all_desktop,
                path_args=["file_path"],
                handler=lambda a, tok: self._run_create_file(fs, verifier, a, tok),
            )
        )

        self.register(
            ToolSpec(
                tool_id="read_document",
                name="Read Local File",
                description="Read a permitted text file inside an approved directory (secret files excluded).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "file_path": {"type": "string", "minLength": 1},
                        "max_bytes": {"type": "integer", "minimum": 64, "maximum": 524288},
                    },
                    "required": ["file_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "content": {"type": "string"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=10.0,
                cancellation_behavior="cooperative",
                verification_method="File readability & size bounds check",
                supported_platforms=all_desktop,
                path_args=["file_path"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": fs.read_document(**a)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="summarize_folder",
                name="Summarize Folder",
                description="Summarize file counts, sizes, and extensions inside an approved folder.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"folder_path": {"type": "string", "minLength": 1}},
                    "required": ["folder_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=20.0,
                cancellation_behavior="cooperative",
                verification_method="Directory inventory snapshot",
                supported_platforms=all_desktop,
                path_args=["folder_path"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": fs.summarize_folder(a["folder_path"])},
            )
        )

        self.register(
            ToolSpec(
                tool_id="search_files",
                name="Search Files",
                description="Search filenames or text content inside an approved directory.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "root_dir": {"type": "string", "minLength": 1},
                        "name_pattern": {"type": "string", "minLength": 1, "maxLength": 120},
                        "contains_text": {"type": "string", "maxLength": 500},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 500},
                    },
                    "required": ["root_dir"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=25.0,
                cancellation_behavior="cooperative",
                verification_method="Bounded approved-root search count",
                supported_platforms=all_desktop,
                path_args=["root_dir"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": fs.search_files(**a)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="find_duplicates",
                name="Find Duplicate Files",
                description="Find byte-identical duplicate files inside an approved folder (read-only).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"folder_path": {"type": "string", "minLength": 1}},
                    "required": ["folder_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=30.0,
                cancellation_behavior="cooperative",
                verification_method="SHA-256 content hash comparison",
                supported_platforms=all_desktop,
                path_args=["folder_path"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": fs.find_duplicates(a["folder_path"])},
            )
        )

        self.register(
            ToolSpec(
                tool_id="organize_folder_preview",
                name="Preview Folder Organization",
                description="Create a non-destructive preview showing how files would be grouped by type.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"folder_path": {"type": "string", "minLength": 1}},
                    "required": ["folder_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=20.0,
                cancellation_behavior="cooperative",
                verification_method="Dry-run plan with zero filesystem mutations",
                supported_platforms=all_desktop,
                path_args=["folder_path"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": fs.organize_folder(a["folder_path"], dry_run=True)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="organize_folder_apply",
                name="Apply Folder Organization",
                description="Organize files by type inside an approved folder (requires explicit approval, compares before/after inventories).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"folder_path": {"type": "string", "minLength": 1}},
                    "required": ["folder_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}}},
                required_permissions=[PermissionAction.BULK_MOVE],
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_sec=45.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Before/after inventory comparison & rollback record",
                supported_platforms=all_desktop,
                path_args=["folder_path"],
                handler=lambda a, tok: self._run_organize_apply(fs, a["folder_path"], tok),
            )
        )

        self.register(
            ToolSpec(
                tool_id="copy_path",
                name="Copy File or Folder",
                description="Copy a file or folder inside approved roots (overwrite requires explicit approval).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "source_path": {"type": "string", "minLength": 1},
                        "dest_path": {"type": "string", "minLength": 1},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["source_path", "dest_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_READ, PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=30.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Destination existence check",
                supported_platforms=all_desktop,
                path_args=["source_path", "dest_path"],
                handler=lambda a, tok: {"ok": True, "result": fs.copy_path(a["source_path"], a["dest_path"], overwrite=bool(a.get("overwrite", False)), approval_token=tok)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="move_path",
                name="Move File or Folder",
                description="Move a file or folder inside approved roots (preserves rollback record).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "source_path": {"type": "string", "minLength": 1},
                        "dest_path": {"type": "string", "minLength": 1},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["source_path", "dest_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.HIGH,
                timeout_sec=30.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Source absence & destination existence check",
                supported_platforms=all_desktop,
                path_args=["source_path", "dest_path"],
                handler=lambda a, tok: {"ok": True, "result": fs.move_path(a["source_path"], a["dest_path"], overwrite=bool(a.get("overwrite", False)), approval_token=tok)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="rename_path",
                name="Rename File or Folder",
                description="Rename a file or folder inside an approved root.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "source_path": {"type": "string", "minLength": 1},
                        "new_name": {"type": "string", "minLength": 1, "maxLength": 180},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["source_path", "new_name"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=15.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Renamed target existence check",
                supported_platforms=all_desktop,
                path_args=["source_path"],
                handler=lambda a, tok: {"ok": True, "result": fs.rename_path(a["source_path"], a["new_name"], overwrite=bool(a.get("overwrite", False)), approval_token=tok)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="delete_path",
                name="Delete File or Folder",
                description="Delete a file or directory inside an approved root (requires explicit user approval).",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"target_path": {"type": "string", "minLength": 1}},
                    "required": ["target_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_DELETE],
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_sec=20.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Target absence & backup/rollback capture",
                supported_platforms=all_desktop,
                path_args=["target_path"],
                handler=lambda a, tok: self._run_delete(fs, a["target_path"], tok),
            )
        )

        self.register(
            ToolSpec(
                tool_id="create_backup",
                name="Create Backup Archive",
                description="Create a ZIP backup archive of an approved folder.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {
                        "source_dir": {"type": "string", "minLength": 1},
                        "archive_path": {"type": "string", "minLength": 1},
                    },
                    "required": ["source_dir", "archive_path"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_READ, PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=60.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_files_exist (non-empty)",
                supported_platforms=all_desktop,
                path_args=["source_dir", "archive_path"],
                handler=lambda a, _tok: self._run_backup(fs, verifier, a),
            )
        )

        self.register(
            ToolSpec(
                tool_id="rollback_operation",
                name="Rollback Filesystem Operation",
                description="Revert a previously recorded filesystem mutation by rollback ID.",
                agent_role="filesystem",
                input_schema={
                    "type": "object",
                    "properties": {"rollback_id": {"type": "string", "minLength": 1, "maxLength": 120}},
                    "required": ["rollback_id"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_WRITE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=20.0,
                cancellation_behavior="non_interruptible_step",
                verification_method="Rollback record confirmation",
                supported_platforms=all_desktop,
                handler=lambda a, _tok: {"ok": True, "result": fs.rollback(a["rollback_id"])},
            )
        )

        # --- Document generation tool ---
        self.register(
            ToolSpec(
                tool_id="generate_document",
                name="Generate Document",
                description="Generate and verify a real PDF, DOCX, XLSX, PPTX, CSV, HTML, Markdown, or TXT document.",
                agent_role="document",
                input_schema={
                    "type": "object",
                    "properties": {
                        "output_path": {"type": "string", "minLength": 1},
                        "format": {
                            "type": "string",
                            "enum": ["pdf", "docx", "xlsx", "pptx", "csv", "html", "md", "txt"],
                        },
                        "title": {"type": "string", "minLength": 1, "maxLength": 240},
                        "subtitle": {"type": "string", "maxLength": 300},
                        "sections": {"type": "array", "items": {"type": "object"}},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["output_path", "format", "title"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "path": {"type": "string"}}},
                required_permissions=[PermissionAction.DOCUMENT_GENERATE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=45.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_document (format + integrity + expected text)",
                supported_platforms=all_desktop,
                path_args=["output_path"],
                handler=lambda a, tok: self._run_generate_document(doc, verifier, a, tok),
            )
        )

        # --- Application builder tools ---
        self.register(
            ToolSpec(
                tool_id="preview_project",
                name="Preview Project Scaffold",
                description="Preview files that would be generated for a Python or React project without writing to disk.",
                agent_role="app_builder",
                input_schema={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string", "minLength": 1, "maxLength": 120},
                        "project_type": {"type": "string", "enum": ["python", "react", "nodejs", "api", "website", "webapp", "database", "java", "c", "cpp", "desktop"]},
                        "parent_dir": {"type": "string", "minLength": 1},
                        "description": {"type": "string", "maxLength": 500},
                    },
                    "required": ["project_name", "project_type", "parent_dir"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.FILE_READ],
                risk_level=RiskLevel.LOW,
                timeout_sec=10.0,
                cancellation_behavior="cooperative",
                verification_method="Non-destructive file list preview",
                supported_platforms=all_desktop,
                path_args=["parent_dir"],
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": app_b.preview_project(**a)},
            )
        )

        self.register(
            ToolSpec(
                tool_id="create_project",
                name="Create Project Scaffold",
                description="Generate real application source files, README, and tests inside an approved workspace (does not run tests automatically).",
                agent_role="app_builder",
                input_schema={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string", "minLength": 1, "maxLength": 120},
                        "project_type": {"type": "string", "enum": ["python", "react", "nodejs", "api", "website", "webapp", "database", "java", "c", "cpp", "desktop"]},
                        "parent_dir": {"type": "string", "minLength": 1},
                        "description": {"type": "string", "maxLength": 500},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["project_name", "project_type", "parent_dir"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "project_dir": {"type": "string"}}},
                required_permissions=[PermissionAction.PROJECT_CREATE],
                risk_level=RiskLevel.MODERATE,
                timeout_sec=45.0,
                cancellation_behavior="abort_before_commit",
                verification_method="ResultVerificationEngine.verify_files_exist (scaffold only; tests separate)",
                supported_platforms=all_desktop,
                path_args=["parent_dir"],
                handler=lambda a, tok: self._run_create_project(app_b, verifier, a, tok),
            )
        )

        self.register(
            ToolSpec(
                tool_id="run_project_tests",
                name="Run Project Tests",
                description="Run generated project tests inside an approved workspace (requires explicit EXECUTE_CODE approval).",
                agent_role="app_builder",
                input_schema={
                    "type": "object",
                    "properties": {
                        "project_dir": {"type": "string", "minLength": 1},
                        "project_type": {"type": "string", "enum": ["python", "react", "nodejs", "api", "website", "webapp", "database", "java", "c", "cpp", "desktop"]},
                    },
                    "required": ["project_dir", "project_type"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "exit_code": {"type": "integer"}}},
                required_permissions=[PermissionAction.EXECUTE_CODE],
                risk_level=RiskLevel.MODERATE,
                requires_approval=True,
                timeout_sec=60.0,
                cancellation_behavior="cooperative",
                verification_method="Test runner exit code & stdout/stderr verification",
                supported_platforms=all_desktop,
                path_args=["project_dir"],
                handler=lambda a, tok: self._run_project_tests(app_b, a, tok),
            )
        )

        # --- Desktop & Browser tools ---
        self.register(
            ToolSpec(
                tool_id="discover_applications",
                name="Discover Installed Applications",
                description="List known local applications and whether they are installed on this device.",
                agent_role="desktop",
                input_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "result": {"type": "array"}}},
                required_permissions=[],
                risk_level=RiskLevel.LOW,
                timeout_sec=15.0,
                cancellation_behavior="cooperative",
                verification_method="Local executable PATH/registry detection",
                supported_platforms=all_desktop,
                parallel_safe=True,
                handler=lambda _a, _tok: {"ok": True, "result": desk.discover_applications()},
            )
        )

        self.register(
            ToolSpec(
                tool_id="propose_installation",
                name="Propose Software Installation",
                description="Propose a trusted OS package manager installation (never installs silently).",
                agent_role="desktop",
                input_schema={
                    "type": "object",
                    "properties": {"app_id": {"type": "string", "minLength": 1, "maxLength": 80}},
                    "required": ["app_id"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "requires_user_approval": {"type": "boolean"}}},
                required_permissions=[PermissionAction.INSTALL_SOFTWARE],
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_sec=10.0,
                cancellation_behavior="cooperative",
                verification_method="Trusted catalog proposal (no silent install)",
                supported_platforms=all_desktop,
                handler=lambda a, _tok: {"ok": True, "result": desk.propose_installation(a["app_id"]), "requires_user_approval": True},
            )
        )

        self.register(
            ToolSpec(
                tool_id="propose_open_url",
                name="Propose Opening Website",
                description="Validate a URL and prepare an approval preview before opening in the user's browser.",
                agent_role="desktop",
                input_schema={
                    "type": "object",
                    "properties": {"url": {"type": "string", "minLength": 4, "maxLength": 2048}},
                    "required": ["url"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[],
                risk_level=RiskLevel.LOW,
                timeout_sec=5.0,
                cancellation_behavior="cooperative",
                verification_method="URL scheme & format validation",
                supported_platforms=all_desktop,
                parallel_safe=True,
                handler=lambda a, _tok: {"ok": True, "result": browser.propose_open_url(a["url"])},
            )
        )

        self.register(
            ToolSpec(
                tool_id="open_url",
                name="Open External URL",
                description="Open a validated URL in the default browser (requires explicit approval; does NOT read webpage content).",
                agent_role="desktop",
                input_schema={
                    "type": "object",
                    "properties": {"url": {"type": "string", "minLength": 4, "maxLength": 2048}},
                    "required": ["url"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}, "content_retrieved": {"type": "boolean"}}},
                required_permissions=[PermissionAction.EXTERNAL_NETWORK],
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_sec=10.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Launch initiation status (explicitly sets content_retrieved=False)",
                supported_platforms=all_desktop,
                handler=lambda a, tok: self._run_open_url(browser, a["url"], tok),
            )
        )

        # --- Mobile companion tool (dynamically UNAVAILABLE unless paired device is online!) ---
        self.register(
            ToolSpec(
                tool_id="mobile_queue_action",
                name="Queue Mobile Companion Action",
                description="Queue an approved action for an online paired Android/iOS companion device.",
                agent_role="desktop",
                input_schema={
                    "type": "object",
                    "properties": {
                        "device_id": {"type": "string", "minLength": 1, "maxLength": 120},
                        "action": {"type": "string", "minLength": 1, "maxLength": 80},
                        "payload": {"type": "object"},
                    },
                    "required": ["device_id", "action", "payload"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
                required_permissions=[PermissionAction.MOBILE_ACTION, PermissionAction.SHARE_FILE],
                risk_level=RiskLevel.HIGH,
                requires_approval=True,
                timeout_sec=15.0,
                cancellation_behavior="abort_before_commit",
                verification_method="Companion queue receipt check",
                supported_platforms=all_desktop,
                availability_check=self._has_online_mobile_companion,
                handler=lambda a, tok: {
                    "ok": True,
                    "result": mobile.build_and_queue_action(
                        device_id=a["device_id"],
                        action=a["action"],
                        payload=a["payload"],
                        approval_token=tok,
                    ),
                },
            )
        )

    # ------------------------------------------------------------------
    # Verified adapter helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _run_create_folder(fs: Any, verifier: Any, args: Dict[str, Any]) -> Dict[str, Any]:
        out = fs.create_folder(args["folder_path"])
        target = out.get("path") or args["folder_path"]
        ver = verifier.verify_directories([target])
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": out,
            "rollback_id": out.get("rollback_id"),
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_create_tree(fs: Any, verifier: Any, args: Dict[str, Any]) -> Dict[str, Any]:
        out = fs.create_directory_tree(**args)
        ver = verifier.verify_directories(out.get("directories", []))
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": out,
            "rollback_id": out.get("rollback_id"),
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_create_file(fs: Any, verifier: Any, args: Dict[str, Any], tok: Optional[str]) -> Dict[str, Any]:
        out = fs.create_file(
            args["file_path"],
            args["content"],
            overwrite=bool(args.get("overwrite", False)),
            approval_token=tok,
        )
        target = out.get("path") or args["file_path"]
        ver = verifier.verify_files_exist([target], require_non_empty=len(args["content"]) > 0)
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": out,
            "rollback_id": out.get("rollback_id"),
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_delete(fs: Any, target_path: str, tok: Optional[str]) -> Dict[str, Any]:
        out = fs.delete_path(target_path, approval_token=tok)
        still_exists = Path(target_path).exists()
        return {
            "ok": bool(out.get("ok")) and not still_exists,
            "result": out,
            "rollback_id": out.get("rollback_id"),
            "verification": {
                "verified": not still_exists,
                "summary": "Target removed from filesystem." if not still_exists else "Target still exists after delete.",
                "checks": [
                    {
                        "name": "target_absent",
                        "passed": not still_exists,
                        "target": target_path,
                        "message": "Deleted cleanly." if not still_exists else "Path still present.",
                    }
                ],
            },
        }

    @staticmethod
    def _run_backup(fs: Any, verifier: Any, args: Dict[str, Any]) -> Dict[str, Any]:
        out = fs.create_backup(args["source_dir"], args["archive_path"])
        target = out.get("archive_path") or args["archive_path"]
        ver = verifier.verify_files_exist([target], require_non_empty=True)
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": out,
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_organize_apply(fs: Any, folder_path: str, tok: Optional[str]) -> Dict[str, Any]:
        before_summary = fs.summarize_folder(folder_path)
        out = fs.organize_folder(folder_path, dry_run=False, approval_token=tok)
        after_summary = fs.summarize_folder(folder_path)
        before_count = before_summary.get("total_files", 0)
        after_count = after_summary.get("total_files", 0)
        preserved = before_count == after_count
        return {
            "ok": bool(out.get("ok")) and preserved,
            "result": out,
            "rollback_id": out.get("rollback_id"),
            "verification": {
                "verified": preserved,
                "summary": f"Before/after inventory: {before_count} -> {after_count} file(s).",
                "checks": [
                    {
                        "name": "inventory_file_count_preserved",
                        "passed": preserved,
                        "target": folder_path,
                        "message": f"Expected {before_count} file(s), found {after_count}.",
                    }
                ],
            },
        }

    @staticmethod
    def _run_generate_document(doc: Any, verifier: Any, args: Dict[str, Any], tok: Optional[str]) -> Dict[str, Any]:
        raw_sections = args.get("sections") or []
        sections: List[DocumentSection] = []
        for s in raw_sections:
            if isinstance(s, dict):
                raw_paras = s.get("paragraphs")
                if isinstance(raw_paras, list):
                    paragraphs = [str(p) for p in raw_paras if p is not None and str(p).strip()]
                elif s.get("body"):
                    paragraphs = [str(s["body"])]
                else:
                    paragraphs = []
                sections.append(
                    DocumentSection(
                        heading=str(s.get("heading", "Section")),
                        paragraphs=paragraphs,
                        bullets=[str(b) for b in s.get("bullets", []) if b is not None],
                    )
                )
        if not sections:
            sections.append(DocumentSection(heading=args["title"], paragraphs=["Generated locally by JARVIS."]))

        spec = DocumentSpec(
            title=args["title"],
            format=args["format"],
            output_path=args["output_path"],
            subtitle=str(args.get("subtitle", "")),
            sections=sections,
            overwrite=bool(args.get("overwrite", False)),
        )
        out = doc.generate_document(spec, approval_token=tok)
        target = out.get("path") or args["output_path"]
        ver = verifier.verify_document(target, expected_text=args["title"])
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": out,
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_create_project(app_b: Any, verifier: Any, args: Dict[str, Any], tok: Optional[str]) -> Dict[str, Any]:
        out = app_b.create_project(
            project_name=args["project_name"],
            project_type=args["project_type"],
            parent_dir=args["parent_dir"],
            description=str(args.get("description", "")),
            overwrite=bool(args.get("overwrite", False)),
            approval_token=tok,
        )
        files = out.get("created_files", [])
        ver = verifier.verify_files_exist(files, require_non_empty=False)
        return {
            "ok": bool(out.get("ok")) and ver.verified,
            "result": {
                **out,
                "tests_executed": False,
                "note": "Project scaffold generated only. Run run_project_tests with explicit approval to verify execution.",
            },
            "verification": ver.to_dict(),
        }

    @staticmethod
    def _run_project_tests(app_b: Any, args: Dict[str, Any], tok: Optional[str]) -> Dict[str, Any]:
        out = app_b.run_project_tests(
            args["project_dir"],
            project_type=args["project_type"],
            approval_token=tok,
        )
        passed = bool(out.get("ok")) and out.get("exit_code") == 0
        return {
            "ok": passed,
            "result": out,
            "verification": {
                "verified": passed,
                "summary": f"Project tests exited with code {out.get('exit_code')}.",
                "checks": [
                    {
                        "name": "test_runner_exit_code",
                        "passed": passed,
                        "target": args["project_dir"],
                        "message": f"exit_code={out.get('exit_code')}",
                    }
                ],
            },
        }

    @staticmethod
    def _run_open_url(browser: Any, url: str, tok: Optional[str]) -> Dict[str, Any]:
        out = browser.open_url(url, approval_token=tok)
        initiated = bool(out.get("ok"))
        return {
            "ok": initiated,
            "result": {
                **out,
                "content_retrieved": False,
                "note": "Browser launch was initiated only; website content was NOT fetched or read.",
            },
            "verification": {
                "verified": initiated,
                "summary": "Browser open initiated (webpage content not retrieved).",
                "checks": [
                    {
                        "name": "browser_launch_initiated",
                        "passed": initiated,
                        "target": url,
                        "message": "Initiated via local OS handler." if initiated else "Launch failed.",
                    }
                ],
            },
        }
