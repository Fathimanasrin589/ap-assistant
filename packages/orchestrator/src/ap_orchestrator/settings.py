"""The orchestrator's settings from the environment (``AP_*`` in ``.env``).

Owner: Person A. Task #21 (feat/21-dev-api).

- ``AP_HOST`` / ``AP_PORT``: where the API listens (127.0.0.1:8000; Swagger at /docs).
- ``AP_CONFIG_DIR``: the folder for local config, e.g. the Epicor connection's non-secret
  part (``erp_connection.json``). Default ``var/config`` (``var/`` is gitignored).
- ``AP_DEV_ENDPOINTS``: mounts the ``/dev/*`` routes (``POST /dev/import``). Off by default and
  never on in production: they import an invoice without extraction, validation or review.
- ``AP_LOG_LEVEL``: INFO by default.

No secret is a setting: the Epicor key and password are kept in Windows Credential Manager.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """pydantic-settings model for the AP_* variables."""

    model_config = SettingsConfigDict(env_prefix="AP_", env_file=".env", extra="ignore")

    env: str = "dev"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    config_dir: Path = Path("var/config")
    dev_endpoints: bool = False
    log_level: str = "INFO"
    #: The largest PDF ``POST /dev/import`` accepts (bytes).
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, gt=0)


__all__ = ["AppSettings"]
