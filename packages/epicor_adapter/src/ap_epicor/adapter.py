"""EpicorAdapter: ap_core's ErpAdapter port for Epicor Kinetic.

Owner: Person B. ``import_ap_invoice`` and the client wiring are filled by task #19
(feat/19-import-invoice).

Every other method is a one-line hand-off to the module that owns the work, so each person
edits only their own files and this file never changes for them:
- lookups and the duplicate check -> ``lookups.py`` (Person A, #8, #13);
- the group -> ``writer/batch.py`` (Person B, #10);
- the attachment -> ``writer/attach.py`` (Person A, #20).

The adapter makes no choice of its own: supplier, group, GL, receipt lines and tax code come
complete in the invoice's ``erp_resolution``. It never calls a posting method.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING
from uuid import uuid4

from ap_core.enums import TargetErp
from ap_epicor import lookups
from ap_epicor.writer import attach, batch

if TYPE_CHECKING:
    import httpx

    from ap_core.erp import (
        ErpBatch,
        ErpCompany,
        ErpCurrency,
        ErpDimensionValue,
        ErpDocType,
        ErpGlAccount,
        ErpPurchaseOrder,
        ErpReceiptLine,
        ErpTaxCode,
        ErpVendor,
        ImportedInvoiceRef,
        SubmittedInvoiceImport,
    )
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.config import EpicorSettings
    from ap_epicor.connection import ConnectionStore


def _correlation_id() -> str:
    """A fresh id for one call, sent as X-Correlation-Id."""
    return uuid4().hex


class EpicorAdapter:
    """The Epicor implementation of ``ap_core.ports.ErpAdapter``."""

    target_erp: TargetErp = TargetErp.EPICOR

    def __init__(
        self,
        connections: ConnectionStore,
        settings: EpicorSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._connections = connections
        self._settings = settings
        self._transport = transport

    def _client(self) -> EpicorClient:
        """A client for the stored connection's own company."""
        raise NotImplementedError("#19 (Person B): EpicorAdapter._client")

    def _client_for(self, company: str) -> EpicorClient:
        """A client for ``company`` with the stored connection's credentials."""
        raise NotImplementedError("#19 (Person B): EpicorAdapter._client_for")

    # ------------------------------------------------------------------ lookups (Person A)
    async def list_companies(self) -> Sequence[ErpCompany]:
        return await lookups.list_companies(self._client())

    async def get_currencies(self, company: str) -> Sequence[ErpCurrency]:
        return await lookups.get_currencies(self._client_for(company), company)

    async def search_vendors(
        self,
        company: str,
        *,
        tax_id: str | None = None,
        name_query: str | None = None,
        code: str | None = None,
        limit: int = 25,
    ) -> Sequence[ErpVendor]:
        return await lookups.search_vendors(
            self._client_for(company),
            company,
            tax_id=tax_id,
            name_query=name_query,
            code=code,
            limit=limit,
        )

    async def list_open_batches(self, company: str, *, limit: int = 20) -> Sequence[ErpBatch]:
        return await lookups.list_open_batches(self._client_for(company), company, limit=limit)

    async def list_open_pos(
        self, company: str, vendor_internal_id: str
    ) -> Sequence[ErpPurchaseOrder]:
        return await lookups.list_open_pos(self._client_for(company), company, vendor_internal_id)

    async def list_uninvoiced_receipts(
        self, company: str, vendor_internal_id: str, po_number: str | None = None
    ) -> Sequence[ErpReceiptLine]:
        return await lookups.list_uninvoiced_receipts(
            self._client_for(company), company, vendor_internal_id, po_number
        )

    async def list_expense_gl_accounts(self, company: str) -> Sequence[ErpGlAccount]:
        return await lookups.list_expense_gl_accounts(self._client_for(company), company)

    async def list_dimension_values(
        self, company: str, dimension_index: int
    ) -> Sequence[ErpDimensionValue]:
        return await lookups.list_dimension_values(
            self._client_for(company), company, dimension_index
        )

    async def list_tax_codes(self, company: str) -> Sequence[ErpTaxCode]:
        return await lookups.list_tax_codes(self._client_for(company), company)

    async def list_doc_types(self, company: str) -> Sequence[ErpDocType]:
        return await lookups.list_doc_types(self._client_for(company), company)

    async def find_duplicate_invoice(
        self, company: str, vendor_internal_id: str, invoice_number: str
    ) -> ImportedInvoiceRef | None:
        return await lookups.find_duplicate_invoice(
            self._client_for(company), company, vendor_internal_id, invoice_number
        )

    # ------------------------------------------------------------------ writes
    async def create_or_open_batch(self, company: str, batch_id: str, apply_date: date) -> ErpBatch:
        return await batch.create_or_open_batch(
            self._client_for(company),
            company,
            batch_id,
            apply_date,
            correlation_id=_correlation_id(),
        )

    async def import_ap_invoice(
        self, invoice: CanonicalAPInvoice, *, correlation_id: str
    ) -> SubmittedInvoiceImport:
        """Header -> lines by type -> tax -> verify, in the group the safe import opened.

        - lines: ``writer.lines_misc`` for non-PO, ``writer.lines_receipt`` for PO;
        - tax: ``writer.tax`` when the invoice has a tax code;
        - verify: ``writer.verify``, header and every line variance 0.00.

        After the header is saved, a definite failure (an Epicor refusal, or a variance that
        is not 0.00) raises ErpPartialWriteError; an unknown outcome (timeout, 5xx) stays
        ErpAmbiguousError, so the safe import looks the invoice up first. The invoice is never
        deleted here. The group itself stays with the safe import (#15).
        """
        raise NotImplementedError("#19 (Person B): import_ap_invoice")

    async def attach_invoice_document(
        self,
        company: str,
        vendor_internal_id: str,
        invoice_number: str,
        doc_type_id: str,
        file_name: str,
        content: bytes,
    ) -> None:
        await attach.attach_invoice_document(
            self._client_for(company),
            company,
            vendor_internal_id,
            invoice_number,
            doc_type_id,
            file_name,
            content,
            correlation_id=_correlation_id(),
        )

    async def release_batch(self, company: str, batch_id: str) -> None:
        await batch.release_batch(
            self._client_for(company), company, batch_id, correlation_id=_correlation_id()
        )

    async def unlock_stale_groups(self, company: str, group_ids: Sequence[str]) -> None:
        await batch.unlock_stale_groups(
            self._client_for(company), company, group_ids, correlation_id=_correlation_id()
        )
