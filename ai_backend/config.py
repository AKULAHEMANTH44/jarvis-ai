"""Configuration for the JARVIS Independent Local Python AI Backend.

All defaults are tuned for an offline CPU-only laptop such as an
Intel Core i7-1185G7 (4 cores / 8 threads, AVX2/AVX-512) with ~16 GB RAM.
No external cloud AI API keys or endpoints are used or accepted.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Literal
from urllib.parse import urlparse

RuntimeKind = Literal["auto", "llama_cpp", "llama_server", "central"]

DEFAULT_SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a personal AI assistant running on infrastructure controlled "
    "by the JARVIS operator. Provide accurate, clear, well-structured, and concise "
    "answers. If you are uncertain or lack information, state that clearly rather than fabricating facts."
)

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback_url(url: str) -> bool:
    """Return True only when *url* uses http/https targeting localhost loopback."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_LOOPBACK_HOSTS


def _default_cpu_threads() -> int:
    """Choose a balanced physical-core thread count for CPU GGUF inference.

    On a 4-core / 8-thread laptop (os.cpu_count() == 8), using 4-6 threads avoids
    starving the OS, browser, Three.js renderer, and MediaPipe hand tracking.
    """
    logical = os.cpu_count() or 4
    if logical <= 2:
        return 1
    if logical <= 4:
        return max(2, logical - 1)
    return max(4, logical // 2)


def _env_int(name: str, default: int, min_val: int, max_val: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(min_val, min(max_val, value))


def _env_float(name: str, default: float, min_val: float, max_val: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return max(min_val, min(max_val, value))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_origins(name: str, default: List[str]) -> List[str]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return list(default)
    origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    # Never allow wildcard CORS origins on the local intelligence backend.
    safe = [o for o in origins if o != "*" and (o.startswith("http://") or o.startswith("https://"))]
    return safe or list(default)


@dataclass(frozen=True)
class BackendConfig:
    """Immutable runtime configuration for the Python AI backend."""

    host: str = "127.0.0.1"
    port: int = 8000
    environment: str = "development"
    models_dir: Path = field(default_factory=lambda: (Path(__file__).resolve().parent / "models"))
    default_model: str = ""
    autoload_default: bool = False
    background_autoload: bool = False
    runtime: RuntimeKind = "auto"

    # llama.cpp CPU inference parameters (tuned for i7-1185G7 / 16 GB RAM)
    n_ctx: int = 4096
    n_threads: int = field(default_factory=_default_cpu_threads)
    n_batch: int = 256
    n_gpu_layers: int = 0
    use_mmap: bool = True
    use_mlock: bool = False

    # Generation defaults & safety bounds
    default_max_tokens: int = 512
    max_allowed_tokens: int = 4096
    default_temperature: float = 0.4
    default_top_p: float = 0.9
    default_repeat_penalty: float = 1.1
    max_prompt_chars: int = 32000
    max_session_messages: int = 60
    max_sessions: int = 100

    # Optional local llama.cpp server endpoint (loopback only)
    llama_server_url: str = "http://127.0.0.1:8080"
    llama_server_timeout_sec: float = 120.0

    # Phase 17 Central Self-Hosted Inference & Platform Persistence (server-side only)
    central_ai_endpoint: str = ""
    central_ai_model: str = "qwen2.5-3b-instruct"
    central_ai_auth_token: str = ""
    central_ai_timeout_sec: float = 60.0
    central_ai_max_concurrent: int = 4
    database_url: str = "sqlite://./ai_backend/data/jarvis_platform.db"
    redis_url: str = ""
    object_storage_dir: Path = field(default_factory=lambda: (Path(__file__).resolve().parent / "data" / "object_storage"))
    public_app_url: str = "http://localhost:3000"
    free_demo_mode: bool = False
    storage_mode: str = "local_disk"
    storage_persistent: bool = True

    # Memory safety margin before loading a GGUF file
    min_free_ram_mb: int = 1024

    # Security: explicit origin allowlist, payload bounds, HTTPS guard & bearer token
    allowed_origins: List[str] = field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    auth_token: str = ""
    require_https: bool = False
    max_request_bytes: int = 2 * 1024 * 1024
    admin_emails: List[str] = field(default_factory=list)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "BackendConfig":
        """Build configuration from environment variables with strict validation."""
        root = base_dir if base_dir is not None else Path(__file__).resolve().parent
        raw_models_dir = os.getenv("JARVIS_MODELS_DIR", "").strip()
        models_dir = Path(raw_models_dir).expanduser().resolve() if raw_models_dir else (root / "models").resolve()

        raw_runtime = os.getenv("JARVIS_AI_RUNTIME", "auto").strip().lower()
        runtime: RuntimeKind = (
            raw_runtime if raw_runtime in ("auto", "llama_cpp", "llama_server", "central") else "auto"
        )

        raw_server_url = os.getenv("JARVIS_LLAMA_SERVER_URL", "http://127.0.0.1:8080").strip()
        if not is_loopback_url(raw_server_url):
            raise ValueError(
                "JARVIS_LLAMA_SERVER_URL must target localhost loopback "
                "(127.0.0.1, localhost, or ::1). External cloud endpoints are forbidden."
            )

        is_render = _env_bool("RENDER", False)
        explicit_env = os.getenv("JARVIS_ENV", "").strip() or os.getenv("ENVIRONMENT", "").strip()
        if explicit_env:
            raw_env = explicit_env.lower()
        elif is_render:
            raw_env = "production"
        else:
            raw_env = os.getenv("NODE_ENV", "development").strip().lower()
        environment = "production" if raw_env == "production" else "development"

        raw_host = os.getenv("JARVIS_AI_HOST", "").strip()
        if not raw_host:
            raw_host = "0.0.0.0" if (is_render or environment == "production") else "127.0.0.1"

        if is_render or not os.getenv("JARVIS_AI_PORT", "").strip():
            port = _env_int("PORT", _env_int("JARVIS_AI_PORT", 8000, 1024, 65535), 1, 65535)
        else:
            port = _env_int("JARVIS_AI_PORT", 8000, 1024, 65535)

        raw_public = os.getenv("PUBLIC_APP_URL", "").strip().rstrip("/")
        default_origins = [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
        if raw_public and raw_public.startswith(("http://", "https://")) and raw_public not in default_origins:
            default_origins.append(raw_public)

        merged_origins = _env_origins("CORS_ORIGINS", _env_origins("JARVIS_ALLOWED_ORIGINS", default_origins))
        if raw_public and raw_public.startswith(("http://", "https://")) and raw_public not in merged_origins:
            merged_origins.append(raw_public)

        raw_admins = os.getenv("JARVIS_ADMIN_EMAILS", "").strip()
        admin_emails = [e.strip().lower() for e in raw_admins.split(",") if e.strip()]

        raw_storage_mode = os.getenv("JARVIS_STORAGE_MODE", "").strip().upper()
        explicit_free_demo = _env_bool("JARVIS_FREE_DEMO", False) or raw_storage_mode == "FREE_DEMO"
        raw_db_url = os.getenv("DATABASE_URL", "").strip()
        is_pg = raw_db_url.startswith(("postgresql://", "postgres://"))
        var_data_mounted = os.path.isdir("/var/data") and os.access("/var/data", os.W_OK)

        if explicit_free_demo or (environment == "production" and not is_pg and not var_data_mounted):
            free_demo_mode = True
            storage_mode = "FREE_DEMO"
            storage_persistent = False
        elif is_pg:
            free_demo_mode = False
            storage_mode = "postgresql"
            storage_persistent = True
        elif var_data_mounted and raw_db_url.startswith("sqlite:////var/data"):
            free_demo_mode = False
            storage_mode = "persistent_disk"
            storage_persistent = True
        else:
            free_demo_mode = False
            storage_mode = "local_disk"
            storage_persistent = environment != "production"

        demo_root = Path(tempfile.gettempdir()) / "jarvis_free_demo"
        raw_storage_dir = os.getenv("OBJECT_STORAGE_DIR", "").strip()
        if free_demo_mode and (not raw_storage_dir or raw_storage_dir.startswith("/var/data")):
            storage_dir = (demo_root / "object_storage").resolve()
        else:
            storage_dir = (
                Path(raw_storage_dir).expanduser().resolve()
                if raw_storage_dir
                else (root / "data" / "object_storage").resolve()
            )

        if not raw_db_url:
            resolved_db_url = (
                f"sqlite:///{(demo_root / 'jarvis_platform.db').resolve()}"
                if free_demo_mode
                else "sqlite://./ai_backend/data/jarvis_platform.db"
            )
        elif free_demo_mode and "/var/data" in raw_db_url:
            resolved_db_url = f"sqlite:///{(demo_root / 'jarvis_platform.db').resolve()}"
        else:
            resolved_db_url = raw_db_url

        central_endpoint = (
            os.getenv("JARVIS_INFERENCE_WORKER_ENDPOINT", "").strip()
            or os.getenv("CENTRAL_AI_ENDPOINT", "").strip()
            or os.getenv("LOCAL_LLM_ENDPOINT", "").strip()
        )
        central_model = (
            os.getenv("CENTRAL_AI_MODEL", "").strip()
            or os.getenv("LOCAL_LLM_MODEL", "").strip()
            or "qwen2.5-3b-instruct"
        )
        central_timeout_ms = _env_int(
            "CENTRAL_AI_TIMEOUT_MS",
            _env_int("LOCAL_LLM_TIMEOUT_MS", 60000, 3000, 300000),
            3000,
            300000,
        )

        return cls(
            host=raw_host,
            port=port,
            environment=environment,
            models_dir=models_dir,
            default_model=os.getenv("JARVIS_DEFAULT_MODEL", "").strip(),
            autoload_default=_env_bool("JARVIS_AUTOLOAD_MODEL", False),
            background_autoload=_env_bool("JARVIS_BACKGROUND_AUTOLOAD", environment == "production"),
            runtime=runtime,
            n_ctx=_env_int("JARVIS_CTX_SIZE", 4096, 512, 16384),
            n_threads=_env_int("JARVIS_THREADS", _default_cpu_threads(), 1, 64),
            n_batch=_env_int("JARVIS_BATCH_SIZE", 256, 32, 2048),
            n_gpu_layers=_env_int("JARVIS_GPU_LAYERS", 0, 0, 200),
            use_mmap=_env_bool("JARVIS_USE_MMAP", True),
            use_mlock=_env_bool("JARVIS_USE_MLOCK", False),
            default_max_tokens=_env_int("JARVIS_MAX_TOKENS", 512, 16, 4096),
            max_allowed_tokens=_env_int("JARVIS_MAX_ALLOWED_TOKENS", 4096, 64, 8192),
            default_temperature=_env_float("JARVIS_TEMPERATURE", 0.4, 0.0, 2.0),
            default_top_p=_env_float("JARVIS_TOP_P", 0.9, 0.05, 1.0),
            default_repeat_penalty=_env_float("JARVIS_REPEAT_PENALTY", 1.1, 0.8, 2.0),
            max_prompt_chars=_env_int("JARVIS_MAX_PROMPT_CHARS", 32000, 512, 200000),
            max_session_messages=_env_int("JARVIS_MAX_SESSION_MESSAGES", 60, 4, 500),
            max_sessions=_env_int("JARVIS_MAX_SESSIONS", 100, 5, 1000),
            llama_server_url=raw_server_url.rstrip("/"),
            llama_server_timeout_sec=_env_float("JARVIS_LLAMA_SERVER_TIMEOUT", 120.0, 5.0, 600.0),
            central_ai_endpoint=central_endpoint.rstrip("/") if central_endpoint else "",
            central_ai_model=central_model,
            central_ai_auth_token=os.getenv("CENTRAL_AI_AUTH_TOKEN", "").strip(),
            central_ai_timeout_sec=round(central_timeout_ms / 1000.0, 1),
            central_ai_max_concurrent=_env_int("CENTRAL_AI_MAX_CONCURRENT", 4, 1, 64),
            database_url=resolved_db_url,
            redis_url=os.getenv("REDIS_URL", "").strip(),
            object_storage_dir=storage_dir,
            public_app_url=raw_public or "http://localhost:3000",
            free_demo_mode=free_demo_mode,
            storage_mode=storage_mode,
            storage_persistent=storage_persistent,
            min_free_ram_mb=_env_int("JARVIS_MIN_FREE_RAM_MB", 1024, 128, 8192),
            allowed_origins=merged_origins,
            auth_token=os.getenv("JARVIS_AI_AUTH_TOKEN", "").strip(),
            require_https=_env_bool("JARVIS_REQUIRE_HTTPS", environment == "production"),
            max_request_bytes=_env_int("JARVIS_MAX_REQUEST_BYTES", 2 * 1024 * 1024, 65536, 50 * 1024 * 1024),
            admin_emails=admin_emails,
            system_prompt=os.getenv("JARVIS_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT).strip() or DEFAULT_SYSTEM_PROMPT,
        )
