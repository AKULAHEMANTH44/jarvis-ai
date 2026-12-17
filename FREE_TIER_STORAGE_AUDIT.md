# JARVIS — Free-Tier Storage Audit

## 1. Complete Storage Inventory
Every persistence path in the repository was audited for Render Free Tier behavior (where `/var/data` does not exist and local disk is ephemeral):

| Component / File | Default Local Path | Free-Tier Runtime Path | Fate on Restart / Spin-Down | Preserved Production Upgrade Path |
|---|---|---|---|---|
| `ai_backend/platform/store.py` (`TenantPlatformStore`) | `ai_backend/data/jarvis_platform.db` | `/tmp/jarvis_free_demo/jarvis_platform.db` | **WIPED** on container restart/redeploy/spin-down | Managed PostgreSQL (`DATABASE_URL=postgresql://...`) or mounted disk |
| `ai_backend/platform/store.py` (`UserObjectStorage`) | `ai_backend/data/object_storage` | `/tmp/jarvis_free_demo/object_storage` | **WIPED** on container restart/redeploy/spin-down | Attached disk (`OBJECT_STORAGE_DIR=/var/data/object_storage`) or S3-compatible bucket |
| `ai_backend/core/memory_store.py` (`SupportingMemoryStore`) | `ai_backend/data/jarvis_memory.db` | `/tmp/jarvis_free_demo/jarvis_memory.db` | **WIPED** on container restart/redeploy/spin-down | Persistent volume or database migration |
| `ai_backend/core/checkpoint_store.py` (`TaskCheckpointStore`) | `ai_backend/data/jarvis_checkpoints.db` | `/tmp/jarvis_free_demo/jarvis_checkpoints.db` | **WIPED** on container restart/redeploy/spin-down | Persistent volume or PostgreSQL store |
| `ai_backend/multimodal/*` | System temp directory | Temporary media files | Auto-cleaned on shutdown and wiped on restart | Ephemeral by design |
| `server/platformStore.ts` + `server/config.ts` | `./ai_backend/data/platform_state.json` & `object_storage` | `/tmp/jarvis_free_demo/*` in `FREE_DEMO` | **WIPED** on container restart/redeploy/spin-down | Managed PostgreSQL (`DATABASE_URL`) / persistent storage |

## 2. Remediations Implemented
1. **Removed Hardcoded Paid `/var/data` Requirements**:
   - `render.yaml`: Removed `plan: starter`, removed `disk:` mount (`/var/data`), and removed `DATABASE_URL=sqlite:////var/data/...`, `OBJECT_STORAGE_DIR=/var/data/...`, and `JARVIS_MODELS_DIR=/var/data/...`.
   - `Dockerfile.render`: Replaced `/var/data/...` creation and environment defaults with `/tmp/jarvis_free_demo/...` and `JARVIS_STORAGE_MODE=FREE_DEMO`.
   - `ai_backend/config.py` & `server/config.ts`: When `JARVIS_STORAGE_MODE=FREE_DEMO`, `JARVIS_FREE_DEMO=true`, or `production` starts without `postgresql://` and without a writable `/var/data` mount, paths automatically route into `tempfile.gettempdir()/jarvis_free_demo` (Python) or `os.tmpdir()/jarvis_free_demo` (Node) instead of failing on unwritable `/var/data`.
2. **Honest `FREE_DEMO` API & UI Disclosures**:
   - Python API (`/api/ai/health`, `/api/v1/health`, `/api/v1/platform/health`, `/api/v1/platform/status`, `/api/v1/platform/auth/register`, `/api/v1/platform/memories`, `/api/v1/platform/admin/summary`) reports `storage_mode: "FREE_DEMO"`, `persistent: false`, `long_term_memory_available: false`, `permanent_file_storage_available: false`, and an explicit warning string.
   - Node Express BFF (`/api/platform/status`, `/auth/register`, `/memories`, `/documents/generate`) reports `platformMode: "FREE_DEMO"` and `storage.ephemeral: true` with an explicit warning.
   - Browser UI (`src/components/Platform/UniversalPlatformWorkspace.tsx`) renders a prominent amber `FREE_DEMO STORAGE NOTICE` banner whenever `FREE_DEMO` / non-persistent storage is active.

## 3. Preserved Paid/Production Architecture
Setting `DATABASE_URL=postgresql://...` (or mounting persistent storage and setting `JARVIS_STORAGE_MODE=persistent_disk`) automatically disables `FREE_DEMO` without code edits.
