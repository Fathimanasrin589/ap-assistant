"""Async OData v2 client for Epicor Kinetic.

Owner: Person B. Filled by task #6 (feat/6-epicor-client), copied from recon-assistant's
EpicorClient.

Every call goes to ``{base}/api/v2/odata/{Company}/{Service}/{Method}`` with the headers
``X-API-Key``, ``Authorization: Basic``, ``CallSettings: {"Company", "Plant"}`` and
``X-Correlation-Id``.

Rules:
- Explicit timeouts and **no automatic retries**. Only the safe import decides a retry.
- Failures are classified by ``ap_epicor.errors.classify_http_failure``. A timeout, 5xx, 408,
  429 or dropped connection on a write is ambiguous (the invoice may exist).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

    from ap_epicor.config import EpicorSettings
    from ap_epicor.connection import ErpConnection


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
        self._transport = transport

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
        raise NotImplementedError("#6 (Person B): EpicorClient.get")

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
        raise NotImplementedError("#6 (Person B): EpicorClient.post")
