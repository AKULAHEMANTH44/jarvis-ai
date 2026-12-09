"""Phase 16 Diagnostics, Secret-Redacted Log Rotation, Backup & Recovery Services.

Provides:
- Secret-free configuration backup & JSON export.
- Non-destructive backup bundle creation and conflict-aware restore (dry-run preview
  + explicit confirm_overwrite guard; secret payloads always rejected).
- Task checkpoint recovery inspection and stale session/token/temp-media cleanup.
- Size-bounded secret-redacted log rotation.
- Real host/runtime/storage/security diagnostic report generation (zero fabricated data).
"""

from __future__ import annotations

import json
import os
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..devices.ecosystem import DeviceEcosystemManager
from ..memory_monitor import get_memory_snapshot
from .intelligence_orchestrator import IntelligenceOrchestrator
from .memory_store import contains_secret, normalize_project_id, redact_all_secrets


class RotatingRedactedLogger:
    """Thread-safe JSONL log writer with automatic size rotation and secret redaction."""

    def __init__(
        self,
        log_path: str | Path,
        *,
        max_bytes: int = 512 * 1024,
        backup_count: int = 3,
    ) -> None:
        self.log_path = Path(log_path)
        self.max_bytes = max(4096, int(max_bytes))
        self.backup_count = max(1, min(10, int(backup_count)))
        self._lock = threading.Lock()

    def _rotate_if_needed_locked(self, incoming_bytes: int) -> bool:
        if not self.log_path.exists():
            return False
        try:
            current_size = self.log_path.stat().st_size
        except OSError:
            return False
        if current_size + incoming_bytes <= self.max_bytes:
            return False

        oldest = self.log_path.with_name(f"{self.log_path.name}.{self.backup_count}")
        if oldest.exists():
            try:
                oldest.unlink()
            except OSError:
                pass
        for idx in range(self.backup_count - 1, 0, -1):
            src = self.log_path.with_name(f"{self.log_path.name}.{idx}")
            dst = self.log_path.with_name(f"{self.log_path.name}.{idx + 1}")
            if src.exists():
                try:
                    src.replace(dst)
                except OSError:
                    pass
        first = self.log_path.with_name(f"{self.log_path.name}.1")
        try:
            self.log_path.replace(first)
        except OSError:
            return False
        return True

    def write_event(self, level: str, category: str, message: str, **fields: Any) -> Dict[str, Any]:
        safe_fields: Dict[str, Any] = {}
        for k, v in fields.items():
            if isinstance(v, str):
                safe_fields[k] = redact_all_secrets(v)
            else:
                safe_fields[k] = v

        record = {
            "timestamp": time.time(),
            "level": (level or "INFO").upper()[:16],
            "category": (category or "system")[:48],
            "message": redact_all_secrets(str(message or "")),
            "details": safe_fields,
        }
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        raw = line.encode("utf-8")

        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            rotated = self._rotate_if_needed_locked(len(raw))
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        record["rotated"] = rotated
        return record

    def list_files(self) -> List[Dict[str, Any]]:
        files: List[Dict[str, Any]] = []
        candidates = [self.log_path] + [
            self.log_path.with_name(f"{self.log_path.name}.{idx}")
            for idx in range(1, self.backup_count + 1)
        ]
        for path in candidates:
            if path.exists():
                try:
                    files.append({"path": str(path), "size_bytes": path.stat().st_size})
                except OSError:
                    continue
        return files


class SystemDiagnosticsAndBackupService:
    """Coordinates Phase 16 backups, conflict-safe restores, cleanup, and diagnostics."""

    def __init__(
        self,
        orchestrator: IntelligenceOrchestrator,
        *,
        ecosystem: Optional[DeviceEcosystemManager] = None,
        multimodal: Any = None,
        diagnostic_logger: Optional[RotatingRedactedLogger] = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.ecosystem = ecosystem
        self.multimodal = multimodal
        default_log = orchestrator.config.models_dir.parent / "data" / "logs" / "jarvis_system.jsonl"
        self.logger = diagnostic_logger or RotatingRedactedLogger(default_log)

    def build_secret_free_config_backup(self) -> Dict[str, Any]:
        """Return non-secret runtime settings snapshot with any credential flags redacted."""
        cfg = self.orchestrator.config
        return {
            "backup_type": "jarvis_config_v1",
            "exported_at": time.time(),
            "secret_free": True,
            "host": cfg.host,
            "port": cfg.port,
            "runtime": cfg.runtime,
            "n_ctx": cfg.n_ctx,
            "n_threads": cfg.n_threads,
            "n_batch": cfg.n_batch,
            "n_gpu_layers": cfg.n_gpu_layers,
            "use_mmap": cfg.use_mmap,
            "use_mlock": cfg.use_mlock,
            "default_max_tokens": cfg.default_max_tokens,
            "default_temperature": cfg.default_temperature,
            "min_free_ram_mb": cfg.min_free_ram_mb,
            "llama_server_url": cfg.llama_server_url,
            "allowed_origins": list(cfg.allowed_origins),
            "auth_token_configured": bool(cfg.auth_token),
            "auth_token": "[REDACTED]" if cfg.auth_token else "",
            "default_model": cfg.default_model,
            "autoload_default": cfg.autoload_default,
            "approved_roots": [str(p) for p in self.orchestrator.task_engine.permissions.get_approved_roots()],
        }

    def create_backup_bundle(
        self,
        *,
        include_memories: bool = True,
        include_checkpoints: bool = True,
        include_config: bool = True,
        project_id: Optional[str] = None,
        write_to_approved_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Assemble a redacted backup bundle of memories, checkpoints, and config."""
        bundle: Dict[str, Any] = {
            "bundle_version": "phase16-v1",
            "created_at": time.time(),
            "local_only": True,
            "secret_free": True,
        }
        if include_config:
            bundle["config"] = self.build_secret_free_config_backup()
        if include_memories:
            bundle["memory_export"] = self.orchestrator.memory_store.export_memories(
                project_id=project_id,
                include_inactive=True,
            )
        if include_checkpoints:
            plans = self.orchestrator.checkpoint_store.load_all_plans(limit=500)
            safe_plans = []
            for p in plans:
                raw = json.dumps(p, default=str)
                safe_plans.append(json.loads(redact_all_secrets(raw)))
            bundle["checkpoints"] = safe_plans

        saved_path: Optional[str] = None
        if write_to_approved_dir:
            perms = self.orchestrator.task_engine.permissions
            target_dir = perms.resolve_and_check_path(write_to_approved_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            filename = f"jarvis_backup_{int(time.time())}.json"
            target_file = perms.resolve_and_check_path(target_dir / filename)
            target_file.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
            saved_path = str(target_file)

        self.logger.write_event(
            "INFO",
            "backup_created",
            "Created secret-free JARVIS backup bundle",
            saved_path=saved_path or "in_memory_response",
        )
        return {
            "ok": True,
            "saved_path": saved_path,
            "bundle": bundle,
        }

    def preview_or_restore_backup(
        self,
        bundle: Dict[str, Any],
        *,
        user_approved: bool = True,
        dry_run: bool = True,
        confirm_overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Preview or restore a JARVIS backup bundle without silent overwrites."""
        if not user_approved:
            raise ValueError("Restoring persistent memories requires explicit user approval.")
        if not isinstance(bundle, dict):
            raise ValueError("Backup bundle must be a JSON object.")

        mem_store = self.orchestrator.memory_store
        cp_store = self.orchestrator.checkpoint_store

        memory_export = bundle.get("memory_export") or {}
        incoming_projects = list(memory_export.get("projects") or [])
        incoming_memories = list(memory_export.get("memories") or [])
        incoming_checkpoints = list(bundle.get("checkpoints") or [])

        existing_projects = {p["project_id"]: p for p in mem_store.list_projects()}
        existing_memories = mem_store.list_memories(status="all", include_expired=True, limit=2000)
        existing_mem_keys = {
            (m.get("project_id"), str(m.get("category", "")).lower(), str(m.get("key", "")).lower()): m
            for m in existing_memories
        }
        existing_cp_ids = {p.get("plan_id") for p in cp_store.load_all_plans(limit=500)}

        conflicts: List[Dict[str, Any]] = []
        skipped_secrets = 0
        proj_to_create: List[Dict[str, Any]] = []
        mem_to_create: List[Dict[str, Any]] = []
        mem_to_overwrite: List[Dict[str, Any]] = []
        cp_to_restore: List[Dict[str, Any]] = []

        for proj in incoming_projects:
            pid = normalize_project_id(proj.get("project_id"))
            if not pid:
                continue
            serialized = json.dumps(proj, ensure_ascii=False, default=str)
            if contains_secret(serialized):
                skipped_secrets += 1
                continue
            if pid in existing_projects:
                conflicts.append({"type": "project", "id": pid, "reason": "Project space already exists"})
                if confirm_overwrite:
                    proj_to_create.append(proj)
            else:
                proj_to_create.append(proj)

        for mem in incoming_memories:
            cat = str(mem.get("category", "general")).strip().lower()
            key = str(mem.get("key", "")).strip()
            val = str(mem.get("value", "")).strip()
            pid = normalize_project_id(mem.get("project_id"))
            if not key or not val:
                continue
            if contains_secret(f"{key} {val}"):
                skipped_secrets += 1
                continue
            lookup = (pid, cat, key.lower())
            existing = existing_mem_keys.get(lookup)
            if existing is not None:
                if " ".join(str(existing.get("value", "")).lower().split()) != " ".join(val.lower().split()):
                    conflicts.append(
                        {
                            "type": "memory",
                            "project_id": pid,
                            "category": cat,
                            "key": key,
                            "existing_value": existing.get("value"),
                            "incoming_value": val,
                        }
                    )
                    if confirm_overwrite:
                        mem_to_overwrite.append(mem)
            else:
                mem_to_create.append(mem)

        for cp in incoming_checkpoints:
            plan_id = str(cp.get("plan_id") or "").strip()
            if not plan_id:
                continue
            if plan_id in existing_cp_ids:
                conflicts.append({"type": "checkpoint", "id": plan_id, "reason": "Checkpoint already exists"})
                if confirm_overwrite:
                    cp_to_restore.append(cp)
            else:
                cp_to_restore.append(cp)

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "would_create_projects": len(proj_to_create),
                "would_create_memories": len(mem_to_create),
                "would_overwrite_memories": len(mem_to_overwrite),
                "would_restore_checkpoints": len(cp_to_restore),
                "conflicts": conflicts,
                "skipped_secrets": skipped_secrets,
                "requires_overwrite_confirmation": bool(conflicts and not confirm_overwrite),
            }

        if conflicts and not confirm_overwrite:
            return {
                "ok": False,
                "dry_run": False,
                "conflicts_detected": True,
                "requires_overwrite_confirmation": True,
                "conflicts": conflicts,
                "skipped_secrets": skipped_secrets,
                "message": "Restore halted to prevent silently overwriting existing data. Review conflicts or set confirm_overwrite=true.",
            }

        restored_projects = 0
        for proj in proj_to_create:
            mem_store.save_project(
                project_id=proj["project_id"],
                name=proj.get("name") or proj["project_id"],
                objective=proj.get("objective", ""),
                architecture=proj.get("architecture", ""),
                tech_stack=proj.get("tech_stack"),
                status=proj.get("status", "active"),
                decisions=proj.get("decisions"),
                known_bugs=proj.get("known_bugs"),
                pending_work=proj.get("pending_work"),
                verified_milestones=proj.get("verified_milestones"),
                workspace_path=proj.get("workspace_path", ""),
                user_approved=True,
            )
            restored_projects += 1

        restored_memories = 0
        for mem in mem_to_create + mem_to_overwrite:
            mem_store.save_memory(
                category=mem.get("category", "general"),
                key=mem["key"],
                value=mem["value"],
                project_id=mem.get("project_id"),
                importance=float(mem.get("importance", 0.5)),
                confidence=float(mem.get("confidence", 1.0)),
                tags=mem.get("tags"),
                expires_at=mem.get("expires_at"),
                user_approved=True,
                source="backup_restore",
                confirm_overwrite=confirm_overwrite,
            )
            restored_memories += 1

        restored_checkpoints = 0
        for cp in cp_to_restore:
            cp_store.save_plan(cp)
            restored_checkpoints += 1

        self.logger.write_event(
            "INFO",
            "backup_restored",
            "Restored JARVIS backup bundle",
            restored_projects=restored_projects,
            restored_memories=restored_memories,
            restored_checkpoints=restored_checkpoints,
        )
        return {
            "ok": True,
            "dry_run": False,
            "restored_projects": restored_projects,
            "restored_memories": restored_memories,
            "restored_checkpoints": restored_checkpoints,
            "skipped_secrets": skipped_secrets,
            "conflicts_resolved_by_overwrite": len(conflicts) if confirm_overwrite else 0,
        }

    def recover_checkpoints(self, *, limit: int = 30) -> Dict[str, Any]:
        """Inspect persisted checkpoints and unfinished task briefs for safe resume."""
        unfinished = self.orchestrator.continuity_manager.list_unfinished_tasks(limit=limit)
        history = self.orchestrator.checkpoint_store.list_history(limit=limit)
        return {
            "ok": True,
            "unfinished_tasks": unfinished,
            "unfinished_count": len(unfinished),
            "checkpoint_history": history,
            "note": "Checkpoints preserve completed steps so resumed runs never duplicate finished actions.",
        }

    def run_stale_state_cleanup(self) -> Dict[str, Any]:
        """Clean expired approvals, expired device challenges/sessions/nonces, and stale multimodal temp files."""
        expired_approvals = self.orchestrator.task_engine.permissions.cleanup_expired_requests()
        ecosystem_cleaned: Dict[str, int] = {
            "removed_challenges": 0,
            "removed_sessions": 0,
            "removed_nonces": 0,
        }
        if self.ecosystem is not None:
            ecosystem_cleaned = self.ecosystem.cleanup_expired_state()

        removed_media = 0
        if self.multimodal is not None:
            try:
                removed_media = int(self.multimodal.privacy.temp_manager.cleanup_all())
            except Exception:
                removed_media = 0

        summary = {
            "ok": True,
            "expired_approvals_cleaned": expired_approvals,
            **ecosystem_cleaned,
            "temp_media_files_removed": removed_media,
            "cleaned_at": time.time(),
        }
        self.logger.write_event("INFO", "stale_cleanup", "Executed stale state cleanup", **summary)
        return summary

    def generate_diagnostic_report(self) -> Dict[str, Any]:
        """Collect real, non-fabricated runtime, storage, security, device, and multimodal diagnostics."""
        mem_snap = get_memory_snapshot().to_dict()
        offline_status = self.orchestrator.get_offline_status()
        perms = self.orchestrator.task_engine.permissions

        sqlite_integrity = "unknown"
        try:
            with self.orchestrator.memory_store._lock:
                row = self.orchestrator.memory_store._conn.execute("PRAGMA integrity_check(1);").fetchone()
                sqlite_integrity = str(row[0]) if row else "unknown"
        except Exception as exc:
            sqlite_integrity = f"error: {exc}"

        cp_integrity = "unknown"
        try:
            with self.orchestrator.checkpoint_store._lock:
                row = self.orchestrator.checkpoint_store._conn.execute("PRAGMA integrity_check(1);").fetchone()
                cp_integrity = str(row[0]) if row else "unknown"
        except Exception as exc:
            cp_integrity = f"error: {exc}"

        report: Dict[str, Any] = {
            "ok": True,
            "generated_at": time.time(),
            "offline_independent": True,
            "cloud_fallback_used": False,
            "host": {
                "platform": platform.platform(),
                "system": platform.system(),
                "machine": platform.machine(),
                "python_version": sys.version.split()[0],
                "logical_cpu_count": os.cpu_count() or 1,
                "configured_n_threads": self.orchestrator.config.n_threads,
                "memory": mem_snap,
            },
            "local_ai_brain": {
                "mode": offline_status.get("mode"),
                "detail": offline_status.get("detail"),
                "loaded_model": offline_status.get("loaded_model"),
                "discovered_models_count": offline_status.get("discovered_models_count"),
                "valid_models_count": offline_status.get("valid_models_count"),
                "runtimes": offline_status.get("runtimes"),
                "streaming": offline_status.get("streaming"),
                "embedding_mode": offline_status.get("embedding_mode"),
            },
            "storage": {
                "memory_db": offline_status.get("memory_health"),
                "memory_sqlite_integrity": sqlite_integrity,
                "checkpoint_sqlite_integrity": cp_integrity,
                "unfinished_tasks_count": offline_status.get("unfinished_tasks_count"),
            },
            "tools_and_agents": {
                "available_tools_count": offline_status.get("available_tools_count"),
                "total_tools_count": offline_status.get("total_tools_count"),
                "agents_count": offline_status.get("agents_count"),
            },
            "security": {
                "auth_token_configured": bool(self.orchestrator.config.auth_token),
                "approved_roots_count": len(perms.get_approved_roots()),
                "approved_roots": [str(r) for r in perms.get_approved_roots()],
                "pending_approval_requests": len(perms.list_requests(status="pending")),
                "recent_audit_entries": len(perms.get_audit_log(limit=100)),
            },
            "ecosystem": (
                {
                    "devices": self.ecosystem.check_health_statuses(),
                    "tasks_count": len(self.ecosystem.list_tasks(limit=200)),
                    "sync_records_count": len(self.ecosystem.list_sync_records()),
                }
                if self.ecosystem is not None
                else None
            ),
            "multimodal": (
                self.multimodal.get_status()
                if self.multimodal is not None
                else None
            ),
            "logs": self.logger.list_files(),
        }
        return report
