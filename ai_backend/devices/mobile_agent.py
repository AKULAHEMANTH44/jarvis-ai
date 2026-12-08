"""Phase 9F & 9G: Android and iOS/iPadOS Native Companion Integration Agent.

IMPORTANT: A desktop browser cannot directly access files on a phone or tablet.
This agent defines the real companion pairing contract and builds native action
payloads for:
- Android: Storage Access Framework (SAF), ACTION_CREATE_DOCUMENT, Share Sheet, Intents
- iOS / iPadOS: Files app UIDocumentPicker, Share Sheet (UIActivityViewController), App Intents

When no native companion device is actually paired and online, every dispatch
honestly fails with ``DEVICE_UNAVAILABLE`` — never pretending a device is connected.
"""

from __future__ import annotations

import secrets
import time
import uuid
from typing import Any, Dict, List, Optional

from ..runtime.base import LocalAIBackendError
from .capability_manager import DeviceCapabilityManager
from .models import DevicePlatform, DeviceStatus, PermissionAction
from .permission_manager import DevicePermissionManager

ANDROID_ACTIONS = frozenset({"SAF_OPEN_TREE", "SAF_CREATE_DOCUMENT", "SHARE_SHEET", "APP_INTENT"})
IOS_ACTIONS = frozenset({"FILES_DOCUMENT_PICKER", "FILES_EXPORT_DOCUMENT", "UIACTIVITY_SHARE", "SHORTCUT_INTENT"})


class DeviceUnavailableError(LocalAIBackendError):
    code = "DEVICE_UNAVAILABLE"
    status_code = 503


class MobileIntegrationAgent:
    """Manages native Android & iOS/iPadOS companion pairing and intent envelopes."""

    def __init__(
        self,
        capabilities: DeviceCapabilityManager,
        permissions: DevicePermissionManager,
    ) -> None:
        self.capabilities = capabilities
        self.permissions = permissions
        self._pairing_codes: Dict[str, Dict[str, Any]] = {}
        self._pending_envelopes: Dict[str, List[Dict[str, Any]]] = {}

    def create_pairing_challenge(self, platform_name: str, device_label: str) -> Dict[str, Any]:
        plat = DevicePlatform(platform_name.strip().lower())
        if plat not in (DevicePlatform.ANDROID, DevicePlatform.IOS, DevicePlatform.IPADOS):
            raise ValueError("Companion pairing supports only 'android', 'ios', or 'ipados'.")
        code = f"{secrets.randbelow(900000) + 100000}"
        challenge_id = f"pair-{uuid.uuid4().hex[:8]}"
        expires_at = time.time() + 180.0
        self._pairing_codes[challenge_id] = {
            "challenge_id": challenge_id,
            "code": code,
            "platform": plat.value,
            "device_label": device_label.strip() or f"JARVIS {plat.value.upper()}",
            "expires_at": expires_at,
        }
        return {
            "ok": True,
            "challenge_id": challenge_id,
            "pairing_code": code,
            "platform": plat.value,
            "expires_at": expires_at,
            "protocol": "jarvis-companion-v1",
            "note": (
                "Enter this pairing code inside the native JARVIS Companion App on your "
                f"{plat.value.upper()} device over your trusted local network."
            ),
        }

    def build_and_queue_action(
        self,
        *,
        device_id: str,
        action: str,
        payload: Dict[str, Any],
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        dev = self.capabilities.discovery.get_device(device_id)
        if dev is None or dev.status != DeviceStatus.ONLINE:
            status_label = dev.status.value if dev else DeviceStatus.UNAVAILABLE.value
            raise DeviceUnavailableError(
                f"Target mobile device '{device_id}' is {status_label}. "
                "Pair and connect the native JARVIS Companion App first; a web browser cannot directly access mobile files.",
                details={"device_id": device_id, "status": status_label},
            )

        act = action.strip().upper()
        if dev.platform == DevicePlatform.ANDROID and act not in ANDROID_ACTIONS:
            raise ValueError(f"Unsupported Android action '{act}'. Allowed: {', '.join(sorted(ANDROID_ACTIONS))}.")
        if dev.platform in (DevicePlatform.IOS, DevicePlatform.IPADOS) and act not in IOS_ACTIONS:
            raise ValueError(f"Unsupported iOS/iPadOS action '{act}'. Allowed: {', '.join(sorted(IOS_ACTIONS))}.")

        if act in ("SHARE_SHEET", "UIACTIVITY_SHARE"):
            self.permissions.require_or_consume_approval(
                PermissionAction.SHARE_FILE,
                f"{device_id}:{act}",
                f"Share file via {dev.platform.value} share sheet",
                approval_token=approval_token,
            )

        envelope = {
            "envelope_id": f"mob-{uuid.uuid4().hex[:10]}",
            "device_id": device_id,
            "platform": dev.platform.value,
            "action": act,
            "payload": dict(payload),
            "requires_user_os_picker": act in ("SAF_OPEN_TREE", "SAF_CREATE_DOCUMENT", "FILES_DOCUMENT_PICKER"),
            "status": "queued_for_companion",
            "created_at": time.time(),
        }
        self._pending_envelopes.setdefault(device_id, []).append(envelope)
        self.permissions.record_audit("mobile_action", f"{device_id}:{act}", "queued")
        return {"ok": True, "envelope": envelope}

    def get_queued_actions(self, device_id: str) -> List[Dict[str, Any]]:
        return list(self._pending_envelopes.get(device_id, []))
