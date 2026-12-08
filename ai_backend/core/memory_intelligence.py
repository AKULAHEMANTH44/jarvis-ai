"""Phase 13 Intelligent Memory Retrieval, Lifecycle & Cross-Session Continuity.

Strictly local-first:
- Supports optional local embedding functions (e.g. a local llama.cpp embedding
  model or offline-cached local sentence-transformers model with zero downloads).
- When no local embedding model is available, reports `mode="keyword_only"`
  honestly and falls back to keyword + recency + importance ranking.
- Never calls external embedding APIs or cloud services.
- Integrates directly with Phase 10 SupportingMemoryStore and Phase 12
  TaskCheckpointStore without creating duplicate databases.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .checkpoint_store import TaskCheckpointStore
from .memory_store import (
    SupportingMemoryStore,
    normalize_project_id,
    sanitize_untrusted_memory_text,
)
from .reflection_engine import is_destructive_or_high_risk

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")

NON_TERMINAL_PLAN_STATUSES = frozenset(
    {
        "planned",
        "running",
        "executing",
        "paused",
        "interrupted",
        "awaiting_approval",
        "failed",
        "needs_clarification",
    }
)


def estimate_tokens(text: str) -> int:
    """Conservative CPU-friendly token estimate (~4 characters per token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _tokenize(text: str) -> List[str]:
    return _TOKEN_RE.findall((text or "").lower())


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        na += fx * fx
        nb += fy * fy
    denom = math.sqrt(na) * math.sqrt(nb)
    if denom <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, dot / denom))


def _jaccard(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    inter = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return inter / union if union else 0.0


class LocalEmbeddingProvider:
    """Optional offline-only embedding provider with honest capability reporting."""

    def __init__(
        self,
        *,
        embed_fn: Optional[Callable[[str], Optional[Sequence[float]]]] = None,
        model_name: Optional[str] = None,
    ) -> None:
        self._embed_fn = embed_fn
        self._model_name = model_name

    @property
    def available(self) -> bool:
        return self._embed_fn is not None

    @property
    def mode(self) -> str:
        return "local_semantic_hybrid" if self.available else "keyword_only"

    def get_status(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "mode": self.mode,
            "model_name": self._model_name,
            "local_only": True,
            "external_api_used": False,
        }

    def embed(self, text: str) -> Optional[List[float]]:
        if self._embed_fn is None or not (text or "").strip():
            return None
        try:
            vec = self._embed_fn(text)
            if not vec:
                return None
            return [float(x) for x in vec]
        except Exception:
            return None


class MemoryRetrievalEngine:
    """Relevance, semantic/keyword, recency, importance & token-budget retrieval."""

    def __init__(
        self,
        store: SupportingMemoryStore,
        *,
        embedding_provider: Optional[LocalEmbeddingProvider] = None,
        recency_half_life_days: float = 30.0,
    ) -> None:
        self.store = store
        self.embedding_provider = embedding_provider or LocalEmbeddingProvider()
        self.recency_half_life_days = max(1.0, float(recency_half_life_days))

    def index_memory_embedding(self, memory_id: str) -> bool:
        """Compute & cache a local embedding for a stored memory if an embedding provider is active."""
        if not self.embedding_provider.available:
            return False
        mem = self.store.get_memory(memory_id)
        if not mem:
            return False
        text = f"{mem.get('category', '')} {mem.get('key', '')}: {mem.get('value', '')}"
        vec = self.embedding_provider.embed(text)
        if not vec:
            return False
        return self.store.set_embedding(memory_id, vec)

    def retrieve(
        self,
        query: str,
        *,
        project_id: Optional[str] = None,
        include_global_preferences: bool = False,
        categories: Optional[Sequence[str]] = None,
        limit: int = 6,
        token_budget: int = 600,
        min_score: float = 0.05,
        record_audit: bool = True,
    ) -> Dict[str, Any]:
        """Rank and assemble strictly scoped memories within a token budget.

        Project isolation rule:
        - When `project_id` is supplied, memories belonging to *other* projects are
          NEVER included.
        - Global memories (`project_id IS NULL`) are included only when
          `include_global_preferences=True`.
        """
        clean_q = (query or "").strip()
        norm_pid = normalize_project_id(project_id) if project_id is not None else None
        q_tokens = _tokenize(clean_q)
        q_token_set = set(q_tokens)
        cat_filter = {c.strip().lower() for c in (categories or []) if c.strip()}

        candidates = self.store.list_memories(
            project_id=norm_pid,
            include_global=(include_global_preferences and norm_pid is not None),
            status="active",
            include_expired=False,
            include_embeddings=True,
            limit=1000,
        )
        if cat_filter:
            candidates = [c for c in candidates if str(c.get("category", "")).lower() in cat_filter]

        query_vec = self.embedding_provider.embed(clean_q) if (clean_q and self.embedding_provider.available) else None
        used_semantic = False
        now = time.time()
        scored: List[Tuple[float, Dict[str, Any]]] = []

        for mem in candidates:
            # Double-check project isolation defensively
            mem_pid = mem.get("project_id")
            if norm_pid is not None and mem_pid is not None and mem_pid != norm_pid:
                continue

            tags_str = " ".join(mem.get("tags") or [])
            hay = f"{mem.get('category', '')} {mem.get('key', '')} {mem.get('value', '')} {tags_str}"
            hay_lower = hay.lower()
            m_tokens = set(_tokenize(hay))

            # Keyword relevance [0..1]
            kw_score = 0.0
            if clean_q:
                if clean_q.lower() in hay_lower:
                    kw_score = 1.0
                elif q_token_set:
                    overlap = len(q_token_set & m_tokens)
                    kw_score = overlap / len(q_token_set)
                    # Slight boost when query token matches memory key directly
                    key_tokens = set(_tokenize(str(mem.get("key", ""))))
                    if q_token_set & key_tokens:
                        kw_score = min(1.0, kw_score + 0.2)
            else:
                kw_score = 0.3

            # Semantic relevance [0..1] if local embedding vectors are present
            sem_score = 0.0
            mem_vec = mem.get("_embedding")
            if query_vec is not None:
                if mem_vec is None:
                    mem_vec = self.embedding_provider.embed(
                        f"{mem.get('category', '')} {mem.get('key', '')}: {mem.get('value', '')}"
                    )
                    if mem_vec is not None:
                        self.store.set_embedding(str(mem["id"]), mem_vec)
                if mem_vec is not None and len(mem_vec) == len(query_vec):
                    used_semantic = True
                    sem_score = max(0.0, _cosine_similarity(query_vec, mem_vec))

            # Skip totally unrelated entries when a concrete query was provided
            if clean_q and kw_score <= 0.0 and sem_score < 0.25:
                continue

            # Recency decay [0..1]
            age_days = max(0.0, (now - float(mem.get("updated_at", now))) / 86400.0)
            recency = math.exp(-math.log(2.0) * age_days / self.recency_half_life_days)

            # Importance [0..1]
            importance = max(0.0, min(1.0, float(mem.get("importance", 0.5))))

            # Project specificity boost
            proj_boost = 0.12 if (norm_pid is not None and mem_pid == norm_pid) else 0.0

            if used_semantic and query_vec is not None and mem_vec is not None:
                final_score = (0.45 * sem_score) + (0.25 * kw_score) + (0.18 * importance) + (0.12 * recency) + proj_boost
            else:
                final_score = (0.60 * kw_score) + (0.24 * importance) + (0.16 * recency) + proj_boost

            if final_score < min_score:
                continue

            public_mem = {k: v for k, v in mem.items() if k != "_embedding"}
            public_mem["relevance_score"] = round(final_score, 4)
            public_mem["score_breakdown"] = {
                "semantic": round(sem_score, 4),
                "keyword": round(kw_score, 4),
                "importance": round(importance, 4),
                "recency": round(recency, 4),
                "project_boost": round(proj_boost, 4),
            }
            scored.append((final_score, public_mem))

        scored.sort(key=lambda pair: (pair[0], float(pair[1].get("updated_at", 0.0))), reverse=True)

        # Assemble context strictly within token_budget and limit
        cap = max(1, min(50, int(limit)))
        budget = max(32, int(token_budget))
        selected: List[Dict[str, Any]] = []
        lines: List[str] = []
        tokens_used = 0

        # Optionally include concise isolated project profile header if scoped to a project
        if norm_pid is not None:
            proj = self.store.get_project(norm_pid)
            if proj and proj.get("objective"):
                header = (
                    f"[active_project:{norm_pid}] {sanitize_untrusted_memory_text(proj['name'])} — "
                    f"objective: {sanitize_untrusted_memory_text(proj['objective'])}"
                )
                if proj.get("tech_stack"):
                    header += f" | stack: {', '.join(sanitize_untrusted_memory_text(t) for t in proj['tech_stack'][:8])}"
                htok = estimate_tokens(header)
                if htok < budget:
                    lines.append(header)
                    tokens_used += htok

        for _, item in scored:
            if len(selected) >= cap:
                break
            cat = sanitize_untrusted_memory_text(str(item.get("category", "general")))
            key = sanitize_untrusted_memory_text(str(item.get("key", "")))
            val = sanitize_untrusted_memory_text(str(item.get("value", "")))
            scope = f"project:{item['project_id']}" if item.get("project_id") else "global"
            line = f"- [{cat} | {scope} | imp:{item.get('importance', 0.5):.1f}] {key}: {val}"
            ltok = estimate_tokens(line)
            if tokens_used + ltok > budget:
                # Truncate only if nothing has been added yet so callers get a bounded snippet
                if not selected and budget > tokens_used + 12:
                    avail_chars = max(24, (budget - tokens_used) * 4 - 4)
                    line = line[:avail_chars] + "..."
                    lines.append(line)
                    tokens_used += estimate_tokens(line)
                    selected.append(item)
                continue
            lines.append(line)
            tokens_used += ltok
            selected.append(item)

        strategy = "hybrid_semantic_keyword" if used_semantic else "keyword_recency_importance"
        if selected:
            self.store.record_access([m["id"] for m in selected])
        if record_audit:
            self.store.record_retrieval_event(
                query=clean_q,
                project_id=norm_pid,
                strategy=strategy,
                returned_ids=[m["id"] for m in selected],
                token_budget=budget,
                tokens_used=tokens_used,
            )

        return {
            "query": clean_q,
            "project_id": norm_pid,
            "strategy": strategy,
            "embedding_mode": self.embedding_provider.mode,
            "retrieval_source": "sqlite_local_memory",
            "generated_by_local_model": False,
            "cloud_fallback_used": False,
            "memories": selected,
            "context_block": "\n".join(lines),
            "token_budget": budget,
            "tokens_used": tokens_used,
            "total_candidates": len(candidates),
            "matched_candidates": len(scored),
        }

    def summarize_memories(
        self,
        *,
        project_id: Optional[str] = None,
        limit: int = 20,
        max_chars: int = 900,
    ) -> Dict[str, Any]:
        """Produce a compact deterministic grouped summary of active memories.

        Clearly labeled `generated_by_local_model=False` so it is never confused
        with independent local LLM generation.
        """
        norm_pid = normalize_project_id(project_id) if project_id is not None else None
        rows = self.store.list_memories(
            project_id=norm_pid,
            include_global=False,
            status="active",
            include_expired=False,
            limit=max(1, min(100, int(limit))),
        )
        if not rows:
            return {
                "project_id": norm_pid,
                "source": "deterministic_summary",
                "generated_by_local_model": False,
                "cloud_fallback_used": False,
                "memory_count": 0,
                "summary": "No active memories stored for this scope.",
            }

        grouped: Dict[str, List[str]] = {}
        for r in rows:
            cat = sanitize_untrusted_memory_text(str(r.get("category", "general")))
            key = sanitize_untrusted_memory_text(str(r.get("key", "")))
            val = sanitize_untrusted_memory_text(str(r.get("value", "")))
            snippet = val if len(val) <= 90 else val[:87] + "..."
            grouped.setdefault(cat, []).append(f"{key}={snippet}")

        parts = [f"[{cat}] {'; '.join(items[:4])}" for cat, items in sorted(grouped.items())]
        joined = " | ".join(parts)
        cap = max(80, int(max_chars))
        if len(joined) > cap:
            joined = joined[: cap - 3] + "..."
        return {
            "project_id": norm_pid,
            "source": "deterministic_summary",
            "generated_by_local_model": False,
            "cloud_fallback_used": False,
            "memory_count": len(rows),
            "categories": sorted(grouped.keys()),
            "summary": joined,
        }

    def find_duplicates(
        self,
        *,
        project_id: Optional[str] = None,
        similarity_threshold: float = 0.82,
    ) -> List[Dict[str, Any]]:
        """Detect exact (`content_hash`) and near-duplicate active memories within the same scope."""
        rows = self.store.list_memories(
            project_id=project_id,
            include_global=False,
            status="active",
            include_expired=False,
            limit=1000,
        )
        clusters: List[Dict[str, Any]] = []
        visited: set[str] = set()
        token_cache = {
            r["id"]: set(_tokenize(f"{r.get('key', '')} {r.get('value', '')}"))
            for r in rows
        }

        for i, primary in enumerate(rows):
            pid = primary["id"]
            if pid in visited:
                continue
            dups: List[Dict[str, Any]] = []
            for other in rows[i + 1 :]:
                oid = other["id"]
                if oid in visited:
                    continue
                if primary.get("project_id") != other.get("project_id"):
                    continue
                if str(primary.get("category", "")).lower() != str(other.get("category", "")).lower():
                    continue
                exact = bool(primary.get("content_hash") and primary.get("content_hash") == other.get("content_hash"))
                sim = 1.0 if exact else _jaccard(token_cache[pid], token_cache[oid])
                if sim >= similarity_threshold:
                    dups.append({"memory": other, "similarity": round(sim, 3), "exact": exact})
                    visited.add(oid)
            if dups:
                visited.add(pid)
                clusters.append({"primary": primary, "duplicates": dups})
        return clusters


class MemoryLifecycleManager:
    """Consolidation, outdated-memory detection, and expiration policies."""

    def __init__(self, store: SupportingMemoryStore, retrieval: MemoryRetrievalEngine) -> None:
        self.store = store
        self.retrieval = retrieval

    def apply_expiration_policies(self, *, now: Optional[float] = None) -> Dict[str, Any]:
        """Mark active memories whose `expires_at` timestamp has passed as `expired`."""
        ts = float(now if now is not None else time.time())
        active = self.store.list_memories(status="active", include_expired=True, limit=2000)
        expired_ids: List[str] = []
        for mem in active:
            exp = mem.get("expires_at")
            if exp is not None and float(exp) <= ts:
                self.store.mark_status(str(mem["id"]), "expired")
                expired_ids.append(str(mem["id"]))
        return {"expired_count": len(expired_ids), "expired_ids": expired_ids}

    def detect_outdated_memories(
        self,
        *,
        stale_days: float = 90.0,
        project_id: Optional[str] = None,
        mark_outdated: bool = False,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Identify stale unaccessed active memories (optionally flagging them `outdated`)."""
        ts = float(now if now is not None else time.time())
        cutoff = ts - (max(1.0, float(stale_days)) * 86400.0)
        active = self.store.list_memories(
            project_id=project_id,
            include_global=False,
            status="active",
            include_expired=False,
            limit=2000,
        )
        outdated: List[Dict[str, Any]] = []
        for mem in active:
            last_touch = max(float(mem.get("updated_at") or 0.0), float(mem.get("last_accessed_at") or 0.0))
            if last_touch < cutoff:
                outdated.append(mem)
                if mark_outdated:
                    self.store.mark_status(str(mem["id"]), "outdated")
        return {
            "stale_days": stale_days,
            "outdated_count": len(outdated),
            "marked": mark_outdated,
            "outdated_ids": [m["id"] for m in outdated],
            "memories": outdated,
        }

    def consolidate_duplicates(
        self,
        *,
        project_id: Optional[str] = None,
        similarity_threshold: float = 0.82,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Non-destructively mark duplicate active memories as `superseded` by the highest-ranked record."""
        clusters = self.retrieval.find_duplicates(
            project_id=project_id,
            similarity_threshold=similarity_threshold,
        )
        superseded_ids: List[str] = []
        for cluster in clusters:
            primary_id = str(cluster["primary"]["id"])
            for dup in cluster["duplicates"]:
                dup_id = str(dup["memory"]["id"])
                superseded_ids.append(dup_id)
                if not dry_run:
                    self.store.mark_status(dup_id, "superseded", supersedes_id=primary_id)
        return {
            "clusters_count": len(clusters),
            "superseded_count": len(superseded_ids),
            "superseded_ids": superseded_ids,
            "dry_run": dry_run,
        }

    def run_maintenance(
        self,
        *,
        stale_days: float = 90.0,
        similarity_threshold: float = 0.82,
        mark_outdated: bool = True,
        project_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run expiration, duplicate consolidation, and outdated detection in one pass."""
        exp_res = self.apply_expiration_policies()
        dup_res = self.consolidate_duplicates(
            project_id=project_id,
            similarity_threshold=similarity_threshold,
            dry_run=False,
        )
        old_res = self.detect_outdated_memories(
            stale_days=stale_days,
            project_id=project_id,
            mark_outdated=mark_outdated,
        )
        return {
            "expired": exp_res,
            "consolidated": dup_res,
            "outdated": {
                "outdated_count": old_res["outdated_count"],
                "outdated_ids": old_res["outdated_ids"],
                "marked": old_res["marked"],
            },
        }


class CrossSessionContinuityManager:
    """Identifies unfinished Phase 12 checkpoints and builds safe restoration briefs."""

    def __init__(self, checkpoint_store: TaskCheckpointStore) -> None:
        self.checkpoint_store = checkpoint_store

    def list_unfinished_tasks(
        self,
        *,
        session_id: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        history = self.checkpoint_store.list_history(session_id=session_id, limit=max(limit * 3, 50))
        out: List[Dict[str, Any]] = []
        for item in history:
            if str(item.get("status", "")).lower() in NON_TERMINAL_PLAN_STATUSES:
                brief = self.build_restoration_brief(str(item["plan_id"]))
                if brief:
                    out.append(brief)
            if len(out) >= limit:
                break
        return out

    def build_restoration_brief(self, plan_id: str) -> Optional[Dict[str, Any]]:
        """Inspect a persisted Phase 12 checkpoint and explain completed vs remaining work."""
        plan = self.checkpoint_store.load_plan(plan_id)
        if plan is None:
            return None

        steps = plan.get("steps") or []
        completed_steps: List[Dict[str, Any]] = []
        remaining_steps: List[Dict[str, Any]] = []
        sensitive_remaining: List[Dict[str, Any]] = []

        for step in steps:
            st = str(step.get("status", "pending")).lower()
            summary = {
                "step_id": step.get("step_id"),
                "title": step.get("title"),
                "tool_id": step.get("tool_id"),
                "status": st,
                "risk_level": step.get("risk_level", "LOW"),
                "requires_approval": bool(step.get("requires_approval", False)),
            }
            if st == "completed":
                completed_steps.append(summary)
            elif st not in ("cancelled", "skipped"):
                remaining_steps.append(summary)
                tool_id = str(step.get("tool_id") or "")
                risk = str(step.get("risk_level") or "LOW")
                args = step.get("args") if isinstance(step.get("args"), dict) else {}
                if summary["requires_approval"] or is_destructive_or_high_risk(tool_id, args, risk):
                    sensitive_remaining.append(summary)

        status = str(plan.get("status", "planned")).lower()
        is_finished = status in ("completed", "cancelled")
        ask_before_resume = len(sensitive_remaining) > 0 or status in ("awaiting_approval", "interrupted")

        if is_finished:
            explanation = f"Task '{plan_id}' is already {status} ({len(completed_steps)}/{len(steps)} steps completed)."
        else:
            explanation = (
                f"Task '{plan_id}' is {status}: {len(completed_steps)} completed step(s) will NOT be repeated; "
                f"{len(remaining_steps)} step(s) remain."
            )
            if sensitive_remaining:
                explanation += (
                    f" Confirmation is required before resuming {len(sensitive_remaining)} sensitive/approval-gated step(s)."
                )

        return {
            "plan_id": str(plan.get("plan_id", plan_id)),
            "session_id": str(plan.get("session_id", "default")),
            "user_request": str(plan.get("user_request", "")),
            "status": status,
            "stage": str(plan.get("stage", "")),
            "progress_percent": int(plan.get("progress_percent", 0)),
            "total_steps": len(steps),
            "completed_count": len(completed_steps),
            "remaining_count": len(remaining_steps),
            "completed_steps": completed_steps,
            "remaining_steps": remaining_steps,
            "sensitive_remaining_steps": sensitive_remaining,
            "requires_confirmation_before_resume": ask_before_resume,
            "can_resume": (not is_finished) and len(remaining_steps) > 0,
            "skip_completed_ids": [s["step_id"] for s in completed_steps],
            "explanation": explanation,
            "updated_at": plan.get("updated_at"),
        }
