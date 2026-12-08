"""Phase 9A: DeviceCapabilityManager and DeviceDiscoveryService.

Accurately detects the local host OS (Windows, macOS, Linux), resolves OS known
folders (Desktop, Documents, Downloads), defines honest per-platform capability
matrices (including Android and iOS/iPadOS companion requirements), and NEVER
pretends a disconnected remote or mobile device is online.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from .models import CapabilitySpec, DeviceInfo, DevicePlatform, DeviceStatus


def detect_host_platform() -> DevicePlatform:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return DevicePlatform.WINDOWS
    if sys_name == "darwin":
        return DevicePlatform.MACOS
    if sys_name == "linux":
        return DevicePlatform.LINUX
    return DevicePlatform.UNKNOWN


def resolve_known_folders(host_platform: Optional[DevicePlatform] = None) -> Dict[str, str]:
    """Resolve standard user folders through OS conventions (no invented paths)."""
    plat = host_platform or detect_host_platform()
    home = Path.home()
    folders: Dict[str, str] = {"home": str(home)}

    if plat == DevicePlatform.WINDOWS:
        user_profile = Path(os.getenv("USERPROFILE", str(home)))
        onedrive = (
            os.getenv("OneDrive")
            or os.getenv("OneDriveConsumer")
            or os.getenv("OneDriveCommercial")
            or ""
        )
        # Prefer active OneDrive Desktop/Documents when Windows folder backup is enabled
        candidates = {
            "desktop": [Path(onedrive) / "Desktop" if onedrive else None, user_profile / "Desktop"],
            "documents": [Path(onedrive) / "Documents" if onedrive else None, user_profile / "Documents"],
            "downloads": [user_profile / "Downloads"],
            "pictures": [Path(onedrive) / "Pictures" if onedrive else None, user_profile / "Pictures"],
        }
        for key, paths in candidates.items():
            chosen = next((p for p in paths if p is not None and p.exists()), None)
            if chosen is None:
                chosen = user_profile / key.title()
            folders[key] = str(chosen)
    else:
        for key, folder_name in (
            ("desktop", "Desktop"),
            ("documents", "Documents"),
            ("downloads", "Downloads"),
            ("pictures", "Pictures"),
        ):
            folders[key] = str(home / folder_name)

    return folders


def build_platform_capabilities(plat: DevicePlatform) -> tuple[Dict[str, CapabilitySpec], List[str]]:
    """Return accurate capability specs and explicit platform limitations."""
    if plat == DevicePlatform.WINDOWS:
        caps = {
            "filesystem": CapabilitySpec("filesystem", True, notes="Approved folders & Windows Desktop/Documents."),
            "file_explorer": CapabilitySpec("file_explorer", True, notes="Open folder in Windows File Explorer."),
            "document_generation": CapabilitySpec("document_generation", True, notes="PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, HTML."),
            "project_creation": CapabilitySpec("project_creation", True, notes="Isolated software project scaffolding & testing."),
            "app_discovery": CapabilitySpec("app_discovery", True, notes="Detect installed CLI & desktop apps."),
            "app_install": CapabilitySpec("app_install", bool(shutil.which("winget")), requires_approval=True, notes="Controlled installs via Windows winget."),
            "app_launch": CapabilitySpec("app_launch", True, requires_approval=False, notes="Safe app launching."),
            "terminal_approved": CapabilitySpec("terminal_approved", True, requires_approval=True, notes="Allowlisted non-shell commands with timeout."),
            "browser_control": CapabilitySpec("browser_control", True, requires_approval=True, notes="Validated HTTP/HTTPS URL opening."),
            "mobile_saf": CapabilitySpec("mobile_saf", False, notes="Android only."),
            "ios_document_picker": CapabilitySpec("ios_document_picker", False, notes="iOS/iPadOS only."),
        }
        limits = [
            "Only operates inside user-approved directories; system directories are blocked.",
            "Browser-only sessions cannot bypass OS sandbox without this local backend or Electron.",
        ]
        return caps, limits

    if plat == DevicePlatform.MACOS:
        caps = {
            "filesystem": CapabilitySpec("filesystem", True, notes="Approved directories on macOS."),
            "finder": CapabilitySpec("finder", True, notes="Reveal in Finder where permitted."),
            "document_generation": CapabilitySpec("document_generation", True, notes="PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, HTML."),
            "project_creation": CapabilitySpec("project_creation", True, notes="Isolated project scaffolding & tests."),
            "app_discovery": CapabilitySpec("app_discovery", True, notes="Discover /Applications & PATH binaries."),
            "app_install": CapabilitySpec("app_install", bool(shutil.which("brew")), requires_approval=True, notes="Controlled installs via Homebrew."),
            "app_launch": CapabilitySpec("app_launch", True, notes="Launch via macOS `open -a`."),
            "terminal_approved": CapabilitySpec("terminal_approved", True, requires_approval=True, notes="Allowlisted commands with timeout."),
            "browser_control": CapabilitySpec("browser_control", True, requires_approval=True, notes="Validated URL opening."),
        }
        limits = [
            "macOS TCC privacy permissions (Desktop/Documents/Automation) must be granted by the user in System Settings.",
        ]
        return caps, limits

    if plat == DevicePlatform.LINUX:
        has_pm = any(shutil.which(pm) for pm in ("apt-get", "dnf", "pacman", "flatpak"))
        caps = {
            "filesystem": CapabilitySpec("filesystem", True, notes="Approved Linux directories."),
            "document_generation": CapabilitySpec("document_generation", True, notes="PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, HTML."),
            "project_creation": CapabilitySpec("project_creation", True, notes="Isolated project scaffolding & tests."),
            "app_discovery": CapabilitySpec("app_discovery", True, notes="PATH & desktop binary discovery."),
            "app_install": CapabilitySpec("app_install", has_pm, requires_approval=True, notes="OS package manager proposals (requires approval/sudo)."),
            "app_launch": CapabilitySpec("app_launch", True, notes="Non-shell app launch when display session exists."),
            "terminal_approved": CapabilitySpec("terminal_approved", True, requires_approval=True, notes="Allowlisted non-shell commands with timeout."),
            "browser_control": CapabilitySpec("browser_control", bool(shutil.which("xdg-open")), requires_approval=True, notes="Validated URL opening via xdg-open."),
        }
        limits = [
            "Windows-specific integrations (File Explorer, winget) are unavailable on Linux.",
            "Headless Linux containers cannot launch GUI desktop apps or open interactive browsers.",
        ]
        return caps, limits

    if plat == DevicePlatform.ANDROID:
        caps = {
            "filesystem": CapabilitySpec("filesystem", True, requires_companion=True, notes="User-selected folders via Android Storage Access Framework (SAF) only."),
            "document_generation": CapabilitySpec("document_generation", True, requires_companion=True, notes="Create & export via SAF ACTION_CREATE_DOCUMENT."),
            "share_sheet": CapabilitySpec("share_sheet", True, requires_companion=True, requires_approval=True, notes="Android Share Sheet intent."),
            "app_intents": CapabilitySpec("app_intents", True, requires_companion=True, requires_approval=True, notes="Explicit approved Android intents."),
            "app_install": CapabilitySpec("app_install", False, notes="Blocked: cannot bypass Google Play / Android package security."),
            "terminal_approved": CapabilitySpec("terminal_approved", False, notes="Not available on standard unrooted Android."),
        }
        limits = [
            "Requires the native JARVIS Android Companion App; a desktop browser cannot access Android files directly.",
            "Scoped storage restricts access exclusively to folders/files picked by the user via SAF.",
            "Must be tested on a real Android device or emulator before marking production-ready.",
        ]
        return caps, limits

    if plat in (DevicePlatform.IOS, DevicePlatform.IPADOS):
        caps = {
            "filesystem": CapabilitySpec("filesystem", True, requires_companion=True, notes="Files app via UIDocumentPickerViewController only."),
            "document_generation": CapabilitySpec("document_generation", True, requires_companion=True, notes="Export user-authorized documents to Files."),
            "share_sheet": CapabilitySpec("share_sheet", True, requires_companion=True, requires_approval=True, notes="iOS UIActivityViewController share sheet."),
            "shortcuts_intents": CapabilitySpec("shortcuts_intents", True, requires_companion=True, requires_approval=True, notes="Supported Apple App Intents & Shortcuts."),
            "app_install": CapabilitySpec("app_install", False, notes="Blocked: iOS App Store restrictions prevent programmatic installation."),
            "terminal_approved": CapabilitySpec("terminal_approved", False, notes="Unavailable under iOS/iPadOS sandboxing."),
        }
        limits = [
            "Requires the native JARVIS iOS/iPadOS Companion App; a web browser cannot access device files directly.",
            "Sandboxed to Files app security-scoped bookmarks approved by the user.",
            "Must be built and tested in Xcode on a real iPhone/iPad or Simulator before marking production-ready.",
        ]
        return caps, limits

    return {}, ["Unknown host platform."]


class DeviceDiscoveryService:
    """Maintains accurate inventory of the local host and explicitly paired devices."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._devices: Dict[str, DeviceInfo] = {}
        self.refresh_local_device()

    def refresh_local_device(self) -> DeviceInfo:
        plat = detect_host_platform()
        caps, limits = build_platform_capabilities(plat)
        device = DeviceInfo(
            device_id="local-host",
            name=f"{socket.gethostname()} (Local {plat.value.title()})",
            platform=plat,
            status=DeviceStatus.ONLINE,
            is_local=True,
            os_version=platform.platform(),
            known_folders=resolve_known_folders(plat),
            capabilities=caps,
            last_seen=time.time(),
            limitations=limits,
        )
        with self._lock:
            self._devices[device.device_id] = device
        return device

    def register_companion_device(
        self,
        *,
        device_id: str,
        name: str,
        plat: DevicePlatform,
        status: DeviceStatus = DeviceStatus.OFFLINE,
        os_version: str = "",
        companion_protocol: str = "jarvis-companion-v1",
    ) -> DeviceInfo:
        """Register a remote/mobile companion device (defaults to OFFLINE until verified)."""
        caps, limits = build_platform_capabilities(plat)
        info = DeviceInfo(
            device_id=device_id.strip(),
            name=name.strip(),
            platform=plat,
            status=status,
            is_local=False,
            os_version=os_version,
            capabilities=caps,
            last_seen=time.time(),
            companion_protocol=companion_protocol,
            limitations=limits,
        )
        with self._lock:
            self._devices[info.device_id] = info
        return info

    def update_device_status(self, device_id: str, status: DeviceStatus) -> Optional[DeviceInfo]:
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return None
            dev.status = status
            dev.last_seen = time.time()
            return dev

    def list_devices(self) -> List[DeviceInfo]:
        with self._lock:
            return list(self._devices.values())

    def get_device(self, device_id: str = "local-host") -> Optional[DeviceInfo]:
        with self._lock:
            return self._devices.get(device_id)


class DeviceCapabilityManager:
    """Checks whether a target device exists, is online, and supports a capability."""

    def __init__(self, discovery: Optional[DeviceDiscoveryService] = None) -> None:
        self.discovery = discovery or DeviceDiscoveryService()

    def get_local_device(self) -> DeviceInfo:
        return self.discovery.get_device("local-host") or self.discovery.refresh_local_device()

    def check_capability(self, device_id: str, capability_name: str) -> Dict[str, object]:
        dev = self.discovery.get_device(device_id)
        if dev is None:
            return {
                "ok": False,
                "reason": f"Device '{device_id}' is not registered or connected.",
                "device_status": DeviceStatus.UNAVAILABLE.value,
                "supported": False,
            }
        if dev.status != DeviceStatus.ONLINE:
            return {
                "ok": False,
                "reason": f"Device '{dev.name}' is currently {dev.status.value}. Connect and pair it first.",
                "device_status": dev.status.value,
                "supported": False,
            }
        spec = dev.capabilities.get(capability_name)
        if spec is None or not spec.supported:
            return {
                "ok": False,
                "reason": (
                    spec.notes
                    if spec is not None and spec.notes
                    else f"Capability '{capability_name}' is not supported on {dev.platform.value}."
                ),
                "device_status": dev.status.value,
                "supported": False,
            }
        return {
            "ok": True,
            "device_id": dev.device_id,
            "platform": dev.platform.value,
            "device_status": dev.status.value,
            "supported": True,
            "requires_companion": spec.requires_companion,
            "requires_approval": spec.requires_approval,
            "notes": spec.notes,
        }
