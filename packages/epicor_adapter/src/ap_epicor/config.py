"""Non-secret Epicor settings from the environment (``EPICOR_*`` in ``.env``).

Owner: Person B. Task #6 (feat/6-epicor-client), copied from recon-assistant.

The connection itself (URL, company, plant, user, API key, password) is never here: it is
entered through ``PUT /erp/connection`` and kept by ``ap_epicor.connection``.

Settings: ``EPICOR_TIMEOUT_SECONDS``, ``EPICOR_TAX_MODE`` (MANUAL; CALCULATED is planned and
the tax writer raises NotImplementedError for it), ``EPICOR_RATE_GROUP`` (MAIN),
``EPICOR_DOC_TYPE_ID`` (APINV).
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ap_core.enums import TaxMode


class EpicorSettings(BaseSettings):
    """pydantic-settings model for the EPICOR_* variables."""

    model_config = SettingsConfigDict(env_prefix="EPICOR_", env_file=".env", extra="ignore")

    timeout_seconds: float = Field(default=60.0, gt=0, description="Timeout of every call")
    tax_mode: TaxMode = TaxMode.MANUAL
    rate_group: str = Field(default="MAIN", min_length=1, description="Currency rate group")
    doc_type_id: str = Field(default="APINV", min_length=1, description="Attachment doc type")
