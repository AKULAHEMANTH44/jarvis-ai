"""Phase 9B: Real File and Folder Management Agent with rollback & safety guards."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..runtime.base import LocalAIBackendError
from .models import PermissionAction
from .permission_manager import DevicePermissionManager, is_secret_path

MAX_READ_BYTES = 512 * 1024  # 512 KB cap for safe text reads
MAX_SEARCH_RESULTS = 200
MAX_DUPLICATE_FILE_BYTES = 50 * 1024 * 1024  # 50 MB per-file hash cap

_EXTENSION_CATEGORIES: Dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".xlsx": "Spreadsheets",
    ".xls": "Spreadsheets",
    ".csv": "Spreadsheets",
    ".pptx": "Presentations",
    ".ppt": "Presentations",
    ".py": "Code",
    ".js": "Code",
    ".ts": "Code",
    ".tsx": "Code",
    ".jsx": "Code",
    ".java": "Code",
    ".c": "Code",
    ".cpp": "Code",
    ".h": "Code",
    ".html": "Code",
    ".css": "Code",
    ".json": "Code",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
    ".svg": "Images",
    ".webp": "Images",
    ".zip": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".7z": "Archives",
}


class FileOperationError(LocalAIBackendError):
    code = "FILE_OPERATION_ERROR"
    status_code = 400


@dataclass
class RollbackRecord:
    rollback_id: str
    operation: str
    created_paths: List[Path] = field(default_factory=list)
    backup_copies: List[tuple[Path, Path]] = field(default_factory=list)  # (backup_file, original_dest)
    moved_pairs: List[tuple[Path, Path]] = field(default_factory=list)  # (new_path, old_path)
    created_at: float = field(default_factory=time.time)
    rolled_back: bool = False


def parse_natural_folder_command(text: str) -> Optional[Dict[str, Any]]:
    """Parse commands like:
    'create a folder called College Projects on my Desktop and inside it create Python, Java and Web Development folders.'
    """
    cleaned = text.strip()
    m = re.search(
        r"create\s+(?:a\s+)?(?:folder|directory)\s+(?:called|named)\s+[\"']?([^\"',.]+?)[\"']?"
        r"(?:\s+(?:on|in)\s+(?:my\s+)?(desktop|documents|downloads|home))?"
        r"(?:\s+(?:and\s+)?(?:inside\s+(?:it\s+)?|with\s+)(?:create\s+)?(.+?)(?:\s+folders?|\s+directories)?\.?)?$",
        cleaned,
        re.IGNORECASE,
    )
    if not m:
        return None
    root_name = m.group(1).strip().strip("'\"")
    location = (m.group(2) or "").strip().lower() or None
    sub_raw = (m.group(3) or "").strip()
    subfolders: List[str] = []
    if sub_raw:
        # Split on commas and " and "
        parts = re.split(r"\s*,\s*|\s+and\s+", sub_raw)
        for part in parts:
            name = re.sub(r"^(?:the|a|an)\s+", "", part.strip(), flags=re.IGNORECASE)
            name = re.sub(r"\s+(?:folder|folders|directory|directories)$", "", name, flags=re.IGNORECASE).strip()
            if name and name not in subfolders:
                subfolders.append(name)
    return {
        "root_folder": root_name,
        "known_location": location,
        "subfolders": subfolders,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class FileSystemAgent:
    """Performs verified, rollback-capable file and folder operations inside approved roots."""

    def __init__(
        self,
        permissions: DevicePermissionManager,
        *,
        backup_dir: Optional[Path] = None,
    ) -> None:
        self.permissions = permissions
        self._backup_dir = (
            Path(backup_dir).resolve()
            if backup_dir is not None
            else Path(tempfile.gettempdir()) / "jarvis_fs_rollback"
        )
        self._rollbacks: Dict[str, RollbackRecord] = {}
        self._lock = threading.RLock()

    def _register_rollback(self, record: RollbackRecord) -> str:
        with self._lock:
            self._rollbacks[record.rollback_id] = record
        return record.rollback_id

    def _snapshot_file(self, src: Path) -> Path:
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        snap = self._backup_dir / f"{uuid.uuid4().hex}_{src.name}"
        shutil.copy2(src, snap)
        return snap

    def create_folder(self, folder_path: str | Path) -> Dict[str, Any]:
        target = self.permissions.resolve_and_check_path(folder_path)
        existed = target.exists()
        created: List[Path] = []
        if not existed:
            # Record which missing segments we actually create for clean rollback.
            missing: List[Path] = []
            cur = target
            while not cur.exists() and cur.parent != cur:
                missing.append(cur)
                cur = cur.parent
            target.mkdir(parents=True, exist_ok=True)
            created = missing  # deepest first

        verified = target.exists() and target.is_dir()
        rb_id = self._register_rollback(
            RollbackRecord(rollback_id=f"rb-{uuid.uuid4().hex[:10]}", operation="create_folder", created_paths=created)
        )
        self.permissions.record_audit("file_create_folder", str(target), "success" if verified else "failed")
        return {
            "ok": verified,
            "path": str(target),
            "already_existed": existed,
            "verified_exists": verified,
            "rollback_id": rb_id,
        }

    def create_directory_tree(
        self,
        base_dir: str | Path,
        root_folder: str,
        subfolders: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Create a root folder and nested subfolders, verifying every single directory exists."""
        base = self.permissions.resolve_and_check_path(base_dir)
        root_target = self.permissions.resolve_and_check_path(base / root_folder)

        targets = [root_target]
        for sub in subfolders or []:
            clean_sub = sub.strip()
            if not clean_sub:
                continue
            targets.append(self.permissions.resolve_and_check_path(root_target / clean_sub))

        created_paths: List[Path] = []
        for t in targets:
            if not t.exists():
                t.mkdir(parents=True, exist_ok=True)
                created_paths.append(t)

        verified_map = {str(t): (t.exists() and t.is_dir()) for t in targets}
        all_ok = all(verified_map.values())
        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="create_directory_tree",
                created_paths=list(reversed(created_paths)),
            )
        )
        self.permissions.record_audit("create_directory_tree", str(root_target), "success" if all_ok else "failed")
        return {
            "ok": all_ok,
            "root_path": str(root_target),
            "directories": [str(t) for t in targets],
            "created_count": len(created_paths),
            "verified_all_exist": all_ok,
            "verification": verified_map,
            "rollback_id": rb_id,
        }

    def create_file(
        self,
        file_path: str | Path,
        content: str | bytes,
        *,
        overwrite: bool = False,
        approval_token: Optional[str] = None,
        encoding: str = "utf-8",
    ) -> Dict[str, Any]:
        target = self.permissions.resolve_and_check_path(file_path)
        existed = target.exists()
        backups: List[tuple[Path, Path]] = []
        created: List[Path] = []

        if existed:
            if target.is_dir():
                raise FileOperationError(f"Target '{target}' is an existing directory.")
            if not overwrite:
                raise FileOperationError(
                    f"File '{target}' already exists. Pass overwrite=true with an approval token to replace it.",
                    details={"path": str(target), "overwrite_protected": True},
                )
            self.permissions.require_or_consume_approval(
                PermissionAction.FILE_OVERWRITE,
                str(target),
                f"Overwrite existing file '{target.name}'",
                approval_token=approval_token,
            )
            snap = self._snapshot_file(target)
            backups.append((snap, target))
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            created.append(target)

        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding=encoding)

        verified = target.exists() and target.is_file()
        size_bytes = target.stat().st_size if verified else 0
        sha256 = _sha256_file(target) if verified else None
        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="create_file",
                created_paths=created,
                backup_copies=backups,
            )
        )
        self.permissions.record_audit("file_write", str(target), "success" if verified else "failed")
        return {
            "ok": verified,
            "path": str(target),
            "overwritten": existed,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "rollback_id": rb_id,
        }

    def rename_path(
        self,
        source_path: str | Path,
        new_name: str,
        *,
        overwrite: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        if "/" in new_name or "\\" in new_name or ".." in new_name:
            raise FileOperationError("new_name must be a single filename without path separators.")
        src = self.permissions.resolve_and_check_path(source_path)
        if not src.exists():
            raise FileOperationError(f"Source path '{src}' does not exist.")
        dst = self.permissions.resolve_and_check_path(src.parent / new_name.strip())
        return self.move_path(src, dst, overwrite=overwrite, approval_token=approval_token)

    def copy_path(
        self,
        source_path: str | Path,
        dest_path: str | Path,
        *,
        overwrite: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        src = self.permissions.resolve_and_check_path(source_path)
        dst = self.permissions.resolve_and_check_path(dest_path)
        if not src.exists():
            raise FileOperationError(f"Source path '{src}' does not exist.")

        backups: List[tuple[Path, Path]] = []
        created: List[Path] = []
        if dst.exists():
            if not overwrite:
                raise FileOperationError(f"Destination '{dst}' already exists (overwrite protected).")
            self.permissions.require_or_consume_approval(
                PermissionAction.FILE_OVERWRITE,
                str(dst),
                f"Overwrite '{dst.name}' via copy",
                approval_token=approval_token,
            )
            if dst.is_file():
                backups.append((self._snapshot_file(dst), dst))
        else:
            created.append(dst)

        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=overwrite, symlinks=False)
        else:
            shutil.copy2(src, dst)

        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="copy_path",
                created_paths=created,
                backup_copies=backups,
            )
        )
        return {
            "ok": dst.exists(),
            "source": str(src),
            "destination": str(dst),
            "rollback_id": rb_id,
        }

    def move_path(
        self,
        source_path: str | Path,
        dest_path: str | Path,
        *,
        overwrite: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        src = self.permissions.resolve_and_check_path(source_path)
        dst = self.permissions.resolve_and_check_path(dest_path)
        if not src.exists():
            raise FileOperationError(f"Source path '{src}' does not exist.")
        if dst.exists():
            if not overwrite:
                raise FileOperationError(f"Destination '{dst}' already exists (overwrite protected).")
            self.permissions.require_or_consume_approval(
                PermissionAction.FILE_OVERWRITE,
                str(dst),
                f"Overwrite '{dst.name}' via move",
                approval_token=approval_token,
            )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="move_path",
                moved_pairs=[(dst, src)],
            )
        )
        self.permissions.record_audit("file_move", f"{src} -> {dst}", "success")
        return {
            "ok": dst.exists() and not src.exists(),
            "source": str(src),
            "destination": str(dst),
            "rollback_id": rb_id,
        }

    def delete_path(
        self,
        target_path: str | Path,
        *,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        target = self.permissions.resolve_and_check_path(target_path)
        if not target.exists():
            raise FileOperationError(f"Path '{target}' does not exist.")
        self.permissions.require_or_consume_approval(
            PermissionAction.FILE_DELETE,
            str(target),
            f"Delete '{target.name}'",
            approval_token=approval_token,
        )
        backups: List[tuple[Path, Path]] = []
        if target.is_file():
            backups.append((self._snapshot_file(target), target))
            target.unlink()
        else:
            shutil.rmtree(target)

        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="delete_path",
                backup_copies=backups,
            )
        )
        self.permissions.record_audit("file_delete", str(target), "success")
        return {
            "ok": not target.exists(),
            "deleted_path": str(target),
            "recoverable": bool(backups),
            "rollback_id": rb_id,
        }

    def read_document(self, file_path: str | Path, max_bytes: int = MAX_READ_BYTES) -> Dict[str, Any]:
        target = self.permissions.resolve_and_check_path(file_path)
        if not target.exists() or not target.is_file():
            raise FileOperationError(f"File '{target}' does not exist.")
        size = target.stat().st_size
        cap = min(max(1024, max_bytes), MAX_READ_BYTES)
        with target.open("rb") as fh:
            raw = fh.read(cap)
        truncated = size > cap
        text = raw.decode("utf-8", errors="replace")
        return {
            "ok": True,
            "path": str(target),
            "size_bytes": size,
            "truncated": truncated,
            "content": text,
        }

    def search_files(
        self,
        root_dir: str | Path,
        *,
        name_pattern: str = "*",
        contains_text: Optional[str] = None,
        max_results: int = 100,
    ) -> Dict[str, Any]:
        base = self.permissions.resolve_and_check_path(root_dir)
        if not base.exists() or not base.is_dir():
            raise FileOperationError(f"Directory '{base}' does not exist.")
        limit = min(max(1, max_results), MAX_SEARCH_RESULTS)
        needle = contains_text.lower() if contains_text else None
        matches: List[Dict[str, Any]] = []

        for path in base.rglob(name_pattern):
            if len(matches) >= limit:
                break
            if path.is_symlink() or is_secret_path(path):
                continue
            if not path.is_file():
                continue
            if needle:
                try:
                    if path.stat().st_size > MAX_READ_BYTES:
                        continue
                    data = path.read_text(encoding="utf-8", errors="ignore").lower()
                    if needle not in data:
                        continue
                except OSError:
                    continue
            matches.append(
                {
                    "path": str(path),
                    "relative_path": path.relative_to(base).as_posix(),
                    "size_bytes": path.stat().st_size,
                }
            )
        return {"ok": True, "root": str(base), "count": len(matches), "matches": matches}

    def organize_folder(
        self,
        folder_path: str | Path,
        *,
        dry_run: bool = True,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        base = self.permissions.resolve_and_check_path(folder_path)
        if not base.exists() or not base.is_dir():
            raise FileOperationError(f"Folder '{base}' does not exist.")

        planned_moves: List[Dict[str, str]] = []
        for entry in sorted(base.iterdir()):
            if not entry.is_file() or entry.is_symlink() or is_secret_path(entry):
                continue
            category = _EXTENSION_CATEGORIES.get(entry.suffix.lower(), "Other")
            dest = base / category / entry.name
            if not dest.exists():
                planned_moves.append({"source": str(entry), "destination": str(dest), "category": category})

        if dry_run:
            return {"ok": True, "dry_run": True, "planned_moves": planned_moves, "count": len(planned_moves)}

        if len(planned_moves) > 1:
            self.permissions.require_or_consume_approval(
                PermissionAction.BULK_MOVE,
                str(base),
                f"Organize {len(planned_moves)} files into category subfolders",
                approval_token=approval_token,
                details={"file_count": len(planned_moves)},
            )

        moved_pairs: List[tuple[Path, Path]] = []
        for item in planned_moves:
            src = Path(item["source"])
            dst = Path(item["destination"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved_pairs.append((dst, src))

        rb_id = self._register_rollback(
            RollbackRecord(
                rollback_id=f"rb-{uuid.uuid4().hex[:10]}",
                operation="organize_folder",
                moved_pairs=moved_pairs,
            )
        )
        return {
            "ok": True,
            "dry_run": False,
            "moved_count": len(moved_pairs),
            "moves": planned_moves,
            "rollback_id": rb_id,
        }

    def create_backup(self, source_dir: str | Path, archive_path: str | Path) -> Dict[str, Any]:
        src = self.permissions.resolve_and_check_path(source_dir)
        dst = self.permissions.resolve_and_check_path(archive_path)
        if not src.exists():
            raise FileOperationError(f"Source '{src}' does not exist.")
        if dst.suffix.lower() != ".zip":
            dst = dst.with_suffix(".zip")
        dst.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
                count = 1
            else:
                for root, dirs, files in os.walk(src, followlinks=False):
                    dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
                    for fname in files:
                        fp = Path(root) / fname
                        if fp.is_symlink() or is_secret_path(fp) or fp.resolve() == dst.resolve():
                            continue
                        zf.write(fp, arcname=fp.relative_to(src).as_posix())
                        count += 1
        return {
            "ok": dst.exists(),
            "archive_path": str(dst),
            "files_archived": count,
            "size_bytes": dst.stat().st_size,
        }

    def find_duplicates(self, folder_path: str | Path) -> Dict[str, Any]:
        base = self.permissions.resolve_and_check_path(folder_path)
        if not base.exists() or not base.is_dir():
            raise FileOperationError(f"Folder '{base}' does not exist.")
        by_size: Dict[int, List[Path]] = {}
        for p in base.rglob("*"):
            if not p.is_file() or p.is_symlink() or is_secret_path(p):
                continue
            try:
                sz = p.stat().st_size
            except OSError:
                continue
            if 0 < sz <= MAX_DUPLICATE_FILE_BYTES:
                by_size.setdefault(sz, []).append(p)

        groups: List[Dict[str, Any]] = []
        for sz, paths in by_size.items():
            if len(paths) < 2:
                continue
            by_hash: Dict[str, List[str]] = {}
            for p in paths:
                digest = _sha256_file(p)
                by_hash.setdefault(digest, []).append(str(p))
            for digest, dup_paths in by_hash.items():
                if len(dup_paths) >= 2:
                    groups.append({"sha256": digest, "size_bytes": sz, "files": sorted(dup_paths)})

        return {"ok": True, "root": str(base), "duplicate_groups": groups, "group_count": len(groups)}

    def summarize_folder(self, folder_path: str | Path) -> Dict[str, Any]:
        base = self.permissions.resolve_and_check_path(folder_path)
        if not base.exists() or not base.is_dir():
            raise FileOperationError(f"Folder '{base}' does not exist.")
        total_files = 0
        total_dirs = 0
        total_bytes = 0
        ext_counts: Dict[str, int] = {}
        for root, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            total_dirs += len(dirs)
            for fname in files:
                fp = Path(root) / fname
                if fp.is_symlink() or is_secret_path(fp):
                    continue
                total_files += 1
                try:
                    total_bytes += fp.stat().st_size
                except OSError:
                    pass
                ext = fp.suffix.lower() or "<no_ext>"
                ext_counts[ext] = ext_counts.get(ext, 0) + 1
        return {
            "ok": True,
            "path": str(base),
            "total_files": total_files,
            "total_subdirectories": total_dirs,
            "total_bytes": total_bytes,
            "extensions": dict(sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        }

    def rollback(self, rollback_id: str) -> Dict[str, Any]:
        """Undo a previously recorded file/folder operation."""
        with self._lock:
            rec = self._rollbacks.get(rollback_id)
        if rec is None:
            raise FileOperationError(f"Rollback record '{rollback_id}' not found.")
        if rec.rolled_back:
            return {"ok": True, "already_rolled_back": True, "rollback_id": rollback_id}

        restored: List[str] = []
        removed: List[str] = []

        # Reverse moves
        for new_p, old_p in reversed(rec.moved_pairs):
            if new_p.exists() and not old_p.exists():
                old_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new_p), str(old_p))
                restored.append(str(old_p))

        # Restore backup snapshots (overwritten/deleted files)
        for snap, orig in rec.backup_copies:
            if snap.exists():
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(snap, orig)
                restored.append(str(orig))

        # Remove newly created files/folders
        for p in rec.created_paths:
            if p.exists():
                if p.is_file():
                    p.unlink()
                    removed.append(str(p))
                elif p.is_dir():
                    try:
                        p.rmdir()
                        removed.append(str(p))
                    except OSError:
                        pass

        rec.rolled_back = True
        self.permissions.record_audit("rollback", rollback_id, "success", f"restored={len(restored)} removed={len(removed)}")
        return {
            "ok": True,
            "rollback_id": rollback_id,
            "operation": rec.operation,
            "restored": restored,
            "removed": removed,
        }
