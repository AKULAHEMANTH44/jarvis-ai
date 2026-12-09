"""Phase 17 Universal Online Platform & Central AI Gateway Python Tests."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from ai_backend.config import BackendConfig
from ai_backend.model_manager import ModelManager
from ai_backend.platform import (
    PasswordPolicyError,
    PlatformAuthError,
    PlatformConflictError,
    PlatformForbiddenError,
    PlatformRateLimitError,
    SlidingWindowRateLimiter,
    TenantPlatformStore,
    redact_platform_secrets,
)
from ai_backend.runtime.base import GenerationRequest, LocalAIBackendError
from ai_backend.runtime.central_inference_runtime import CentralInferenceRuntime


class _FakeCentralHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    received_auth: list[str] = []

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:
        _FakeCentralHandler.received_auth.append(self.headers.get("Authorization", ""))
        if self.path == "/health":
            body = json.dumps({"status": "ok", "version": "llama-server-mock-1.0"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        _FakeCentralHandler.received_auth.append(self.headers.get("Authorization", ""))
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        if self.path == "/v1/chat/completions":
            chunks = [
                'data: {"choices":[{"delta":{"content":"Central "}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"AI "}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"Ready"}}]}\n\n',
                "data: [DONE]\n\n",
            ]
            payload = "".join(chunks).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.send_response(404)
            self.end_headers()


class Phase17PlatformPythonTests(unittest.TestCase):
    def test_config_rejects_metadata_ssrf_and_migrates_legacy_central_env(self) -> None:
        old_env = os.environ.copy()
        try:
            os.environ["LOCAL_LLM_ENDPOINT"] = "http://127.0.0.1:9099"
            os.environ["LOCAL_LLM_MODEL"] = "qwen2.5-14b-q4"
            os.environ["JARVIS_AI_RUNTIME"] = "central"
            cfg = BackendConfig.from_env()
            self.assertEqual(cfg.runtime, "central")
            self.assertEqual(cfg.central_ai_endpoint, "http://127.0.0.1:9099")
            self.assertEqual(cfg.central_ai_model, "qwen2.5-14b-q4")
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        with self.assertRaises(ValueError):
            CentralInferenceRuntime("http://169.254.169.254/latest/meta-data", default_model="x")

    def test_central_inference_runtime_streaming_and_model_manager_without_local_gguf(self) -> None:
        server = HTTPServer(("127.0.0.1", 0), _FakeCentralHandler)
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = BackendConfig(
                    models_dir=Path(tmp),
                    runtime="central",
                    central_ai_endpoint=f"http://127.0.0.1:{port}",
                    central_ai_model="central-qwen-mock",
                    central_ai_auth_token="secret-central-token-xyz",
                )
                mm = ModelManager(cfg)
                loaded = mm.load_model("central-qwen-mock", runtime="central")
                self.assertEqual(loaded.runtime_name, "central")
                chunks = list(
                    mm.stream_generate(
                        GenerationRequest(messages=[{"role": "user", "content": "ping"}], max_tokens=64)
                    )
                )
                self.assertEqual("".join(c.delta for c in chunks), "Central AI Ready")
                self.assertTrue(any("Bearer secret-central-token-xyz" in h for h in _FakeCentralHandler.received_auth))
                mm.unload_model()
        finally:
            server.shutdown()
            server.server_close()

    def test_auth_sessions_ttl_reset_and_account_purge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TenantPlatformStore(
                db_path_or_url=Path(tmp) / "platform.db",
                object_storage_dir=Path(tmp) / "storage",
                session_ttl_sec=60,
            )
            with self.assertRaises(PasswordPolicyError):
                store.register_user("a@example.com", "short")

            reg = store.register_user("alice@example.com", "StrongPass!123", "Alice")
            token = reg["token"]
            uid = reg["user"]["user_id"]
            who = store.authenticate_token(f"Bearer {token}")
            self.assertEqual(who["user_id"], uid)

            # Save a file & memory, verify present before purge
            fmeta = store.save_user_file(uid, "brief.txt", "txt", "text/plain", b"hello")
            self.assertEqual(len(store.list_user_files(uid)), 1)
            mem = store.add_memory(uid, "Prefer metric units", project_id="robotics")
            self.assertTrue(mem["created"])

            # Reset password revokes existing sessions
            rst = store.request_password_reset("alice@example.com")
            self.assertTrue(rst["reset_token"])
            store.confirm_password_reset(rst["reset_token"], "NewStrongPass!456")
            with self.assertRaises(PlatformAuthError):
                store.authenticate_token(token)

            # Reuse reset token fails
            with self.assertRaises(PlatformAuthError):
                store.confirm_password_reset(rst["reset_token"], "AnotherPass!789")

            # Login with new password succeeds, then delete account purges files
            login = store.login_user("alice@example.com", "NewStrongPass!456")
            store.delete_account(uid, "NewStrongPass!456")
            with self.assertRaises(PlatformAuthError):
                store.authenticate_token(login["token"])
            self.assertFalse(Path(tmp, "storage", "users", uid, fmeta["storage_name"]).exists())

    def test_strict_tenant_isolation_memory_tasks_files_and_devices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TenantPlatformStore(
                db_path_or_url=Path(tmp) / "platform.db",
                object_storage_dir=Path(tmp) / "storage",
            )
            alice = store.register_user("alice@example.com", "StrongPass!123", "Alice")
            bob = store.register_user("bob@example.com", "StrongPass!123", "Bob")
            a_id = alice["user"]["user_id"]
            b_id = bob["user"]["user_id"]

            # Conversations NEVER auto-save into permanent memory
            conv = store.create_conversation(a_id, "Apollo Architecture", project_id="apollo")
            store.append_conversation_turn(a_id, conv["conversation_id"], "user", "Use Postgres.")
            self.assertEqual(len(store.list_memories(a_id)), 0)

            mem = store.add_memory(a_id, "Apollo uses Postgres", project_id="apollo")["memory"]
            task = store.create_task(a_id, "Deploy Prep", "Verify config", requires_approval=True)
            fmeta = store.save_user_file(a_id, "secret.txt", "txt", "text/plain", b"classified")
            dev = store.create_device_pairing(a_id, "Alice Phone", "android", ["sync"])

            # Cross-tenant reads/mutations blocked
            with self.assertRaises(PlatformForbiddenError):
                store.get_conversation(b_id, conv["conversation_id"])
            with self.assertRaises(PlatformForbiddenError):
                store.get_memory(b_id, mem["memory_id"])
            with self.assertRaises(PlatformForbiddenError):
                store.approve_task(b_id, task["task_id"])
            with self.assertRaises(PlatformForbiddenError):
                store.read_user_file_bytes(b_id, fmeta["file_id"])
            with self.assertRaises(PlatformForbiddenError):
                store.verify_device_pairing(b_id, dev["device_id"], dev["pairing_code"])

            # Path traversal blocked inside user storage
            with self.assertRaises(PlatformForbiddenError):
                store.storage.resolve_user_file(a_id, "../../etc/passwd")

            # Device replay nonce & version conflict
            store.verify_device_pairing(a_id, dev["device_id"], dev["pairing_code"])
            hb = store.record_device_heartbeat(a_id, dev["device_id"], "nonce-12345678", expected_version=1)
            self.assertEqual(hb["version"], 2)
            with self.assertRaises(PlatformAuthError):
                store.record_device_heartbeat(a_id, dev["device_id"], "nonce-12345678")
            with self.assertRaises(PlatformConflictError):
                store.record_device_heartbeat(a_id, dev["device_id"], "nonce-99999999", expected_version=1)

    def test_rate_limiter_and_secret_redaction(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=2, window_sec=60.0)
        limiter.check("ip:1.2.3.4")
        limiter.check("ip:1.2.3.4")
        with self.assertRaises(PlatformRateLimitError):
            limiter.check("ip:1.2.3.4")

        masked = redact_platform_secrets(
            "Authorization: Bearer jvp_secret123456789 gsk_abc1234567890 postgres://admin:superpass@db:5432/jarvis"
        )
        self.assertNotIn("jvp_secret123456789", masked)
        self.assertNotIn("gsk_abc1234567890", masked)
        self.assertNotIn("superpass", masked)

    @unittest.skipUnless(
        bool(os.getenv("CENTRAL_AI_ENDPOINT", "").strip()),
        "Real central inference server not configured in sandbox (CENTRAL_AI_ENDPOINT unset).",
    )
    def test_real_central_model_server_inference(self) -> None:
        cfg = BackendConfig.from_env()
        mm = ModelManager(cfg)
        mm.load_model(cfg.central_ai_model, runtime="central")
        chunks = list(
            mm.stream_generate(
                GenerationRequest(messages=[{"role": "user", "content": "Say READY."}], max_tokens=24)
            )
        )
        out = "".join(c.delta for c in chunks)
        self.assertTrue(len(out.strip()) > 0)


if __name__ == "__main__":
    unittest.main()
