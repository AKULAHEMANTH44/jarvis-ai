# JARVIS Phase 12 — Agent Coordination Report

**Module:** `ai_backend/core/agent_coordinator.py` (`AgentCoordinator`)  
**Status:** `VERIFIED VIA AUTOMATED UNIT & INTEGRATION TESTS`

---

## 1. Eight-Role Agent Architecture

`AgentCoordinator` coordinates 8 specialized roles layered directly over `UnifiedToolRegistry` and Phase 9 device agents (no duplicate implementations):

| Role | Primary Domain |
| --- | --- |
| `planner` | Task decomposition, dependency ordering, replanning |
| `filesystem` | Safe workspace folder/file inspection, creation, copy/move, backup, duplicates |
| `document` | Real document generation & verification (PDF, DOCX, XLSX, PPTX, CSV, HTML, MD, TXT) |
| `app_builder` | Project scaffolding (`python`, `react`, `nodejs`, `api`, `website`, `webapp`, etc.) |
| `desktop` | Application discovery & explicit-approval launch/install proposals |
| `browser` | Guarded browser launch / URL handling |
| `mobile` | Companion-device messaging (honestly rejects unpaired/offline devices) |
| `verifier` | Independent output verification & final verification reports |

---

## 2. Typed Agent Contracts (`AgentContract`)

Phase 12 extends every `AgentContract` with explicit `input_schema` and `output_schema` declarations alongside its tool allowlist:

- **Allowlist Enforcement:** A role can only invoke tools explicitly listed on its contract. Cross-domain tool calls are rejected immediately.
- **Unavailable-Tool Rejection:** Before delegation, the coordinator checks live availability in `UnifiedToolRegistry`; unavailable tools fail cleanly with a clear explanation rather than hanging or fabricating results.
- **Schema Validation:** Delegation inputs are validated against registered tool and contract schemas before execution.

---

## 3. Structured Inter-Agent Messaging (`AgentMessage`)

Agents communicate exclusively through structured `AgentMessage` records managed by `AgentCoordinator.send_message()` and inspected via `get_messages()` (exposed over `GET /api/ai/unified/messages`):

- **Fields:** `message_id`, `plan_id`, `sender_role`, `recipient_role`, `message_type`, `payload`, `timestamp`.
- **Loop Guard:** `MAX_MESSAGES_PER_PLAN = 80`. Once a plan reaches 80 inter-agent messages, further sends are rejected with a clear loop-guard error so cyclic handoffs cannot run indefinitely.
- **Delegation Recursion Guard:** Existing Phase 11 recursion depth protection remains enforced.

---

## 4. Audit Integration

Every agent delegation, message-loop rejection, unavailable-tool block, and approval pause hooks into Phase 9 `DevicePermissionManager.record_audit(...)` so operators have a single chronological trail across planner, coordinator, and device agents.

---

## 5. Verification Coverage

Verified in `ai_backend/tests/test_phase12_autonomous_coordination.py`:

- `test_efg_agent_messages_loop_guard_availability_and_validation`: Confirms valid `AgentMessage` exchange, `MAX_MESSAGES_PER_PLAN = 80` loop guard enforcement, unavailable-tool rejection, and schema/allowlist validation.
- `test_o_agent_delegation_allowlist_and_recursion_limit` (Phase 11 regression): Still passes without modification.
