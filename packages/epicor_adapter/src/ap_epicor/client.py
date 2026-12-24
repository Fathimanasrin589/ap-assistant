"""Async OData v2 client for Epicor Kinetic.

Owner: Person B. Task #6 (feat/6-epicor-client), copied from recon-assistant's EpicorClient
and extended with ``get`` for OData reads.

Every call goes to ``{base}/api/v2/odata/{Company}/{Service}/{Method}`` with the headers::

    Accept: application/json
    CallSettings: {"Company": "<company>", "Plant": "<plant>"}
    X-API-Key: <api key>
    Authorization: Basic <user:password>
    X-Correlation-Id: <ours, for log and audit correlation>

Rules:
- Explicit timeouts and **no automatic retries**. A failed call is sent once and reported;
  only the safe import decides a retry.
- Failures are classified by ``ap_epicor.errors``. A timeout, 5xx, 408, 429 or dropped
  connection on a write is ambiguous (the invoice may exist); a read failure never is.
- Never log secrets or payloads: only the service, method and correlation id.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from ap_core.enums import TaxMode
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.errors import classify_http_failure, classify_unconfirmed_success

log = logging.getLogger(__name__)

#: Failures raised before the request left this machine: nothing reached Epicor.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)


class EpicorClient:
    """One Epicor connection for one company. Holds no state between calls."""

    def __init__(
        self,
        connection: ErpConnection,
        settings: EpicorSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._connection = connection
        self._settings = settings
        self._transport = transport  # tests inject httpx.MockTransport

    @property
    def company(self) -> str:
        return self._connection.company

    @property
    def username(self) -> str:
        """The API user: Epicor puts it in ``ActiveUserID`` on the groups we lock."""
        return self._connection.username

    @property
    def tax_mode(self) -> TaxMode:
        """How tax reaches Epicor (``EPICOR_TAX_MODE``); only MANUAL is built."""
        return self._settings.tax_mode

    async def get(
        self,
        service: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        correlation_id: str,
    ) -> dict[str, Any]:
        """GET an OData resource, e.g. ``Erp.BO.VendorSvc`` / ``Vendors`` with a $filter.

        Read-only: a failure is never ambiguous, so it is a configuration or rejected error.
        """
        return await self._send(
            "GET", service, path, params=params, write=False, correlation_id=correlation_id
        )

    async def post(
        self,
        service: str,
        method: str,
        body: dict[str, Any],
        *,
        write: bool,
        correlation_id: str,
    ) -> dict[str, Any]:
        """POST a business-object method, e.g. ``Erp.BO.APInvoiceSvc`` / ``UpdateMaster``.

        ``write=True`` marks a call that changes Epicor: an unclear outcome then raises
        ErpAmbiguousError, and a 2xx answer without a JSON object is ambiguous too.
        """
        return await self._send(
            "POST", service, method, body=body, write=write, correlation_id=correlation_id
        )

    # ------------------------------------------------------------------ transport
    def _headers(self, correlation_id: str) -> dict[str, str]:
        conn = self._connection
        return {
            "Accept": "application/json",
            "CallSettings": json.dumps({"Company": conn.company, "Plant": conn.plant}),
            "X-API-Key": conn.api_key.get_secret_value(),
            "X-Correlation-Id": correlation_id,
        }

    async def _send(
        self,
        verb: str,
        service: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        write: bool,
        correlation_id: str,
    ) -> dict[str, Any]:
        conn = self._connection
        url = f"{conn.odata_base}/{service}/{path}"
        auth = httpx.BasicAuth(conn.username, conn.password.get_secret_value())
        log.info("epicor %s %s/%s correlation=%s", verb, service, path, correlation_id)
        try:
            # A new client per call: no connection reuse and no retries (httpx's default
            # transport makes none; we never add any).
            async with httpx.AsyncClient(
                timeout=self._settings.timeout_seconds,
                verify=conn.verify_tls,
                transport=self._transport,
            ) as client:
                response = await client.request(
                    verb,
                    url,
                    params=params,
                    json=body,
                    headers=self._headers(correlation_id),
                    auth=auth,
                )
        except _NOT_SENT as exc:
            raise classify_http_failure(
                status_code=None,
                body_text=None,
                write=write,
                sent=False,
                correlation_id=correlation_id,
            ) from exc
        except httpx.HTTPError as exc:
            # Sent, but no answer: read timeout, write timeout, dropped connection.
            raise classify_http_failure(
                status_code=None,
                body_text=None,
                write=write,
                sent=True,
                correlation_id=correlation_id,
            ) from exc
        return self._parse(response, service, path, write=write, correlation_id=correlation_id)

    @staticmethod
    def _parse(
        response: httpx.Response,
        service: str,
        path: str,
        *,
        write: bool,
        correlation_id: str,
    ) -> dict[str, Any]:
        status = response.status_code
        if not 200 <= status < 300:
            raise classify_http_failure(
                status_code=status,
                body_text=response.text,
                write=write,
                sent=True,
                correlation_id=correlation_id,
            )
        # A 2xx counts only when it carries Epicor's JSON object. A 202 Accepted, or an empty
        # or HTML body (a proxy or login page), does not show that Epicor did the work.
        try:
            data = response.json() if status != 202 else None
        except ValueError:
            data = None
        if isinstance(data, dict):
            return data
        log.warning(
            "epicor %s/%s answered HTTP %s without a JSON object (correlation=%s)",
            service,
            path,
            status,
            correlation_id,
        )
        raise classify_unconfirmed_success(
            status_code=status,
            body_text=response.text,
            write=write,
            correlation_id=correlation_id,
        )
