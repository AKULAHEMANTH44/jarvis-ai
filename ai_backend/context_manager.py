"""Multi-turn conversation context manager with approximate token-budget windowing.

Memory here is strictly a supporting component to pass relevant conversation
context into the local language model. Persistent storage hooks will be expanded
in Phase 4 without replacing the language model as the primary brain.
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional

from .security import validate_session_id

Role = Literal["system", "user", "assistant"]


def estimate_tokens(text: str) -> int:
    """Fast character-based token estimate (~3.8 chars per token + framing overhead)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.8))


@dataclass
class ChatMessage:
    role: Role
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_prompt_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ConversationSession:
    session_id: str
    system_prompt: str
    messages: List[ChatMessage] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def summary(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "message_count": len(self.messages),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "estimated_tokens": sum(estimate_tokens(m.content) for m in self.messages),
        }


class ConversationContextManager:
    """Thread-safe in-memory conversation store with context-window trimming."""

    def __init__(
        self,
        default_system_prompt: str,
        max_sessions: int = 100,
        max_messages_per_session: int = 60,
    ) -> None:
        self.default_system_prompt = default_system_prompt
        self.max_sessions = max(5, max_sessions)
        self.max_messages_per_session = max(4, max_messages_per_session)
        self._sessions: Dict[str, ConversationSession] = {}
        self._lock = threading.RLock()

    def create_session(
        self,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
    ) -> ConversationSession:
        sid = validate_session_id(session_id) if session_id else f"sess-{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._evict_if_full()
            session = ConversationSession(
                session_id=sid,
                system_prompt=(system_prompt or self.default_system_prompt).strip(),
            )
            self._sessions[sid] = session
            return session

    def get_or_create_session(
        self,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
    ) -> ConversationSession:
        if not session_id:
            return self.create_session(system_prompt=system_prompt)
        sid = validate_session_id(session_id)
        with self._lock:
            existing = self._sessions.get(sid)
            if existing is not None:
                if system_prompt and system_prompt.strip():
                    existing.system_prompt = system_prompt.strip()
                return existing
            return self.create_session(session_id=sid, system_prompt=system_prompt)

    def get_session(self, session_id: str) -> Optional[ConversationSession]:
        sid = validate_session_id(session_id)
        with self._lock:
            return self._sessions.get(sid)

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            items = sorted(self._sessions.values(), key=lambda s: s.updated_at, reverse=True)
            return [s.summary() for s in items]

    def delete_session(self, session_id: str) -> bool:
        sid = validate_session_id(session_id)
        with self._lock:
            return self._sessions.pop(sid, None) is not None

    def append_message(
        self,
        session_id: str,
        role: Role,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> ChatMessage:
        sid = validate_session_id(session_id)
        with self._lock:
            session = self._sessions.get(sid)
            if session is None:
                session = self.create_session(session_id=sid)
            msg = ChatMessage(role=role, content=content, metadata=dict(metadata or {}))
            session.messages.append(msg)
            if len(session.messages) > self.max_messages_per_session:
                session.messages = session.messages[-self.max_messages_per_session :]
            session.updated_at = time.time()
            return msg

    def build_prompt_messages(
        self,
        session_id: str,
        n_ctx: int,
        reserve_output_tokens: int,
        extra_messages: Optional[List[Dict[str, str]]] = None,
    ) -> tuple[List[Dict[str, str]], bool]:
        """Build a context-window-bounded message list for local LLM inference.

        Always preserves the system prompt and the most recent user message.
        Returns ``(messages, was_trimmed)``.
        """
        sid = validate_session_id(session_id)
        with self._lock:
            session = self._sessions.get(sid)
            if session is None:
                system_text = self.default_system_prompt
                history: List[Dict[str, str]] = []
            else:
                system_text = session.system_prompt
                history = [m.to_prompt_dict() for m in session.messages]

        if extra_messages:
            history.extend(extra_messages)

        budget = max(128, n_ctx - max(64, reserve_output_tokens) - 64)
        system_tokens = estimate_tokens(system_text) + 8
        remaining = max(64, budget - system_tokens)

        selected_reversed: List[Dict[str, str]] = []
        trimmed = False

        for idx, msg in enumerate(reversed(history)):
            cost = estimate_tokens(msg["content"]) + 8
            if idx == 0:
                # Always keep the latest message; truncate head only if it exceeds budget massively.
                if cost > remaining:
                    max_chars = max(128, int((remaining - 8) * 3.8))
                    selected_reversed.append(
                        {"role": msg["role"], "content": msg["content"][-max_chars:]}
                    )
                    trimmed = True
                    remaining = 0
                else:
                    selected_reversed.append(msg)
                    remaining -= cost
            elif cost <= remaining:
                selected_reversed.append(msg)
                remaining -= cost
            else:
                trimmed = True
                break

        prompt = [{"role": "system", "content": system_text}]
        prompt.extend(reversed(selected_reversed))
        return prompt, trimmed

    def _evict_if_full(self) -> None:
        while len(self._sessions) >= self.max_sessions:
            oldest_id = min(self._sessions, key=lambda k: self._sessions[k].updated_at)
            del self._sessions[oldest_id]
