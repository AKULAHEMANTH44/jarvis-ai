"""Security and permission manager for universal device operations.

Enforces:
- Approved workspace roots with canonical path resolution and symlink checks.
- Secret file exclusion (.env, private keys, credentials, etc.).
- Single-use cryptographic approval tokens for sensitive or destructive actions.
- Redacted audit logging of all allowed, pending, and denied operations.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..runtime.base import LocalAIBackendError
from ..security import redact_secrets
from .models import (
    APPROVAL_REQUIRED_ACTIONS,
    ApprovalRequest,
    AuditLogEntry,
    PermissionAction,
)

SECRET_FILENAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        "credentials.json",
        "secrets.json",
        "id_rsa",
        "id_ed25519",
        "id_dsa",
        "id_ecdsa",
        ".npmrc",
        ".pypirc",
        ".netrc",
    }
)

SECRET_EXTENSIONS = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".kdbx"})


class PermissionDeniedError(LocalAIBackendError):
    code = "PERMISSION_DENIED"
    status_code = 403


class ApprovalRequiredError(LocalAIBackendError):
    code = "APPROVAL_REQUIRED"
    status_code = 428


class PathViolationError(LocalAIBackendError):
    code = "PATH_VIOLATION"
    status_code = 403


def is_secret_path(path: Path) -> bool:
    """Return True if *path* looks like a private credential or secret file."""
    name_lower = path.name.lower()
    if name_lower in SECRET_FILENAMES:
        return True
    if name_lower.startswith(".env.") and name_lower not in (".env.example", ".env.template"):
        return True
    if path.suffix.lower() in SECRET_EXTENSIONS:
        return True
    return False


class DevicePermissionManager:
    """Centralized path confinement, approval token lifecycle, and audit log."""

    def __init__(
        self,
        approved_roots: Optional[Iterable[Path]] = None,
        *,
        audit_log_path: Optional[Path] = None,
        approval_ttl_sec: float = 300.0,
        max_audit_entries: int = 500,
        max_requests: int = 500,
    ) -> None:
        self._lock = threading.RLock()
        self._approved_roots: List[Path] = []
        self._requests: Dict[str, ApprovalRequest] = {}
        self._audit: List[AuditLogEntry] = []
        self._audit_log_path = audit_log_path
        self.approval_ttl_sec = max(30.0, approval_ttl_sec)
        self.max_audit_entries = max(50, max_audit_entries)
        self.max_requests = max(50, max_requests)

        if approved_roots:
            for root in approved_roots:
                self.add_approved_root(root)

    @staticmethod
    def _normalize_target(target: str) -> str:
        clean = redact_secrets((target or "").strip())
        if not clean:
            return ""
        slashed = clean.replace("\\", "/")
        while "//" in slashed:
            slashed = slashed.replace("//", "/")
        if len(slashed) > 1:
            slashed = slashed.rstrip("/")
        return os.path.normcase(slashed)

    def cleanup_expired_requests(self) -> int:
        """Expire stale pending/approved tokens and prune old terminal requests beyond max_requests."""
        now = time.time()
        changed = 0
        with self._lock:
            for req in self._requests.values():
                if req.status in ("pending", "approved") and now > req.expires_at:
                    req.status = "expired"
                    req.approval_token = None
                    changed += 1
            if len(self._requests) > self.max_requests:
                terminal = sorted(
                    (
                        r
                        for r in self._requests.values()
                        if r.status in ("consumed", "denied", "expired")
                    ),
                    key=lambda r: r.created_at,
                )
                overflow = len(self._requests) - self.max_requests
                for req in terminal[:overflow]:
                    self._requests.pop(req.request_id, None)
                    changed += 1
        return changed

    def add_approved_root(self, root: Path) -> Path:
        resolved = Path(root).expanduser().resolve()
        with self._lock:
            if resolved not in self._approved_roots:
                self._approved_roots.append(resolved)
        self.record_audit("root_approved", str(resolved), "allowed", "Workspace root added")
        return resolved

    def remove_approved_root(self, root: Path) -> bool:
        resolved = Path(root).expanduser().resolve()
        with self._lock:
            if resolved in self._approved_roots:
                self._approved_roots.remove(resolved)
                self.record_audit("root_removed", str(resolved), "allowed", "Workspace root removed")
                return True
        return False

    def get_approved_roots(self) -> List[Path]:
        with self._lock:
            return list(self._approved_roots)

    def resolve_and_check_path(
        self,
        raw_path: str | Path,
        *,
        allow_secret: bool = False,
        base_root: Optional[Path] = None,
    ) -> Path:
        """Resolve *raw_path* and verify it remains strictly within an approved root.

        Blocks null bytes, parent traversal escaping approved roots, external
        symlinks (both on existing files and ancestor directories), and secret
        files unless explicitly allowed.
        """
        raw_str = str(raw_path).strip()
        if not raw_str or "\x00" in raw_str:
            self.record_audit("path_check", "<empty>", "denied", "Empty or null-byte path")
            raise PathViolationError("Path must be non-empty and contain no null bytes.")

        candidate = Path(raw_str).expanduser()
        if not candidate.is_absolute():
            if base_root is not None:
                candidate = base_root / candidate
            else:
                roots = self.get_approved_roots()
                if not roots:
                    raise PathViolationError("No approved workspace roots are configured.")
                candidate = roots[0] / candidate

        # Detect symlink escapes on candidate or any existing ancestor.
        resolved = candidate.resolve()

        with self._lock:
            roots = list(self._approved_roots)

        if not roots:
            raise PathViolationError("No approved workspace roots are configured.")

        def _is_within(child: Path, parent: Path) -> bool:
            p_norm = os.path.normcase(str(parent)).rstrip("\\/")
            c_norm = os.path.normcase(str(child)).rstrip("\\/")
            return c_norm == p_norm or c_norm.startswith(p_norm + os.sep)

        inside_root = any(_is_within(resolved, root) for root in roots)

        if not inside_root:
            self.record_audit("path_check", redact_secrets(raw_str), "denied", "Outside approved roots")
            raise PathViolationError(
                f"Path '{raw_str}' is outside approved workspace roots.",
                details={"approved_roots": [str(r) for r in roots]},
            )

        # Also check whether an existing symlink component targets outside approved roots.
        probe = candidate
        for _ in range(64):
            if probe.is_symlink():
                link_target = probe.resolve()
                ok_link = any(_is_within(link_target, r) for r in roots)
                if not ok_link:
                    self.record_audit("path_check", redact_secrets(raw_str), "denied", "Symlink escape blocked")
                    raise PathViolationError(
                        f"Symlink '{probe}' resolves outside approved workspace roots."
                    )
            if probe.parent == probe:
                break
            probe = probe.parent

        if not allow_secret and is_secret_path(resolved):
            self.record_audit("path_check", str(resolved), "denied", "Secret file excluded")
            raise PermissionDeniedError(
                f"Access to sensitive/secret file '{resolved.name}' is blocked by security policy.",
                details={"filename": resolved.name},
            )

        return resolved

    def requires_approval(self, action: PermissionAction) -> bool:
        return action in APPROVAL_REQUIRED_ACTIONS

    def request_approval(
        self,
        action: PermissionAction,
        target: str,
        reason: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> ApprovalRequest:
        req = ApprovalRequest(
            request_id=f"apr-{uuid.uuid4().hex[:10]}",
            action=action,
            target=redact_secrets(target),
            reason=redact_secrets(reason),
            details=dict(details or {}),
            expires_at=time.time() + self.approval_ttl_sec,
        )
        with self._lock:
            self._requests[req.request_id] = req
            if len(self._requests) > self.max_requests:
                self.cleanup_expired_requests()
        self.record_audit(action.value, req.target, "pending_approval", req.reason)
        return req

    def approve_request(self, request_id: str) -> ApprovalRequest:
        with self._lock:
            req = self._requests.get(request_id)
            if req is None:
                raise PermissionDeniedError(f"Approval request '{request_id}' was not found.")
            if time.time() > req.expires_at:
                req.status = "expired"
                raise PermissionDeniedError(f"Approval request '{request_id}' has expired.")
            if req.status != "pending":
                raise PermissionDeniedError(
                    f"Approval request '{request_id}' cannot be approved from state '{req.status}'."
                )
            req.status = "approved"
            req.approval_token = f"tok_{secrets.token_urlsafe(24)}"
            req.decided_at = time.time()
        self.record_audit(req.action.value, req.target, "approved", f"Approved {request_id}")
        return req

    def deny_request(self, request_id: str, reason: str = "Denied by user") -> ApprovalRequest:
        with self._lock:
            req = self._requests.get(request_id)
            if req is None:
                raise PermissionDeniedError(f"Approval request '{request_id}' was not found.")
            req.status = "denied"
            req.approval_token = None
            req.decided_at = time.time()
        self.record_audit(req.action.value, req.target, "denied", redact_secrets(reason))
        return req

    def require_or_consume_approval(
        self,
        action: PermissionAction,
        target: str,
        reason: str,
        approval_token: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Consume a valid single-use approval token bound to action and target."""
        if not self.requires_approval(action):
            return

        if not approval_token:
            req = self.request_approval(action, target, reason, details=details)
            raise ApprovalRequiredError(
                f"Explicit user approval is required for '{action.value}' on '{target}'.",
                details={"approval_request": req.to_dict(include_token=False)},
            )

        now = time.time()
        norm_target = self._normalize_target(target)
        with self._lock:
            for req in self._requests.values():
                if (
                    req.status == "approved"
                    and req.approval_token
                    and hmac.compare_digest(req.approval_token, approval_token.strip())
                ):
                    if now > req.expires_at:
                        req.status = "expired"
                        req.approval_token = None
                        self.record_audit(action.value, target, "denied", "Expired approval token")
                        raise PermissionDeniedError("Approval token has expired. Request fresh approval.")
                    if req.action != action:
                        self.record_audit(action.value, target, "denied", "Approval action mismatch")
                        raise PermissionDeniedError(
                            f"Approval token was issued for '{req.action.value}', not '{action.value}'."
                        )
                    if self._normalize_target(req.target) != norm_target:
                        self.record_audit(
                            action.value,
                            target,
                            "denied",
                            f"Approval target mismatch (issued for '{req.target}')",
                        )
                        raise PermissionDeniedError(
                            f"Approval token target mismatch: token was issued for '{req.target}', not '{target}'."
                        )
                    # Single-use consumption
                    req.status = "consumed"
                    req.approval_token = None
                    self.record_audit(action.value, target, "authorized", f"Consumed {req.request_id}")
                    return

        self.record_audit(action.value, target, "denied", "Invalid or already-used approval token")
        raise PermissionDeniedError("Invalid, revoked, or already-consumed approval token.")

    def list_requests(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            items = []
            for req in sorted(self._requests.values(), key=lambda r: r.created_at, reverse=True):
                if req.status == "pending" and now > req.expires_at:
                    req.status = "expired"
                if status and req.status != status:
                    continue
                items.append(req.to_dict(include_token=False))
            return items

    def record_audit(
        self,
        action: str,
        target: str,
        outcome: str,
        reason: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> AuditLogEntry:
        entry = AuditLogEntry(
            timestamp=time.time(),
            action=action,
            target=redact_secrets(target),
            outcome=outcome,
            reason=redact_secrets(reason),
            details=dict(details or {}),
        )
        with self._lock:
            self._audit.append(entry)
            if len(self._audit) > self.max_audit_entries:
                self._audit = self._audit[-self.max_audit_entries :]
        if self._audit_log_path is not None:
            try:
                self._audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._audit_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
            except OSError:
                pass
        return entry

    def get_audit_log(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in reversed(self._audit[-max(1, limit) :])]
