"""Core data models for the JARVIS Phase 9 Universal Personal Device Assistant."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class DevicePlatform(str, Enum):
    WINDOWS = "windows"
    MACOS = "macos"
    LINUX = "linux"
    ANDROID = "android"
    IOS = "ios"
    IPADOS = "ipados"
    UNKNOWN = "unknown"


class DeviceStatus(str, Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNPAIRED = "unpaired"
    UNAVAILABLE = "unavailable"


class PermissionAction(str, Enum):
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    FILE_CREATE_FOLDER = "file_create_folder"
    FILE_OVERWRITE = "file_overwrite"
    FILE_DELETE = "file_delete"
    BULK_MOVE = "bulk_move"
    SENSITIVE_READ = "sensitive_read"
    DOCUMENT_GENERATE = "document_generate"
    PROJECT_CREATE = "project_create"
    EXECUTE_CODE = "execute_code"
    INSTALL_SOFTWARE = "install_software"
    APP_LAUNCH = "app_launch"
    APP_CLOSE = "app_close"
    SYSTEM_SETTINGS = "system_settings"
    SHARE_FILE = "share_file"
    EXTERNAL_NETWORK = "external_network"
    MOBILE_ACTION = "mobile_action"


APPROVAL_REQUIRED_ACTIONS = frozenset(
    {
        PermissionAction.FILE_DELETE,
        PermissionAction.FILE_OVERWRITE,
        PermissionAction.BULK_MOVE,
        PermissionAction.INSTALL_SOFTWARE,
        PermissionAction.EXECUTE_CODE,
        PermissionAction.SYSTEM_SETTINGS,
        PermissionAction.SENSITIVE_READ,
        PermissionAction.SHARE_FILE,
        PermissionAction.EXTERNAL_NETWORK,
        PermissionAction.APP_CLOSE,
    }
)


class TaskStage(str, Enum):
    UNDERSTAND = "UNDERSTAND"
    RETRIEVE_CONTEXT = "RETRIEVE_CONTEXT"
    REASON = "REASON"
    PLAN = "PLAN"
    IDENTIFY_DEVICE = "IDENTIFY_DEVICE"
    CHECK_CAPABILITIES = "CHECK_CAPABILITIES"
    REQUEST_PERMISSION = "REQUEST_PERMISSION"
    EXECUTE = "EXECUTE"
    VERIFY = "VERIFY"
    REPORT = "REPORT"


LIFECYCLE_ORDER: List[TaskStage] = [
    TaskStage.UNDERSTAND,
    TaskStage.RETRIEVE_CONTEXT,
    TaskStage.REASON,
    TaskStage.PLAN,
    TaskStage.IDENTIFY_DEVICE,
    TaskStage.CHECK_CAPABILITIES,
    TaskStage.REQUEST_PERMISSION,
    TaskStage.EXECUTE,
    TaskStage.VERIFY,
    TaskStage.REPORT,
]


@dataclass(frozen=True)
class CapabilitySpec:
    name: str
    supported: bool
    requires_companion: bool = False
    requires_approval: bool = False
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DeviceInfo:
    device_id: str
    name: str
    platform: DevicePlatform
    status: DeviceStatus
    is_local: bool
    os_version: str = ""
    known_folders: Dict[str, str] = field(default_factory=dict)
    capabilities: Dict[str, CapabilitySpec] = field(default_factory=dict)
    last_seen: float = field(default_factory=time.time)
    companion_protocol: Optional[str] = None
    limitations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "platform": self.platform.value,
            "status": self.status.value,
            "is_local": self.is_local,
            "os_version": self.os_version,
            "known_folders": dict(self.known_folders),
            "capabilities": {k: v.to_dict() for k, v in self.capabilities.items()},
            "last_seen": self.last_seen,
            "companion_protocol": self.companion_protocol,
            "limitations": list(self.limitations),
        }


@dataclass
class ApprovalRequest:
    request_id: str
    action: PermissionAction
    target: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)
    status: str = "pending"  # pending | approved | denied | consumed | expired
    approval_token: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 300.0)
    decided_at: Optional[float] = None

    def to_dict(self, include_token: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "request_id": self.request_id,
            "action": self.action.value,
            "target": self.target,
            "reason": self.reason,
            "details": dict(self.details),
            "status": self.status,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "decided_at": self.decided_at,
        }
        if include_token and self.approval_token:
            payload["approval_token"] = self.approval_token
        return payload


@dataclass(frozen=True)
class AuditLogEntry:
    timestamp: float
    action: str
    target: str
    outcome: str
    reason: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationCheck:
    name: str
    passed: bool
    target: str
    message: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationReport:
    verified: bool
    checks: List[VerificationCheck] = field(default_factory=list)
    summary: str = ""
    verified_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verified": self.verified,
            "checks": [c.to_dict() for c in self.checks],
            "summary": self.summary,
            "verified_at": self.verified_at,
        }


@dataclass
class TaskPlanStep:
    step_id: str
    title: str
    agent: str
    operation: str
    params: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    requires_approval: bool = False
    permission_action: Optional[PermissionAction] = None
    status: str = "pending"  # pending | awaiting_approval | running | completed | failed | cancelled | rolled_back
    output: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    rollback_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "agent": self.agent,
            "operation": self.operation,
            "params": dict(self.params),
            "depends_on": list(self.depends_on),
            "requires_approval": self.requires_approval,
            "permission_action": self.permission_action.value if self.permission_action else None,
            "status": self.status,
            "output": self.output,
            "error": self.error,
            "rollback_id": self.rollback_id,
        }


@dataclass
class TaskRunRecord:
    task_id: str
    user_request: str
    path_mode: str  # "fast" | "full"
    target_device_id: str
    target_platform: str
    destination: Optional[str]
    current_stage: TaskStage
    completed_stages: List[str] = field(default_factory=list)
    status: str = "planned"  # planned | awaiting_approval | running | completed | partial | failed | cancelled | rolled_back
    progress_percent: int = 0
    steps: List[TaskPlanStep] = field(default_factory=list)
    pending_approvals: List[Dict[str, Any]] = field(default_factory=list)
    created_files: List[str] = field(default_factory=list)
    verification: Optional[VerificationReport] = None
    summary: str = ""
    errors: List[str] = field(default_factory=list)
    recovery_options: List[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "user_request": self.user_request,
            "path_mode": self.path_mode,
            "target_device_id": self.target_device_id,
            "target_platform": self.target_platform,
            "destination": self.destination,
            "current_stage": self.current_stage.value,
            "completed_stages": list(self.completed_stages),
            "status": self.status,
            "progress_percent": self.progress_percent,
            "steps": [s.to_dict() for s in self.steps],
            "pending_approvals": list(self.pending_approvals),
            "created_files": list(self.created_files),
            "verification": self.verification.to_dict() if self.verification else None,
            "summary": self.summary,
            "errors": list(self.errors),
            "recovery_options": list(self.recovery_options),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
