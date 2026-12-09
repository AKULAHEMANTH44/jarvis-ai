# Database and Persistence Plan for Render

## 1. Ephemeral Filesystem Warning

Render Web Service containers use an **ephemeral local filesystem** by default: every deploy, restart, or idle spin-down wipes `./ai_backend/data/*`. Running SQLite without a mounted Persistent Disk or Managed PostgreSQL will erase all user accounts, sessions, conversations, memories, tasks, and uploaded/generated documents.

## 2. Persistence Strategy

### Primary Recommended Setup (Managed Render Disk + SQLite Single Worker)
`render.yaml` attaches a persistent disk at `/var/data` (`sizeGB: 5`) and sets:
- `DATABASE_URL=sqlite:////var/data/jarvis_platform.db`
- `OBJECT_STORAGE_DIR=/var/data/object_storage`
- `JARVIS_MODELS_DIR=/var/data/models`
- Uvicorn `--workers 1` with SQLite `WAL` mode and `PRAGMA foreign_keys=ON`.

### Horizontal Scaling Path (Render Managed PostgreSQL + External Object Storage)
1. `ai_backend/requirements-render.txt` includes `psycopg[binary]>=3.2.0,<4.0.0` so the container image has native PostgreSQL driver support.
2. `TenantPlatformStore` parses `DATABASE_URL=postgresql://...` (`db_backend == "postgresql"`) and tracks non-destructive forward migrations. Currently runtime SQL tables in `TenantPlatformStore` execute against SQLite on `/var/data` unless a PostgreSQL adapter layer is wired for multi-replica writes; single-worker Render Starter/Standard deployments with `/var/data` Persistent Disk guarantee full durability today.
3. For multi-replica scaling (>1 instance), attach Render PostgreSQL (`DATABASE_URL`), Render Key-Value/Redis (`REDIS_URL`) for shared rate limiting, and S3-compatible object storage for user documents.

## 3. Idempotent Schema Migrations (`schema_migrations`)

`TenantPlatformStore._run_migrations()` executes safely at startup without dropping data:
- `001_initial_platform_schema`: `users`, `sessions`, `password_resets`, `conversations`, `user_memories`, `user_tasks`, `user_files`, `user_devices`, `device_nonces`, `audit_logs`, `schema_migrations`.
- `002_user_roles_and_indexes`: Safely checks `PRAGMA table_info(users)` and adds `role TEXT NOT NULL DEFAULT 'user'` to pre-existing tables, then creates tenant query indexes (`idx_sessions_user`, `idx_memories_user_proj`, `idx_conversations_user`, `idx_tasks_user`, `idx_files_user`, `idx_devices_user`).
- Admin endpoints inspect migration state via `GET /api/v1/platform/migrations`.

## 4. Data Isolation & Ownership

- All user tables carry `user_id` with `ON DELETE CASCADE` foreign keys and application-level ownership checks raising `403 TENANT_FORBIDDEN`.
- Long-term memory records (`user_memories`) enforce `project_id` isolation and are created **only** on explicit user request (never auto-ingested from chat turns).
- `UserObjectStorage` enforces canonical path normalization and trailing `os.sep` boundary checks before reading, writing, or purging per-user files.
