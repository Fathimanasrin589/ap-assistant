"""Non-secret Epicor settings from the environment (``EPICOR_*`` in ``.env``).

Owner: Person B. Filled by task #6 (feat/6-epicor-client), copied from recon-assistant.

Settings: ``EPICOR_TIMEOUT_SECONDS``, ``EPICOR_TAX_MODE`` (MANUAL; CALCULATED is planned and
raises NotImplementedError), ``EPICOR_RATE_GROUP`` (MAIN), ``EPICOR_DOC_TYPE_ID`` (APINV).
"""

from __future__ import annotations


class EpicorSettings:
    """pydantic-settings model for the EPICOR_* variables."""

    def __init__(self) -> None:
        raise NotImplementedError("#6 (Person B): EpicorSettings")
