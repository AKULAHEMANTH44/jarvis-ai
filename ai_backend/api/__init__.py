"""Modular Phase 10–16 FastAPI API routers."""

from .chat_routes import create_chat_router
from .ecosystem_routes import create_ecosystem_router
from .health_routes import create_health_router
from .memory_routes import create_memory_router
from .model_routes import create_model_router
from .multimodal_routes import create_multimodal_router
from .platform_routes import create_platform_router
from .system_routes import create_system_router
from .unified_routes import create_unified_router

__all__ = [
    "create_chat_router",
    "create_ecosystem_router",
    "create_health_router",
    "create_memory_router",
    "create_model_router",
    "create_multimodal_router",
    "create_platform_router",
    "create_system_router",
    "create_unified_router",
]
