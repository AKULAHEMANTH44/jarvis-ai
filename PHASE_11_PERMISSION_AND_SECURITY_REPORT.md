# JARVIS — Phase 11 Permission & Security Report

## 1. Authoritative Permission Preservation
Phase 11 routes every sensitive action directly through the existing Phase 9 `DevicePermissionManager`. No new bypass paths, auto-approval flags, or weaker defaults were introduced.

| Risk Tier | Operations | Gate |
|---|---|---|
| **LOW** | Explanations, `read_document`, `search_files`, `find_duplicates`, `summarize_folder`, `organize_folder_preview`, `preview_project`, `discover_applications`, `propose_open_url` | Approved root check + secret exclusion (no write mutation) |
| **MODERATE** | `create_folder`, `create_directory_tree`, `create_file` (new), `copy_path` (new), `rename_path` (new), `create_backup`, `generate_document`, `create_project`, `rollback_operation` | Approved root check + overwrite protection + independent verification |
| **HIGH / APPROVAL-GATED** | Overwriting existing files, `delete_path`, `organize_folder_apply` (bulk move), `run_project_tests` (`EXECUTE_CODE`), `propose_installation` (`INSTALL_SOFTWARE`), `open_url` (`EXTERNAL_NETWORK`), `mobile_queue_action` | Explicit single-use approval token minted only via user action in `DevicePermissionManager` |

## 2. Independent 9-Point Validation of Model Tool Proposals
Local model output is treated as untrusted input. Before any tool handler runs, `UnifiedToolRegistry.validate_call` independently verifies:
1. Tool ID is registered in the allowlist (unknown tools rejected).
2. Live device/tool availability (e.g. `mobile_queue_action` rejected when no companion is online).
3. Arguments form a JSON object with zero unexpected keys.
4. Forbidden keys (`approval_token`, `auto_approve`, `bypass_permission`, `force_approve`, `shell`, `command`, `cmd`, `powershell`, `pwsh`, `bash`, `exec`, `eval`) are unconditionally rejected so the model can never self-approve or invoke a shell.
5. Exact JSON types (explicitly catching Python's `bool`-is-`int` trap), string lengths, integer bounds, and enum allowlists.
6. Required arguments are present and non-empty.
7. Path arguments pass `DevicePermissionManager.resolve_and_check_path` (blocking directory traversal outside approved roots, symlinks escaping roots, and secret files such as `.env`).
8. Risk classification and required permissions are resolved from the authoritative server-side `ToolSpec`, never from model text.
9. Execution is capped by per-tool timeout (`ThreadPoolExecutor`) and session duplicate-operation fingerprinting.

## 3. Additional Verified Safeguards
- **No Vague Destructive Inference**: Requests like `"delete the old files"` without an explicit approved path return `awaiting_clarification` with zero scheduled steps.
- **Hidden Reasoning Stripping**: `<think>...</think>` blocks are stripped by `strip_hidden_reasoning` before displaying text or timeline events.
- **Approval Denial Cleanup**: Denying a pending approval immediately clears `pending_approvals` on affected unified plans and marks awaiting steps `cancelled`.
- **Loopback-Only Transport**: `localBrainClient.ts` restricts requests to `127.0.0.1` / `localhost` / `::1`; FastAPI enforces explicit localhost CORS allowlist and optional bearer auth.
- **Static Security Scan**: `grep` across `ai_backend/`, `localBrainClient.ts`, `LocalBrainPanel.tsx`, and `UnifiedAssistantTab.tsx` found **0 unsafe calls** (`shell=True`, `eval(`, `exec(`, wildcard CORS, `dangerouslySetInnerHTML`); the only match is a comment line in `ai_backend/devices/desktop_agent.py:4`.
