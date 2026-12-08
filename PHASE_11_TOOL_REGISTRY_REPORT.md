# JARVIS — Phase 11 Unified Tool Registry Report

## 1. Contract Specification
Every tool in `ai_backend/core/tool_registry.py` (`UnifiedToolRegistry`) declares all 12 required attributes:
1. `tool_id` (unique identifier)
2. `name` (human-readable label)
3. `description`
4. `input_schema` (strict JSON Schema with `properties`, `required`, `additionalProperties: false`, types, bounds, enums)
5. `output_schema`
6. `required_permissions` (`PermissionAction` values)
7. `risk_level` (`low` | `moderate` | `high`)
8. `timeout_sec` (bounded execution timeout)
9. `cancellation_behavior` (`cooperative` | `abort_before_commit` | `non_interruptible_step`)
10. `verification_method`
11. `supported_platforms` (`["windows", "linux", "macos"]`)
12. `availability_status` (`available` | `unavailable` | `degraded`) + `availability_reason`

`get_prompt_schemas()` exposes **only currently available tools** to the local LLM system prompt so the model is never invited to call disconnected tools.

## 2. Registered Phase 9 Tools (24 Total)

| Tool ID | Agent Role | Risk | Approval Required | Timeout | Parallel Safe | Verification Method |
|---|---|---|---|---|---|---|
| `create_folder` | `filesystem` | `moderate` | Scoped root | 10s | No | `verify_directories` |
| `create_directory_tree` | `filesystem` | `moderate` | Scoped root | 15s | No | `verify_directories` |
| `create_file` | `filesystem` | `moderate` | On overwrite | 15s | No | `verify_files_exist` |
| `read_document` | `filesystem` | `low` | Scoped root | 10s | Yes | Readability & size bounds |
| `summarize_folder` | `filesystem` | `low` | Scoped root | 20s | Yes | Directory inventory snapshot |
| `search_files` | `filesystem` | `low` | Scoped root | 25s | Yes | Bounded approved-root search |
| `find_duplicates` | `filesystem` | `low` | Scoped root | 30s | Yes | SHA-256 content hash comparison |
| `organize_folder_preview` | `filesystem` | `low` | Scoped root | 20s | Yes | Non-destructive dry run (`dry_run=True`) |
| `organize_folder_apply` | `filesystem` | `high` | **Yes (`BULK_MOVE`)** | 45s | No | Before/after inventory file count + rollback ID |
| `copy_path` | `filesystem` | `moderate` | On overwrite | 30s | No | Destination existence check |
| `move_path` | `filesystem` | `high` | On overwrite | 30s | No | Source absence & destination existence |
| `rename_path` | `filesystem` | `moderate` | On overwrite | 15s | No | Renamed target existence |
| `delete_path` | `filesystem` | `high` | **Yes (`FILE_DELETE`)** | 20s | No | Target absence & rollback capture |
| `create_backup` | `filesystem` | `moderate` | Scoped root | 60s | No | Non-empty ZIP archive verification |
| `rollback_operation` | `filesystem` | `moderate` | Scoped root | 20s | No | Rollback record confirmation |
| `generate_document` | `document` | `moderate` | On overwrite | 45s | No | `verify_document` (format + integrity + title text) |
| `preview_project` | `app_builder` | `low` | Scoped root | 10s | Yes | Non-destructive file list preview |
| `create_project` | `app_builder` | `moderate` | On overwrite | 45s | No | `verify_files_exist` (`tests_executed=False`) |
| `run_project_tests` | `app_builder` | `moderate` | **Yes (`EXECUTE_CODE`)** | 60s | No | Subprocess exit code & stdout/stderr |
| `discover_applications` | `desktop` | `low` | None | 15s | Yes | PATH / registry detection |
| `propose_installation` | `desktop` | `high` | **Yes (`INSTALL_SOFTWARE`)** | 10s | No | Trusted catalog proposal (no silent install) |
| `propose_open_url` | `desktop` | `low` | None | 5s | Yes | URL scheme & format validation |
| `open_url` | `desktop` | `high` | **Yes (`EXTERNAL_NETWORK`)** | 10s | No | Launch initiated only (`content_retrieved=False`) |
| `mobile_queue_action` | `desktop` | `high` | **Yes (`MOBILE_ACTION`)** | 15s | No | Dynamic check: **UNAVAILABLE** unless paired online companion exists |

## 3. Defects Caught & Fixed During Real-Agent Integration
1. **`DocumentSection` signature**: `generate_document` adapter originally passed `body=...`; Phase 9 `DocumentSection` requires `paragraphs: List[str]`. Updated adapter to accept either `paragraphs` or `body` and normalize to `paragraphs`.
2. **`ApplicationBuilderAgent` `project_type` enum**: Aligned JSON schema enum to exact Phase 9 `SUPPORTED_PROJECT_TYPES` (`python`, `react`, `nodejs`, `api`, `website`, `webapp`, `database`, `java`, `c`, `cpp`, `desktop`).
3. **Empty `__init__.py` verification**: Switched `create_project` scaffold check to `require_non_empty=False` so legitimate 0-byte Python `__init__.py` files verify cleanly while explicitly reporting `tests_executed: false`.
