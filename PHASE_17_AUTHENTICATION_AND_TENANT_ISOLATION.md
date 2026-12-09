# PHASE 17 — AUTHENTICATION AND TENANT ISOLATION

## 1. Authentication Implementation
Implemented consistently across `server/platformStore.ts` (Node runtime) and `ai_backend/platform/store.py` (Python runtime):
- **Password Security**: `scrypt` (`N=16384, r=8, p=1`, 16-byte per-user random salt, 32-byte derived key) verified via constant-time comparison (`crypto.timingSafeEqual` / `hmac.compare_digest`). Enforces minimum 8-character passwords (`<=128`).
- **Bearer Session Tokens**: Prefixed opaque random tokens (`jvp_...`) hashed with SHA-256 before persistence. Tokens carry `expiresAt` (`AUTH_TOKEN_TTL_SEC`, default 86400s) and `revoked` state.
- **Session Lifecycle**:
  - `POST /api/platform/auth/register` & `/login`
  - `POST /api/platform/auth/logout` (revokes current session)
  - `POST /api/platform/auth/revoke-all` (revokes every active session for the authenticated user)
  - `POST /api/platform/auth/password-reset/request` & `/confirm` (single-use expiring `jvr_...` token; invalidates all prior user sessions upon password change)
  - `PATCH /api/platform/auth/profile` (`displayName`, `retentionDays`)
  - `POST /api/platform/auth/delete-account` (requires password confirmation; atomically deletes all user conversations, memories, tasks, file metadata, device records, audit logs, and purges the user's storage directory).

## 2. Browser Token Handling
- `src/services/platformClient.ts` holds the session bearer token **exclusively in JavaScript module memory** (`private memoryToken`).
- Neither `localStorage` nor `sessionStorage` is ever written or read for auth tokens.

## 3. Strict Tenant Isolation Rules
- **Authoritative Server Identity**: Every authenticated endpoint resolves `userId` strictly from the verified session token in `Authorization: Bearer <token>`. Any client-supplied `userId` parameter is ignored.
- **Ownership Enforcement**:
  - Accessing another user's `conversationId`, `memoryId`, `taskId`, `fileId`, or `deviceId` raises `TENANT_FORBIDDEN` (`HTTP 403`) or `NOT_FOUND` (`HTTP 404`) if nonexistent.
- **Isolated User File Storage (`UserObjectStorage`)**:
  - Each user's files reside under `<OBJECT_STORAGE_DIR>/users/<safeUserId>/`.
  - Directory traversal (`..`), `/` or `\` separators in filenames, and boundary escapes are rejected via `path.resolve()` + trailing `path.sep` prefix checks prior to read, write, download, or purge.
