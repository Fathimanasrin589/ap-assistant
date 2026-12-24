"""Run the API: ``uv run python -m ap_orchestrator`` (or ``tools/run_local.py``).

Owner: Person A. Task #21. Listens on ``AP_HOST``:``AP_PORT`` (127.0.0.1:8000); Swagger at /docs.
"""

from __future__ import annotations

import logging

import uvicorn

from ap_orchestrator.settings import AppSettings
from ap_orchestrator.wiring import build_app


def main() -> None:
    settings = AppSettings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    uvicorn.run(build_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
