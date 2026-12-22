"""The Epicor connection and where it is stored.

Owner: Person B. Task #6 (feat/6-epicor-client), copied from recon-assistant.

The connection (URL, company, plant, user, API key, password) is entered through
``PUT /erp/connection``.

- Secrets (API key, password) go to the OS credential store through ``keyring``: Windows
  Credential Manager on Windows, under the service name ``ap-assistant/epicor``.
- Everything else goes to ``{AP_CONFIG_DIR}/erp_connection.json`` (``var/`` is gitignored).
- Secrets never appear in code, logs, fixtures or docs, and never on disk in plain text.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

KEYRING_SERVICE = "ap-assistant/epicor"
CONNECTION_FILE = "erp_connection.json"
_API_KEY = "api_key"
_PASSWORD = "password"  # noqa: S105 - the keyring entry name, not a password


class ErpConnection(BaseModel):
    """Everything needed to call Epicor's OData v2 API. Secrets are masked in repr and logs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str  # https://{host}/{instance}, e.g. https://epicor.example/server
    company: str
    plant: str
    username: str
    api_key: SecretStr
    password: SecretStr
    verify_tls: bool = True

    @property
    def odata_base(self) -> str:
        """``{base}/api/v2/odata/{Company}``."""
        return f"{self.base_url.rstrip('/')}/api/v2/odata/{self.company}"


class StoredConnection(BaseModel):
    """What the connection store saves: the connection and when it was last tested."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection: ErpConnection
    last_tested_at: datetime | None = None


class ConnectionStore(Protocol):
    """Loads and saves the one Epicor connection."""

    def load(self) -> StoredConnection | None: ...

    def save(self, stored: StoredConnection) -> None: ...


class SecretBackend(Protocol):
    """The part of the ``keyring`` module API that the store uses."""

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...


class KeyringConnectionStore:
    """Secrets in Windows Credential Manager (keyring), the rest in a JSON file."""

    def __init__(self, config_dir: Path, backend: SecretBackend | None = None) -> None:
        self._file = config_dir / CONNECTION_FILE
        self._backend = backend  # tests pass a fake; None means the real keyring

    def _secrets(self) -> SecretBackend:
        if self._backend is None:
            import keyring  # imported lazily: only needed once a connection is used

            self._backend = keyring
        return self._backend

    def load(self) -> StoredConnection | None:
        """The stored connection, or None when it is not (fully) configured."""
        if not self._file.is_file():
            return None
        data: dict[str, Any] = json.loads(self._file.read_text(encoding="utf-8"))
        api_key = self._secrets().get_password(KEYRING_SERVICE, _API_KEY)
        password = self._secrets().get_password(KEYRING_SERVICE, _PASSWORD)
        if not api_key or not password:
            return None
        last_tested_at = data.pop("last_tested_at", None)
        connection = ErpConnection(api_key=SecretStr(api_key), password=SecretStr(password), **data)
        return StoredConnection.model_validate(
            {"connection": connection, "last_tested_at": last_tested_at}
        )

    def save(self, stored: StoredConnection) -> None:
        """Write the secrets to the credential store and the rest to the JSON file."""
        conn = stored.connection
        self._secrets().set_password(KEYRING_SERVICE, _API_KEY, conn.api_key.get_secret_value())
        self._secrets().set_password(KEYRING_SERVICE, _PASSWORD, conn.password.get_secret_value())
        public = conn.model_dump(mode="json", exclude={"api_key", "password"})
        public["last_tested_at"] = (
            stored.last_tested_at.isoformat() if stored.last_tested_at else None
        )
        self._file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(public, indent=2), encoding="utf-8")
        tmp.replace(self._file)


class MemoryConnectionStore:
    """In-memory store for tests: no credential store, no files."""

    def __init__(self, stored: StoredConnection | None = None) -> None:
        self.stored = stored

    def load(self) -> StoredConnection | None:
        return self.stored

    def save(self, stored: StoredConnection) -> None:
        self.stored = stored
