"""EpicorClient against httpx.MockTransport: URL, headers, classification, no retries.

Never calls Epicor. The credentials are fake test values.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ap_core.errors import (
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpError,
    ErpRejectedError,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection

TEST_API_KEY = "test-api-key-not-real"
TEST_PASSWORD = "test-password-not-real"
CID = "corr-123"

Handler = Callable[[httpx.Request], httpx.Response]


def connection(**overrides: Any) -> ErpConnection:
    data: dict[str, Any] = {
        "base_url": "https://epicor.test/server/",
        "company": "LB",
        "plant": "MfgSys",
        "username": "tester",
        "api_key": SecretStr(TEST_API_KEY),
        "password": SecretStr(TEST_PASSWORD),
    }
    data.update(overrides)
    return ErpConnection(**data)


class Recorder:
    """A MockTransport handler that records every request and answers with ``handler``."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


def make_client(handler: Handler) -> tuple[EpicorClient, Recorder]:
    recorder = Recorder(handler)
    client = EpicorClient(
        connection(),
        EpicorSettings(timeout_seconds=5),
        transport=httpx.MockTransport(recorder),
    )
    return client, recorder


def post(client: EpicorClient, *, write: bool = True) -> dict[str, Any]:
    return asyncio.run(
        client.post(
            "Erp.BO.APInvoiceSvc",
            "UpdateMaster",
            {"ds": {}},
            write=write,
            correlation_id=CID,
        )
    )


def get(client: EpicorClient) -> dict[str, Any]:
    return asyncio.run(
        client.get(
            "Erp.BO.VendorSvc",
            "Vendors",
            params={"$filter": "VendorID eq 'V1'"},
            correlation_id=CID,
        )
    )


def raising(exc: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


# --------------------------------------------------------------------------- success
def test_post_sends_url_headers_and_body() -> None:
    client, rec = make_client(lambda _: httpx.Response(200, json={"parameters": {"ds": {}}}))
    assert post(client) == {"parameters": {"ds": {}}}

    (request,) = rec.requests
    assert request.method == "POST"
    assert (
        str(request.url)
        == "https://epicor.test/server/api/v2/odata/LB/Erp.BO.APInvoiceSvc/UpdateMaster"
    )
    assert request.headers["X-API-Key"] == TEST_API_KEY
    assert request.headers["X-Correlation-Id"] == CID
    assert json.loads(request.headers["CallSettings"]) == {"Company": "LB", "Plant": "MfgSys"}
    expected = base64.b64encode(f"tester:{TEST_PASSWORD}".encode()).decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert json.loads(request.content) == {"ds": {}}


def test_get_sends_odata_query() -> None:
    client, rec = make_client(lambda _: httpx.Response(200, json={"value": [{"VendorNum": 1}]}))
    assert get(client) == {"value": [{"VendorNum": 1}]}

    (request,) = rec.requests
    assert request.method == "GET"
    assert request.url.path == "/server/api/v2/odata/LB/Erp.BO.VendorSvc/Vendors"
    assert request.url.params["$filter"] == "VendorID eq 'V1'"
    assert request.headers["X-API-Key"] == TEST_API_KEY


def test_timeout_comes_from_settings() -> None:
    client, rec = make_client(lambda _: httpx.Response(200, json={}))
    post(client)
    assert rec.requests[0].extensions["timeout"] == {
        "connect": 5,
        "read": 5,
        "write": 5,
        "pool": 5,
    }


# --------------------------------------------------------------------------- classification
@pytest.mark.parametrize("status", [401, 403, 404])
@pytest.mark.parametrize("write", [True, False])
def test_login_and_not_found_are_configuration_errors(status: int, write: bool) -> None:
    body = {"ErrorMessage": "Access denied"}
    client, _ = make_client(lambda _: httpx.Response(status, json=body))
    with pytest.raises(ErpConfigurationError) as info:
        post(client, write=write)
    assert info.value.http_status == status
    assert info.value.correlation_id == CID
    assert "Access denied" in info.value.user_message


def test_epicor_refusal_is_rejected_with_its_message() -> None:
    body = {"HttpStatus": 400, "ErrorMessage": "Supplier is on hold."}
    client, _ = make_client(lambda _: httpx.Response(400, json=body))
    with pytest.raises(ErpRejectedError) as info:
        post(client)
    assert type(info.value) is ErpRejectedError
    assert info.value.user_message == "Epicor rejected the request: Supplier is on hold."
    assert info.value.erp_message is not None
    assert "Supplier is on hold." in info.value.erp_message


@pytest.mark.parametrize("status", [500, 502, 503, 408, 429])
def test_no_clear_answer_on_a_write_is_ambiguous(status: int) -> None:
    client, _ = make_client(lambda _: httpx.Response(status, text="busy"))
    with pytest.raises(ErpAmbiguousError) as info:
        post(client, write=True)
    assert info.value.http_status == status


@pytest.mark.parametrize("status", [500, 503, 408, 429])
def test_no_clear_answer_on_a_read_is_rejected(status: int) -> None:
    client, _ = make_client(lambda _: httpx.Response(status, text="busy"))
    with pytest.raises(ErpRejectedError):
        get(client)


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("read timed out"),
        httpx.WriteTimeout("write timed out"),
        httpx.RemoteProtocolError("connection dropped"),
        httpx.ReadError("connection reset"),
    ],
)
def test_sent_but_no_answer(exc: Exception) -> None:
    client, _ = make_client(raising(exc))
    with pytest.raises(ErpAmbiguousError) as ambiguous:
        post(client, write=True)
    assert ambiguous.value.http_status is None

    client, _ = make_client(raising(exc))
    with pytest.raises(ErpRejectedError):
        post(client, write=False)


@pytest.mark.parametrize(
    "exc",
    [httpx.ConnectError("refused"), httpx.ConnectTimeout("connect timed out")],
)
def test_connect_failure_is_rejected_even_on_a_write(exc: Exception) -> None:
    client, _ = make_client(raising(exc))
    with pytest.raises(ErpRejectedError) as info:
        post(client, write=True)
    assert type(info.value) is ErpRejectedError
    assert info.value.correlation_id == CID


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text=""),
        httpx.Response(200, text="<html>login</html>"),
        httpx.Response(200, json=[1, 2]),
        httpx.Response(202, json={"accepted": True}),
    ],
)
def test_success_without_json_object(response: httpx.Response) -> None:
    client, _ = make_client(lambda _: response)
    with pytest.raises(ErpAmbiguousError):
        post(client, write=True)

    client, _ = make_client(lambda _: response)
    with pytest.raises(ErpRejectedError):
        post(client, write=False)


# --------------------------------------------------------------------------- no retries
@pytest.mark.parametrize(
    "handler",
    [
        lambda _: httpx.Response(503),
        lambda _: httpx.Response(500, json={"ErrorMessage": "boom"}),
        lambda _: httpx.Response(429),
        raising(httpx.ReadTimeout("read timed out")),
        raising(httpx.ConnectError("refused")),
    ],
)
def test_a_failed_call_is_sent_only_once(handler: Handler) -> None:
    client, rec = make_client(handler)
    with pytest.raises(ErpError):
        post(client, write=True)
    assert len(rec.requests) == 1


# --------------------------------------------------------------------------- secrets
def test_secrets_are_masked_in_repr() -> None:
    text = repr(connection())
    assert TEST_API_KEY not in text
    assert TEST_PASSWORD not in text


def test_secrets_are_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG", logger="ap_epicor")
    client, _ = make_client(lambda _: httpx.Response(200, text=""))
    with pytest.raises(ErpAmbiguousError):
        post(client)
    assert caplog.records
    assert TEST_API_KEY not in caplog.text
    assert TEST_PASSWORD not in caplog.text
