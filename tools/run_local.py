"""Start the backend API locally: http://127.0.0.1:8000/docs (Swagger).

Run it in your own terminal from the repo root:  uv run python tools/run_local.py

Settings come from ``.env`` (copy ``.env.example``): ``AP_PORT``, ``AP_CONFIG_DIR``,
``AP_DEV_ENDPOINTS=true`` for ``POST /dev/import``. Stop it with Ctrl+C. Jobs are kept in
memory only, so they are gone when it stops; the Epicor connection stays (Credential Manager
and ``var/config``).
"""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main() -> None:
    os.chdir(REPO)  # .env and the relative AP_CONFIG_DIR are read from the repo root
    from ap_orchestrator.__main__ import main as serve

    serve()


if __name__ == "__main__":
    main()
