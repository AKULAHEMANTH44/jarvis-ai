# JARVIS — Phase 11 Agent Integration Report

## 1. Central Coordination Model
`AgentCoordinator` (`ai_backend/core/agent_coordinator.py`) manages **8 distinct agent roles** while keeping `IntelligenceOrchestrator` in full control of the task lifecycle, permissions, cancellation, and retries. Every role wraps an existing Phase 9 agent or the Phase 10 local LLM — no empty wrapper clones were created.

## 2. Agent Contracts & Tool Allowlists

| Role | Backing Component | Allowed Tools | Max Steps | Local LLM | Verification Responsibility |
|---|---|---|---|---|---|
| `planning` | `UnifiedTaskPlanner` + local GGUF model | *(plan synthesis only)* | 12 | Yes | DAG acyclicity, valid tool IDs, schema checks |
| `filesystem` | Phase 9 `FileSystemAgent` | 15 filesystem tools (`create_folder`, `read_document`, `search_files`, `find_duplicates`, `organize_folder_preview/apply`, `delete_path`, `rollback_operation`, etc.) | 12 | No | Directory/file existence, absence after delete, before/after inventory |
| `document` | Phase 9 `DocumentCreationAgent` | `generate_document`, `read_document` | 6 | No | Format integrity & expected text verification |
| `app_builder` | Phase 9 `ApplicationBuilderAgent` | `preview_project`, `create_project`, `run_project_tests`, `summarize_folder`, `read_document` | 8 | No | Distinguish scaffold creation from executed test exit codes |
| `desktop` | Phase 9 `DesktopControlAgent`, `BrowserControlAgent`, `MobileIntegrationAgent` | `discover_applications`, `propose_installation`, `propose_open_url`, `open_url`, `mobile_queue_action` | 6 | No | Initiation status only; never claim website content was read |
| `coding` | Local GGUF model + read-only FS inspection | `read_document`, `search_files`, `summarize_folder` | 6 | Yes | Reference actual read files; read-only scope enforced |
| `research` | Local GGUF model + `SupportingMemoryStore` + FS search | `search_files`, `read_document`, `summarize_folder` | 6 | Yes | Distinguish local file snippets from offline knowledge |
| `verification` | Phase 9 `ResultVerificationEngine` | `summarize_folder`, `read_document` | 8 | No | Emit explicit pass/fail checks (`completed` vs `partially_completed` vs `failed`) |

## 3. Delegation & Safety Rules
- **Least-Privilege Allowlists**: Each call to `delegate_tool(agent_role=..., tool_id=...)` checks that `tool_id in contract.allowed_tools`. For example, the `coding` agent is strictly read-only and is blocked (`ToolValidationError`) if it attempts to invoke `delete_path`.
- **Bounded Recursion**: `MAX_DELEGATION_DEPTH = 3` prevents unbounded agent-to-agent loops (`AgentDelegationError`).
- **Activity Tracking**: Every delegation records role, tool ID, status (`completed`, `awaiting_approval`, `failed`, `rejected`, `skipped_duplicate`), and duration in milliseconds, exposed via `GET /api/ai/unified/agents` and rendered in the Command Center **Agents & Registry** tab.
