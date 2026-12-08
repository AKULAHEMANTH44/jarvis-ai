"""Phase 12 Persistent Task Checkpoint & History Store (SQLite WAL).

Persists UnifiedTaskPlan snapshots, completed-operation fingerprints, and
pending clarification slots so long-running multi-step tasks survive backend
restarts without inconsistent state or duplicate execution.

All queries are strictly parameterized and stored payloads are secret-redacted.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..security import redact_secrets


class TaskCheckpointStore:
    """Atomic SQLite WAL store for Phase 12 task plans, fingerprints, and clarifications."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    plan_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    user_request TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress_percent INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'deterministic_offline',
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_fingerprints (
                    session_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    recorded_at REAL NOT NULL,
                    PRIMARY KEY (session_id, fingerprint)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_clarifications (
                    session_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def save_plan(self, plan_dict: Dict[str, Any]) -> None:
        """Atomically persist a secret-redacted snapshot of a UnifiedTaskPlan."""
        safe_json = redact_secrets(json.dumps(plan_dict, default=str))
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO task_checkpoints (
                    plan_id, session_id, user_request, status, stage,
                    progress_percent, source, payload_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_id) DO UPDATE SET
                    status = excluded.status,
                    stage = excluded.stage,
                    progress_percent = excluded.progress_percent,
                    source = excluded.source,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    str(plan_dict["plan_id"]),
                    str(plan_dict.get("session_id", "default")),
                    redact_secrets(str(plan_dict.get("user_request", ""))),
                    str(plan_dict.get("status", "planned")),
                    str(plan_dict.get("stage", "Planning")),
                    int(plan_dict.get("progress_percent", 0)),
                    str(plan_dict.get("source", "deterministic_offline")),
                    safe_json,
                    float(plan_dict.get("created_at", now)),
                    now,
                ),
            )
            self._conn.commit()

    def load_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM task_checkpoints WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["payload_json"])
        except json.JSONDecodeError:
            return None

    def load_all_plans(self, *, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM task_checkpoints ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(1000, limit)),),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                out.append(json.loads(row["payload_json"]))
            except json.JSONDecodeError:
                continue
        return out

    def list_history(self, *, session_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        cap = max(1, min(200, limit))
        with self._lock:
            if session_id:
                rows = self._conn.execute(
                    """
                    SELECT plan_id, session_id, user_request, status, stage,
                           progress_percent, source, created_at, updated_at
                    FROM task_checkpoints
                    WHERE session_id = ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (session_id, cap),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT plan_id, session_id, user_request, status, stage,
                           progress_percent, source, created_at, updated_at
                    FROM task_checkpoints
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (cap,),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_plan(self, plan_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM task_checkpoints WHERE plan_id = ?", (plan_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def record_fingerprint(self, session_id: str, fingerprint: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO session_fingerprints (session_id, fingerprint, recorded_at)
                VALUES (?, ?, ?)
                """,
                (session_id, fingerprint, time.time()),
            )
            self._conn.commit()

    def load_all_fingerprints(self) -> Dict[str, set[str]]:
        with self._lock:
            rows = self._conn.execute("SELECT session_id, fingerprint FROM session_fingerprints").fetchall()
        out: Dict[str, set[str]] = {}
        for row in rows:
            out.setdefault(row["session_id"], set()).add(row["fingerprint"])
        return out

    def save_clarification(self, session_id: str, payload: Dict[str, Any]) -> None:
        safe = redact_secrets(json.dumps(payload, default=str))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pending_clarifications (session_id, payload_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (session_id, safe, time.time()),
            )
            self._conn.commit()

    def clear_clarification(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM pending_clarifications WHERE session_id = ?", (session_id,))
            self._conn.commit()

    def load_all_clarifications(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT session_id, payload_json FROM pending_clarifications").fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            try:
                out[row["session_id"]] = json.loads(row["payload_json"])
            except json.JSONDecodeError:
                continue
        return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()
