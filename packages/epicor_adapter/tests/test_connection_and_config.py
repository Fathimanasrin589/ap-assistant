"""Connection store (secrets only in the credential store), settings and error helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from ap_core.enums import TaxMode
from ap_core.errors import ErpRejectedError
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import (
    CONNECTION_FILE,
    KEYRING_SERVICE,
    ConnectionStore,
    ErpConnection,
    KeyringConnectionStore,
    MemoryConnectionStore,
    StoredConnection,
)
from ap_epicor.errors import classify_http_failure, epicor_error_message

TEST_API_KEY = "test-api-key-not-real"
TEST_PASSWORD = "test-password-not-real"


def connection() -> ErpConnection:
    return ErpConnection(
        base_url="https://epicor.test/server",
        company="LB",
        plant="MfgSys",
        username="tester",
        api_key=SecretStr(TEST_API_KEY),
        password=SecretStr(TEST_PASSWORD),
    )


class FakeKeyring:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.entries.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.entries[(service_name, username)] = password


# --------------------------------------------------------------------------- connection
def test_odata_base() -> None:
    assert connection().odata_base == "https://epicor.test/server/api/v2/odata/LB"


def test_connection_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ErpConnection.model_validate({**connection().model_dump(), "instance": "x"})


def test_keyring_round_trip_keeps_secrets_out_of_the_file(tmp_path: Path) -> None:
    keyring = FakeKeyring()
    store = KeyringConnectionStore(tmp_path, backend=keyring)
    assert store.load() is None

    tested = datetime(2026, 12, 22, 9, 30, tzinfo=UTC)
    store.save(StoredConnection(connection=connection(), last_tested_at=tested))

    on_disk = (tmp_path / CONNECTION_FILE).read_text(encoding="utf-8")
    assert TEST_API_KEY not in on_disk
    assert TEST_PASSWORD not in on_disk
    assert keyring.entries[(KEYRING_SERVICE, "api_key")] == TEST_API_KEY
    assert keyring.entries[(KEYRING_SERVICE, "password")] == TEST_PASSWORD
    assert KEYRING_SERVICE == "ap-assistant/epicor"

    loaded = store.load()
    assert loaded == StoredConnection(connection=connection(), last_tested_at=tested)


def test_missing_secret_means_not_configured(tmp_path: Path) -> None:
    keyring = FakeKeyring()
    store = KeyringConnectionStore(tmp_path, backend=keyring)
    store.save(StoredConnection(connection=connection()))
    keyring.entries.clear()
    assert store.load() is None


def test_memory_store_round_trip() -> None:
    store: ConnectionStore = MemoryConnectionStore()
    assert store.load() is None
    stored = StoredConnection(connection=connection())
    store.save(stored)
    assert store.load() == stored


# --------------------------------------------------------------------------- settings
def test_settings_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    for name in ("TIMEOUT_SECONDS", "TAX_MODE", "RATE_GROUP", "DOC_TYPE_ID"):
        monkeypatch.delenv(f"EPICOR_{name}", raising=False)
    settings = EpicorSettings()
    assert settings.timeout_seconds == 60.0
    assert settings.tax_mode is TaxMode.MANUAL
    assert settings.rate_group == "MAIN"
    assert settings.doc_type_id == "APINV"


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EPICOR_TIMEOUT_SECONDS", "15")
    monkeypatch.setenv("EPICOR_TAX_MODE", "CALCULATED")
    monkeypatch.setenv("EPICOR_RATE_GROUP", "SPOT")
    settings = EpicorSettings()
    assert settings.timeout_seconds == 15.0
    assert settings.tax_mode is TaxMode.CALCULATED
    assert settings.rate_group == "SPOT"


def test_settings_reject_a_zero_timeout() -> None:
    with pytest.raises(ValidationError):
        EpicorSettings(timeout_seconds=0)


# --------------------------------------------------------------------------- error helpers
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (None, None),
        ("", None),
        ("not json", None),
        ("[1]", None),
        ('{"ErrorMessage": "  Group is locked.  "}', "Group is locked."),
        ('{"error": {"code": "x", "message": "Bad $filter"}}', "Bad $filter"),
        ('{"ErrorMessage": ""}', None),
    ],
)
def test_epicor_error_message(body: str | None, expected: str | None) -> None:
    assert epicor_error_message(body) == expected


def test_rejected_without_a_message_names_the_status() -> None:
    error = classify_http_failure(status_code=409, body_text="", write=True, sent=True)
    assert isinstance(error, ErpRejectedError)
    assert error.user_message == "Epicor rejected the request (HTTP 409)."
