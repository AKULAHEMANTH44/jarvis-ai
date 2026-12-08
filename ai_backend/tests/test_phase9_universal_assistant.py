"""Real-disk integration and security tests for Phase 9 (9A-9H).

Every test creates and verifies REAL directories, files, PDF/DOCX/XLSX/PPTX
documents, and runnable software projects inside an isolated TemporaryDirectory.
Zero outbound network calls are made.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from ai_backend.devices import (
    ApplicationBuilderAgent,
    ApprovalRequiredError,
    BrowserControlAgent,
    DesktopControlAgent,
    DeviceCapabilityManager,
    DeviceDiscoveryService,
    DevicePermissionManager,
    DeviceUnavailableError,
    DocumentCreationAgent,
    DocumentSection,
    DocumentSpec,
    FileSystemAgent,
    MobileIntegrationAgent,
    PathViolationError,
    PermissionDeniedError,
    ResultVerificationEngine,
    TaskExecutionEngine,
)
from ai_backend.devices.desktop_agent import DesktopControlError
from ai_backend.devices.filesystem_agent import FileOperationError, parse_natural_folder_command
from ai_backend.devices.models import DevicePlatform, DeviceStatus, PermissionAction


class Phase9UniversalAssistantTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "workspace"
        self.outside = Path(self._tmp.name) / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        self.perms = DevicePermissionManager(approved_roots=[self.root])
        self.fs = FileSystemAgent(self.perms, backup_dir=Path(self._tmp.name) / "backups")
        self.docs = DocumentCreationAgent(self.perms)
        self.builder = ApplicationBuilderAgent(self.perms)
        self.verifier = ResultVerificationEngine()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # --- Phase 9A: Device Architecture ---
    def test_local_device_discovery_and_capability_matrix(self) -> None:
        disc = DeviceDiscoveryService()
        cap_mgr = DeviceCapabilityManager(disc)
        local = cap_mgr.get_local_device()
        self.assertTrue(local.is_local)
        self.assertEqual(local.status, DeviceStatus.ONLINE)
        self.assertIn("desktop", local.known_folders)
        self.assertTrue(cap_mgr.check_capability("local-host", "filesystem")["ok"])
        # Unknown device is honestly reported unavailable
        bad = cap_mgr.check_capability("missing-phone", "filesystem")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["device_status"], "unavailable")

    # --- Phase 9B: Real File & Folder Management + Rollback ---
    def test_folder_tree_creation_and_natural_language_parser(self) -> None:
        parsed = parse_natural_folder_command(
            "JARVIS, create a folder called College Projects on my Desktop and inside it create Python, Java and Web Development folders."
        )
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["root_folder"], "College Projects")
        self.assertEqual(parsed["known_location"], "desktop")
        self.assertEqual(parsed["subfolders"], ["Python", "Java", "Web Development"])

        res = self.fs.create_directory_tree(self.root, parsed["root_folder"], parsed["subfolders"])
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified_all_exist"])
        for sub in ("Python", "Java", "Web Development"):
            self.assertTrue((self.root / "College Projects" / sub).is_dir())

        # Rollback removes newly created tree cleanly
        rb = self.fs.rollback(res["rollback_id"])
        self.assertTrue(rb["ok"])
        self.assertFalse((self.root / "College Projects").exists())

    def test_file_create_move_overwrite_protection_and_rollback(self) -> None:
        f1 = self.root / "notes.txt"
        created = self.fs.create_file(f1, "version 1")
        self.assertTrue(created["ok"])
        self.assertEqual(f1.read_text(encoding="utf-8"), "version 1")

        # Overwrite rejected by default
        with self.assertRaises(FileOperationError):
            self.fs.create_file(f1, "version 2", overwrite=False)

        # Overwrite=True without approval raises ApprovalRequiredError
        with self.assertRaises(ApprovalRequiredError) as ctx:
            self.fs.create_file(f1, "version 2", overwrite=True)
        req_id = ctx.exception.details["approval_request"]["request_id"]

        # Approve and consume single-use token
        approved = self.perms.approve_request(req_id)
        token = approved.approval_token
        updated = self.fs.create_file(f1, "version 2", overwrite=True, approval_token=token)
        self.assertTrue(updated["ok"])
        self.assertEqual(f1.read_text(encoding="utf-8"), "version 2")

        # Reusing single-use token MUST fail
        with self.assertRaises(PermissionDeniedError):
            self.fs.create_file(f1, "version 3", overwrite=True, approval_token=token)

        # Rollback restores version 1
        self.fs.rollback(updated["rollback_id"])
        self.assertEqual(f1.read_text(encoding="utf-8"), "version 1")

        # Move & rollback move
        f2 = self.root / "moved" / "notes_moved.txt"
        mv = self.fs.move_path(f1, f2)
        self.assertTrue(mv["ok"])
        self.assertTrue(f2.exists() and not f1.exists())
        self.fs.rollback(mv["rollback_id"])
        self.assertTrue(f1.exists() and not f2.exists())

    def test_duplicates_search_backup_and_summary(self) -> None:
        self.fs.create_file(self.root / "a.txt", "duplicate content 123")
        self.fs.create_file(self.root / "sub/b.txt", "duplicate content 123")
        self.fs.create_file(self.root / "unique.md", "# Unique Heading")

        dups = self.fs.find_duplicates(self.root)
        self.assertEqual(dups["group_count"], 1)
        self.assertEqual(len(dups["duplicate_groups"][0]["files"]), 2)

        search = self.fs.search_files(self.root, contains_text="Unique Heading")
        self.assertEqual(search["count"], 1)

        backup = self.fs.create_backup(self.root, self.root / "backup.zip")
        self.assertTrue(backup["ok"])
        self.assertGreaterEqual(backup["files_archived"], 3)

        summary = self.fs.summarize_folder(self.root)
        self.assertGreaterEqual(summary["total_files"], 4)

    # --- Security Tests: Traversal, Symlink Escape, Secret Exclusion, Denial ---
    def test_security_traversal_symlink_secret_and_permission_denial(self) -> None:
        secret_outside = self.outside / "leak.txt"
        secret_outside.write_text("top secret", encoding="utf-8")

        with self.assertRaises(PathViolationError):
            self.fs.read_document(self.root / ".." / "outside" / "leak.txt")

        with self.assertRaises(PathViolationError):
            self.fs.create_file(self.outside / "evil.txt", "nope")

        # Secret file inside approved root is blocked
        env_file = self.root / ".env"
        env_file.write_text("API_KEY=secret123", encoding="utf-8")
        with self.assertRaises(PermissionDeniedError):
            self.fs.read_document(env_file)

        # Symlink escape blocked
        link = self.root / "escape_link.txt"
        try:
            link.symlink_to(secret_outside)
        except (OSError, NotImplementedError):
            pass
        else:
            with self.assertRaises(PathViolationError):
                self.fs.read_document(link)

        # Permission denial flow
        req = self.perms.request_approval(PermissionAction.FILE_DELETE, str(self.root / "x"), "Test delete")
        denied = self.perms.deny_request(req.request_id)
        self.assertEqual(denied.status, "denied")
        self.assertIsNone(denied.approval_token)

    # --- Phase 9C: Real Document Generation & Verification (All 8 Formats) ---
    def test_generate_and_verify_all_8_document_formats(self) -> None:
        sections = [
            DocumentSection(
                heading="Introduction to Artificial Intelligence",
                paragraphs=["Artificial intelligence builds systems capable of local reasoning and problem solving."],
                bullets=["Offline independence", "Verifiable outputs"],
                table=[["Metric", "Value"], ["Latency", "12ms"], ["Accuracy", "94%"]],
            ),
            DocumentSection(
                heading="System Architecture",
                paragraphs=["Modular local agents coordinate file creation, documents, and code generation."],
            ),
        ]

        for fmt in ("pdf", "docx", "xlsx", "pptx", "txt", "md", "csv", "html"):
            out_path = str(self.root / f"report.{fmt}")
            spec = DocumentSpec(
                title="AI Project Report",
                subtitle="Phase 9C Verification",
                format=fmt,
                output_path=out_path,
                sections=sections,
            )
            res = self.docs.generate_document(spec)
            self.assertTrue(res["ok"], f"Failed generating {fmt}")
            self.assertGreater(res["size_bytes"], 0)

            expected = "Metric" if fmt == "csv" else "AI Project Report"
            report = self.verifier.verify_document(res["path"], expected_text=expected)
            self.assertTrue(report.verified, f"{fmt} verification failed: {report.to_dict()}")

        # Multi-page PDF check (10-page report)
        ten_sections = [
            DocumentSection(
                heading=f"Chapter {i}: AI Topic {i}",
                paragraphs=[f"Detailed offline analysis paragraph for chapter {i}. " * 18],
            )
            for i in range(1, 11)
        ]
        pdf10 = self.docs.generate_document(
            DocumentSpec(
                title="Ten Page AI Report",
                format="pdf",
                output_path=str(self.root / "ai_10_page.pdf"),
                sections=ten_sections,
                target_pages=10,
            )
        )
        ver10 = self.verifier.verify_document(pdf10["path"], expected_text="Ten Page AI Report", min_pages=5)
        self.assertTrue(ver10.verified, f"10-page PDF check failed: {ver10.to_dict()}")

    # --- Phase 9D: Real Project Scaffolding & Approval-Gated Test Execution ---
    def test_python_student_management_scaffold_and_real_unittest_run(self) -> None:
        res = self.builder.create_project(
            project_name="Student Management System",
            project_type="python",
            parent_dir=self.root,
            description="Create a student management system using Python.",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified_all_exist"])
        self.assertFalse(res["production_ready"])

        # Running generated tests requires explicit approval first
        with self.assertRaises(ApprovalRequiredError) as ctx:
            self.builder.run_project_tests(res["project_dir"], project_type="python")
        req_id = ctx.exception.details["approval_request"]["request_id"]
        token = self.perms.approve_request(req_id).approval_token

        run_res = self.builder.run_project_tests(res["project_dir"], project_type="python", approval_token=token)
        self.assertTrue(run_res["ok"])
        self.assertTrue(run_res["passed"], f"Generated project tests failed: {run_res}")
        self.assertEqual(run_res["exit_code"], 0)

        # Export project zip
        exp = self.builder.export_project_zip(res["project_dir"], self.root / "student_export.zip")
        self.assertTrue(exp["ok"])
        self.assertGreaterEqual(exp["files_exported"], 5)

    # --- Phase 9E: Safe App Discovery, Install Proposal & Browser URL Guard ---
    def test_desktop_discovery_install_proposal_and_browser_guard(self) -> None:
        desk = DesktopControlAgent(self.perms)
        apps = desk.discover_applications()
        self.assertTrue(any(a["app_id"] == "python" and a["installed"] for a in apps))

        prop = desk.propose_installation("git")
        self.assertTrue(prop["requires_approval"])
        self.assertIn("git-scm.com", prop["official_source"])

        browser = BrowserControlAgent(self.perms)
        self.assertEqual(browser.validate_url("https://example.com"), "https://example.com")
        for bad_url in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,hi"):
            with self.assertRaises(DesktopControlError):
                browser.validate_url(bad_url)

    # --- Phase 9F & 9G: Mobile Companion (Offline/Unavailable Honesty) ---
    def test_mobile_companion_honestly_rejects_unpaired_or_offline_device(self) -> None:
        disc = DeviceDiscoveryService()
        disc.register_companion_device(
            device_id="pixel-9",
            name="My Android Phone",
            plat=DevicePlatform.ANDROID,
            status=DeviceStatus.OFFLINE,
        )
        caps = DeviceCapabilityManager(disc)
        mobile = MobileIntegrationAgent(caps, self.perms)

        pair = mobile.create_pairing_challenge("ios", "Hemanth iPhone")
        self.assertEqual(len(pair["pairing_code"]), 6)

        # Offline device MUST fail with DeviceUnavailableError
        with self.assertRaises(DeviceUnavailableError):
            mobile.build_and_queue_action(
                device_id="pixel-9",
                action="SAF_OPEN_TREE",
                payload={"hint": "Documents"},
            )

        # Once genuinely marked ONLINE, SAF envelope queues cleanly
        disc.update_device_status("pixel-9", DeviceStatus.ONLINE)
        queued = mobile.build_and_queue_action(
            device_id="pixel-9",
            action="SAF_OPEN_TREE",
            payload={"hint": "Documents"},
        )
        self.assertTrue(queued["ok"])
        self.assertTrue(queued["envelope"]["requires_user_os_picker"])

    # --- Phase 9H: Full 10-Stage TaskExecutionEngine + Cancel + Rollback ---
    def test_task_engine_full_lifecycle_cancel_and_rollback(self) -> None:
        engine = TaskExecutionEngine(approved_roots=[self.root])

        # 1. Folder tree request end-to-end
        planned = engine.plan_task(
            user_request="Create a folder called College Projects and inside it create Python, Java and Web Development folders.",
            destination=str(self.root),
        )
        self.assertEqual(planned.status, "planned")
        done = engine.execute_task(planned.task_id)
        self.assertEqual(done.status, "completed")
        self.assertIsNotNone(done.verification)
        assert done.verification is not None
        self.assertTrue(done.verification.verified)
        self.assertIn("VERIFY", done.completed_stages)

        # Rollback task
        engine.rollback_task(done.task_id)
        self.assertFalse((self.root / "College Projects").exists())

        # 2. Fast-path request
        fast = engine.plan_task(user_request="List applications")
        self.assertEqual(fast.path_mode, "fast")
        fast_done = engine.execute_task(fast.task_id)
        self.assertEqual(fast_done.status, "completed")

        # 3. Cancellation before execution
        c_task = engine.plan_task(user_request="Create a PDF report about robotics", destination=str(self.root))
        cancelled = engine.cancel_task(c_task.task_id)
        self.assertEqual(cancelled.status, "cancelled")

        # 4. Multi-step project pauses for EXECUTE_CODE approval and resumes cleanly
        p_task = engine.plan_task(
            user_request="Create a student management system using Python",
            destination=str(self.root),
        )
        paused = engine.execute_task(p_task.task_id)
        self.assertEqual(paused.status, "awaiting_approval")
        self.assertEqual(len(paused.pending_approvals), 1)
        apr = paused.pending_approvals[0]
        tok = engine.permissions.approve_request(apr["request_id"]).approval_token
        assert tok is not None
        resumed = engine.execute_task(p_task.task_id, approval_tokens={apr["step_id"]: tok})
        self.assertEqual(resumed.status, "completed")


if __name__ == "__main__":
    unittest.main()
