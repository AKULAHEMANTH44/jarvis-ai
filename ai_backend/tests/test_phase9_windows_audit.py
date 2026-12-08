"""Regression tests for Windows-specific and integration audit fixes."""

from __future__ import annotations

import os
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from ai_backend.devices import (
    BrowserControlAgent,
    DevicePermissionManager,
    ResultVerificationEngine,
    TaskExecutionEngine,
)
from ai_backend.devices.capability_manager import resolve_known_folders
from ai_backend.devices.models import DevicePlatform, PermissionAction


class Phase9WindowsAuditRegressionTests(unittest.TestCase):
    def test_onedrive_desktop_preferred_when_present_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            profile = base / "User"
            onedrive = base / "OneDrive"
            (profile / "Desktop").mkdir(parents=True)
            (onedrive / "Desktop").mkdir(parents=True)
            (profile / "Documents").mkdir(parents=True)

            with mock.patch.dict(os.environ, {"USERPROFILE": str(profile), "OneDrive": str(onedrive)}, clear=False):
                folders = resolve_known_folders(DevicePlatform.WINDOWS)
                self.assertEqual(folders["desktop"], str(onedrive / "Desktop"))
                self.assertEqual(folders["documents"], str(profile / "Documents"))

    def test_flatedecode_compressed_pdf_text_is_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "compressed.pdf"
            compressed = zlib.compress(b"BT /F1 12 Tf (JARVIS Compressed Report) Tj ET")
            raw = (
                b"%PDF-1.4\n"
                b"1 0 obj\n<< /Type /Page >>\nendobj\n"
                b"2 0 obj\n<< /Filter /FlateDecode /Length "
                + str(len(compressed)).encode("ascii")
                + b" >>\nstream\n"
                + compressed
                + b"\nendstream\nendobj\n"
                b"xref\n0 1\n0000000000 65535 f \n"
                b"trailer\n<< /Size 1 >>\nstartxref\n0\n%%EOF\n"
            )
            pdf_path.write_bytes(raw)
            report = ResultVerificationEngine().verify_document(pdf_path, expected_text="JARVIS Compressed Report")
            self.assertTrue(report.verified, report.to_dict())

    def test_approval_denial_clears_pending_approvals_on_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = TaskExecutionEngine(approved_roots=[root])
            task = engine.plan_task(
                user_request="Create a student management system using Python",
                destination=str(root),
            )
            paused = engine.execute_task(task.task_id)
            self.assertEqual(paused.status, "awaiting_approval")
            req_id = paused.pending_approvals[0]["request_id"]

            engine.permissions.deny_request(req_id)
            affected = engine.handle_approval_denied(req_id)
            self.assertEqual(affected, [task.task_id])
            self.assertEqual(paused.pending_approvals, [])
            self.assertEqual(paused.status, "partial")

    def test_windows_browser_uses_startfile_instead_of_cmd_shell(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            perms = DevicePermissionManager(approved_roots=[Path(tmp)])
            browser = BrowserControlAgent(perms)
            browser.platform = DevicePlatform.WINDOWS
            req = perms.request_approval(PermissionAction.EXTERNAL_NETWORK, "https://example.com?a=1&b=2", "open")
            tok = perms.approve_request(req.request_id).approval_token

            fake_startfile = mock.MagicMock()
            with mock.patch.object(os, "startfile", fake_startfile, create=True):
                res = browser.open_url("https://example.com?a=1&b=2", approval_token=tok)
            self.assertTrue(res["ok"])
            fake_startfile.assert_called_once_with("https://example.com?a=1&b=2")


if __name__ == "__main__":
    unittest.main()
