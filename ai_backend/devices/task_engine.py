"""Phase 9H: TaskExecutionEngine implementing the 10-stage intelligent lifecycle.

Full Lifecycle (complex tasks):
    UNDERSTAND -> RETRIEVE_CONTEXT -> REASON -> PLAN -> IDENTIFY_DEVICE ->
    CHECK_CAPABILITIES -> REQUEST_PERMISSION -> EXECUTE -> VERIFY -> REPORT

Fast Path (simple read/status queries):
    UNDERSTAND -> IDENTIFY_DEVICE -> EXECUTE -> REPORT
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..runtime.base import LocalAIBackendError
from .app_builder_agent import ApplicationBuilderAgent
from .capability_manager import DeviceCapabilityManager, DeviceDiscoveryService
from .desktop_agent import BrowserControlAgent, DesktopControlAgent
from .document_agent import DocumentCreationAgent, DocumentSection, DocumentSpec
from .filesystem_agent import FileSystemAgent, parse_natural_folder_command
from .mobile_agent import MobileIntegrationAgent
from .models import (
    DeviceStatus,
    PermissionAction,
    TaskPlanStep,
    TaskRunRecord,
    TaskStage,
    VerificationReport,
)
from .permission_manager import ApprovalRequiredError, DevicePermissionManager
from .verification_engine import ResultVerificationEngine


class TaskExecutionEngine:
    """Plans, authorizes, executes, verifies, cancels, and rolls back device tasks."""

    def __init__(
        self,
        *,
        approved_roots: Optional[List[Path]] = None,
        permissions: Optional[DevicePermissionManager] = None,
        discovery: Optional[DeviceDiscoveryService] = None,
        capabilities: Optional[DeviceCapabilityManager] = None,
    ) -> None:
        self.discovery = discovery or DeviceDiscoveryService()
        self.capabilities = capabilities or DeviceCapabilityManager(self.discovery)
        default_roots = approved_roots if approved_roots is not None else [Path.cwd() / "jarvis_workspace"]
        self.permissions = permissions or DevicePermissionManager(approved_roots=default_roots)

        self.fs_agent = FileSystemAgent(self.permissions)
        self.doc_agent = DocumentCreationAgent(self.permissions)
        self.app_builder = ApplicationBuilderAgent(self.permissions)
        self.desktop_agent = DesktopControlAgent(self.permissions)
        self.browser_agent = BrowserControlAgent(self.permissions)
        self.mobile_agent = MobileIntegrationAgent(self.capabilities, self.permissions)
        self.verifier = ResultVerificationEngine()

        self._tasks: Dict[str, TaskRunRecord] = {}
        self._cancel_flags: Dict[str, threading.Event] = {}
        self._lock = threading.RLock()

    def _advance(self, rec: TaskRunRecord, stage: TaskStage, progress: int) -> None:
        if rec.current_stage.value not in rec.completed_stages and rec.current_stage != stage:
            rec.completed_stages.append(rec.current_stage.value)
        rec.current_stage = stage
        rec.progress_percent = max(0, min(100, progress))
        rec.updated_at = time.time()

    def _resolve_destination(self, destination: Optional[str], known_key: Optional[str] = None) -> Path:
        roots = self.permissions.get_approved_roots()
        if destination:
            return self.permissions.resolve_and_check_path(destination)
        if known_key:
            local_dev = self.capabilities.get_local_device()
            known_path = local_dev.known_folders.get(known_key)
            if known_path:
                try:
                    return self.permissions.resolve_and_check_path(known_path)
                except LocalAIBackendError:
                    pass
        if not roots:
            raise ValueError("No approved workspace root is configured.")
        roots[0].mkdir(parents=True, exist_ok=True)
        return roots[0]

    def plan_task(
        self,
        *,
        user_request: str,
        target_device_id: str = "local-host",
        destination: Optional[str] = None,
    ) -> TaskRunRecord:
        """Analyze a natural-language task and build a dependency-aware execution plan."""
        text = (user_request or "").strip()
        if not text:
            raise ValueError("Task request must not be empty.")

        task_id = f"task-{uuid.uuid4().hex[:10]}"
        lower = text.lower()
        is_fast = bool(re.match(r"^(list|discover|status|check)\s+(apps|applications|devices|engines)\b", lower))

        dev = self.discovery.get_device(target_device_id)
        plat_label = dev.platform.value if dev else "unavailable"

        rec = TaskRunRecord(
            task_id=task_id,
            user_request=text,
            path_mode="fast" if is_fast else "full",
            target_device_id=target_device_id,
            target_platform=plat_label,
            destination=destination,
            current_stage=TaskStage.UNDERSTAND,
            status="planned",
            progress_percent=10,
        )

        if not is_fast:
            self._advance(rec, TaskStage.RETRIEVE_CONTEXT, 20)
            self._advance(rec, TaskStage.REASON, 30)
            self._advance(rec, TaskStage.PLAN, 40)

        steps: List[TaskPlanStep] = []
        required_capability = "filesystem"

        folder_cmd = parse_natural_folder_command(text)
        doc_match = re.search(
            r"create\s+(?:a\s+)?(?:(\d+)[\s-]page\s+)?(pdf|docx|xlsx|pptx|txt|md|markdown|csv|html)\b.*?(?:about|titled|for|on)\s+(.+?)\.?$",
            text,
            re.IGNORECASE,
        )
        proj_match = re.search(
            r"create\s+(?:a\s+)?(.+?)\s+(?:using|in|with)\s+(python|react|nodejs|node\.js|java|c\+\+|cpp|c|website|webapp|api|database|desktop|mobile)\b",
            text,
            re.IGNORECASE,
        )
        install_match = re.search(r"install\s+(vscode|git|python|nodejs|vlc|firefox)\b", lower)

        if is_fast:
            required_capability = "app_discovery"
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title="Discover installed local applications",
                    agent="DesktopControlAgent",
                    operation="discover_applications",
                )
            )
        elif folder_cmd:
            dest_path = self._resolve_destination(destination, folder_cmd.get("known_location"))
            rec.destination = str(dest_path)
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title=f"Create folder tree '{folder_cmd['root_folder']}'",
                    agent="FileSystemAgent",
                    operation="create_directory_tree",
                    params={
                        "base_dir": str(dest_path),
                        "root_folder": folder_cmd["root_folder"],
                        "subfolders": folder_cmd["subfolders"],
                    },
                )
            )
        elif doc_match:
            required_capability = "document_generation"
            pages = int(doc_match.group(1)) if doc_match.group(1) else None
            fmt = doc_match.group(2).lower()
            if fmt == "markdown":
                fmt = "md"
            topic = doc_match.group(3).strip().strip("'\"")
            dest_path = self._resolve_destination(destination)
            rec.destination = str(dest_path)
            safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", topic.lower()).strip("_")[:48] or "jarvis_document"
            out_file = str(dest_path / f"{safe_stem}.{fmt}")
            sec_count = max(3, min(12, pages or 3))
            sections = [
                {
                    "heading": f"Section {i}: {topic.title()} — Aspect {i}",
                    "paragraphs": [
                        f"Offline structured analysis for '{topic}' covering key concepts, practical workflows, and measurable outcomes (section {i} of {sec_count})."
                    ],
                    "bullets": [f"Key takeaway {i}.1 for {topic}", f"Key takeaway {i}.2 for {topic}"],
                }
                for i in range(1, sec_count + 1)
            ]
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title=f"Generate {fmt.upper()} document: {topic}",
                    agent="DocumentCreationAgent",
                    operation="generate_document",
                    params={
                        "title": topic.title(),
                        "format": fmt,
                        "output_path": out_file,
                        "target_pages": pages,
                        "sections": sections,
                    },
                )
            )
        elif proj_match:
            required_capability = "project_creation"
            proj_name = proj_match.group(1).strip().strip("'\"")
            raw_type = proj_match.group(2).lower()
            type_map = {"node.js": "nodejs", "c++": "cpp"}
            ptype = type_map.get(raw_type, raw_type)
            dest_path = self._resolve_destination(destination)
            rec.destination = str(dest_path)
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title=f"Scaffold {ptype} project '{proj_name}'",
                    agent="ApplicationBuilderAgent",
                    operation="create_project",
                    params={
                        "project_name": proj_name,
                        "project_type": ptype,
                        "parent_dir": str(dest_path),
                        "description": text,
                    },
                )
            )
            if ptype in ("python", "database", "nodejs", "api"):
                steps.append(
                    TaskPlanStep(
                        step_id="step-2",
                        title=f"Run generated {ptype} project tests",
                        agent="ApplicationBuilderAgent",
                        operation="run_project_tests",
                        params={"project_type": ptype},
                        depends_on=["step-1"],
                        requires_approval=True,
                        permission_action=PermissionAction.EXECUTE_CODE,
                    )
                )
        elif install_match:
            required_capability = "app_install"
            app_id = install_match.group(1)
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title=f"Propose trusted installation for '{app_id}'",
                    agent="DesktopControlAgent",
                    operation="propose_installation",
                    params={"app_id": app_id},
                    requires_approval=True,
                    permission_action=PermissionAction.INSTALL_SOFTWARE,
                )
            )
        else:
            dest_path = self._resolve_destination(destination)
            rec.destination = str(dest_path)
            steps.append(
                TaskPlanStep(
                    step_id="step-1",
                    title="Summarize approved workspace folder",
                    agent="FileSystemAgent",
                    operation="summarize_folder",
                    params={"folder_path": str(dest_path)},
                )
            )

        rec.steps = steps
        self._advance(rec, TaskStage.IDENTIFY_DEVICE, 50)
        cap_check = self.capabilities.check_capability(target_device_id, required_capability)
        if not is_fast:
            self._advance(rec, TaskStage.CHECK_CAPABILITIES, 60)

        if not cap_check.get("ok"):
            rec.status = "failed"
            rec.errors.append(str(cap_check.get("reason", "Target device or capability unavailable.")))
            rec.recovery_options.append("Select an online device or pair the required native companion app.")
            self._advance(rec, TaskStage.REPORT, 100)
        else:
            rec.summary = f"Planned {len(steps)} step(s) for {target_device_id} ({plat_label})."

        with self._lock:
            self._tasks[task_id] = rec
            self._cancel_flags[task_id] = threading.Event()
        return rec

    def execute_task(
        self,
        task_id: str,
        *,
        approval_tokens: Optional[Dict[str, str]] = None,
    ) -> TaskRunRecord:
        with self._lock:
            rec = self._tasks.get(task_id)
            cancel_ev = self._cancel_flags.get(task_id)
        if rec is None:
            raise ValueError(f"Task '{task_id}' was not found.")
        if rec.status == "cancelled":
            return rec
        if rec.status == "failed" and not rec.steps:
            return rec

        tokens = approval_tokens or {}
        if rec.path_mode == "full":
            self._advance(rec, TaskStage.REQUEST_PERMISSION, 68)
        self._advance(rec, TaskStage.EXECUTE, 75)
        rec.status = "running"
        rec.pending_approvals = []

        verify_dirs: List[str] = []
        verify_docs: List[tuple[str, Optional[str], int]] = []
        verify_files: List[str] = []
        last_project_dir: Optional[str] = None

        for step in rec.steps:
            if cancel_ev is not None and cancel_ev.is_set():
                step.status = "cancelled"
                rec.status = "cancelled"
                rec.summary = "Task cancelled by user before completion."
                self._advance(rec, TaskStage.REPORT, 100)
                return rec

            if step.status == "completed":
                if isinstance(step.output, dict) and step.output.get("project_dir"):
                    last_project_dir = str(step.output["project_dir"])
                continue

            step.status = "running"
            rec.updated_at = time.time()
            try:
                tok = tokens.get(step.step_id) or tokens.get(step.permission_action.value if step.permission_action else "")
                if step.operation == "discover_applications":
                    out = {"apps": self.desktop_agent.discover_applications()}
                elif step.operation == "create_directory_tree":
                    out = self.fs_agent.create_directory_tree(**step.params)
                    verify_dirs.extend(out.get("directories", []))
                    step.rollback_id = out.get("rollback_id")
                elif step.operation == "summarize_folder":
                    out = self.fs_agent.summarize_folder(**step.params)
                elif step.operation == "generate_document":
                    secs = [DocumentSection(**s) for s in step.params.get("sections", [])]
                    spec = DocumentSpec(
                        title=step.params["title"],
                        format=step.params["format"],
                        output_path=step.params["output_path"],
                        target_pages=step.params.get("target_pages"),
                        sections=secs,
                    )
                    out = self.doc_agent.generate_document(spec, approval_token=tok)
                    rec.created_files.append(out["path"])
                    verify_docs.append((out["path"], spec.title, spec.target_pages or 1))
                elif step.operation == "create_project":
                    out = self.app_builder.create_project(**step.params, approval_token=tok)
                    last_project_dir = out["project_dir"]
                    rec.created_files.extend(out.get("created_files", []))
                    verify_files.extend(out.get("created_files", []))
                elif step.operation == "run_project_tests":
                    pdir = step.params.get("project_dir") or last_project_dir
                    if not pdir:
                        raise ValueError("Missing project_dir for test execution.")
                    out = self.app_builder.run_project_tests(
                        pdir,
                        project_type=step.params["project_type"],
                        approval_token=tok,
                    )
                elif step.operation == "propose_installation":
                    out = self.desktop_agent.propose_installation(step.params["app_id"])
                else:
                    raise ValueError(f"Unsupported task operation '{step.operation}'.")

                step.output = out
                step.status = "completed"
            except ApprovalRequiredError as exc:
                step.status = "awaiting_approval"
                req_info = exc.details.get("approval_request")
                if req_info:
                    rec.pending_approvals.append({"step_id": step.step_id, **req_info})
                rec.status = "awaiting_approval"
                rec.summary = f"Paused at '{step.title}' awaiting explicit user approval."
                rec.recovery_options.append("Approve the pending permission request and resume execution.")
                rec.updated_at = time.time()
                return rec
            except Exception as exc:
                step.status = "failed"
                step.error = str(exc)
                rec.errors.append(f"{step.title}: {exc}")
                rec.status = "partial" if any(s.status == "completed" for s in rec.steps) else "failed"
                rec.recovery_options.append("Inspect error details, adjust inputs, or roll back completed steps.")
                self._advance(rec, TaskStage.REPORT, 100)
                return rec

        # Verification stage
        if rec.path_mode == "full":
            self._advance(rec, TaskStage.VERIFY, 90)
            all_checks = []
            if verify_dirs:
                all_checks.extend(self.verifier.verify_directories(verify_dirs).checks)
            for doc_path, expected_title, min_pages in verify_docs:
                all_checks.extend(
                    self.verifier.verify_document(doc_path, expected_text=expected_title, min_pages=min_pages).checks
                )
            if verify_files:
                all_checks.extend(self.verifier.verify_files_exist(verify_files).checks)
            verified_ok = all(c.passed for c in all_checks) if all_checks else True
            rec.verification = VerificationReport(
                verified=verified_ok,
                checks=all_checks,
                summary=(
                    f"Verified {sum(c.passed for c in all_checks)}/{len(all_checks)} checks."
                    if all_checks
                    else "Execution completed with no file artifacts to verify."
                ),
            )
            rec.status = "completed" if verified_ok else "partial"
        else:
            rec.status = "completed"

        self._advance(rec, TaskStage.REPORT, 100)
        rec.completed_stages.append(TaskStage.REPORT.value)
        rec.summary = f"Task {rec.status}: {sum(s.status == 'completed' for s in rec.steps)}/{len(rec.steps)} step(s) completed."
        return rec

    def cancel_task(self, task_id: str) -> TaskRunRecord:
        with self._lock:
            rec = self._tasks.get(task_id)
            ev = self._cancel_flags.get(task_id)
        if rec is None:
            raise ValueError(f"Task '{task_id}' was not found.")
        if ev is not None:
            ev.set()
        for step in rec.steps:
            if step.status in ("pending", "awaiting_approval"):
                step.status = "cancelled"
        rec.status = "cancelled"
        rec.summary = "Task cancelled by user."
        rec.updated_at = time.time()
        return rec

    def handle_approval_denied(self, request_id: str, reason: str = "Denied by user") -> List[str]:
        """Update any task paused on *request_id* so denied approvals clear immediately."""
        affected: List[str] = []
        with self._lock:
            for rec in self._tasks.values():
                matching = [a for a in rec.pending_approvals if a.get("request_id") == request_id]
                if not matching:
                    continue
                rec.pending_approvals = [a for a in rec.pending_approvals if a.get("request_id") != request_id]
                denied_step_ids = {a.get("step_id") for a in matching}
                for step in rec.steps:
                    if step.step_id in denied_step_ids and step.status == "awaiting_approval":
                        step.status = "cancelled"
                        step.error = f"Permission denied: {reason}"
                rec.errors.append(f"Approval request {request_id} was denied by user.")
                rec.status = "partial" if any(s.status == "completed" for s in rec.steps) else "cancelled"
                rec.summary = f"Permission denied ({request_id}); paused step cancelled."
                rec.recovery_options.append("Re-run the task to request fresh approval or roll back completed steps.")
                rec.updated_at = time.time()
                affected.append(rec.task_id)
        return affected

    def rollback_task(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            rec = self._tasks.get(task_id)
        if rec is None:
            raise ValueError(f"Task '{task_id}' was not found.")
        results = []
        for step in reversed(rec.steps):
            if step.rollback_id:
                results.append(self.fs_agent.rollback(step.rollback_id))
                step.status = "rolled_back"
        rec.status = "rolled_back"
        rec.summary = f"Rolled back {len(results)} recorded step(s)."
        rec.updated_at = time.time()
        return {"ok": True, "task_id": task_id, "rollbacks": results}

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [t.to_dict() for t in sorted(self._tasks.values(), key=lambda x: x.created_at, reverse=True)]

    def get_task(self, task_id: str) -> Optional[TaskRunRecord]:
        with self._lock:
            return self._tasks.get(task_id)
