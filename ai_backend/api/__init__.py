"""Modular Phase 10–14 FastAPI API routers."""

from .chat_routes import create_chat_router
from .health_routes import create_health_router
from .memory_routes import create_memory_router
from .model_routes import create_model_router
from .multimodal_routes import create_multimodal_router
from .unified_routes import create_unified_router

__all__ = [
    "create_chat_router",
    "create_health_router",
    "create_memory_router",
    "create_model_router",
    "create_multimodal_router",
    "create_unified_router",
]
