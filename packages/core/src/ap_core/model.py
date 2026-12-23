"""The CanonicalAPInvoice JSON contract (design doc: "The ErpAdapter port for invoices").

Every extractor, validator, UI and ERP adapter communicates through this one structure.
Field ownership:

======================  ==================================================================
``job_context``         orchestrator
``invoice_header``      AP Invoice Extractor; user corrections via the orchestrator
``invoice_lines``       AP Invoice Extractor; user corrections via the orchestrator
``tax_lines``           AP Invoice Extractor; user corrections via the orchestrator
``erp_resolution``      orchestrator: ERP lookups plus the user's choices (never the adapter)
``approval_and_import`` orchestrator + ERP adapter
======================  ==================================================================

Leniency rule: fields whose data quality the validator judges (dates, amounts, currency,
confidence) are typed leniently (``str | None`` / ``Decimal | None``), so a misread value
reaches the validator and is reported with its rule, instead of failing the whole document.
Missing is ``None``, never 0. Fields the orchestrator fully controls are strict.

A ``validation_report`` block arrives with the validator milestone (an optional field, so
adding it is not a breaking change).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ap_core.enums import (
    BatchAction,
    BillingMode,
    DocumentKind,
    ExtractorUsed,
    ImportStatus,
    InvoiceType,
    TargetErp,
    TaxTreatment,
)
from ap_core.errors import PolicyViolation, UnsupportedInvoice
from ap_core.money import amounts_equal

Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
IsoDateText = Annotated[
    str, Field(description="ISO-8601 calendar date YYYY-MM-DD. Validity is a validator rule.")
]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
Amount = Annotated[Decimal, Field(ge=0, description="Unsigned Decimal; never a float.")]

REVERSE_CHARGE_MESSAGE = "Reverse-charge invoice: enter it manually in Epicor."
CREDIT_NOTE_MESSAGE = (
    "Credit note: enter it manually in Epicor (credit notes are not imported yet)."
)


class _Contract(BaseModel):
    """Base for wire-contract models: unknown fields are a contract violation."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# --------------------------------------------------------------------------- job context
class JobContext(_Contract):
    """Owned by the orchestrator. The extractor never produces this block."""

    job_id: UUID
    file_name: str
    file_fingerprint_sha256: Sha256Hex
    extractor_used: ExtractorUsed
    ai_attempts_count: int = Field(default=0, ge=0, le=1, description="At most one AI attempt.")
    target_erp: TargetErp = TargetErp.EPICOR
    company: str = Field(description="The ERP company the invoice is entered in, e.g. 'LB'.")


# --------------------------------------------------------------------------- extracted data
class InvoiceHeader(_Contract):
    """Values as printed on the invoice. Never adjusted to make the invoice balance."""

    document_kind: DocumentKind = DocumentKind.INVOICE
    invoice_number: str | None = None
    invoice_date: IsoDateText | None = None
    due_date: IsoDateText | None = None
    currency: str | None = Field(default=None, description="ISO-4217 code, e.g. AED, USD.")
    supplier_name: str | None = None
    supplier_tax_id: str | None = Field(default=None, description="TRN / VAT number as printed.")
    po_number: str | None = None
    subtotal_amount: Decimal | None = None
    tax_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    total_amount: Decimal | None = Field(default=None, description="Grand total incl. tax.")
    header_confidence_score: Confidence | None = None


class InvoiceLine(_Contract):
    line_number: int = Field(ge=1)
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    line_total: Decimal | None = Field(default=None, description="Before tax.")
    confidence_score: Confidence | None = None
    user_corrected: bool = False


class TaxLine(_Contract):
    """A tax amount as printed (one per rate on the invoice)."""

    rate_percent: Decimal | None = Field(default=None, description="e.g. 5 for 5% VAT.")
    taxable_amount: Decimal | None = None
    tax_amount: Decimal | None = None
    description: str | None = None


# --------------------------------------------------------------------------- ERP resolution
class ResolvedVendor(_Contract):
    vendor_internal_id: str = Field(description="The ERP's internal key (Epicor VendorNum).")
    vendor_code: str = Field(description="The supplier code people see (Epicor VendorID).")
    vendor_name: str | None = None
    terms_code: str | None = None


class GlAllocation(_Contract):
    """Where a non-PO line's cost goes. One per line unless GL splits are agreed."""

    gl_account: str = Field(description="Full account, e.g. '601090|80001|2005|LB'.")
    amount: Amount


class ReceiptMatch(_Contract):
    """A received PO line billed by this invoice line (PO receipt billing)."""

    po_number: str
    po_line: int = Field(ge=1)
    po_release: int | None = Field(default=None, ge=0)
    pack_slip: str
    pack_line: int = Field(ge=1)
    quantity: Amount


class LineResolution(_Contract):
    """The ERP coding of one invoice line: GL allocations (non-PO) or receipt matches (PO)."""

    line_number: int = Field(ge=1)
    gl_allocations: list[GlAllocation] = Field(default_factory=list)
    matched_receipts: list[ReceiptMatch] = Field(default_factory=list)


class TaxMapping(_Contract):
    """A tax code confirmed by the user. Written as a manual tax row in release 1."""

    tax_code: str
    treatment: TaxTreatment
    taxable_amount: Amount
    tax_amount: Amount = Field(description="As printed; 0.00 for zero-rated and exempt codes.")


class ErpResolution(_Contract):
    """Everything the ERP needs that the invoice itself doesn't say. Filled by the
    orchestrator from live lookups and the user's choices, before approval."""

    billing_mode: BillingMode | None = None
    vendor: ResolvedVendor | None = None
    currency_erp_code: str | None = Field(
        default=None, description="The ERP's own currency key (Epicor: '0' for USD in LB)."
    )
    batch_action: BatchAction | None = None
    batch_id: str | None = None
    apply_date: date | None = None
    lines: list[LineResolution] = Field(default_factory=list)
    tax_mappings: list[TaxMapping] = Field(default_factory=list)
    doc_type_id: str | None = Field(default=None, description="Attachment type, e.g. 'APINV'.")


# --------------------------------------------------------------------------- approval/import
class ApprovalAndImport(_Contract):
    approved_by: str | None = None
    approved_at_utc: datetime | None = None
    import_status: ImportStatus = ImportStatus.NOT_STARTED
    import_attempts: int = Field(default=0, ge=0, le=2, description="One try plus one retry.")
    erp_batch_ref: str | None = None
    erp_invoice_ref: str | None = None
    attachment_uploaded: bool | None = None
    erp_correlation_id: str | None = None


# --------------------------------------------------------------------------- the contract
class CanonicalAPInvoice(_Contract):
    schema_version: Literal["1.0"] = "1.0"  # keep equal to CANONICAL_SCHEMA_VERSION
    job_context: JobContext
    invoice_header: InvoiceHeader
    invoice_lines: list[InvoiceLine] = Field(default_factory=list)
    tax_lines: list[TaxLine] = Field(default_factory=list)
    erp_resolution: ErpResolution = Field(default_factory=ErpResolution)
    approval_and_import: ApprovalAndImport = Field(default_factory=ApprovalAndImport)


# --------------------------------------------------------------------------- invoice type
def has_tax_code(invoice: CanonicalAPInvoice) -> bool:
    """True when a tax code is set, whatever the amount (5%, zero-rated or exempt)."""
    return bool(invoice.erp_resolution.tax_mappings)


def invoice_type(invoice: CanonicalAPInvoice) -> InvoiceType:
    """The one place that decides the import type (design doc: tax scope for release 1).

    - ``PO`` when the billing mode is PO receipt (the tax step then runs only when a tax
      code is set);
    - ``NON_PO_TAX`` when a tax code is set, whatever the amount: 5% VAT, zero-rated or
      exempt. Not ``tax_amount > 0``: a zero-rated invoice prints no VAT but still needs its
      code on the VAT return;
    - ``NON_PO`` otherwise.

    Raises UnsupportedInvoice for a credit note (open question: not imported until decided,
    because importing it as an invoice would book it the wrong way round) and for a
    reverse-charge tax code (out of scope for release 1). Raises PolicyViolation when the
    billing mode is not resolved yet (never guessed).
    """
    if invoice.invoice_header.document_kind is not DocumentKind.INVOICE:
        raise UnsupportedInvoice(
            "credit notes are not imported yet", user_message=CREDIT_NOTE_MESSAGE
        )
    resolution = invoice.erp_resolution
    if any(m.treatment is TaxTreatment.REVERSE_CHARGE for m in resolution.tax_mappings):
        raise UnsupportedInvoice(
            "reverse charge is out of scope for release 1", user_message=REVERSE_CHARGE_MESSAGE
        )
    if resolution.billing_mode is None:
        raise PolicyViolation(
            "billing mode not resolved",
            user_message="Choose whether this is a PO invoice or a non-PO invoice.",
        )
    if resolution.billing_mode is BillingMode.PO_RECEIPT:
        return InvoiceType.PO
    return InvoiceType.NON_PO_TAX if has_tax_code(invoice) else InvoiceType.NON_PO


# --------------------------------------------------------------------------- unsupported content
def unsupported_reasons(invoice: CanonicalAPInvoice) -> list[str]:
    """Why release 1 can't import this invoice's amounts or coding; empty when it can.

    Pure, so the validator and the review screen can show the reasons before approval:
    - an invoice discount (no agreed way to enter it);
    - a line split over several GL accounts (not agreed yet);
    - a non-PO line whose printed quantity x unit price is not its line total: probably an
      extraction error, so a person must look at it. A missing quantity or price is fine.

    Credit notes and reverse charge are refused by ``invoice_type()``.
    """
    header, resolution = invoice.invoice_header, invoice.erp_resolution
    currency = (header.currency or "").strip()
    reasons = []
    if header.discount_amount:
        reasons.append("the invoice has a discount")
    for coded in resolution.lines:
        if len(coded.gl_allocations) > 1:
            reasons.append(f"line {coded.line_number} is split over several GL accounts")
    if currency and resolution.billing_mode is not BillingMode.PO_RECEIPT:
        for line in invoice.invoice_lines:
            if line.quantity is None or line.unit_price is None or line.line_total is None:
                continue
            if not amounts_equal(line.quantity * line.unit_price, line.line_total, currency):
                reasons.append(
                    f"line {line.line_number}: {line.quantity} x {line.unit_price} "
                    f"is not the line total {line.line_total}"
                )
    return reasons


def check_supported(invoice: CanonicalAPInvoice) -> None:
    """Raise UnsupportedInvoice with every reason. Call it before anything is written."""
    reasons = unsupported_reasons(invoice)
    if reasons:
        text = "; ".join(reasons)
        raise UnsupportedInvoice(
            f"not supported in release 1: {text}",
            user_message=f"This invoice can't be imported: {text}. "
            "Correct it if it was read wrongly, or enter it manually in Epicor.",
        )
