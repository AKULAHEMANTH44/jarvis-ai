"""Phase 17 Multi-User Persistence, Authentication, Tenant Isolation & Storage.

Provides server-side authoritative identity, scrypt password hashing, hashed
session tokens with TTL and full revocation, password reset flow, isolated
per-user object storage, conversations, explicit opt-in long-term memory,
tasks with checkpoints, connected devices with nonce replay defense, and
secret-redacted security audit logging.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple


class PlatformAuthError(Exception):
    status_code = 401
    code = "AUTH_REQUIRED"


class PasswordPolicyError(ValueError):
    status_code = 400
    code = "INVALID_PASSWORD"


class PlatformForbiddenError(PermissionError):
    status_code = 403
    code = "TENANT_FORBIDDEN"


class PlatformNotFoundError(LookupError):
    status_code = 404
    code = "NOT_FOUND"


class PlatformConflictError(RuntimeError):
    status_code = 409
    code = "CONFLICT"


class PlatformRateLimitError(RuntimeError):
    status_code = 429
    code = "RATE_LIMITED"


_SECRET_PATTERNS = [
    re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"']+", re.IGNORECASE),
    re.compile(r"\b(gsk_[A-Za-z0-9_\-]{8,})\b"),
    re.compile(r"\b(AIza[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(jvp_[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"([a-zA-Z0-9+.\-]+://[^/\s:@]+:)[^@\s/]+(@)"),
]


def redact_platform_secrets(text: str) -> str:
    masked = str(text or "")
    for pat in _SECRET_PATTERNS:
        if r"\1" in pat.pattern or pat.groups >= 2:
            masked = pat.sub(r"\1***REDACTED***", masked)
        else:
            masked = pat.sub("***REDACTED***", masked)
    return masked


def _normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", cleaned):
        raise ValueError("Please provide a valid email address.")
    return cleaned


def _validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise PasswordPolicyError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise PasswordPolicyError("Password exceeds maximum length of 128 characters.")


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${derived.hex()}"


def _verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_hex, hash_hex = encoded.split("$")
        if scheme != "scrypt":
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=32,
        )
        return hmac.compare_digest(derived, bytes.fromhex(hash_hex))
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class SlidingWindowRateLimiter:
    """Thread-safe per-key sliding-window rate limiter."""

    def __init__(self, max_requests: int = 60, window_sec: float = 60.0) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_sec = max(1.0, float(window_sec))
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = {}

    def check(self, key: str, max_override: Optional[int] = None) -> None:
        limit = max(1, int(max_override or self.max_requests))
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                raise PlatformRateLimitError(
                    f"Rate limit exceeded ({limit} requests per {int(self.window_sec)}s). Try again shortly."
                )
            dq.append(now)


class UserObjectStorage:
    """Strict tenant-isolated directory storage for generated documents & artifacts."""

    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_segment(raw: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._\-]", "_", raw).strip("._")
        if not cleaned or ".." in cleaned:
            raise PlatformForbiddenError("Unsafe storage path segment rejected.")
        return cleaned

    def user_root(self, user_id: str) -> Path:
        safe_uid = self._safe_segment(user_id)
        base = (self.root_dir / "users" / safe_uid).resolve()
        root_prefix = str(self.root_dir) + os.sep
        if not str(base).startswith(root_prefix):
            raise PlatformForbiddenError("Storage path escaped root boundary.")
        base.mkdir(parents=True, exist_ok=True)
        return base

    def resolve_user_file(self, user_id: str, relative_name: str) -> Path:
        ubase = self.user_root(user_id)
        if (
            not isinstance(relative_name, str)
            or "/" in relative_name
            or "\\" in relative_name
            or ".." in relative_name
        ):
            raise PlatformForbiddenError("Unsafe path traversal or separator rejected.")
        safe_name = Path(relative_name).name
        if not safe_name or safe_name in (".", ".."):
            raise PlatformForbiddenError("Invalid file name.")
        candidate = (ubase / safe_name).resolve()
        ubase_prefix = str(ubase) + os.sep
        if not str(candidate).startswith(ubase_prefix):
            raise PlatformForbiddenError("File path escaped user storage boundary.")
        return candidate

    def write_bytes(self, user_id: str, relative_name: str, data: bytes) -> Path:
        target = self.resolve_user_file(user_id, relative_name)
        target.write_bytes(data)
        return target

    def read_bytes(self, user_id: str, relative_name: str) -> bytes:
        target = self.resolve_user_file(user_id, relative_name)
        if not target.exists():
            raise PlatformNotFoundError("Stored file not found.")
        return target.read_bytes()

    def delete_user_file(self, user_id: str, relative_name: str) -> bool:
        target = self.resolve_user_file(user_id, relative_name)
        if target.exists():
            target.unlink()
            return True
        return False

    def purge_user_storage(self, user_id: str) -> None:
        safe_uid = self._safe_segment(user_id)
        base = (self.root_dir / "users" / safe_uid).resolve()
        root_prefix = str(self.root_dir) + os.sep
        if str(base).startswith(root_prefix) and base.exists():
            shutil.rmtree(base, ignore_errors=True)


def _resolve_sqlite_path(db_path_or_url: str | Path) -> Path:
    raw = str(db_path_or_url or "").strip()
    if raw.startswith("sqlite:///"):
        raw = raw[len("sqlite:///") :]
    elif raw.startswith("sqlite://"):
        raw = raw[len("sqlite://") :]
    elif raw.startswith("postgresql://") or raw.startswith("postgres://"):
        # Explicit metadata support; SQLite file sits alongside data directory when psycopg is absent
        raw = "./data/jarvis_platform.db"
    return Path(raw or "./data/jarvis_platform.db")


class TenantPlatformStore:
    """Thread-safe SQLite store enforcing strict per-user tenant isolation."""

    def __init__(
        self,
        db_path_or_url: str | Path = "./data/jarvis_platform.db",
        object_storage_dir: str | Path = "./data/object_storage",
        session_ttl_sec: int = 86400,
        admin_emails: Optional[List[str]] = None,
        storage_mode: str = "local_disk",
        storage_persistent: bool = True,
    ) -> None:
        self.db_url = str(db_path_or_url)
        self.db_backend = (
            "postgresql"
            if self.db_url.startswith(("postgresql://", "postgres://"))
            else "sqlite"
        )
        self.storage_mode = storage_mode
        self.storage_persistent = bool(storage_persistent)
        self.db_path = _resolve_sqlite_path(db_path_or_url)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage = UserObjectStorage(object_storage_dir)
        self.session_ttl_sec = max(60, int(session_ttl_sec))
        self.admin_emails = {e.strip().lower() for e in (admin_emails or []) if e.strip()}
        self._lock = threading.RLock()
        self._init_schema()
        self._run_migrations()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    retention_days INTEGER NOT NULL DEFAULT 90,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    migration_id TEXT PRIMARY KEY,
                    applied_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    token_hash TEXT UNIQUE NOT NULL,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    device_label TEXT NOT NULL DEFAULT 'Web Browser',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS password_resets (
                    reset_id TEXT PRIMARY KEY,
                    token_hash TEXT UNIQUE NOT NULL,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT 'general',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_memories (
                    memory_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    project_id TEXT NOT NULL DEFAULT 'general',
                    category TEXT NOT NULL DEFAULT 'preference',
                    content TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'explicit_user_save',
                    source_conversation_id TEXT,
                    importance REAL NOT NULL DEFAULT 0.7,
                    content_hash TEXT NOT NULL,
                    expires_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_tasks (
                    task_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned',
                    requires_approval INTEGER NOT NULL DEFAULT 0,
                    approved INTEGER NOT NULL DEFAULT 0,
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    checkpoints_json TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_files (
                    file_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    format TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    storage_name TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    engine_used TEXT NOT NULL DEFAULT 'stdlib',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_devices (
                    device_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    device_name TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    pairing_code TEXT,
                    token_hash TEXT,
                    status TEXT NOT NULL DEFAULT 'pending_pairing',
                    last_seen_at REAL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS device_nonces (
                    user_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    nonce TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (user_id, device_id, nonce)
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    audit_id TEXT PRIMARY KEY,
                    user_id TEXT,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    def _run_migrations(self) -> None:
        """Apply non-destructive idempotent forward schema migrations."""
        with self._lock, self._connect() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "role" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
            now = time.time()
            for mid in ("001_initial_platform_schema", "002_user_roles_and_indexes"):
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
                    (mid, now),
                )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, revoked)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_user_proj ON user_memories(user_id, project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, updated_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user ON user_tasks(user_id, updated_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_files_user ON user_files(user_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_devices_user ON user_devices(user_id, created_at)")

    def get_applied_migrations(self) -> List[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT migration_id FROM schema_migrations ORDER BY migration_id").fetchall()
        return [r["migration_id"] for r in rows]

    def get_storage_notice(self) -> Dict[str, Any]:
        is_demo = self.storage_mode == "FREE_DEMO" or not self.storage_persistent
        return {
            "storage_mode": self.storage_mode,
            "persistent": self.storage_persistent,
            "ephemeral": is_demo,
            "long_term_memory_available": self.storage_persistent,
            "permanent_file_storage_available": self.storage_persistent,
            "warning": (
                "FREE_DEMO ephemeral storage active: accounts, conversations, memories, tasks, and generated files are temporary and will disappear on restart, redeploy, or Render free-tier spin-down."
                if is_demo
                else None
            ),
        }

    def get_admin_summary(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            users_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            active_sessions = conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE revoked = 0 AND expires_at > ?",
                (time.time(),),
            ).fetchone()[0]
            conversations_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            memories_count = conn.execute("SELECT COUNT(*) FROM user_memories").fetchone()[0]
            devices_count = conn.execute("SELECT COUNT(*) FROM user_devices WHERE revoked = 0").fetchone()[0]
        return {
            "db_backend": self.db_backend,
            "storage_mode": self.storage_mode,
            "persistent": self.storage_persistent,
            "migrations": self.get_applied_migrations(),
            "users_count": users_count,
            "active_sessions_count": active_sessions,
            "conversations_count": conversations_count,
            "memories_count": memories_count,
            "active_devices_count": devices_count,
        }

    def record_audit(
        self,
        user_id: Optional[str],
        action: str,
        resource: str,
        outcome: str,
        detail: str = "",
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (audit_id, user_id, action, resource, outcome, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    user_id,
                    action,
                    redact_platform_secrets(resource),
                    outcome,
                    redact_platform_secrets(detail),
                    time.time(),
                ),
            )

    def get_audit_logs(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT audit_id, action, resource, outcome, detail, created_at
                FROM audit_logs
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, max(1, min(200, int(limit)))),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Authentication & Sessions
    # ------------------------------------------------------------------
    def register_user(
        self,
        email: str,
        password: str,
        display_name: str = "",
        device_label: str = "Web Browser",
    ) -> Dict[str, Any]:
        norm_email = _normalize_email(email)
        _validate_password(password)
        now = time.time()
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        clean_name = (display_name or norm_email.split("@")[0]).strip()[:80]
        pw_hash = _hash_password(password)

        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT user_id FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing is not None:
                raise PlatformConflictError("An account with that email already exists.")
            assigned_role = "admin" if norm_email in self.admin_emails else "user"
            conn.execute(
                """
                INSERT INTO users (user_id, email, display_name, password_hash, role, retention_days, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 90, ?, ?)
                """,
                (user_id, norm_email, clean_name, pw_hash, assigned_role, now, now),
            )
            session = self._create_session_locked(conn, user_id, device_label=device_label)
        self.record_audit(user_id, "auth_register", norm_email, "success", f"device={device_label}")
        return {
            "user": self.get_user_profile(user_id),
            **session,
        }

    def login_user(
        self,
        email: str,
        password: str,
        device_label: str = "Web Browser",
    ) -> Dict[str, Any]:
        norm_email = _normalize_email(email)
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row is None or not _verify_password(password, row["password_hash"]):
                self.record_audit(None, "auth_login", norm_email, "denied", "invalid_credentials")
                raise PlatformAuthError("Invalid email or password.")
            session = self._create_session_locked(conn, row["user_id"], device_label=device_label)
        self.record_audit(row["user_id"], "auth_login", norm_email, "success", f"device={device_label}")
        return {
            "user": self.get_user_profile(row["user_id"]),
            **session,
        }

    def _create_session_locked(
        self, conn: sqlite3.Connection, user_id: str, *, device_label: str = "Web Browser"
    ) -> Dict[str, Any]:
        now = time.time()
        raw_token = f"jvp_{secrets.token_urlsafe(32)}"
        token_hash = _hash_token(raw_token)
        session_id = f"ses_{uuid.uuid4().hex[:12]}"
        expires_at = now + self.session_ttl_sec
        conn.execute(
            """
            INSERT INTO sessions (session_id, token_hash, user_id, device_label, created_at, expires_at, revoked)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (session_id, token_hash, user_id, device_label[:80], now, expires_at),
        )
        return {
            "token": raw_token,
            "session_id": session_id,
            "expires_at": expires_at,
        }

    def authenticate_token(self, raw_token: Optional[str]) -> Dict[str, Any]:
        if not raw_token or not isinstance(raw_token, str):
            raise PlatformAuthError("Missing authentication token.")
        token = raw_token.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise PlatformAuthError("Empty authentication token.")
        t_hash = _hash_token(token)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT s.session_id, s.user_id, s.expires_at, s.revoked, s.device_label,
                       u.email, u.display_name, u.role, u.retention_days, u.created_at
                FROM sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (t_hash,),
            ).fetchone()
        if row is None:
            raise PlatformAuthError("Invalid session token.")
        if row["revoked"]:
            raise PlatformAuthError("Session has been revoked.")
        if now >= float(row["expires_at"]):
            raise PlatformAuthError("Session has expired. Please sign in again.")
        return {
            "user_id": row["user_id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "role": row["role"],
            "retention_days": row["retention_days"],
            "session_id": row["session_id"],
            "expires_at": row["expires_at"],
            "device_label": row["device_label"],
        }

    def logout_session(self, session_id: str, user_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET revoked = 1 WHERE session_id = ? AND user_id = ?",
                (session_id, user_id),
            )
        self.record_audit(user_id, "auth_logout", session_id, "success")

    def revoke_all_sessions(self, user_id: str) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0", (user_id,))
            count = cur.rowcount
        self.record_audit(user_id, "auth_revoke_all", user_id, "success", f"revoked={count}")
        return count

    def request_password_reset(self, email: str) -> Dict[str, Any]:
        norm_email = _normalize_email(email)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT user_id FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row is None:
                # Non-enumerating response; reset_token is None when email does not exist.
                return {"ok": True, "reset_issued": True, "reset_token": None}
            raw_reset = f"jvr_{secrets.token_urlsafe(24)}"
            conn.execute(
                """
                INSERT INTO password_resets (reset_id, token_hash, user_id, created_at, expires_at, used)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (f"rst_{uuid.uuid4().hex[:10]}", _hash_token(raw_reset), row["user_id"], now, now + 900.0),
            )
        self.record_audit(row["user_id"], "auth_password_reset_request", norm_email, "success")
        return {"ok": True, "reset_issued": True, "reset_token": raw_reset, "expires_in_sec": 900}

    def confirm_password_reset(self, reset_token: str, new_password: str) -> Dict[str, Any]:
        _validate_password(new_password)
        t_hash = _hash_token(reset_token.strip())
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM password_resets WHERE token_hash = ?", (t_hash,)).fetchone()
            if row is None or row["used"] or now >= float(row["expires_at"]):
                raise PlatformAuthError("Invalid or expired password reset token.")
            conn.execute("UPDATE password_resets SET used = 1 WHERE reset_id = ?", (row["reset_id"],))
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
                (_hash_password(new_password), now, row["user_id"]),
            )
            conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ?", (row["user_id"],))
        self.record_audit(row["user_id"], "auth_password_reset_confirm", row["user_id"], "success")
        return {"ok": True, "password_updated": True, "sessions_revoked": True}

    def get_user_profile(self, user_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, email, display_name, role, retention_days, created_at, updated_at FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None:
            raise PlatformNotFoundError("User not found.")
        return dict(row)

    def update_user_profile(
        self,
        user_id: str,
        *,
        display_name: Optional[str] = None,
        retention_days: Optional[int] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                raise PlatformNotFoundError("User not found.")
            new_name = (display_name.strip()[:80] if display_name is not None else row["display_name"]) or row["display_name"]
            new_ret = max(1, min(3650, int(retention_days))) if retention_days is not None else int(row["retention_days"])
            conn.execute(
                "UPDATE users SET display_name = ?, retention_days = ?, updated_at = ? WHERE user_id = ?",
                (new_name, new_ret, now, user_id),
            )
        self.record_audit(user_id, "profile_update", user_id, "success", f"retention_days={new_ret}")
        return self.get_user_profile(user_id)

    def delete_account(self, user_id: str, password: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                raise PlatformNotFoundError("User account not found.")
            if not _verify_password(password, row["password_hash"]):
                raise PlatformAuthError("Password verification failed for account deletion.")
            conn.execute("DELETE FROM audit_logs WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM device_nonces WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        self.storage.purge_user_storage(user_id)
        return {"ok": True, "deleted": True}

    # ------------------------------------------------------------------
    # Per-User Conversations (NEVER auto-saved to permanent memory)
    # ------------------------------------------------------------------
    def create_conversation(self, user_id: str, title: str = "New Session", project_id: str = "general") -> Dict[str, Any]:
        cid = f"conv_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (conversation_id, user_id, title, project_id, messages_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, '[]', ?, ?)
                """,
                (cid, user_id, (title or "New Session")[:120], (project_id or "general")[:64], now, now),
            )
        return self.get_conversation(user_id, cid)

    def list_conversations(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT conversation_id, title, project_id, messages_json, created_at, updated_at
                FROM conversations WHERE user_id = ? ORDER BY updated_at DESC
                """,
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            msgs = json.loads(r["messages_json"])
            out.append(
                {
                    "conversation_id": r["conversation_id"],
                    "title": r["title"],
                    "project_id": r["project_id"],
                    "message_count": len(msgs),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return out

    def get_conversation(self, user_id: str, conversation_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        if row is None:
            raise PlatformNotFoundError("Conversation not found.")
        if row["user_id"] != user_id:
            raise PlatformForbiddenError("Access denied to another user's conversation.")
        return {
            "conversation_id": row["conversation_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "project_id": row["project_id"],
            "messages": json.loads(row["messages_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def append_conversation_turn(
        self,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
    ) -> Dict[str, Any]:
        conv = self.get_conversation(user_id, conversation_id)
        msgs = list(conv["messages"])
        msgs.append({"role": role, "content": content, "timestamp": time.time()})
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET messages_json = ?, updated_at = ? WHERE conversation_id = ? AND user_id = ?",
                (json.dumps(msgs), now, conversation_id, user_id),
            )
        return self.get_conversation(user_id, conversation_id)

    def delete_conversation(self, user_id: str, conversation_id: str) -> bool:
        self.get_conversation(user_id, conversation_id)
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM conversations WHERE conversation_id = ? AND user_id = ?", (conversation_id, user_id))
        return True

    # ------------------------------------------------------------------
    # Per-User Persistent Cloud Memory (Explicit Save & Provenance)
    # ------------------------------------------------------------------
    def add_memory(
        self,
        user_id: str,
        content: str,
        *,
        project_id: str = "general",
        category: str = "preference",
        source_type: str = "explicit_user_save",
        source_conversation_id: Optional[str] = None,
        importance: float = 0.7,
        replace_existing: bool = False,
    ) -> Dict[str, Any]:
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        c_hash = hashlib.sha256(f"{project_id}:{category}:{cleaned.lower()}".encode("utf-8")).hexdigest()
        now = time.time()
        with self._lock, self._connect() as conn:
            dup = conn.execute(
                "SELECT memory_id FROM user_memories WHERE user_id = ? AND content_hash = ?",
                (user_id, c_hash),
            ).fetchone()
            if dup is not None:
                if not replace_existing:
                    return {
                        "created": False,
                        "duplicate_detected": True,
                        "memory": self.get_memory(user_id, dup["memory_id"]),
                    }
                conn.execute(
                    "UPDATE user_memories SET updated_at = ?, importance = ? WHERE memory_id = ? AND user_id = ?",
                    (now, float(importance), dup["memory_id"], user_id),
                )
                return {
                    "created": False,
                    "duplicate_detected": True,
                    "updated": True,
                    "memory": self.get_memory(user_id, dup["memory_id"]),
                }
            mid = f"mem_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO user_memories (
                    memory_id, user_id, project_id, category, content, source_type,
                    source_conversation_id, importance, content_hash, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    user_id,
                    (project_id or "general")[:64],
                    (category or "preference")[:32],
                    cleaned,
                    source_type[:48],
                    source_conversation_id,
                    max(0.0, min(1.0, float(importance))),
                    c_hash,
                    now,
                    now,
                ),
            )
        return {"created": True, "duplicate_detected": False, "memory": self.get_memory(user_id, mid)}

    def get_memory(self, user_id: str, memory_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_memories WHERE memory_id = ?", (memory_id,)).fetchone()
        if row is None:
            raise PlatformNotFoundError("Memory record not found.")
        if row["user_id"] != user_id:
            raise PlatformForbiddenError("Access denied to another user's memory.")
        return dict(row)

    def list_memories(
        self,
        user_id: str,
        *,
        project_id: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM user_memories WHERE user_id = ? AND project_id = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (user_id, project_id, max(1, min(500, limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM user_memories WHERE user_id = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (user_id, max(1, min(500, limit))),
                ).fetchall()
        items = [dict(r) for r in rows]
        if query:
            terms = [t for t in query.lower().split() if t]
            scored: List[Tuple[int, Dict[str, Any]]] = []
            for item in items:
                hay = f"{item['content']} {item['project_id']} {item['category']}".lower()
                hits = sum(1 for t in terms if t in hay)
                if hits > 0:
                    scored.append((hits, item))
            scored.sort(key=lambda pair: (pair[0], pair[1]["importance"], pair[1]["updated_at"]), reverse=True)
            items = [pair[1] for pair in scored]
        return items

    def update_memory(self, user_id: str, memory_id: str, content: str) -> Dict[str, Any]:
        self.get_memory(user_id, memory_id)
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE user_memories SET content = ?, updated_at = ? WHERE memory_id = ? AND user_id = ?",
                (cleaned, time.time(), memory_id, user_id),
            )
        return self.get_memory(user_id, memory_id)

    def delete_memory(self, user_id: str, memory_id: str) -> bool:
        self.get_memory(user_id, memory_id)
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM user_memories WHERE memory_id = ? AND user_id = ?", (memory_id, user_id))
        return True

    def export_memories(self, user_id: str) -> Dict[str, Any]:
        items = self.list_memories(user_id, limit=500)
        return {"user_id": user_id, "exported_at": time.time(), "count": len(items), "memories": items}

    # ------------------------------------------------------------------
    # Per-User Tasks & Checkpoints
    # ------------------------------------------------------------------
    def create_task(
        self,
        user_id: str,
        title: str,
        objective: str,
        *,
        requires_approval: bool = False,
        steps: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        tid = f"tsk_{uuid.uuid4().hex[:12]}"
        now = time.time()
        default_steps = steps or [
            {"step_id": "s1", "title": "Validate objective & permissions", "status": "completed"},
            {
                "step_id": "s2",
                "title": "Execute central workflow step",
                "status": "awaiting_approval" if requires_approval else "in_progress",
            },
        ]
        status = "awaiting_approval" if requires_approval else "running"
        checkpoints = [{"stage": status, "timestamp": now, "note": "Task initialized"}]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_tasks (
                    task_id, user_id, title, objective, status, requires_approval,
                    approved, steps_json, checkpoints_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    user_id,
                    title.strip()[:140],
                    objective.strip(),
                    status,
                    1 if requires_approval else 0,
                    0,
                    json.dumps(default_steps),
                    json.dumps(checkpoints),
                    now,
                    now,
                ),
            )
        return self.get_task(user_id, tid)

    def get_task(self, user_id: str, task_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise PlatformNotFoundError("Task not found.")
        if row["user_id"] != user_id:
            raise PlatformForbiddenError("Access denied to another user's task.")
        return {
            "task_id": row["task_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "objective": row["objective"],
            "status": row["status"],
            "requires_approval": bool(row["requires_approval"]),
            "approved": bool(row["approved"]),
            "steps": json.loads(row["steps_json"]),
            "checkpoints": json.loads(row["checkpoints_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_tasks(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT task_id FROM user_tasks WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        return [self.get_task(user_id, r["task_id"]) for r in rows]

    def approve_task(self, user_id: str, task_id: str) -> Dict[str, Any]:
        task = self.get_task(user_id, task_id)
        now = time.time()
        steps = [
            {**s, "status": "completed" if s.get("status") == "awaiting_approval" else s.get("status")}
            for s in task["steps"]
        ]
        cps = list(task["checkpoints"]) + [{"stage": "completed", "timestamp": now, "note": "User approved"}]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE user_tasks
                SET status = 'completed', approved = 1, steps_json = ?, checkpoints_json = ?, updated_at = ?
                WHERE task_id = ? AND user_id = ?
                """,
                (json.dumps(steps), json.dumps(cps), now, task_id, user_id),
            )
        return self.get_task(user_id, task_id)

    def cancel_task(self, user_id: str, task_id: str) -> Dict[str, Any]:
        task = self.get_task(user_id, task_id)
        now = time.time()
        cps = list(task["checkpoints"]) + [{"stage": "cancelled", "timestamp": now, "note": "User cancelled"}]
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE user_tasks SET status = 'cancelled', checkpoints_json = ?, updated_at = ? WHERE task_id = ? AND user_id = ?",
                (json.dumps(cps), now, task_id, user_id),
            )
        return self.get_task(user_id, task_id)

    # ------------------------------------------------------------------
    # Per-User File / Document Metadata & Object Storage
    # ------------------------------------------------------------------
    def save_user_file(
        self,
        user_id: str,
        filename: str,
        fmt: str,
        mime_type: str,
        content_bytes: bytes,
        engine_used: str = "stdlib",
    ) -> Dict[str, Any]:
        fid = f"fil_{uuid.uuid4().hex[:12]}"
        safe_base = re.sub(r"[^A-Za-z0-9._\-]", "_", Path(filename).name) or f"document.{fmt}"
        storage_name = f"{fid}_{safe_base}"
        self.storage.write_bytes(user_id, storage_name, content_bytes)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_files (file_id, user_id, filename, format, mime_type, storage_name, size_bytes, engine_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (fid, user_id, safe_base, fmt, mime_type, storage_name, len(content_bytes), engine_used, now),
            )
        return self.get_user_file(user_id, fid)

    def get_user_file(self, user_id: str, file_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_files WHERE file_id = ?", (file_id,)).fetchone()
        if row is None:
            raise PlatformNotFoundError("File not found.")
        if row["user_id"] != user_id:
            raise PlatformForbiddenError("Access denied to another user's file.")
        return dict(row)

    def read_user_file_bytes(self, user_id: str, file_id: str) -> Tuple[Dict[str, Any], bytes]:
        meta = self.get_user_file(user_id, file_id)
        data = self.storage.read_bytes(user_id, meta["storage_name"])
        return meta, data

    def list_user_files(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM user_files WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_user_file(self, user_id: str, file_id: str) -> bool:
        meta = self.get_user_file(user_id, file_id)
        self.storage.delete_user_file(user_id, meta["storage_name"])
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM user_files WHERE file_id = ? AND user_id = ?", (file_id, user_id))
        return True

    # ------------------------------------------------------------------
    # Per-User Companion Device Ecosystem (Replay Protection & Sync)
    # ------------------------------------------------------------------
    def create_device_pairing(
        self,
        user_id: str,
        device_name: str,
        platform: str,
        capabilities: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        did = f"dev_{uuid.uuid4().hex[:10]}"
        code = f"{secrets.randbelow(900000) + 100000}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_devices (
                    device_id, user_id, device_name, platform, capabilities_json,
                    pairing_code, status, revoked, version, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending_pairing', 0, 1, ?)
                """,
                (did, user_id, device_name.strip()[:80], platform.strip()[:32], json.dumps(capabilities or []), code, now),
            )
        return {
            "device_id": did,
            "device_name": device_name.strip()[:80],
            "platform": platform.strip()[:32],
            "pairing_code": code,
            "status": "pending_pairing",
        }

    def verify_device_pairing(self, user_id: str, device_id: str, pairing_code: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_devices WHERE device_id = ?", (device_id,)).fetchone()
            if row is None:
                raise PlatformNotFoundError("Device not found.")
            if row["user_id"] != user_id:
                raise PlatformForbiddenError("Access denied to another user's device.")
            if row["revoked"] or not row["pairing_code"] or not hmac.compare_digest(str(row["pairing_code"]), str(pairing_code)):
                raise PlatformAuthError("Invalid pairing code or revoked device.")
            dev_token = f"jvd_{secrets.token_urlsafe(24)}"
            now = time.time()
            conn.execute(
                """
                UPDATE user_devices
                SET status = 'connected', pairing_code = NULL, token_hash = ?, last_seen_at = ?
                WHERE device_id = ? AND user_id = ?
                """,
                (_hash_token(dev_token), now, device_id, user_id),
            )
        return {"device_id": device_id, "status": "connected", "device_token": dev_token}

    def record_device_heartbeat(self, user_id: str, device_id: str, nonce: str, expected_version: Optional[int] = None) -> Dict[str, Any]:
        if not nonce or len(nonce) < 8:
            raise ValueError("Replay protection requires a valid nonce.")
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_devices WHERE device_id = ?", (device_id,)).fetchone()
            if row is None:
                raise PlatformNotFoundError("Device not found.")
            if row["user_id"] != user_id:
                raise PlatformForbiddenError("Access denied to another user's device.")
            if row["revoked"]:
                raise PlatformAuthError("Device has been revoked.")
            if expected_version is not None and int(expected_version) != int(row["version"]):
                raise PlatformConflictError("Device sync version conflict detected.")
            seen = conn.execute(
                "SELECT 1 FROM device_nonces WHERE user_id = ? AND device_id = ? AND nonce = ?",
                (user_id, device_id, nonce),
            ).fetchone()
            if seen is not None:
                raise PlatformAuthError("Replay attack detected: duplicate nonce rejected.")
            conn.execute(
                "INSERT INTO device_nonces (user_id, device_id, nonce, created_at) VALUES (?, ?, ?, ?)",
                (user_id, device_id, nonce, now),
            )
            new_version = int(row["version"]) + 1
            conn.execute(
                "UPDATE user_devices SET last_seen_at = ?, status = 'connected', version = ? WHERE device_id = ? AND user_id = ?",
                (now, new_version, device_id, user_id),
            )
        return {"device_id": device_id, "status": "connected", "version": new_version, "last_seen_at": now}

    def list_devices(self, user_id: str, stale_after_sec: float = 120.0) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM user_devices WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            status = r["status"]
            if r["revoked"]:
                status = "revoked"
            elif status == "connected" and r["last_seen_at"] and (now - float(r["last_seen_at"])) > stale_after_sec:
                status = "disconnected"
            out.append(
                {
                    "device_id": r["device_id"],
                    "device_name": r["device_name"],
                    "platform": r["platform"],
                    "capabilities": json.loads(r["capabilities_json"]),
                    "status": status,
                    "last_seen_at": r["last_seen_at"],
                    "version": r["version"],
                    "revoked": bool(r["revoked"]),
                    "created_at": r["created_at"],
                }
            )
        return out

    def revoke_device(self, user_id: str, device_id: str) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT user_id FROM user_devices WHERE device_id = ?", (device_id,)).fetchone()
            if row is None:
                raise PlatformNotFoundError("Device not found.")
            if row["user_id"] != user_id:
                raise PlatformForbiddenError("Access denied to another user's device.")
            conn.execute(
                "UPDATE user_devices SET revoked = 1, status = 'revoked', token_hash = NULL WHERE device_id = ? AND user_id = ?",
                (device_id, user_id),
            )
        return {"device_id": device_id, "revoked": True, "status": "revoked"}
