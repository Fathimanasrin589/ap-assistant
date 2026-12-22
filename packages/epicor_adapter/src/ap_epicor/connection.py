"""The Epicor connection and where it is stored.

Owner: Person B. Filled by task #6 (feat/6-epicor-client), copied from recon-assistant.

The connection (URL, company, plant, user, API key, password) is entered through
``PUT /erp/connection``. Secrets go to Windows Credential Manager under
``ap-assistant/epicor``; the rest goes to a JSON file in ``AP_CONFIG_DIR``. Secrets never
appear in code, logs, fixtures or docs.
"""

from __future__ import annotations

from typing import Protocol


class ErpConnection:
    """Base URL, instance, company, plant, user name, API key and password (secrets masked)."""

    def __init__(self) -> None:
        raise NotImplementedError("#6 (Person B): ErpConnection")

    @property
    def odata_base(self) -> str:
        """``{base}/{instance}/api/v2/odata``."""
        raise NotImplementedError("#6 (Person B): ErpConnection.odata_base")


class StoredConnection:
    """What the connection store saves: the connection and when it was last tested."""

    def __init__(self) -> None:
        raise NotImplementedError("#6 (Person B): StoredConnection")


class ConnectionStore(Protocol):
    """Loads and saves the one Epicor connection."""

    def load(self) -> StoredConnection | None: ...

    def save(self, stored: StoredConnection) -> None: ...


class KeyringConnectionStore:
    """Secrets in Windows Credential Manager (keyring), the rest in a JSON file."""

    def load(self) -> StoredConnection | None:
        raise NotImplementedError("#6 (Person B): KeyringConnectionStore.load")

    def save(self, stored: StoredConnection) -> None:
        raise NotImplementedError("#6 (Person B): KeyringConnectionStore.save")


class MemoryConnectionStore:
    """In-memory store for tests."""

    def load(self) -> StoredConnection | None:
        raise NotImplementedError("#6 (Person B): MemoryConnectionStore.load")

    def save(self, stored: StoredConnection) -> None:
        raise NotImplementedError("#6 (Person B): MemoryConnectionStore.save")
