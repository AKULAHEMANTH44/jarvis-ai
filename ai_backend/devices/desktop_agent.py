"""Phase 9E: Safe Application Installation, Desktop Control, and Browser Control Agents.

NEVER silently downloads or installs software.
NEVER runs shell=True or arbitrary commands.
Always requires explicit user approval tokens before installing packages,
closing applications, or opening external browser URLs.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ..runtime.base import LocalAIBackendError
from .capability_manager import detect_host_platform
from .models import DevicePlatform, PermissionAction
from .permission_manager import DevicePermissionManager


class DesktopControlError(LocalAIBackendError):
    code = "DESKTOP_CONTROL_ERROR"
    status_code = 400


@dataclass(frozen=True)
class TrustedSoftwareEntry:
    app_id: str
    display_name: str
    executables: tuple[str, ...]
    winget_id: Optional[str] = None
    brew_formula: Optional[str] = None
    apt_package: Optional[str] = None
    dependencies: tuple[str, ...] = ()
    official_source: str = ""


TRUSTED_SOFTWARE_CATALOG: Dict[str, TrustedSoftwareEntry] = {
    "vscode": TrustedSoftwareEntry(
        app_id="vscode",
        display_name="Visual Studio Code",
        executables=("code", "code.cmd"),
        winget_id="Microsoft.VisualStudioCode",
        brew_formula="visual-studio-code",
        apt_package="code",
        official_source="https://code.visualstudio.com/",
    ),
    "git": TrustedSoftwareEntry(
        app_id="git",
        display_name="Git",
        executables=("git",),
        winget_id="Git.Git",
        brew_formula="git",
        apt_package="git",
        official_source="https://git-scm.com/",
    ),
    "python": TrustedSoftwareEntry(
        app_id="python",
        display_name="Python 3",
        executables=("python3", "python"),
        winget_id="Python.Python.3.12",
        brew_formula="python@3.12",
        apt_package="python3",
        official_source="https://www.python.org/",
    ),
    "nodejs": TrustedSoftwareEntry(
        app_id="nodejs",
        display_name="Node.js LTS",
        executables=("node",),
        winget_id="OpenJS.NodeJS.LTS",
        brew_formula="node",
        apt_package="nodejs",
        dependencies=("npm",),
        official_source="https://nodejs.org/",
    ),
    "notepad": TrustedSoftwareEntry(
        app_id="notepad",
        display_name="Windows Notepad",
        executables=("notepad.exe", "notepad"),
        official_source="Built-in Windows application",
    ),
    "calculator": TrustedSoftwareEntry(
        app_id="calculator",
        display_name="Calculator",
        executables=("calc.exe", "gnome-calculator"),
        official_source="Built-in OS application",
    ),
    "vlc": TrustedSoftwareEntry(
        app_id="vlc",
        display_name="VLC Media Player",
        executables=("vlc",),
        winget_id="VideoLAN.VLC",
        brew_formula="vlc",
        apt_package="vlc",
        official_source="https://www.videolan.org/vlc/",
    ),
    "firefox": TrustedSoftwareEntry(
        app_id="firefox",
        display_name="Mozilla Firefox",
        executables=("firefox",),
        winget_id="Mozilla.Firefox",
        brew_formula="firefox",
        apt_package="firefox",
        official_source="https://www.mozilla.org/firefox/",
    ),
}


class DesktopControlAgent:
    """Discovers installed software and proposes/runs approval-gated OS actions."""

    def __init__(self, permissions: DevicePermissionManager) -> None:
        self.permissions = permissions
        self.platform = detect_host_platform()

    def discover_applications(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        for entry in TRUSTED_SOFTWARE_CATALOG.values():
            found_path: Optional[str] = None
            for exe in entry.executables:
                hit = shutil.which(exe)
                if hit:
                    found_path = hit
                    break
            results.append(
                {
                    "app_id": entry.app_id,
                    "display_name": entry.display_name,
                    "installed": found_path is not None,
                    "executable_path": found_path,
                    "official_source": entry.official_source,
                    "dependencies": list(entry.dependencies),
                }
            )
        return results

    def propose_installation(self, app_id: str) -> Dict[str, Any]:
        key = app_id.strip().lower()
        entry = TRUSTED_SOFTWARE_CATALOG.get(key)
        if entry is None:
            raise DesktopControlError(
                f"Application '{app_id}' is not in the trusted package catalog. "
                f"Supported: {', '.join(sorted(TRUSTED_SOFTWARE_CATALOG.keys()))}."
            )

        package_manager: Optional[str] = None
        argv: Optional[List[str]] = None
        if self.platform == DevicePlatform.WINDOWS and entry.winget_id:
            if shutil.which("winget"):
                package_manager = "winget"
                argv = [
                    "winget",
                    "install",
                    "--id",
                    entry.winget_id,
                    "--exact",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ]
        elif self.platform == DevicePlatform.MACOS and entry.brew_formula:
            if shutil.which("brew"):
                package_manager = "brew"
                argv = ["brew", "install", entry.brew_formula]
        elif self.platform == DevicePlatform.LINUX and entry.apt_package:
            if shutil.which("apt-get"):
                package_manager = "apt-get"
                argv = ["apt-get", "install", "-y", entry.apt_package]

        return {
            "ok": True,
            "app_id": entry.app_id,
            "display_name": entry.display_name,
            "platform": self.platform.value,
            "official_source": entry.official_source,
            "dependencies": list(entry.dependencies),
            "package_manager": package_manager,
            "proposed_command": argv,
            "available_for_automated_install": argv is not None,
            "requires_approval": True,
            "note": (
                "Explicit user approval is required before executing this installation."
                if argv
                else f"No supported OS package manager found for {entry.display_name} on {self.platform.value}. Install from official source: {entry.official_source}"
            ),
        }

    def install_application(
        self,
        app_id: str,
        *,
        approval_token: Optional[str] = None,
        timeout_sec: float = 180.0,
    ) -> Dict[str, Any]:
        proposal = self.propose_installation(app_id)
        argv = proposal["proposed_command"]
        if not argv:
            raise DesktopControlError(proposal["note"])

        self.permissions.require_or_consume_approval(
            PermissionAction.INSTALL_SOFTWARE,
            proposal["display_name"],
            f"Install {proposal['display_name']} via {proposal['package_manager']}",
            approval_token=approval_token,
            details={"command": argv, "official_source": proposal["official_source"]},
        )

        try:
            proc = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=max(10.0, min(600.0, timeout_sec)),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.permissions.record_audit("install_software", app_id, "failed", str(exc))
            raise DesktopControlError(f"Installation failed: {exc}") from exc

        installed_after = any(
            shutil.which(exe) for exe in TRUSTED_SOFTWARE_CATALOG[app_id.strip().lower()].executables
        )
        ok = proc.returncode == 0
        self.permissions.record_audit("install_software", app_id, "success" if ok else "failed", f"rc={proc.returncode}")
        return {
            "ok": ok,
            "app_id": app_id,
            "exit_code": proc.returncode,
            "verified_installed": installed_after,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        }

    def launch_application(self, app_id: str) -> Dict[str, Any]:
        key = app_id.strip().lower()
        entry = TRUSTED_SOFTWARE_CATALOG.get(key)
        if entry is None:
            raise DesktopControlError(f"Application '{app_id}' is not in the allowlisted application catalog.")
        exe_path = next((shutil.which(e) for e in entry.executables if shutil.which(e)), None)
        if not exe_path:
            raise DesktopControlError(
                f"Application '{entry.display_name}' is not installed on this device."
            )
        try:
            proc = subprocess.Popen([exe_path], shell=False)
        except OSError as exc:
            raise DesktopControlError(f"Failed to launch '{entry.display_name}': {exc}") from exc
        self.permissions.record_audit("app_launch", entry.display_name, "success", f"pid={proc.pid}")
        return {"ok": True, "app_id": key, "display_name": entry.display_name, "pid": proc.pid, "path": exe_path}


class BrowserControlAgent:
    """Validates and opens HTTP/HTTPS URLs only after explicit approval."""

    def __init__(self, permissions: DevicePermissionManager) -> None:
        self.permissions = permissions
        self.platform = detect_host_platform()

    @staticmethod
    def validate_url(url: str) -> str:
        cleaned = (url or "").strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise DesktopControlError(
                "Only valid http:// or https:// URLs are permitted (file:, javascript:, and data: schemes are blocked)."
            )
        return cleaned

    def propose_open_url(self, url: str) -> Dict[str, Any]:
        safe_url = self.validate_url(url)
        return {
            "ok": True,
            "url": safe_url,
            "platform": self.platform.value,
            "requires_approval": True,
            "action": PermissionAction.EXTERNAL_NETWORK.value,
        }

    def open_url(self, url: str, *, approval_token: Optional[str] = None) -> Dict[str, Any]:
        safe_url = self.validate_url(url)
        self.permissions.require_or_consume_approval(
            PermissionAction.EXTERNAL_NETWORK,
            safe_url,
            f"Open external URL in system browser: {safe_url}",
            approval_token=approval_token,
        )
        if self.platform == DevicePlatform.WINDOWS:
            startfile = getattr(__import__("os"), "startfile", None)
            if callable(startfile):
                startfile(safe_url)
                self.permissions.record_audit("external_network", safe_url, "success")
                return {"ok": True, "opened_url": safe_url, "platform": self.platform.value}
            raise DesktopControlError("Windows ShellExecute (os.startfile) is unavailable in this environment.")
        elif self.platform == DevicePlatform.MACOS:
            opener = shutil.which("open")
            argv = [opener, safe_url] if opener else None
        else:
            opener = shutil.which("xdg-open")
            argv = [opener, safe_url] if opener else None

        if not argv:
            raise DesktopControlError(f"No interactive browser opener available on {self.platform.value}.")

        subprocess.Popen(argv, shell=False)
        self.permissions.record_audit("external_network", safe_url, "success")
        return {"ok": True, "opened_url": safe_url, "platform": self.platform.value}
