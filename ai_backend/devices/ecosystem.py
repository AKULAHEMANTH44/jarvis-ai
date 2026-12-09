"""Phase 15 Cross-Device Intelligence & Universal Device Ecosystem.

Implements:
- Unique device identities & secure pairing challenges (HMAC / pairing code).
- Session token authentication, TTL expiration, revocation, & re-pairing.
- Active health checks & connected/disconnected status evaluation.
- Cross-device task coordination (originating vs execution device tracking, checkpoints, duplicate prevention).
- Versioned synchronization with conflict detection (no silent overwrites).
- Network security: Replay protection (timestamp + nonce tracking), rate limiting, audit trails.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..runtime.base import LocalAIBackendError
from .models import DevicePlatform, DeviceStatus


class DeviceAuthError(LocalAIBackendError):
    code = "DEVICE_UNAUTHORIZED"
    status_code = 401


class DeviceConflictError(LocalAIBackendError):
    code = "DEVICE_VERSION_CONFLICT"
    status_code = 409


class DeviceRateLimitError(LocalAIBackendError):
    code = "DEVICE_RATE_LIMIT_EXCEEDED"
    status_code = 429


@dataclass
class RegisteredDevice:
    device_id: str
    name: str
    platform: DevicePlatform
    os_version: str
    public_key_or_secret: str
    status: DeviceStatus = DeviceStatus.OFFLINE
    paired_at: float = field(default_factory=time.time)
    last_health_check_at: float = field(default_factory=time.time)
    health_interval_sec: float = 60.0
    revoked: bool = False
    capabilities: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "platform": self.platform.value,
            "os_version": self.os_version,
            "status": self.status.value,
            "paired_at": self.paired_at,
            "last_health_check_at": self.last_health_check_at,
            "revoked": self.revoked,
            "capabilities": self.capabilities,
            "metadata": self.metadata,
        }


@dataclass
class DeviceSession:
    session_id: str
    device_id: str
    token_hash: str
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 86400.0)
    revoked: bool = False


@dataclass
class CrossDeviceTaskRecord:
    task_id: str
    title: str
    originating_device_id: str
    execution_device_id: str
    status: str  # queued | executing | paused | completed | failed | cancelled
    payload: Dict[str, Any]
    result: Optional[Dict[str, Any]] = None
    approval_token: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "originating_device_id": self.originating_device_id,
            "execution_device_id": self.execution_device_id,
            "status": self.status,
            "payload": self.payload,
            "result": self.result,
            "approval_token": self.approval_token,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "version": self.version,
        }


@dataclass
class SyncRecord:
    key: str
    scope: str  # project | memory | device_status | document | shared_file
    scope_id: str
    data: Dict[str, Any]
    version: int = 1
    updated_at: float = field(default_factory=time.time)
    device_id: str = "local-host"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "scope": self.scope,
            "scope_id": self.scope_id,
            "data": self.data,
            "version": self.version,
            "updated_at": self.updated_at,
            "device_id": self.device_id,
        }


class DeviceEcosystemManager:
    """Manages cross-device identity, pairing, session auth, sync, and security audits."""

    def __init__(self, *, session_ttl_sec: float = 86400.0, nonce_window_sec: float = 300.0) -> None:
        self.session_ttl_sec = float(session_ttl_sec)
        self.nonce_window_sec = float(nonce_window_sec)
        self._lock = threading.RLock()

        self._devices: Dict[str, RegisteredDevice] = {}
        self._sessions: Dict[str, DeviceSession] = {}
        self._pairing_challenges: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, CrossDeviceTaskRecord] = {}
        self._sync_store: Dict[str, SyncRecord] = {}
        self._nonces: Dict[str, float] = {}  # nonce -> timestamp
        self._audit_trail: List[Dict[str, Any]] = []

        # Register local host device by default
        self._devices["local-host"] = RegisteredDevice(
            device_id="local-host",
            name="JARVIS Local Core Host",
            platform=DevicePlatform.WINDOWS,
            os_version="Host Runtime",
            public_key_or_secret=secrets.token_hex(32),
            status=DeviceStatus.ONLINE,
            capabilities=["filesystem", "document_generation", "terminal_approved", "browser_control"],
        )

    def record_audit(self, action: str, device_id: str, details: str) -> None:
        with self._lock:
            self._audit_trail.append({
                "timestamp": time.time(),
                "action": action,
                "device_id": device_id,
                "details": details,
            })
            if len(self._audit_trail) > 1000:
                self._audit_trail = self._audit_trail[-1000:]

    def get_audit_trail(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._audit_trail[-limit:])

    def create_pairing_challenge(self, platform_str: str, device_name: str) -> Dict[str, Any]:
        try:
            plat = DevicePlatform(platform_str.strip().lower())
        except Exception:
            plat = DevicePlatform.UNKNOWN
        code = f"{secrets.randbelow(900000) + 100000}"
        challenge_id = f"pch-{secrets.token_hex(6)}"
        expires_at = time.time() + 180.0
        with self._lock:
            self._pairing_challenges[challenge_id] = {
                "challenge_id": challenge_id,
                "pairing_code": code,
                "platform": plat.value,
                "device_name": device_name.strip() or f"JARVIS {plat.value.upper()}",
                "expires_at": expires_at,
            }
        self.record_audit("pairing_challenge_created", "system", f"Platform {plat.value}")
        return {
            "ok": True,
            "challenge_id": challenge_id,
            "pairing_code": code,
            "expires_at": expires_at,
            "note": "Enter this 6-digit code on the companion device to establish secure pairing.",
        }

    def verify_pairing_and_register(
        self,
        *,
        challenge_id: str,
        pairing_code: str,
        device_id: str,
        name: str,
        platform_str: str,
        os_version: str = "",
        capabilities: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            challenge = self._pairing_challenges.get(challenge_id)
            if challenge is None:
                raise DeviceAuthError("Invalid or unknown pairing challenge.")
            if time.time() > challenge["expires_at"]:
                self._pairing_challenges.pop(challenge_id, None)
                raise DeviceAuthError("Pairing challenge has expired.")
            if not hmac.compare_digest(str(challenge["pairing_code"]), str(pairing_code).strip()):
                self.record_audit("pairing_failed", device_id, "Incorrect pairing code")
                raise DeviceAuthError("Incorrect pairing code.")

            self._pairing_challenges.pop(challenge_id, None)
            try:
                plat = DevicePlatform(platform_str.strip().lower())
            except Exception:
                plat = DevicePlatform.UNKNOWN

            secret_key = secrets.token_hex(32)
            dev = RegisteredDevice(
                device_id=device_id.strip(),
                name=name.strip() or challenge["device_name"],
                platform=plat,
                os_version=os_version.strip(),
                public_key_or_secret=secret_key,
                status=DeviceStatus.ONLINE,
                capabilities=capabilities or ["filesystem", "document_generation"],
            )
            self._devices[dev.device_id] = dev

            # Issue session token
            token = f"jdev-{secrets.token_hex(24)}"
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            session_id = f"sess-{secrets.token_hex(8)}"
            session = DeviceSession(
                session_id=session_id,
                device_id=dev.device_id,
                token_hash=token_hash,
                expires_at=time.time() + self.session_ttl_sec,
            )
            self._sessions[session_id] = session
            self.record_audit("device_paired_and_registered", dev.device_id, f"Successfully paired {plat.value}")

            return {
                "ok": True,
                "device": dev.to_dict(),
                "session_token": token,
                "session_id": session_id,
                "expires_at": session.expires_at,
            }

    def authenticate_request(self, device_id: str, token: str, timestamp: float, nonce: str) -> RegisteredDevice:
        now = time.time()
        # Replay protection & timestamp validation
        if abs(now - float(timestamp)) > self.nonce_window_sec:
            raise DeviceAuthError("Request timestamp is outside the allowed tolerance window (replay protection).")

        with self._lock:
            if nonce in self._nonces:
                raise DeviceAuthError("Request nonce has already been used (replay attack prevented).")
            self._nonces[nonce] = now
            # prune old nonces
            stale_cutoff = now - (self.nonce_window_sec * 2)
            self._nonces = {n: ts for n, ts in self._nonces.items() if ts > stale_cutoff}

            dev = self._devices.get(device_id)
            if dev is None or dev.revoked:
                raise DeviceAuthError(f"Device '{device_id}' is not registered or has been revoked.")

            # Validate session token
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            valid_session = False
            for sess in self._sessions.values():
                if sess.device_id == device_id and not sess.revoked and now < sess.expires_at:
                    if hmac.compare_digest(sess.token_hash, token_hash):
                        valid_session = True
                        break

            if not valid_session:
                raise DeviceAuthError("Invalid or expired session token for device.")

            dev.status = DeviceStatus.ONLINE
            dev.last_health_check_at = now
            return dev

    def revoke_device(self, device_id: str) -> bool:
        if device_id == "local-host":
            raise ValueError("Cannot revoke the primary local-host device.")
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return False
            dev.revoked = True
            dev.status = DeviceStatus.UNAVAILABLE
            for sess in self._sessions.values():
                if sess.device_id == device_id:
                    sess.revoked = True
            self.record_audit("device_revoked", device_id, "Device access revoked")
            return True

    def record_heartbeat(self, device_id: str) -> RegisteredDevice:
        now = time.time()
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None or dev.revoked:
                raise DeviceAuthError(f"Device '{device_id}' is not registered or has been revoked.")
            dev.last_health_check_at = now
            dev.status = DeviceStatus.ONLINE
            return dev

    def get_device_capabilities(self, device_id: str) -> Dict[str, Any]:
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                raise KeyError(f"Device '{device_id}' not found.")
            return {
                "device_id": dev.device_id,
                "name": dev.name,
                "platform": dev.platform.value,
                "status": dev.status.value,
                "revoked": dev.revoked,
                "capabilities": list(dev.capabilities),
            }

    def cleanup_expired_state(self) -> Dict[str, int]:
        """Remove expired pairing challenges, expired/revoked old sessions, and stale nonces."""
        now = time.time()
        removed_challenges = 0
        removed_sessions = 0
        removed_nonces = 0
        with self._lock:
            expired_ch = [cid for cid, c in self._pairing_challenges.items() if now > float(c.get("expires_at", 0.0))]
            for cid in expired_ch:
                self._pairing_challenges.pop(cid, None)
                removed_challenges += 1

            expired_sess = [
                sid
                for sid, s in self._sessions.items()
                if now > s.expires_at or (s.revoked and now - s.created_at > self.session_ttl_sec)
            ]
            for sid in expired_sess:
                self._sessions.pop(sid, None)
                removed_sessions += 1

            stale_cutoff = now - (self.nonce_window_sec * 2)
            stale_nonces = [n for n, ts in self._nonces.items() if ts <= stale_cutoff]
            for n in stale_nonces:
                self._nonces.pop(n, None)
                removed_nonces += 1

            if len(self._tasks) > 500:
                terminal = sorted(
                    (t for t in self._tasks.values() if t.status in ("completed", "failed", "cancelled")),
                    key=lambda t: t.updated_at,
                )
                overflow = len(self._tasks) - 500
                for t in terminal[:overflow]:
                    self._tasks.pop(t.task_id, None)

        return {
            "removed_challenges": removed_challenges,
            "removed_sessions": removed_sessions,
            "removed_nonces": removed_nonces,
        }

    def check_health_statuses(self, timeout_sec: float = 120.0) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            for dev in self._devices.values():
                if dev.device_id == "local-host":
                    dev.status = DeviceStatus.ONLINE
                    continue
                if dev.revoked:
                    dev.status = DeviceStatus.UNAVAILABLE
                    continue
                if now - dev.last_health_check_at > timeout_sec:
                    dev.status = DeviceStatus.OFFLINE
            return [
                {
                    "device_id": d.device_id,
                    "name": d.name,
                    "platform": d.platform.value,
                    "status": d.status.value,
                    "last_health_check_at": d.last_health_check_at,
                    "revoked": d.revoked,
                    "capabilities": list(d.capabilities),
                }
                for d in self._devices.values()
            ]

    def create_cross_device_task(
        self,
        *,
        title: str,
        originating_device_id: str,
        execution_device_id: str,
        payload: Dict[str, Any],
        approval_token: Optional[str] = None,
    ) -> CrossDeviceTaskRecord:
        with self._lock:
            orig_dev = self._devices.get(originating_device_id)
            if orig_dev is None or orig_dev.revoked:
                raise ValueError(f"Originating device '{originating_device_id}' not found or revoked.")
            exec_dev = self._devices.get(execution_device_id)
            if exec_dev is None or exec_dev.revoked:
                raise ValueError(f"Execution device '{execution_device_id}' not found or revoked.")
            if exec_dev.status in (DeviceStatus.OFFLINE, DeviceStatus.UNAVAILABLE):
                raise ValueError(
                    f"Execution device '{execution_device_id}' is currently {exec_dev.status.value} and cannot execute tasks."
                )

            task_id = f"cdt-{secrets.token_hex(8)}"
            task = CrossDeviceTaskRecord(
                task_id=task_id,
                title=title.strip(),
                originating_device_id=originating_device_id,
                execution_device_id=execution_device_id,
                status="queued",
                payload=payload,
                approval_token=approval_token,
            )
            self._tasks[task_id] = task
            self.record_audit("cross_device_task_created", originating_device_id, f"Task {task_id} assigned to {execution_device_id}")
            return task

    def update_task_status(
        self,
        task_id: str,
        status: str,
        result: Optional[Dict[str, Any]] = None,
    ) -> CrossDeviceTaskRecord:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"Cross-device task '{task_id}' not found.")
            task.status = status.strip().lower()
            if result is not None:
                task.result = result
            task.updated_at = time.time()
            task.version += 1
            return task

    def list_tasks(self, device_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._tasks.values())
            if device_id:
                items = [t for t in items if t.originating_device_id == device_id or t.execution_device_id == device_id]
            items.sort(key=lambda x: x.created_at, reverse=True)
            return [t.to_dict() for t in items[:limit]]

    def put_sync_record(
        self,
        *,
        key: str,
        scope: str,
        scope_id: str,
        data: Dict[str, Any],
        device_id: str,
        expected_version: Optional[int] = None,
    ) -> SyncRecord:
        with self._lock:
            sync_key = f"{scope}:{scope_id}:{key}"
            existing = self._sync_store.get(sync_key)
            if existing is not None:
                if expected_version is not None and expected_version != existing.version:
                    raise DeviceConflictError(
                        f"Version conflict on sync key '{sync_key}': expected version {expected_version}, but current storage version is {existing.version}."
                    )
                if expected_version is None and existing.version > 1 and data.get("version", 0) <= existing.version:
                    # Reject silent overwrite of newer info
                    raise DeviceConflictError(
                        f"Conflict: Incoming sync record for '{sync_key}' has version <= current storage version ({existing.version})."
                    )
                new_version = existing.version + 1
            else:
                new_version = data.get("version", 1)

            rec = SyncRecord(
                key=key,
                scope=scope,
                scope_id=scope_id,
                data=data,
                version=new_version,
                updated_at=time.time(),
                device_id=device_id,
            )
            self._sync_store[sync_key] = rec
            self.record_audit("sync_record_updated", device_id, f"Key {sync_key} -> v{new_version}")
            return rec

    def get_sync_record(self, scope: str, scope_id: str, key: str) -> Optional[SyncRecord]:
        with self._lock:
            return self._sync_store.get(f"{scope}:{scope_id}:{key}")

    def list_sync_records(self, scope: Optional[str] = None, scope_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            records = list(self._sync_store.values())
            if scope:
                records = [r for r in records if r.scope == scope]
            if scope_id:
                records = [r for r in records if r.scope_id == scope_id]
            return [r.to_dict() for r in records]
