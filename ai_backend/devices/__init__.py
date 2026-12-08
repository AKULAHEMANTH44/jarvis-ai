"""JARVIS Phase 9 — Universal Personal Device Assistant modules."""

from .app_builder_agent import ApplicationBuilderAgent
from .capability_manager import DeviceCapabilityManager, DeviceDiscoveryService
from .desktop_agent import BrowserControlAgent, DesktopControlAgent
from .document_agent import DocumentCreationAgent, DocumentSection, DocumentSpec
from .filesystem_agent import FileSystemAgent
from .mobile_agent import DeviceUnavailableError, MobileIntegrationAgent
from .permission_manager import (
    ApprovalRequiredError,
    DevicePermissionManager,
    PathViolationError,
    PermissionDeniedError,
)
from .task_engine import TaskExecutionEngine
from .verification_engine import ResultVerificationEngine

__all__ = [
    "ApplicationBuilderAgent",
    "ApprovalRequiredError",
    "BrowserControlAgent",
    "DesktopControlAgent",
    "DeviceCapabilityManager",
    "DeviceDiscoveryService",
    "DevicePermissionManager",
    "DeviceUnavailableError",
    "DocumentCreationAgent",
    "DocumentSection",
    "DocumentSpec",
    "FileSystemAgent",
    "MobileIntegrationAgent",
    "PathViolationError",
    "PermissionDeniedError",
    "ResultVerificationEngine",
    "TaskExecutionEngine",
]
