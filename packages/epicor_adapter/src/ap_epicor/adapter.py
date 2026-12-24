"""EpicorAdapter: ap_core's ErpAdapter port for Epicor Kinetic.

Owner: Person B. ``import_ap_invoice`` and the client wiring: task #19 (feat/19-import-invoice).

``import_ap_invoice`` runs the writers in order. Every other method is a one-line hand-off to the
module that owns the work, so each person edits only their own files and this file never changes
for them:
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

from ap_core.enums import InvoiceType, TargetErp
from ap_core.erp import SubmittedInvoiceImport
from ap_core.errors import (
    ApError,
    ErpConfigurationError,
    ErpError,
    ErpRejectedError,
    PolicyViolation,
)
from ap_core.model import invoice_type
from ap_epicor import lookups
from ap_epicor.client import EpicorClient
from ap_epicor.tableset import first
from ap_epicor.writer import attach, batch, header, lines_misc, lines_receipt, tax, verify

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
    )
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.config import EpicorSettings
    from ap_epicor.connection import ConnectionStore, ErpConnection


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

    def _connection(self) -> ErpConnection:
        """The stored connection, read again for every call: a change works at once."""
        stored = self._connections.load()
        if stored is None:
            raise ErpConfigurationError(
                "no Epicor connection is stored",
                user_message="The Epicor connection is not set up. Enter the Base URL, company, "
                "site, user name, password and API key first.",
            )
        return stored.connection

    def _client(self) -> EpicorClient:
        """A client for the stored connection's own company."""
        return EpicorClient(self._connection(), self._settings, transport=self._transport)

    def _client_for(self, company: str) -> EpicorClient:
        """A client for ``company`` with the stored connection's credentials.

        The site (plant) stays the stored one. Another company may have other sites: test it in
        Epicor before importing into a second company.
        """
        connection = self._connection().model_copy(update={"company": company})
        return EpicorClient(connection, self._settings, transport=self._transport)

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

        1. Every check, before anything is written: the type, the tax, and the lines (for PO,
           also a read of the receipts). A problem here leaves nothing in Epicor.
        2. ``writer.header`` saves the header.
        3. ``writer.lines_misc`` for non-PO, ``writer.lines_receipt`` for PO.
        4. ``writer.tax``, also without a tax code: Epicor may have added a tax row itself.
        5. ``writer.verify`` reads the invoice back and compares it with the approved one.

        After the header is saved, a definite failure (an Epicor refusal, or a variance that
        is not 0.00) raises ErpPartialWriteError; an unknown outcome (timeout, 5xx) stays
        ErpAmbiguousError, so the safe import looks the invoice up first. The invoice is never
        deleted here. The group itself stays with the safe import (#15).
        """
        client = self._client_for(invoice.job_context.company)
        kind = await self._check_before_writing(client, invoice, correlation_id=correlation_id)

        ds = await header.write_header(client, invoice, correlation_id=correlation_id)
        write_lines = (
            lines_receipt.write_receipt_lines
            if kind is InvoiceType.PO
            else lines_misc.write_misc_lines
        )
        ds = await write_lines(client, ds, invoice, correlation_id=correlation_id)
        await tax.write_tax(client, ds, invoice, correlation_id=correlation_id)
        ds = await verify.verify_invoice(client, invoice, correlation_id=correlation_id)

        saved = first(ds, "APInvHed")
        return SubmittedInvoiceImport(
            batch_id=str(saved["GroupID"]),
            vendor_internal_id=str(saved["VendorNum"]),
            invoice_number=str(saved["InvoiceNum"]),
            invoice_type=kind,
        )

    async def _check_before_writing(
        self, client: EpicorClient, invoice: CanonicalAPInvoice, *, correlation_id: str
    ) -> InvoiceType:
        """The import type, once every check has passed. Only reads from Epicor.

        Nothing is written yet, so every failure is a definite one (never ambiguous).
        """
        try:
            kind = invoice_type(invoice)
            tax.check_tax(invoice, client.tax_mode)
            if kind is InvoiceType.PO:
                await lines_receipt.preflight_receipts(
                    client, invoice, correlation_id=correlation_id
                )
            else:
                lines_misc.check_misc_lines(invoice)
        except NotImplementedError as exc:
            raise ErpConfigurationError(
                f"tax mode {client.tax_mode.value} is not built yet",
                user_message="The app is set to let Epicor calculate the tax, which is not "
                "available yet. Set EPICOR_TAX_MODE=MANUAL.",
                correlation_id=correlation_id,
            ) from exc
        except (ErpError, PolicyViolation):
            raise
        except ApError as exc:  # e.g. a supplier number that is not a number
            raise ErpRejectedError(
                f"the invoice can't be written: {exc}",
                user_message=exc.user_message,
                correlation_id=correlation_id,
            ) from exc
        return kind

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
