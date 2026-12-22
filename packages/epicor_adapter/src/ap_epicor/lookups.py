"""Live, read-only Epicor lookups: L2 validation, UI dropdowns, the duplicate check.

Owner: Person A. Filled by tasks #8 (feat/8-lookups) and #13 (feat/13-duplicate-check).

``EpicorAdapter`` (adapter.py, Person B) calls these functions one-to-one, so the lookups are
written here and adapter.py never changes for them.

Verified rules (AP guide §8):
- Vendors: filter ``Inactive eq false``; match TaxPayerID, VendorID, Name, LegalName.
- Groups: ``PostInProcess`` false and ``ActiveUserID`` empty. Never ``GetByID`` a group: it
  locks it.
- Receipts: ``RcvDtls`` with ``Invoiced eq false``; no ``$orderby=ReceiptDate desc`` (HTTP 500),
  sort in code.
- GL accounts: ``GLAcctDisps`` with ``CatType eq 'I'``; filter NormalBalance in code.
- Dimensions: segment 2 = Department, 3 = Product, COA ``Main``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
    from ap_epicor.client import EpicorClient


async def list_companies(client: EpicorClient) -> Sequence[ErpCompany]:
    """Companies the API user can see."""
    raise NotImplementedError("#8 (Person A): list_companies")


async def get_currencies(client: EpicorClient, company: str) -> Sequence[ErpCurrency]:
    """``GET Erp.BO.CurrencySvc/Currencies``: ISO CurrencyID mapped to Epicor CurrencyCode."""
    raise NotImplementedError("#8 (Person A): get_currencies")


async def search_vendors(
    client: EpicorClient,
    company: str,
    *,
    tax_id: str | None = None,
    name_query: str | None = None,
    code: str | None = None,
    limit: int = 25,
) -> Sequence[ErpVendor]:
    """``GET Erp.BO.VendorSvc/Vendors``: active suppliers by TRN, name or code."""
    raise NotImplementedError("#8 (Person A): search_vendors")


async def list_open_batches(
    client: EpicorClient, company: str, *, limit: int = 20
) -> Sequence[ErpBatch]:
    """``GET Erp.BO.APInvGrpSvc/APInvGrps``: unposted groups nobody has open."""
    raise NotImplementedError("#8 (Person A): list_open_batches")


async def list_open_pos(
    client: EpicorClient, company: str, vendor_internal_id: str
) -> Sequence[ErpPurchaseOrder]:
    """``GET Erp.BO.POSvc/POes?$expand=PODetails`` (PODetail uses upper-case PONUM)."""
    raise NotImplementedError("#8 (Person A): list_open_pos")


async def list_uninvoiced_receipts(
    client: EpicorClient,
    company: str,
    vendor_internal_id: str,
    po_number: str | None = None,
) -> Sequence[ErpReceiptLine]:
    """``GET Erp.BO.ReceiptSvc/RcvDtls`` (Invoiced eq false), sorted in code.

    Must offer the same receipts as GetAPUninvoicedReceipts at import: compared in step 0 (#14).
    """
    raise NotImplementedError("#8 (Person A): list_uninvoiced_receipts")


async def list_expense_gl_accounts(client: EpicorClient, company: str) -> Sequence[ErpGlAccount]:
    """``GET Erp.BO.GLAcctDispSvc/GLAcctDisps`` (CatType eq 'I')."""
    raise NotImplementedError("#8 (Person A): list_expense_gl_accounts")


async def list_dimension_values(
    client: EpicorClient, company: str, dimension_index: int
) -> Sequence[ErpDimensionValue]:
    """``GET Erp.BO.COASegValuesSvc/COASegValues`` for one COA segment."""
    raise NotImplementedError("#8 (Person A): list_dimension_values")


async def list_tax_codes(client: EpicorClient, company: str) -> Sequence[ErpTaxCode]:
    """``GET Erp.BO.SalesTaxSvc/SalesTaxes`` (service name confirmed in step 0)."""
    raise NotImplementedError("#8 (Person A): list_tax_codes")


async def list_doc_types(client: EpicorClient, company: str) -> Sequence[ErpDocType]:
    """``GET Ice.BO.DocTypeSvc/DocTypes``: active document types only."""
    raise NotImplementedError("#8 (Person A): list_doc_types")


async def find_duplicate_invoice(
    client: EpicorClient,
    company: str,
    vendor_internal_id: str,
    invoice_number: str,
) -> ImportedInvoiceRef | None:
    """The invoice with this supplier + number, posted or unposted, with its balanced flag.

    Used for the duplicate pre-check (DUP-02) and for safe recovery. ``GET APInvoices`` and
    ``POST ValidateInvoiceID``: step 0 decides which is authoritative.
    """
    raise NotImplementedError("#13 (Person A): find_duplicate_invoice")
