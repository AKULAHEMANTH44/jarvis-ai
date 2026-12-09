"""Module entrypoint: ``python -m ai_backend``."""

from __future__ import annotations

import uvicorn

from .config import BackendConfig


def main() -> None:
    cfg = BackendConfig.from_env()
    uvicorn.run(
        "ai_backend.app:app",
        host=cfg.host,
        port=cfg.port,
        workers=1,
        timeout_graceful_shutdown=30,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
