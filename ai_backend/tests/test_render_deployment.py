"""Automated deployment, security, RBAC, migration & FastAPI tests for Render prep."""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ai_backend.config import BackendConfig
from ai_backend.platform import TenantPlatformStore
from ai_backend.security import check_bearer_auth, verify_strict_bearer_token

try:
    from fastapi.testclient import TestClient  # type: ignore
    from ai_backend.app import create_app

    HAS_FASTAPI_TESTCLIENT = True
except Exception:
    HAS_FASTAPI_TESTCLIENT = False


REPO_ROOT = Path(__file__).resolve().parents[2]


class RenderDeploymentConfigAndSecurityTests(unittest.TestCase):
    def test_render_env_binds_port_and_0000_with_non_wildcard_cors(self) -> None:
        old_env = os.environ.copy()
        try:
            os.environ["RENDER"] = "true"
            os.environ["PORT"] = "10000"
            os.environ["PUBLIC_APP_URL"] = "https://ais-pre-example.run.app/"
            os.environ["CORS_ORIGINS"] = "*,https://ais-dev-example.run.app,not-a-url"
            os.environ["JARVIS_ADMIN_EMAILS"] = "Owner@Example.com, ops@example.com"
            os.environ["JARVIS_MAX_REQUEST_BYTES"] = "1048576"
            cfg = BackendConfig.from_env()

            self.assertEqual(cfg.environment, "production")
            self.assertEqual(cfg.host, "0.0.0.0")
            self.assertEqual(cfg.port, 10000)
            self.assertTrue(cfg.background_autoload)
            self.assertTrue(cfg.require_https)
            self.assertEqual(cfg.max_request_bytes, 1048576)
            self.assertNotIn("*", cfg.allowed_origins)
            self.assertIn("https://ais-dev-example.run.app", cfg.allowed_origins)
            self.assertIn("https://ais-pre-example.run.app", cfg.allowed_origins)
            self.assertEqual(cfg.admin_emails, ["owner@example.com", "ops@example.com"])
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_strict_bearer_auth_fails_closed_when_empty_in_production(self) -> None:
        ok, code = check_bearer_auth("", None, allow_empty_token=False)
        self.assertFalse(ok)
        self.assertEqual(code, "AUTH_NOT_CONFIGURED")
        self.assertFalse(verify_strict_bearer_token("", "Bearer anything", allow_empty_token=False))

        ok_dev, code_dev = check_bearer_auth("", None, allow_empty_token=True)
        self.assertTrue(ok_dev)
        self.assertEqual(code_dev, "OK")

        self.assertFalse(verify_strict_bearer_token("secret-token-123", None, allow_empty_token=False))
        self.assertFalse(verify_strict_bearer_token("secret-token-123", "Bearer wrong", allow_empty_token=False))
        self.assertTrue(
            verify_strict_bearer_token("secret-token-123", "Bearer secret-token-123", allow_empty_token=False)
        )

    def test_store_rbac_roles_and_non_destructive_schema_migrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "legacy.db"
            # Simulate pre-migration DB missing `role` and `schema_migrations`
            with sqlite3.connect(str(db_file)) as conn:
                conn.executescript(
                    """
                    CREATE TABLE users (
                        user_id TEXT PRIMARY KEY,
                        email TEXT UNIQUE NOT NULL,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        retention_days INTEGER NOT NULL DEFAULT 90,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    INSERT INTO users VALUES ('usr_legacy1', 'legacy@example.com', 'Legacy', 'x', 90, 1.0, 1.0);
                    """
                )

            store = TenantPlatformStore(
                db_path_or_url=db_file,
                object_storage_dir=Path(tmp) / "storage",
                admin_emails=["admin@example.com"],
            )
            self.assertEqual(store.db_backend, "sqlite")
            migrations = store.get_applied_migrations()
            self.assertIn("001_initial_platform_schema", migrations)
            self.assertIn("002_user_roles_and_indexes", migrations)

            # Verify pre-existing row preserved with default 'user' role
            legacy_profile = store.get_user_profile("usr_legacy1")
            self.assertEqual(legacy_profile["role"], "user")

            # Verify admin assignment + regular user role isolation
            admin_reg = store.register_user("admin@example.com", "StrongAdmin!123", "Owner")
            member_reg = store.register_user("member@example.com", "StrongUser!123", "Member")
            self.assertEqual(admin_reg["user"]["role"], "admin")
            self.assertEqual(member_reg["user"]["role"], "user")

            admin_auth = store.authenticate_token(admin_reg["token"])
            member_auth = store.authenticate_token(member_reg["token"])
            self.assertEqual(admin_auth["role"], "admin")
            self.assertEqual(member_auth["role"], "user")

            summary = store.get_admin_summary()
            self.assertEqual(summary["users_count"], 3)
            self.assertGreaterEqual(summary["active_sessions_count"], 2)

            # Second store initialization stays idempotent
            store2 = TenantPlatformStore(db_path_or_url=db_file, object_storage_dir=Path(tmp) / "storage")
            self.assertEqual(store2.get_applied_migrations(), migrations)

    def test_postgres_url_backend_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                store = TenantPlatformStore(
                    db_path_or_url="postgresql://user:pass@localhost:5432/jarvis",
                    object_storage_dir=Path(tmp) / "storage",
                )
                self.assertEqual(store.db_backend, "postgresql")
            finally:
                os.chdir(cwd)

    def test_render_deployment_files_consistency_and_no_secrets(self) -> None:
        render_yaml = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
        dockerfile = (REPO_ROOT / "Dockerfile.render").read_text(encoding="utf-8")
        reqs = (REPO_ROOT / "ai_backend" / "requirements-render.txt").read_text(encoding="utf-8")
        contract = (REPO_ROOT / "ai_backend" / "API_CONTRACT_V1.md").read_text(encoding="utf-8")

        self.assertIn("name: jarvis-ai", render_yaml)
        self.assertIn("plan: free", render_yaml)
        self.assertIn("rootDir: .", render_yaml)
        self.assertIn("healthCheckPath: /api/ai/health", render_yaml)
        self.assertIn("ai_backend.app:app --host 0.0.0.0 --port $PORT --workers 1", render_yaml)
        self.assertIn("ai_backend/requirements-render.txt", render_yaml)
        self.assertIn("FREE_DEMO", render_yaml)
        self.assertNotIn("\n    disk:", render_yaml)
        self.assertNotIn("/var/data", render_yaml)

        self.assertIn("ai_backend.app:app --host 0.0.0.0 --port ${PORT:-10000}", dockerfile)
        self.assertIn("USER jarvis", dockerfile)
        self.assertIn("JARVIS_STORAGE_MODE=FREE_DEMO", dockerfile)
        self.assertNotIn("/var/data", dockerfile)

        self.assertIn("fastapi", reqs)
        self.assertIn("psycopg[binary]", reqs)
        self.assertNotIn("\nllama-cpp-python", reqs)

        self.assertIn("/api/v1/platform", contract)
        self.assertIn("/v1/chat/completions", contract)

        secret_re = re.compile(r"\b(gsk_[A-Za-z0-9]{12,}|AIza[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{12,})\b")
        for label, content in (
            ("render.yaml", render_yaml),
            ("Dockerfile.render", dockerfile),
            ("requirements-render.txt", reqs),
        ):
            self.assertIsNone(secret_re.search(content), f"Found secret-like token in {label}")

    @unittest.skipUnless(HAS_FASTAPI_TESTCLIENT, "FastAPI TestClient not installed in this Python environment.")
    def test_fastapi_production_security_rbac_and_honest_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BackendConfig(
                host="0.0.0.0",
                port=10000,
                environment="production",
                models_dir=Path(tmp) / "models",
                database_url=f"sqlite:///{Path(tmp) / 'platform.db'}",
                object_storage_dir=Path(tmp) / "storage",
                auth_token="prod-internal-token-123",
                require_https=True,
                max_request_bytes=1024,
                admin_emails=["admin@example.com"],
                allowed_origins=["https://ais-pre-example.run.app"],
            )
            app = create_app(cfg)
            with TestClient(app) as client:
                # Health probe succeeds over internal HTTP and sets security headers
                r_health = client.get("/api/ai/health", headers={"x-forwarded-proto": "http"})
                self.assertEqual(r_health.status_code, 200)
                self.assertEqual(r_health.headers.get("x-content-type-options"), "nosniff")
                self.assertFalse(r_health.json()["model_loaded"])
                self.assertEqual(r_health.json()["gateway_status"], "ONLINE")
                self.assertEqual(r_health.json()["ai_readiness"], "MODEL_UNAVAILABLE")

                # Honest central readiness endpoint returns 503 MODEL_UNAVAILABLE when no model loaded
                r_central = client.get("/health", headers={"x-forwarded-proto": "https"})
                self.assertEqual(r_central.status_code, 503)
                self.assertEqual(r_central.json()["status"], "MODEL_UNAVAILABLE")
                self.assertTrue(r_central.json()["gateway_online"])

                # Plain HTTP rejected on non-health routes when require_https=True
                r_http = client.get("/api/ai/status", headers={"x-forwarded-proto": "http"})
                self.assertEqual(r_http.status_code, 426)

                # Auth required for internal/gateway endpoints
                r_unauth = client.get("/api/ai/status", headers={"x-forwarded-proto": "https"})
                self.assertEqual(r_unauth.status_code, 401)
                r_auth = client.get(
                    "/api/ai/status",
                    headers={"x-forwarded-proto": "https", "Authorization": "Bearer prod-internal-token-123"},
                )
                self.assertEqual(r_auth.status_code, 200)

                # Oversized request rejected with 413
                r_big = client.post(
                    "/api/v1/platform/auth/register",
                    content="x" * 2048,
                    headers={"x-forwarded-proto": "https", "Content-Type": "application/json"},
                )
                self.assertEqual(r_big.status_code, 413)

                # RBAC check on /api/v1/platform/admin/summary
                u_res = client.post(
                    "/api/v1/platform/auth/register",
                    json={"email": "user@example.com", "password": "StrongUser!123"},
                    headers={"x-forwarded-proto": "https"},
                ).json()
                a_res = client.post(
                    "/api/v1/platform/auth/register",
                    json={"email": "admin@example.com", "password": "StrongAdmin!123"},
                    headers={"x-forwarded-proto": "https"},
                ).json()

                r_forbidden = client.get(
                    "/api/v1/platform/admin/summary",
                    headers={"x-forwarded-proto": "https", "Authorization": f"Bearer {u_res['token']}"},
                )
                self.assertEqual(r_forbidden.status_code, 403)

                r_admin = client.get(
                    "/api/v1/platform/admin/summary",
                    headers={"x-forwarded-proto": "https", "Authorization": f"Bearer {a_res['token']}"},
                )
                self.assertEqual(r_admin.status_code, 200)
                self.assertEqual(r_admin.json()["summary"]["users_count"], 2)

    def test_endpoint_separation_and_self_reference_prevention(self) -> None:
        old_env = os.environ.copy()
        try:
            os.environ["JARVIS_AI_RUNTIME"] = "central"
            os.environ["JARVIS_INFERENCE_WORKER_ENDPOINT"] = "https://private-llama-worker.internal"
            cfg = BackendConfig.from_env()
            self.assertEqual(cfg.central_ai_endpoint, "https://private-llama-worker.internal")
            self.assertEqual(cfg.runtime, "central")
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_auth_boundaries_missing_and_invalid_credentials(self) -> None:
        ok_missing, code_missing = check_bearer_auth("secret-token-xyz", None, allow_empty_token=False)
        self.assertFalse(ok_missing)
        self.assertEqual(code_missing, "UNAUTHORIZED")

        ok_invalid, code_invalid = check_bearer_auth("secret-token-xyz", "Bearer wrong-token", allow_empty_token=False)
        self.assertFalse(ok_invalid)
        self.assertEqual(code_invalid, "UNAUTHORIZED")

        ok_scheme, code_scheme = check_bearer_auth("secret-token-xyz", "Basic dXNlcjpwYXNz", allow_empty_token=False)
        self.assertFalse(ok_scheme)
        self.assertEqual(code_scheme, "UNAUTHORIZED")

    def test_central_runtime_bypasses_local_gguf_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BackendConfig(
                models_dir=Path(tmp) / "empty_models",
                runtime="central",
                central_ai_endpoint="http://127.0.0.1:9099",
                central_ai_model="qwen2.5-3b-instruct",
            )
            self.assertFalse((Path(tmp) / "empty_models").exists())
            from ai_backend.model_manager import ModelManager
            from ai_backend.runtime.base import RuntimeAvailability

            mm = ModelManager(cfg)
            central_rt = mm._runtimes["central"]
            orig_check = central_rt.check_availability
            central_rt.check_availability = lambda: RuntimeAvailability(name="central", available=True, version="qwen2.5-3b-instruct")
            try:
                loaded = mm.load_model("qwen2.5-3b-instruct", runtime="central")
                self.assertEqual(loaded.runtime_name, "central")
                self.assertEqual(loaded.model_id, "qwen2.5-3b-instruct")
                mm.unload_model()
            finally:
                central_rt.check_availability = orig_check

    def test_free_demo_storage_mode_activation_and_honest_warning(self) -> None:
        old_env = os.environ.copy()
        try:
            os.environ["JARVIS_ENV"] = "production"
            os.environ["JARVIS_AI_RUNTIME"] = "central"
            os.environ.pop("DATABASE_URL", None)
            os.environ.pop("OBJECT_STORAGE_DIR", None)
            os.environ.pop("JARVIS_STORAGE_MODE", None)
            os.environ.pop("CENTRAL_AI_ENDPOINT", None)
            os.environ.pop("JARVIS_INFERENCE_WORKER_ENDPOINT", None)

            cfg = BackendConfig.from_env()
            self.assertTrue(cfg.free_demo_mode)
            self.assertEqual(cfg.storage_mode, "FREE_DEMO")
            self.assertFalse(cfg.storage_persistent)
            self.assertFalse(cfg.autoload_default)
            self.assertEqual(cfg.central_ai_endpoint, "")
            self.assertNotIn("/var/data", cfg.database_url)
            self.assertNotIn("/var/data", str(cfg.object_storage_dir))

            with tempfile.TemporaryDirectory() as tmp:
                store = TenantPlatformStore(
                    db_path_or_url=Path(tmp) / "demo.db",
                    object_storage_dir=Path(tmp) / "demo_storage",
                    storage_mode=cfg.storage_mode,
                    storage_persistent=cfg.storage_persistent,
                )
                notice = store.get_storage_notice()
                self.assertEqual(notice["storage_mode"], "FREE_DEMO")
                self.assertFalse(notice["persistent"])
                self.assertTrue(notice["ephemeral"])
                self.assertFalse(notice["long_term_memory_available"])
                self.assertFalse(notice["permanent_file_storage_available"])
                self.assertIn("ephemeral", str(notice["warning"]).lower())

                summary = store.get_admin_summary()
                self.assertEqual(summary["storage_mode"], "FREE_DEMO")
                self.assertFalse(summary["persistent"])
        finally:
            os.environ.clear()
            os.environ.update(old_env)


if __name__ == "__main__":
    unittest.main()
