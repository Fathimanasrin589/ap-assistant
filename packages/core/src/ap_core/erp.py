"""ERP-neutral lookup and import types that every ERP adapter speaks.

Names are neutral (``vendor_internal_id``, ``batch_id``); the Epicor meaning is in each
description. Lookup results feed the validator's ERP rules and the UI dropdowns.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ap_core.enums import InvoiceType, TargetErp


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- lookups
class ErpCompany(_Frozen):
    target_erp: TargetErp
    company: str = Field(description="The ERP's company ID, e.g. 'LB'.")
    name: str | None = None


class ErpCurrency(_Frozen):
    """Maps the ISO code to the ERP's own currency key (Epicor: CurrencyID -> CurrencyCode)."""

    iso_code: str = Field(description="ISO-4217, e.g. 'USD'.")
    erp_code: str = Field(description="The ERP's key, e.g. '0' for USD in company LB.")
    description: str | None = None
    is_base: bool = False


class ErpVendor(_Frozen):
    """A supplier (Epicor: Erp.BO.VendorSvc)."""

    vendor_internal_id: str = Field(description="Epicor VendorNum (internal integer key).")
    vendor_code: str = Field(description="Epicor VendorID, the code people see.")
    name: str
    legal_name: str | None = None
    tax_id: str | None = Field(default=None, description="Epicor TaxPayerID (TRN).")
    terms_code: str | None = None
    currency_erp_code: str | None = None
    tax_region_code: str | None = None
    on_hold: bool = Field(default=False, description="Epicor PayHold.")
    inactive: bool = False


class ErpBatch(_Frozen):
    """An unposted AP group (Epicor: APInvGrp). Only one session can edit it at a time."""

    batch_id: str = Field(description="Epicor GroupID.")
    apply_date: date | None = None
    fiscal_year: int | None = None
    fiscal_period: int | None = None
    locked_by: str | None = Field(
        default=None, description="Epicor ActiveUserID; None when nobody has the group open."
    )
    posting_in_process: bool = False


class ErpPurchaseOrder(_Frozen):
    po_number: str
    vendor_internal_id: str
    order_date: date | None = None
    currency_erp_code: str | None = None
    open: bool = True
    approved: bool = True


class ErpReceiptLine(_Frozen):
    """An uninvoiced receipt line that a PO invoice can bill (Epicor: RcvDtl)."""

    po_number: str
    po_line: int
    po_release: int | None = None
    pack_slip: str
    pack_line: int
    part_number: str | None = None
    description: str | None = None
    quantity: Decimal = Field(ge=0, description="Received and not yet invoiced.")
    unit_cost: Decimal = Field(ge=0, description="The PO price, in the document currency.")
    currency_erp_code: str | None = None
    receipt_date: date | None = None


class ErpGlAccount(_Frozen):
    """An active expense GL account (Epicor: GLAcctDisp, COA 'Main')."""

    gl_account: str = Field(description="Stored form, e.g. '601090|80001|2005|LB'.")
    display: str = Field(description="Display form, e.g. '601090-80001-2005-LB'.")
    description: str | None = None


class ErpDimensionValue(_Frozen):
    """A value of one GL segment (Epicor: COASegValues; 2 = Department, 3 = Product)."""

    dimension_index: int = Field(ge=1)
    code: str
    name: str | None = None


class ErpTaxCode(_Frozen):
    """A purchase tax code. Several codes can share a rate; the user confirms the code."""

    tax_code: str
    description: str | None = None
    rate_percent: Decimal | None = Field(
        default=None, description="Where the ERP gives one; the rate may live elsewhere."
    )


class ErpDocType(_Frozen):
    """An attachment document type (Epicor: Ice.BO.DocType), e.g. 'APINV'."""

    doc_type_id: str
    description: str | None = None


# --------------------------------------------------------------------------- import
class ImportedInvoiceRef(_Frozen):
    """An invoice that already exists in the ERP (duplicate pre-check and safe recovery)."""

    batch_id: str | None = Field(default=None, description="The group it sits in, if unposted.")
    vendor_internal_id: str
    invoice_number: str
    posted: bool
    balanced: bool = Field(description="Header and every line variance are 0.00.")
    erp_invoice_ref: str | None = None


class SubmittedInvoiceImport(_Frozen):
    """The ERP accepted every write, and the variance check passed."""

    batch_id: str
    vendor_internal_id: str
    invoice_number: str
    invoice_type: InvoiceType
    erp_invoice_ref: str | None = None
    response_payload: dict[str, Any] = Field(default_factory=dict)
