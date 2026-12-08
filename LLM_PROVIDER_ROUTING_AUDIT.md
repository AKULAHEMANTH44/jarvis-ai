# JARVIS — LLM Provider Routing Audit

**Audit Scope:** Frontend UI (`LLMStatusPanel.tsx`, `AIConfigModal.tsx`), browser persistence (`contextualAI.ts`), Node.js Express backend (`server/llmService.ts`, `server/routes.ts`, `server/groqProvider.ts`, `server/geminiProvider.ts`), Python FastAPI local brain (`ai_backend/`), and environment templates (`.env.example`, `server/.env.example`).

---

## 1. Exact Source of Every Stale Displayed Label

| Displayed Label | Exact Root Cause / File & Line | Why It Appeared |
| --- | --- | --- |
| `MODE: GROQ_ONLY` | `src/services/contextualAI.ts` (`loadConfig()` reading `localStorage['jarvis_ai_provider_config']`) + `LLMStatusPanel.tsx` lines 20–50 | `DEFAULT_AI_CONFIG` defaulted to `backendMode: 'AUTO'`, `LLMStatusPanel` only cycled `AUTO -> GEMINI_ONLY -> GROQ_ONLY` (omitting `LOCAL_ONLY`), and `loadConfig()` restored stale `GROQ_ONLY` from browser `localStorage` and passed `?mode=GROQ_ONLY` to `GET /api/llm/status`. |
| `Google Gemini: CONNECTED / BYPASSED` | `src/components/CommandCenter/LLMStatusPanel.tsx` lines 131–163 + `server/llmService.ts` lines 812–815 | Because `?mode=GROQ_ONLY` was forwarded to `/api/llm/status`, `isCloudMode('GROQ_ONLY')` evaluated `true`, causing the Node backend to report Gemini status from any previously configured server env key, while the UI hardcoded `BYPASSED` when `currentMode === 'GROQ_ONLY'`. |
| `Groq Ultra-Fast: ACTIVE PRIMARY` | `src/components/CommandCenter/LLMStatusPanel.tsx` lines 170–191 | Hardcoded card label `Groq Ultra-Fast` and ternary `currentMode === 'GROQ_ONLY' ? 'ACTIVE PRIMARY' : 'READY (FALLBACK)'`. |
| `Model: openai/gpt-oss-120b` | `server/groqProvider.ts` line 33 (`process.env.GROQ_MODEL \|\| DEFAULT_GROQ_MODEL`) | Not hardcoded anywhere in the repository (`DEFAULT_GROQ_MODEL` is `llama-3.3-70b-versatile`). Came from a local runtime/shell or untracked local `server/.env` `GROQ_MODEL` value returned by `/api/llm/status?mode=GROQ_ONLY`. |
| `JARVIS Local Core MK-7: 100% READY` | `src/components/CommandCenter/LLMStatusPanel.tsx` lines 210–212 | **Hardcoded static JSX string** (`<span className="text-emerald-400 font-bold">100% READY</span>`). Never queried the Python Local AI backend or checked if a `.gguf` file existed or was loaded. |
| `Active Provider: Groq Fallback` | `src/components/CommandCenter/LLMStatusPanel.tsx` lines 217–225 | Returned `Groq Fallback` whenever Node `/api/llm/status` returned `activeProvider: 'GROQ'` under the stale `GROQ_ONLY` query param. |

---

## 2. Routing Gap Identified in `ContextualAIService`

- `src/services/contextualAI.ts` already handled `provider === 'LOCAL_LLM'` inside `queryStreamingCompletion()` (forwarding to `localBrainClient.streamChat()` on `http://127.0.0.1:8000`), **but `queryStructuredCompletion()` had no `LOCAL_LLM` branch**, causing non-streaming calls to miss the Python local brain completely.
- `.env.example` and `server/.env.example` both still shipped `DEFAULT_LLM_MODE=AUTO` even though `server/llmService.ts` line 85 already defaulted to `LOCAL_ONLY`.

---

## 3. Repository Environment Check

- No `.env`, `server/.env`, or `ai_backend/.env` files exist inside the repository workspace.
- If `GROQ_MODEL`, `GROQ_API_KEY`, `GEMINI_API_KEY`, or `DEFAULT_LLM_MODE=GROQ_ONLY` remain set in your local Windows `server/.env` or OS environment variables, remove them or set `DEFAULT_LLM_MODE=LOCAL_ONLY` so the Node server stays strictly local on restart.
