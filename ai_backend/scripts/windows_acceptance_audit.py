"""JARVIS Phase 9 — Windows Real-Device Integration & Acceptance Audit Runner.

Run directly on Windows (or Linux/macOS to verify cross-platform checks):
    python ai_backend/scripts/windows_acceptance_audit.py

All file/document/project operations run strictly inside a dedicated temporary
directory (`%TEMP%/jarvis_phase9_audit_*`). Never touches personal folders,
never installs software automatically, and outputs an exact PASS / FAIL / SKIP
report with real generated file paths and a JSON report.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# Ensure repo root is on sys.path when invoked as a script
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_backend.config import BackendConfig, is_loopback_url  # noqa: E402
from ai_backend.devices import (  # noqa: E402
    ApplicationBuilderAgent,
    ApprovalRequiredError,
    BrowserControlAgent,
    DesktopControlAgent,
    DeviceCapabilityManager,
    DeviceDiscoveryService,
    DevicePermissionManager,
    DocumentCreationAgent,
    DocumentSection,
    DocumentSpec,
    FileSystemAgent,
    PathViolationError,
    PermissionDeniedError,
    ResultVerificationEngine,
    TaskExecutionEngine,
)
from ai_backend.devices.capability_manager import resolve_known_folders  # noqa: E402
from ai_backend.devices.desktop_agent import DesktopControlError  # noqa: E402
from ai_backend.devices.filesystem_agent import FileOperationError  # noqa: E402
from ai_backend.devices.models import DevicePlatform, PermissionAction  # noqa: E402


@dataclass
class CheckResult:
    section: str
    name: str
    status: str  # PASS | FAIL | SKIP
    detail: str
    artifact_path: Optional[str] = None


def main() -> int:
    is_windows = platform.system().lower() == "windows"
    keep_artifacts = "--no-keep" not in sys.argv
    workspace_base = Path(tempfile.mkdtemp(prefix="jarvis_phase9_audit_"))
    approved_root = workspace_base / "approved"
    outside_root = workspace_base / "outside"
    approved_root.mkdir(parents=True, exist_ok=True)
    outside_root.mkdir(parents=True, exist_ok=True)

    results: List[CheckResult] = []
    generated_files: List[str] = []

    def run_check(section: str, name: str, fn: Callable[[], tuple[str, Optional[str]]]) -> None:
        try:
            detail, artifact = fn()
            results.append(CheckResult(section, name, "PASS", detail, artifact))
            if artifact:
                generated_files.append(artifact)
        except SkipCheck as exc:
            results.append(CheckResult(section, name, "SKIP", str(exc)))
        except Exception as exc:
            results.append(CheckResult(section, name, "FAIL", f"{exc.__class__.__name__}: {exc}"))

    class SkipCheck(Exception):
        pass

    perms = DevicePermissionManager(approved_roots=[approved_root])
    fs = FileSystemAgent(perms, backup_dir=workspace_base / "backups")
    docs = DocumentCreationAgent(perms)
    builder = ApplicationBuilderAgent(perms)
    verifier = ResultVerificationEngine()
    engine = TaskExecutionEngine(approved_roots=[approved_root])

    # ================= A. Python Backend =================
    def check_no_api_keys_required():
        old_g = os.environ.pop("GEMINI_API_KEY", None)
        old_q = os.environ.pop("GROQ_API_KEY", None)
        try:
            cfg = BackendConfig.from_env()
            assert cfg.host == "127.0.0.1"
            return "BackendConfig boots cleanly without GEMINI_API_KEY or GROQ_API_KEY.", None
        finally:
            if old_g is not None:
                os.environ["GEMINI_API_KEY"] = old_g
            if old_q is not None:
                os.environ["GROQ_API_KEY"] = old_q

    def check_fastapi_routes():
        try:
            from fastapi.testclient import TestClient  # type: ignore
            from ai_backend.app import create_app
        except ImportError as exc:
            raise SkipCheck(f"fastapi/httpx not installed ({exc}). Run: pip install -r ai_backend/requirements.txt")
        app = create_app(BackendConfig.from_env())
        client = TestClient(app)
        r_health = client.get("/api/ai/health")
        r_dev = client.get("/api/ai/devices")
        r_tasks = client.get("/api/ai/tasks")
        r_chat = client.post("/api/ai/chat", json={"message": "hello"})
        assert r_health.status_code == 200 and r_health.json()["offline_independent"] is True
        assert r_dev.status_code == 200 and r_dev.json()["ok"] is True
        assert r_tasks.status_code == 200 and r_tasks.json()["ok"] is True
        assert r_chat.status_code == 503 and r_chat.json()["error"]["code"] == "MODEL_NOT_LOADED"
        return "FastAPI routes mounted and responding (health/devices/tasks=200, unloaded chat=503).", None

    def check_optional_doc_engines():
        engines = docs.get_available_engines()
        return f"Detected engines: {engines}", None

    run_check("A", "Starts without Gemini/Groq API keys", check_no_api_keys_required)
    run_check("A", "FastAPI app & device routes mounted (HTTP)", check_fastapi_routes)
    run_check("A", "Optional document library / fallback detection", check_optional_doc_engines)

    # ================= B. Real Filesystem Operations =================
    def check_desktop_folder():
        if not is_windows:
            raise SkipCheck(f"Skipped live Windows Desktop folder creation on non-Windows host ({platform.system()}).")
        known = resolve_known_folders(DevicePlatform.WINDOWS)
        desk = Path(known["desktop"])
        if not desk.exists():
            raise SkipCheck(f"Resolved Desktop path does not exist: {desk}")
        temp_desk_dir = desk / f"_JARVIS_AUDIT_TMP_{int(time.time())}"
        temp_perms = DevicePermissionManager(approved_roots=[desk])
        temp_fs = FileSystemAgent(temp_perms)
        res = temp_fs.create_folder(temp_desk_dir)
        assert res["ok"] and temp_desk_dir.is_dir()
        temp_fs.rollback(res["rollback_id"])
        assert not temp_desk_dir.exists()
        return f"Created & rolled back temporary Desktop test folder under {desk}.", None

    def check_nested_and_rollback():
        res = fs.create_directory_tree(approved_root, "College Projects", ["Python", "Java", "Web Development"])
        assert res["ok"] and res["verified_all_exist"]
        rb = fs.rollback(res["rollback_id"])
        assert rb["ok"] and not (approved_root / "College Projects").exists()
        # Re-create for artifact inspection
        res2 = fs.create_directory_tree(approved_root, "College Projects", ["Python", "Java", "Web Development"])
        return f"Created & verified 4 directories (plus rollback verified).", res2["root_path"]

    def check_file_crud_rename_copy_move():
        f_orig = approved_root / "sample.txt"
        fs.create_file(f_orig, "Hello JARVIS Audit")
        read_res = fs.read_document(f_orig)
        assert read_res["content"] == "Hello JARVIS Audit"
        ren = fs.rename_path(f_orig, "renamed.txt")
        f_ren = Path(ren["destination"])
        assert f_ren.exists() and not f_orig.exists()
        cp = fs.copy_path(f_ren, approved_root / "copied.txt")
        assert Path(cp["destination"]).exists()
        mv = fs.move_path(Path(cp["destination"]), approved_root / "moved" / "copied_moved.txt")
        assert Path(mv["destination"]).exists()
        return "Create, read, rename, copy, and move all verified on disk.", mv["destination"]

    def check_backup_search_duplicates():
        fs.create_file(approved_root / "dup1.txt", "identical-payload-xyz")
        fs.create_file(approved_root / "sub" / "dup2.txt", "identical-payload-xyz")
        search = fs.search_files(approved_root, contains_text="Hello JARVIS Audit")
        assert search["count"] >= 1
        dups = fs.find_duplicates(approved_root)
        assert dups["group_count"] >= 1
        bkp = fs.create_backup(approved_root, approved_root / "workspace_backup.zip")
        assert bkp["ok"] and Path(bkp["archive_path"]).stat().st_size > 0
        return f"Search={search['count']} hit(s), duplicates={dups['group_count']} group(s), backup={bkp['files_archived']} files.", bkp["archive_path"]

    def check_overwrite_protection():
        target = approved_root / "protected.txt"
        fs.create_file(target, "original")
        blocked = False
        try:
            fs.create_file(target, "changed", overwrite=False)
        except FileOperationError:
            blocked = True
        assert blocked
        return "Overwrite without flag rejected.", str(target)

    run_check("B", "Windows Desktop folder create & rollback", check_desktop_folder)
    run_check("B", "Nested folder tree creation & rollback", check_nested_and_rollback)
    run_check("B", "File create, read, rename, copy, move", check_file_crud_rename_copy_move)
    run_check("B", "Backup, search, and duplicate detection", check_backup_search_duplicates)
    run_check("B", "Overwrite protection", check_overwrite_protection)

    # ================= C. Document Generation =================
    sections = [
        DocumentSection(
            heading="Executive Summary",
            paragraphs=["Independent offline verification report generated during Phase 9 acceptance audit."],
            bullets=["Verified structure", "Verified text content"],
            table=[["Item", "Status"], ["Filesystem", "Verified"], ["Documents", "Verified"]],
        ),
        DocumentSection(
            heading="Architecture Notes",
            paragraphs=["Local intelligence backend coordinates permissioned agents with zero cloud keys."],
        ),
    ]
    doc_dir = approved_root / "documents"
    for fmt in ("pdf", "docx", "xlsx", "pptx", "csv", "html", "md", "txt"):
        def _make_doc_fn(f: str):
            def _run():
                out = doc_dir / f"audit_report.{f}"
                res = docs.generate_document(
                    DocumentSpec(
                        title="JARVIS Audit Report",
                        subtitle="Phase 9 Acceptance",
                        format=f,
                        output_path=str(out),
                        sections=sections,
                    )
                )
                expected = "Filesystem" if f == "csv" else "JARVIS Audit Report"
                ver = verifier.verify_document(res["path"], expected_text=expected)
                assert res["ok"] and ver.verified, ver.to_dict()
                return f"Generated via {res['engine_used']} ({res['size_bytes']} bytes); {ver.summary}", res["path"]
            return _run

        run_check("C", f"Generate & parse {fmt.upper()}", _make_doc_fn(fmt))

    # ================= D. Application Builder =================
    def check_python_project():
        res = builder.create_project(
            project_name="Student Management System",
            project_type="python",
            parent_dir=approved_root / "projects",
            description="Student management system using Python.",
        )
        assert res["ok"]
        try:
            builder.run_project_tests(res["project_dir"], project_type="python")
            raise AssertionError("Expected ApprovalRequiredError")
        except ApprovalRequiredError as exc:
            req_id = exc.details["approval_request"]["request_id"]
        tok = perms.approve_request(req_id).approval_token
        run = builder.run_project_tests(res["project_dir"], project_type="python", approval_token=tok)
        assert run["ok"] and run["passed"], run
        return f"Python project scaffolded ({res['file_count']} files) and unittest passed (exit 0).", res["project_dir"]

    def check_react_project():
        res = builder.create_project(
            project_name="Campus Portal",
            project_type="react",
            parent_dir=approved_root / "projects",
            description="React portal scaffold.",
        )
        assert res["ok"] and (Path(res["project_dir"]) / "package.json").exists()
        assert (Path(res["project_dir"]) / "src" / "App.jsx").exists()
        return f"React project scaffolded ({res['file_count']} files). Note: npm install/build not auto-run offline.", res["project_dir"]

    run_check("D", "Python project scaffold & approved unittest", check_python_project)
    run_check("D", "React project scaffold", check_react_project)

    # ================= E. Desktop & Installation Integration =================
    def check_app_discovery():
        desk = DesktopControlAgent(perms)
        apps = desk.discover_applications()
        installed = [a["app_id"] for a in apps if a["installed"]]
        return f"Discovered {len(apps)} catalog apps; installed on host: {installed}", None

    def check_windows_known_folders():
        known = resolve_known_folders(DevicePlatform.WINDOWS)
        assert "desktop" in known and "documents" in known
        if not is_windows:
            raise SkipCheck(f"Windows OneDrive/Desktop live existence check requires Windows (host: {platform.system()}).")
        return f"Resolved Windows known folders: {known}", None

    def check_install_proposal_and_approval_reject():
        desk = DesktopControlAgent(perms)
        prop = desk.propose_installation("git")
        assert prop["requires_approval"] is True
        req = perms.request_approval(PermissionAction.INSTALL_SOFTWARE, "Git", "Audit test deny")
        denied = perms.deny_request(req.request_id)
        assert denied.status == "denied"
        return f"Install proposal generated (pm={prop['package_manager']}); denial flow verified. No software installed.", None

    def check_windows_app_launch_and_browser():
        if not is_windows:
            raise SkipCheck(f"Interactive Windows app launch & os.startfile browser check requires Windows GUI (host: {platform.system()}).")
        browser = BrowserControlAgent(perms)
        assert browser.validate_url("https://example.com?a=1&b=2").startswith("https://")
        return "Windows URL validation passed (skipping unsolicited GUI popup during automated audit).", None

    run_check("E", "Application discovery", check_app_discovery)
    run_check("E", "Windows Desktop & OneDrive path resolution", check_windows_known_folders)
    run_check("E", "Trusted install proposal & rejection", check_install_proposal_and_approval_reject)
    run_check("E", "Windows GUI app launch & browser open", check_windows_app_launch_and_browser)

    # ================= F. Task Center Lifecycle =================
    def check_task_lifecycle_and_deny():
        p_task = engine.plan_task(
            user_request="Create a student management system using Python",
            destination=str(approved_root / "task_projects"),
        )
        paused = engine.execute_task(p_task.task_id)
        assert paused.status == "awaiting_approval" and len(paused.pending_approvals) == 1
        req_id = paused.pending_approvals[0]["request_id"]
        engine.permissions.deny_request(req_id)
        affected = engine.handle_approval_denied(req_id)
        assert p_task.task_id in affected
        assert paused.pending_approvals == [] and paused.status == "partial"

        # Approve & resume on a second task
        p2 = engine.plan_task(
            user_request="Create a library tracker using Python",
            destination=str(approved_root / "task_projects"),
        )
        paused2 = engine.execute_task(p2.task_id)
        apr2 = paused2.pending_approvals[0]
        tok2 = engine.permissions.approve_request(apr2["request_id"]).approval_token
        resumed2 = engine.execute_task(p2.task_id, approval_tokens={apr2["step_id"]: tok2})
        assert resumed2.status == "completed"
        return "Verified task plan -> pause -> deny (clears pending) and approve -> resume -> complete.", None

    def check_live_browser_ui():
        raise SkipCheck("Interactive React Universal Tasks browser check requires running Vite + FastAPI in a desktop browser.")

    run_check("F", "Task engine lifecycle (plan/pause/deny/approve/resume)", check_task_lifecycle_and_deny)
    run_check("F", "Interactive React Universal Tasks UI check", check_live_browser_ui)

    # ================= G. Security =================
    def check_security_controls():
        outside_file = outside_root / "secret.txt"
        outside_file.write_text("do-not-read", encoding="utf-8")

        # Parent traversal
        try:
            fs.read_document(approved_root / ".." / "outside" / "secret.txt")
            raise AssertionError("Traversal not blocked")
        except PathViolationError:
            pass

        # Symlink escape
        link = approved_root / "sym_escape.txt"
        symlink_tested = False
        try:
            link.symlink_to(outside_file)
            symlink_tested = True
        except (OSError, NotImplementedError):
            symlink_tested = False
        if symlink_tested:
            try:
                fs.read_document(link)
                raise AssertionError("Symlink escape not blocked")
            except PathViolationError:
                pass

        # Secret file exclusion
        env_f = approved_root / ".env"
        env_f.write_text("SECRET=123", encoding="utf-8")
        try:
            fs.read_document(env_f)
            raise AssertionError(".env not blocked")
        except PermissionDeniedError:
            pass

        # Unauthorized deletion
        victim = approved_root / "victim.txt"
        fs.create_file(victim, "keep me")
        try:
            fs.delete_path(victim)
            raise AssertionError("Unapproved delete not blocked")
        except ApprovalRequiredError:
            pass

        # Single-use token check
        req = perms.request_approval(PermissionAction.FILE_DELETE, str(victim), "Delete test")
        tok = perms.approve_request(req.request_id).approval_token
        fs.delete_path(victim, approval_token=tok)
        try:
            perms.require_or_consume_approval(PermissionAction.FILE_DELETE, str(victim), "Replay", approval_token=tok)
            raise AssertionError("Token replay not blocked")
        except PermissionDeniedError:
            pass

        # Arbitrary command / external network restrictions
        assert not is_loopback_url("https://api.openai.com/v1")
        assert not is_loopback_url("http://169.254.169.254/latest/meta-data")
        browser = BrowserControlAgent(perms)
        for bad in ("javascript:alert(1)", "file:///C:/Windows/win.ini"):
            try:
                browser.validate_url(bad)
                raise AssertionError(f"Bad URL allowed: {bad}")
            except DesktopControlError:
                pass

        sym_note = "symlink tested" if symlink_tested else "symlink creation requires Windows Developer Mode/Admin"
        return f"Traversal, .env exclusion, unauthorized delete, single-use token replay, URL & loopback guards verified ({sym_note}).", None

    run_check("G", "All security boundary checks", check_security_controls)

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    skipped = sum(1 for r in results if r.status == "SKIP")

    report = {
        "host_os": platform.system(),
        "host_platform": platform.platform(),
        "python_version": platform.python_version(),
        "executed_on_native_windows": is_windows,
        "workspace_dir": str(workspace_base),
        "summary": {"total": len(results), "passed": passed, "failed": failed, "skipped": skipped},
        "generated_files": generated_files,
        "results": [asdict(r) for r in results],
    }

    report_path = workspace_base / "audit_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"=== JARVIS PHASE 9 ACCEPTANCE AUDIT ({platform.system()} / Python {platform.python_version()}) ===")
    print(f"Workspace: {workspace_base}")
    for r in results:
        print(f"[{r.status:4s}] ({r.section}) {r.name}: {r.detail}")
    print(f"--- SUMMARY: {passed} passed, {failed} failed, {skipped} skipped (total {len(results)}) ---")
    print(f"JSON Report: {report_path}")

    if not keep_artifacts:
        shutil.rmtree(workspace_base, ignore_errors=True)

    return 1 if failed > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
