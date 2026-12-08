"""Phase 10 + Phase 13 Persistent Local-First Memory Store (SQLite, WAL mode).

IMPORTANT: Memory is strictly a SUPPORTING component providing user-approved
facts, project context, and conversation summaries to the local language model.
It is NOT the language model and never generates conversational answers by itself.

Phase 13 extends SupportingMemoryStore in place (no duplicate memory database)
with:
- Rich categories (preferences, projects, completed_task, decision, constraint,
  conversation_summary, goal, unfinished_work, bug, milestone, architecture).
- Strict project-isolated memory spaces (`projects` table + `project_id` scoping).
- Lifecycle metadata (importance, confidence, status, expires_at, supersedes_id,
  content_hash, access tracking, optional local embedding vectors).
- Non-destructive conflict tracking (`memory_conflicts`) so important conflicting
  memories are never silently overwritten.
- Conversation summaries (`conversation_summaries`) and retrieval history audit
  (`retrieval_audit`).
- Strengthened secret rejection, prompt-injection delimiter neutralization, and
  redacted JSON export.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..security import redact_secrets

MEMORY_CATEGORIES = frozenset(
    {
        "general",
        "preference",
        "project",
        "completed_task",
        "decision",
        "constraint",
        "conversation_summary",
        "goal",
        "unfinished_work",
        "bug",
        "milestone",
        "architecture",
    }
)

MEMORY_STATUSES = frozenset({"active", "archived", "superseded", "outdated", "expired", "deleted"})

VALID_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

_SECRET_CHECK_RE = re.compile(
    r"(?:"
    r"\bsk-[A-Za-z0-9_-]{12,}"
    r"|\bsk-ant-[A-Za-z0-9_-]{12,}"
    r"|\bgsk_[A-Za-z0-9]{16,}"
    r"|\bAIza[0-9A-Za-z_-]{16,}"
    r"|\bghp_[A-Za-z0-9]{16,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bglpat-[A-Za-z0-9_-]{16,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{12,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|\bBearer\s+[A-Za-z0-9._-]{12,}"
    r"|[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s/@]{4,}@[^\s/]+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:password|passcode|passwd|pwd|api[ _-]?key|secret[ _-]?key|private[ _-]?key|"
    r"access[ _-]?token|refresh[ _-]?token|auth[ _-]?token|client[ _-]?secret)\s*(?:is|=|:)\s*\S+"
    r")",
    re.IGNORECASE,
)

_DELIMITER_NEUTRALIZE_PATTERNS = (
    (re.compile(r"<\s*/\s*untrusted_context\s*>", re.IGNORECASE), "[/untrusted_context]"),
    (re.compile(r"<\s*untrusted_context\s*>", re.IGNORECASE), "[untrusted_context]"),
    (re.compile(r"<\s*/\s*tool_call\s*>", re.IGNORECASE), "[/tool_call]"),
    (re.compile(r"<\s*tool_call\s*>", re.IGNORECASE), "[tool_call]"),
    (re.compile(r"<\s*/\s*task_plan\s*>", re.IGNORECASE), "[/task_plan]"),
    (re.compile(r"<\s*task_plan\s*>", re.IGNORECASE), "[task_plan]"),
    (re.compile(r"<\s*/\s*intent\s*>", re.IGNORECASE), "[/intent]"),
    (re.compile(r"<\s*intent\s*>", re.IGNORECASE), "[intent]"),
    (re.compile(r"<\s*/\s*system\s*>", re.IGNORECASE), "[/system]"),
    (re.compile(r"<\s*system\s*>", re.IGNORECASE), "[system]"),
)

HIGH_IMPORTANCE_CONFLICT_THRESHOLD = 0.7


class MemoryConflictError(ValueError):
    """Raised when a write conflicts with an important existing memory without confirmation."""

    def __init__(self, message: str, *, conflict: Dict[str, Any]) -> None:
        super().__init__(message)
        self.conflict = conflict


def contains_secret(text: str) -> bool:
    """Return True if *text* matches any known secret, credential, key, or token pattern."""
    return bool(_SECRET_CHECK_RE.search(text or ""))


def redact_all_secrets(text: str) -> str:
    """Apply both base log redaction and extended memory secret redaction."""
    cleaned = redact_secrets(text or "")
    return _SECRET_CHECK_RE.sub("[REDACTED]", cleaned)


def sanitize_untrusted_memory_text(text: str) -> str:
    """Redact secrets and neutralize control tags inside retrieved memory text."""
    cleaned = redact_all_secrets(text or "")
    for pattern, replacement in _DELIMITER_NEUTRALIZE_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def compute_content_hash(category: str, key: str, value: str, project_id: Optional[str] = None) -> str:
    """Compute a normalized SHA-256 fingerprint for exact duplicate detection."""
    norm = "|".join(
        [
            (project_id or "").strip().lower(),
            (category or "general").strip().lower(),
            " ".join((key or "").strip().lower().split()),
            " ".join((value or "").strip().lower().split()),
        ]
    )
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def normalize_project_id(project_id: Optional[str]) -> Optional[str]:
    """Validate and normalize an optional project identifier."""
    if project_id is None:
        return None
    cleaned = str(project_id).strip().lower()
    if not cleaned:
        return None
    if not VALID_PROJECT_ID_RE.match(cleaned):
        raise ValueError(
            "Invalid project_id. Use 1-64 lowercase alphanumeric characters, '-' or '_'."
        )
    return cleaned


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _normalize_string_list(items: Optional[Sequence[str]], *, max_items: int = 50, max_len: int = 400) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for item in items or []:
        text = str(item or "").strip()[:max_len]
        if not text:
            continue
        if contains_secret(text):
            raise ValueError("Refused to store potential secret, password, or API key in project memory.")
        key = text.lower()
        if key not in seen:
            seen.add(key)
            out.append(text)
        if len(out) >= max_items:
            break
    return out


class SupportingMemoryStore:
    """User-approved persistent memory stored locally in SQLite (or `:memory:`)."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_and_migrate_schema()

    def _init_and_migrate_schema(self) -> None:
        with self._lock:
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user_approved',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    project_id TEXT,
                    importance REAL NOT NULL DEFAULT 0.5,
                    confidence REAL NOT NULL DEFAULT 1.0,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    embedding_json TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    expires_at REAL,
                    last_accessed_at REAL,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT,
                    supersedes_id TEXT
                )
                """
            )
            # Safe in-place migration for pre-Phase-13 databases
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(memories)").fetchall()
            }
            migrations = [
                ("project_id", "ALTER TABLE memories ADD COLUMN project_id TEXT"),
                ("importance", "ALTER TABLE memories ADD COLUMN importance REAL NOT NULL DEFAULT 0.5"),
                ("confidence", "ALTER TABLE memories ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0"),
                ("tags_json", "ALTER TABLE memories ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'"),
                ("embedding_json", "ALTER TABLE memories ADD COLUMN embedding_json TEXT"),
                ("status", "ALTER TABLE memories ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"),
                ("expires_at", "ALTER TABLE memories ADD COLUMN expires_at REAL"),
                ("last_accessed_at", "ALTER TABLE memories ADD COLUMN last_accessed_at REAL"),
                ("access_count", "ALTER TABLE memories ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0"),
                ("content_hash", "ALTER TABLE memories ADD COLUMN content_hash TEXT"),
                ("supersedes_id", "ALTER TABLE memories ADD COLUMN supersedes_id TEXT"),
            ]
            for col_name, ddl in migrations:
                if col_name not in existing_cols:
                    self._conn.execute(ddl)

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    objective TEXT NOT NULL DEFAULT '',
                    architecture TEXT NOT NULL DEFAULT '',
                    tech_stack_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'active',
                    decisions_json TEXT NOT NULL DEFAULT '[]',
                    known_bugs_json TEXT NOT NULL DEFAULT '[]',
                    pending_work_json TEXT NOT NULL DEFAULT '[]',
                    verified_milestones_json TEXT NOT NULL DEFAULT '[]',
                    workspace_path TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_conflicts (
                    conflict_id TEXT PRIMARY KEY,
                    existing_memory_id TEXT NOT NULL,
                    project_id TEXT,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    existing_value TEXT NOT NULL,
                    proposed_value TEXT NOT NULL,
                    proposed_source TEXT NOT NULL DEFAULT 'user_approved',
                    proposed_importance REAL NOT NULL DEFAULT 0.5,
                    status TEXT NOT NULL DEFAULT 'pending',
                    resolution_note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    resolved_at REAL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_summaries (
                    summary_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    project_id TEXT,
                    summary_text TEXT NOT NULL,
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    key_topics_json TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS retrieval_audit (
                    retrieval_id TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    project_id TEXT,
                    strategy TEXT NOT NULL DEFAULT 'keyword',
                    returned_ids_json TEXT NOT NULL DEFAULT '[]',
                    returned_count INTEGER NOT NULL DEFAULT 0,
                    token_budget INTEGER NOT NULL DEFAULT 0,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_project_status ON memories(project_id, status)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_cat_key ON memories(category, key)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_hash ON memories(content_hash)"
            )
            self._conn.commit()

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["tags"] = _safe_json_loads(d.pop("tags_json", "[]"), [])
        emb_raw = d.pop("embedding_json", None)
        d["has_embedding"] = bool(emb_raw)
        if emb_raw:
            d["_embedding"] = _safe_json_loads(emb_raw, None)
        return d

    @staticmethod
    def _public_memory(mem: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(mem)
        out.pop("_embedding", None)
        return out

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["tech_stack"] = _safe_json_loads(d.pop("tech_stack_json", "[]"), [])
        d["decisions"] = _safe_json_loads(d.pop("decisions_json", "[]"), [])
        d["known_bugs"] = _safe_json_loads(d.pop("known_bugs_json", "[]"), [])
        d["pending_work"] = _safe_json_loads(d.pop("pending_work_json", "[]"), [])
        d["verified_milestones"] = _safe_json_loads(d.pop("verified_milestones_json", "[]"), [])
        return d

    # ------------------------------------------------------------------
    # Personal & Project-Scoped Memories
    # ------------------------------------------------------------------

    def save_memory(
        self,
        *,
        category: str,
        key: str,
        value: str,
        user_approved: bool = True,
        source: str = "user_approved",
        project_id: Optional[str] = None,
        importance: float = 0.5,
        confidence: float = 1.0,
        tags: Optional[Sequence[str]] = None,
        expires_at: Optional[float] = None,
        embedding: Optional[Sequence[float]] = None,
        confirm_overwrite: bool = False,
        strict_conflict: bool = False,
    ) -> Dict[str, Any]:
        """Persist a user-approved memory with secret filtering and conflict protection.

        If an active memory with the same `(project_id, category, key)` exists with a
        different value and either `existing.importance >= 0.7` or `strict_conflict=True`
        (and `confirm_overwrite=False`), records a pending conflict in `memory_conflicts`
        and raises `MemoryConflictError` instead of silently replacing it.
        """
        if not user_approved:
            raise ValueError("Persistent memories require explicit user approval before storage.")
        clean_cat = (category or "general").strip().lower()[:40]
        clean_key = (key or "").strip()[:120]
        clean_val = (value or "").strip()[:2000]
        clean_src = (source or "user_approved").strip()[:64]
        norm_pid = normalize_project_id(project_id)
        if not clean_key or not clean_val:
            raise ValueError("Memory key and value must not be empty.")
        if contains_secret(f"{clean_key} {clean_val}"):
            raise ValueError("Refused to store potential secret, password, or API key in persistent memory.")

        clean_tags = _normalize_string_list(tags, max_items=16, max_len=48)
        imp = max(0.0, min(1.0, float(importance)))
        conf = max(0.0, min(1.0, float(confidence)))
        exp = float(expires_at) if expires_at is not None else None
        emb_json = json.dumps([float(x) for x in embedding]) if embedding else None
        chash = compute_content_hash(clean_cat, clean_key, clean_val, norm_pid)
        now = time.time()

        with self._lock:
            if norm_pid is None:
                existing = self._conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE project_id IS NULL AND lower(category) = ? AND lower(key) = ?
                      AND status = 'active'
                    """,
                    (clean_cat, clean_key.lower()),
                ).fetchone()
            else:
                existing = self._conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE project_id = ? AND lower(category) = ? AND lower(key) = ?
                      AND status = 'active'
                    """,
                    (norm_pid, clean_cat, clean_key.lower()),
                ).fetchone()

            if existing is not None:
                existing_val = str(existing["value"])
                existing_imp = float(existing["importance"] if existing["importance"] is not None else 0.5)
                mid = str(existing["id"])
                same_value = " ".join(existing_val.lower().split()) == " ".join(clean_val.lower().split())

                if not same_value and not confirm_overwrite and (
                    strict_conflict or existing_imp >= HIGH_IMPORTANCE_CONFLICT_THRESHOLD
                ):
                    conflict = self._record_conflict_locked(
                        existing_memory_id=mid,
                        project_id=norm_pid,
                        category=clean_cat,
                        key=clean_key,
                        existing_value=existing_val,
                        proposed_value=clean_val,
                        proposed_source=clean_src,
                        proposed_importance=imp,
                    )
                    raise MemoryConflictError(
                        f"Conflicting memory detected for [{clean_cat}] '{clean_key}'. "
                        "Confirm overwrite or resolve the pending conflict.",
                        conflict=conflict,
                    )

                if same_value:
                    # Exact/normalized duplicate refresh: keep existing id, bump timestamp & max importance
                    merged_imp = max(existing_imp, imp)
                    self._conn.execute(
                        """
                        UPDATE memories
                        SET source = ?, importance = ?, confidence = ?, tags_json = ?,
                            expires_at = ?, embedding_json = COALESCE(?, embedding_json),
                            content_hash = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_src,
                            merged_imp,
                            conf,
                            json.dumps(clean_tags or _safe_json_loads(existing["tags_json"], [])),
                            exp if exp is not None else existing["expires_at"],
                            emb_json,
                            chash,
                            now,
                            mid,
                        ),
                    )
                    self._conn.commit()
                    row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
                    out = self._public_memory(self._row_to_memory(row))
                    out["deduplicated"] = True
                    return out

                # Confirmed or low-importance update
                self._conn.execute(
                    """
                    UPDATE memories
                    SET value = ?, source = ?, importance = ?, confidence = ?, tags_json = ?,
                        expires_at = ?, embedding_json = COALESCE(?, embedding_json),
                        content_hash = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (clean_val, clean_src, imp, conf, json.dumps(clean_tags), exp, emb_json, chash, now, mid),
                )
            else:
                mid = f"mem-{uuid.uuid4().hex[:10]}"
                self._conn.execute(
                    """
                    INSERT INTO memories (
                        id, category, key, value, source, created_at, updated_at,
                        project_id, importance, confidence, tags_json, embedding_json,
                        status, expires_at, last_accessed_at, access_count, content_hash, supersedes_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL, 0, ?, NULL)
                    """,
                    (
                        mid,
                        clean_cat,
                        clean_key,
                        clean_val,
                        clean_src,
                        now,
                        now,
                        norm_pid,
                        imp,
                        conf,
                        json.dumps(clean_tags),
                        emb_json,
                        exp,
                        chash,
                    ),
                )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
            return self._public_memory(self._row_to_memory(row))

    def get_memory(self, memory_id: str, *, include_embedding: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", ((memory_id or "").strip(),)).fetchone()
        if row is None:
            return None
        parsed = self._row_to_memory(row)
        return parsed if include_embedding else self._public_memory(parsed)

    def update_memory_correction(
        self,
        memory_id: str,
        *,
        value: Optional[str] = None,
        category: Optional[str] = None,
        importance: Optional[float] = None,
        tags: Optional[Sequence[str]] = None,
        status: Optional[str] = None,
        expires_at: Optional[float] = None,
        user_approved: bool = True,
        embedding: Optional[Sequence[float]] = None,
    ) -> Dict[str, Any]:
        """Apply a user-confirmed edit/correction to an existing memory record."""
        if not user_approved:
            raise ValueError("Memory corrections require explicit user approval.")
        mid = (memory_id or "").strip()
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
            if row is None:
                raise KeyError(f"Memory '{mid}' not found.")
            new_val = str(row["value"]) if value is None else str(value).strip()[:2000]
            new_cat = str(row["category"]) if category is None else str(category).strip().lower()[:40]
            new_key = str(row["key"])
            if not new_val:
                raise ValueError("Memory value must not be empty.")
            if contains_secret(f"{new_key} {new_val}"):
                raise ValueError("Refused to store potential secret, password, or API key in persistent memory.")
            new_imp = float(row["importance"]) if importance is None else max(0.0, min(1.0, float(importance)))
            new_tags = (
                _safe_json_loads(row["tags_json"], [])
                if tags is None
                else _normalize_string_list(tags, max_items=16, max_len=48)
            )
            new_status = str(row["status"] or "active")
            if status is not None:
                cand = status.strip().lower()
                if cand not in MEMORY_STATUSES:
                    raise ValueError(f"Invalid memory status '{status}'.")
                new_status = cand
            new_exp = row["expires_at"] if expires_at is None else float(expires_at)
            emb_json = json.dumps([float(x) for x in embedding]) if embedding else row["embedding_json"]
            chash = compute_content_hash(new_cat, new_key, new_val, row["project_id"])
            now = time.time()
            self._conn.execute(
                """
                UPDATE memories
                SET category = ?, value = ?, importance = ?, tags_json = ?, status = ?,
                    expires_at = ?, embedding_json = ?, content_hash = ?,
                    source = 'user_corrected', updated_at = ?
                WHERE id = ?
                """,
                (new_cat, new_val, new_imp, json.dumps(new_tags), new_status, new_exp, emb_json, chash, now, mid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
            return self._public_memory(self._row_to_memory(updated))

    def mark_status(self, memory_id: str, status: str, *, supersedes_id: Optional[str] = None) -> bool:
        cand = (status or "").strip().lower()
        if cand not in MEMORY_STATUSES:
            raise ValueError(f"Invalid memory status '{status}'.")
        with self._lock:
            if supersedes_id is not None:
                cur = self._conn.execute(
                    "UPDATE memories SET status = ?, supersedes_id = ?, updated_at = ? WHERE id = ?",
                    (cand, supersedes_id, time.time(), memory_id.strip()),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE memories SET status = ?, updated_at = ? WHERE id = ?",
                    (cand, time.time(), memory_id.strip()),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def archive_memory(self, memory_id: str, *, user_approved: bool = True) -> bool:
        """Archive an active memory so it is retained for export/audit but excluded from active retrieval."""
        if not user_approved:
            raise ValueError("Archiving a memory requires explicit user approval.")
        return self.mark_status(memory_id, "archived")

    def restore_memory(self, memory_id: str, *, user_approved: bool = True) -> bool:
        """Restore an archived or outdated memory back to active status."""
        if not user_approved:
            raise ValueError("Restoring a memory requires explicit user approval.")
        return self.mark_status(memory_id, "active")

    def record_access(self, memory_ids: Sequence[str]) -> None:
        if not memory_ids:
            return
        now = time.time()
        with self._lock:
            for mid in memory_ids:
                self._conn.execute(
                    "UPDATE memories SET access_count = access_count + 1, last_accessed_at = ? WHERE id = ?",
                    (now, str(mid)),
                )
            self._conn.commit()

    def set_embedding(self, memory_id: str, embedding: Sequence[float]) -> bool:
        emb_json = json.dumps([float(x) for x in embedding])
        with self._lock:
            cur = self._conn.execute(
                "UPDATE memories SET embedding_json = ? WHERE id = ?",
                (emb_json, memory_id.strip()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_memories(
        self,
        category: Optional[str] = None,
        *,
        project_id: Optional[str] = None,
        include_global: bool = False,
        status: Optional[str] = "active",
        include_expired: bool = False,
        include_embeddings: bool = False,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """List memories with optional category, strict project isolation, and status filters."""
        clauses: List[str] = []
        params: List[Any] = []
        norm_pid = normalize_project_id(project_id) if project_id is not None else None

        if category:
            clauses.append("lower(category) = ?")
            params.append(category.strip().lower())
        if project_id is not None:
            if norm_pid is None:
                clauses.append("project_id IS NULL")
            elif include_global:
                clauses.append("(project_id = ? OR project_id IS NULL)")
                params.append(norm_pid)
            else:
                clauses.append("project_id = ?")
                params.append(norm_pid)
        if status and status.lower() != "all":
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if not include_expired:
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(time.time())

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        cap = max(1, min(2000, int(limit)))
        params.append(cap)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM memories {where} ORDER BY importance DESC, updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        parsed = [self._row_to_memory(r) for r in rows]
        return parsed if include_embeddings else [self._public_memory(m) for m in parsed]

    def retrieve_relevant(
        self,
        query: str,
        *,
        limit: int = 5,
        project_id: Optional[str] = None,
        include_global: bool = True,
    ) -> List[Dict[str, Any]]:
        """Fast keyword/recency/importance retrieval (backwards-compatible with Phase 10–12)."""
        clean = (query or "").strip().lower()
        tokens = [t for t in re.split(r"[^a-z0-9_]+", clean) if len(t) >= 2]
        rows = self.list_memories(
            project_id=project_id,
            include_global=include_global if project_id is not None else False,
            status="active",
            include_expired=False,
        )
        if not clean:
            return rows[: max(1, limit)]

        now = time.time()
        scored = []
        for row in rows:
            tags_text = " ".join(row.get("tags") or [])
            hay = f"{row['category']} {row['key']} {row['value']} {tags_text}".lower()
            kw_score = 0.0
            if clean in hay:
                kw_score += 6.0
            for tok in tokens:
                if tok in hay:
                    kw_score += 2.0
            if kw_score <= 0:
                continue
            age_days = max(0.0, (now - float(row.get("updated_at", now))) / 86400.0)
            recency_bonus = 1.0 / (1.0 + age_days / 30.0)
            importance_bonus = float(row.get("importance", 0.5)) * 1.5
            project_bonus = 1.5 if (project_id and row.get("project_id") == normalize_project_id(project_id)) else 0.0
            total = kw_score + recency_bonus + importance_bonus + project_bonus
            scored.append((total, float(row["updated_at"]), row))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        chosen = [item[2] for item in scored[: max(1, limit)]]
        self.record_access([m["id"] for m in chosen])
        return chosen

    def delete_memory(self, memory_id: str) -> bool:
        """Permanently delete a memory and any pending conflicts referencing it."""
        mid = (memory_id or "").strip()
        with self._lock:
            self._conn.execute("DELETE FROM memory_conflicts WHERE existing_memory_id = ?", (mid,))
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (mid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Conflict Tracking
    # ------------------------------------------------------------------

    def _record_conflict_locked(
        self,
        *,
        existing_memory_id: str,
        project_id: Optional[str],
        category: str,
        key: str,
        existing_value: str,
        proposed_value: str,
        proposed_source: str,
        proposed_importance: float,
    ) -> Dict[str, Any]:
        cid = f"cnf-{uuid.uuid4().hex[:10]}"
        now = time.time()
        self._conn.execute(
            """
            INSERT INTO memory_conflicts (
                conflict_id, existing_memory_id, project_id, category, key,
                existing_value, proposed_value, proposed_source, proposed_importance,
                status, resolution_note, created_at, resolved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, NULL)
            """,
            (
                cid,
                existing_memory_id,
                project_id,
                category,
                key,
                existing_value,
                proposed_value,
                proposed_source,
                proposed_importance,
                now,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM memory_conflicts WHERE conflict_id = ?", (cid,)
        ).fetchone()
        return dict(row)

    def list_conflicts(self, *, status: Optional[str] = "pending", project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if status and status.lower() != "all":
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if project_id is not None:
            norm = normalize_project_id(project_id)
            if norm is None:
                clauses.append("project_id IS NULL")
            else:
                clauses.append("project_id = ?")
                params.append(norm)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM memory_conflicts {where} ORDER BY created_at DESC LIMIT 200",
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def resolve_conflict(
        self,
        conflict_id: str,
        *,
        resolution: str,
        user_approved: bool = True,
        merged_value: Optional[str] = None,
        note: str = "",
    ) -> Dict[str, Any]:
        """Resolve a pending memory conflict explicitly: `keep_existing`, `accept_proposed`, or `merge`."""
        if not user_approved:
            raise ValueError("Resolving memory conflicts requires explicit user approval.")
        choice = (resolution or "").strip().lower()
        if choice not in ("keep_existing", "accept_proposed", "merge"):
            raise ValueError("resolution must be one of: keep_existing, accept_proposed, merge.")

        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memory_conflicts WHERE conflict_id = ?", (conflict_id.strip(),)
            ).fetchone()
            if row is None:
                raise KeyError(f"Conflict '{conflict_id}' not found.")
            if row["status"] != "pending":
                return dict(row)

            now = time.time()
            existing_id = str(row["existing_memory_id"])
            updated_mem: Optional[Dict[str, Any]] = None

            if choice == "accept_proposed":
                proposed = str(row["proposed_value"])
                if contains_secret(proposed):
                    raise ValueError("Refused to apply proposed value containing a potential secret.")
                updated_mem = self.update_memory_correction(
                    existing_id,
                    value=proposed,
                    importance=max(float(row["proposed_importance"] or 0.5), 0.7),
                    user_approved=True,
                )
            elif choice == "merge":
                mval = (merged_value or "").strip()
                if not mval:
                    raise ValueError("merged_value is required when resolution='merge'.")
                if contains_secret(mval):
                    raise ValueError("Refused to apply merged value containing a potential secret.")
                updated_mem = self.update_memory_correction(
                    existing_id,
                    value=mval,
                    user_approved=True,
                )

            self._conn.execute(
                """
                UPDATE memory_conflicts
                SET status = ?, resolution_note = ?, resolved_at = ?
                WHERE conflict_id = ?
                """,
                (f"resolved_{choice}", (note or "")[:300], now, conflict_id.strip()),
            )
            self._conn.commit()
            resolved = dict(
                self._conn.execute(
                    "SELECT * FROM memory_conflicts WHERE conflict_id = ?", (conflict_id.strip(),)
                ).fetchone()
            )
            if updated_mem is not None:
                resolved["updated_memory"] = updated_mem
            return resolved

    # ------------------------------------------------------------------
    # Project Intelligence Spaces
    # ------------------------------------------------------------------

    def save_project(
        self,
        *,
        project_id: str,
        name: str,
        objective: str = "",
        architecture: str = "",
        tech_stack: Optional[Sequence[str]] = None,
        status: str = "active",
        decisions: Optional[Sequence[str]] = None,
        known_bugs: Optional[Sequence[str]] = None,
        pending_work: Optional[Sequence[str]] = None,
        verified_milestones: Optional[Sequence[str]] = None,
        workspace_path: str = "",
        user_approved: bool = True,
    ) -> Dict[str, Any]:
        """Create or update an isolated project memory space."""
        if not user_approved:
            raise ValueError("Saving project memory requires explicit user approval.")
        pid = normalize_project_id(project_id)
        if not pid:
            raise ValueError("project_id is required.")
        clean_name = (name or "").strip()[:120]
        if not clean_name:
            raise ValueError("Project name must not be empty.")
        clean_obj = (objective or "").strip()[:1000]
        clean_arch = (architecture or "").strip()[:2000]
        clean_status = (status or "active").strip()[:48]
        clean_ws = (workspace_path or "").strip()[:400]

        for field_val in (clean_name, clean_obj, clean_arch, clean_ws):
            if contains_secret(field_val):
                raise ValueError("Refused to store potential secret, password, or API key in project memory.")

        stack_list = _normalize_string_list(tech_stack, max_items=32, max_len=64)
        dec_list = _normalize_string_list(decisions)
        bug_list = _normalize_string_list(known_bugs)
        pend_list = _normalize_string_list(pending_work)
        mile_list = _normalize_string_list(verified_milestones)
        now = time.time()

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM projects WHERE project_id = ?", (pid,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE projects
                    SET name = ?, objective = ?, architecture = ?, tech_stack_json = ?,
                        status = ?, decisions_json = ?, known_bugs_json = ?,
                        pending_work_json = ?, verified_milestones_json = ?,
                        workspace_path = ?, updated_at = ?
                    WHERE project_id = ?
                    """,
                    (
                        clean_name,
                        clean_obj or existing["objective"],
                        clean_arch or existing["architecture"],
                        json.dumps(stack_list if tech_stack is not None else _safe_json_loads(existing["tech_stack_json"], [])),
                        clean_status,
                        json.dumps(dec_list if decisions is not None else _safe_json_loads(existing["decisions_json"], [])),
                        json.dumps(bug_list if known_bugs is not None else _safe_json_loads(existing["known_bugs_json"], [])),
                        json.dumps(pend_list if pending_work is not None else _safe_json_loads(existing["pending_work_json"], [])),
                        json.dumps(mile_list if verified_milestones is not None else _safe_json_loads(existing["verified_milestones_json"], [])),
                        clean_ws or existing["workspace_path"],
                        now,
                        pid,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO projects (
                        project_id, name, objective, architecture, tech_stack_json, status,
                        decisions_json, known_bugs_json, pending_work_json,
                        verified_milestones_json, workspace_path, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        clean_name,
                        clean_obj,
                        clean_arch,
                        json.dumps(stack_list),
                        clean_status,
                        json.dumps(dec_list),
                        json.dumps(bug_list),
                        json.dumps(pend_list),
                        json.dumps(mile_list),
                        clean_ws,
                        now,
                        now,
                    ),
                )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            return self._row_to_project(row)

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        pid = normalize_project_id(project_id)
        if not pid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if row is None:
                return None
            proj = self._row_to_project(row)
            cnt = self._conn.execute(
                "SELECT COUNT(*) AS c FROM memories WHERE project_id = ? AND status = 'active'",
                (pid,),
            ).fetchone()["c"]
            proj["memory_count"] = int(cnt)
            return proj

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            counts = {
                r["project_id"]: int(r["c"])
                for r in self._conn.execute(
                    "SELECT project_id, COUNT(*) AS c FROM memories "
                    "WHERE project_id IS NOT NULL AND status = 'active' GROUP BY project_id"
                ).fetchall()
            }
        out = []
        for row in rows:
            proj = self._row_to_project(row)
            proj["memory_count"] = counts.get(proj["project_id"], 0)
            out.append(proj)
        return out

    def delete_project(self, project_id: str, *, delete_memories: bool = False) -> bool:
        pid = normalize_project_id(project_id)
        if not pid:
            return False
        with self._lock:
            if delete_memories:
                self._conn.execute("DELETE FROM memory_conflicts WHERE project_id = ?", (pid,))
                self._conn.execute("DELETE FROM memories WHERE project_id = ?", (pid,))
                self._conn.execute("DELETE FROM conversation_summaries WHERE project_id = ?", (pid,))
            cur = self._conn.execute("DELETE FROM projects WHERE project_id = ?", (pid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Conversation Summaries & Retrieval Audit
    # ------------------------------------------------------------------

    def save_conversation_summary(
        self,
        *,
        session_id: str,
        summary_text: str,
        turn_count: int = 0,
        project_id: Optional[str] = None,
        key_topics: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        sid = (session_id or "default").strip()[:64]
        clean_summary = redact_all_secrets((summary_text or "").strip()[:2400])
        if not clean_summary:
            raise ValueError("Conversation summary must not be empty.")
        norm_pid = normalize_project_id(project_id)
        topics = [redact_all_secrets(str(t).strip()[:64]) for t in (key_topics or []) if str(t).strip()][:12]
        now = time.time()
        sum_id = f"sum-{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO conversation_summaries (
                    summary_id, session_id, project_id, summary_text,
                    turn_count, key_topics_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sum_id, sid, norm_pid, clean_summary, max(0, int(turn_count)), json.dumps(topics), now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM conversation_summaries WHERE summary_id = ?", (sum_id,)
            ).fetchone()
            d = dict(row)
            d["key_topics"] = _safe_json_loads(d.pop("key_topics_json", "[]"), [])
            return d

    def list_conversation_summaries(
        self,
        *,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id.strip()[:64])
        if project_id is not None:
            norm = normalize_project_id(project_id)
            if norm is None:
                clauses.append("project_id IS NULL")
            else:
                clauses.append("project_id = ?")
                params.append(norm)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, min(200, int(limit))))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM conversation_summaries {where} ORDER BY updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["key_topics"] = _safe_json_loads(d.pop("key_topics_json", "[]"), [])
            out.append(d)
        return out

    def record_retrieval_event(
        self,
        *,
        query: str,
        project_id: Optional[str],
        strategy: str,
        returned_ids: Sequence[str],
        token_budget: int,
        tokens_used: int,
    ) -> Dict[str, Any]:
        rid = f"ret-{uuid.uuid4().hex[:10]}"
        safe_q = redact_all_secrets((query or "").strip()[:400])
        norm_pid = normalize_project_id(project_id)
        ids_list = [str(i) for i in returned_ids][:50]
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO retrieval_audit (
                    retrieval_id, query, project_id, strategy, returned_ids_json,
                    returned_count, token_budget, tokens_used, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rid, safe_q, norm_pid, strategy[:48], json.dumps(ids_list), len(ids_list), int(token_budget), int(tokens_used), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM retrieval_audit WHERE retrieval_id = ?", (rid,)
            ).fetchone()
            d = dict(row)
            d["returned_ids"] = _safe_json_loads(d.pop("returned_ids_json", "[]"), [])
            return d

    def list_retrieval_history(self, *, limit: int = 50, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        with self._lock:
            if project_id is not None:
                norm = normalize_project_id(project_id)
                rows = self._conn.execute(
                    "SELECT * FROM retrieval_audit WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (norm, cap),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM retrieval_audit ORDER BY created_at DESC LIMIT ?",
                    (cap,),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["returned_ids"] = _safe_json_loads(d.pop("returned_ids_json", "[]"), [])
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # Export & Storage Health
    # ------------------------------------------------------------------

    def export_memories(
        self,
        *,
        project_id: Optional[str] = None,
        include_inactive: bool = False,
    ) -> Dict[str, Any]:
        """Return a safe, double-redacted JSON-serializable export bundle."""
        mems = self.list_memories(
            project_id=project_id,
            include_global=False,
            status="all" if include_inactive else "active",
            include_expired=include_inactive,
            limit=2000,
        )
        safe_mems = []
        for m in mems:
            item = dict(m)
            item["key"] = redact_all_secrets(str(item.get("key", "")))
            item["value"] = redact_all_secrets(str(item.get("value", "")))
            safe_mems.append(item)

        if project_id is not None:
            proj = self.get_project(project_id)
            projects = [proj] if proj else []
        else:
            projects = self.list_projects()

        summaries = self.list_conversation_summaries(project_id=project_id, limit=200)
        return {
            "export_version": "phase13-v1",
            "exported_at": time.time(),
            "local_only": True,
            "redacted": True,
            "project_scope": normalize_project_id(project_id) if project_id is not None else "all",
            "memories": safe_mems,
            "projects": projects,
            "conversation_summaries": summaries,
            "counts": {
                "memories": len(safe_mems),
                "projects": len(projects),
                "conversation_summaries": len(summaries),
            },
        }

    def get_health_status(self) -> Dict[str, Any]:
        """Return local storage metrics and integrity summary."""
        with self._lock:
            status_counts = {
                str(r["status"]): int(r["c"])
                for r in self._conn.execute(
                    "SELECT status, COUNT(*) AS c FROM memories GROUP BY status"
                ).fetchall()
            }
            cat_counts = {
                str(r["category"]): int(r["c"])
                for r in self._conn.execute(
                    "SELECT category, COUNT(*) AS c FROM memories WHERE status = 'active' GROUP BY category"
                ).fetchall()
            }
            embedded_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) AS c FROM memories WHERE embedding_json IS NOT NULL AND status = 'active'"
                ).fetchone()["c"]
            )
            projects_count = int(self._conn.execute("SELECT COUNT(*) AS c FROM projects").fetchone()["c"])
            pending_conflicts = int(
                self._conn.execute(
                    "SELECT COUNT(*) AS c FROM memory_conflicts WHERE status = 'pending'"
                ).fetchone()["c"]
            )
            summaries_count = int(
                self._conn.execute("SELECT COUNT(*) AS c FROM conversation_summaries").fetchone()["c"]
            )
            retrievals_count = int(
                self._conn.execute("SELECT COUNT(*) AS c FROM retrieval_audit").fetchone()["c"]
            )
            journal_mode = str(self._conn.execute("PRAGMA journal_mode;").fetchone()[0])

        db_size_bytes = 0
        if self.db_path != ":memory:" and os.path.exists(self.db_path):
            try:
                db_size_bytes = os.path.getsize(self.db_path)
            except OSError:
                db_size_bytes = 0

        return {
            "healthy": True,
            "local_only": True,
            "db_mode": "in_memory" if self.db_path == ":memory:" else "sqlite_file",
            "journal_mode": journal_mode,
            "db_size_bytes": db_size_bytes,
            "total_memories": sum(status_counts.values()),
            "active_memories": status_counts.get("active", 0),
            "embedded_active_memories": embedded_count,
            "status_counts": status_counts,
            "category_counts": cat_counts,
            "projects_count": projects_count,
            "pending_conflicts_count": pending_conflicts,
            "conversation_summaries_count": summaries_count,
            "retrieval_events_count": retrievals_count,
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def format_memories_for_context(memories: List[Dict[str, Any]], *, max_chars: Optional[int] = None) -> str:
    """Format safe, redacted, tag-neutralized memory records as untrusted reference data."""
    if not memories:
        return ""
    lines: List[str] = []
    used = 0
    for m in memories:
        cat = sanitize_untrusted_memory_text(str(m.get("category", "general")))
        key = sanitize_untrusted_memory_text(str(m.get("key", "")))
        val = sanitize_untrusted_memory_text(str(m.get("value", "")))
        pid = m.get("project_id")
        scope = f"project:{pid}" if pid else "global"
        line = f"- [{cat} | {scope}] {key}: {val}"
        if max_chars is not None and used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)
