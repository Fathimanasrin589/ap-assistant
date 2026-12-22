"""Shared vocabulary. ERP-neutral names only (no Epicor terms here)."""

from __future__ import annotations

from enum import StrEnum


class TargetErp(StrEnum):
    EPICOR = "EPICOR"


class DocumentKind(StrEnum):
    INVOICE = "INVOICE"
    CREDIT_NOTE = "CREDIT_NOTE"  # not imported in release 1 (open question: credit notes)


class ExtractorUsed(StrEnum):
    NON_AI_TEMPLATE = "NON_AI_TEMPLATE"
    AI = "AI"
    MANUAL_JSON = "MANUAL_JSON"  # POST /dev/import and tests


class BillingMode(StrEnum):
    """How the invoice lines are billed."""

    PO_RECEIPT = "PO_RECEIPT"  # lines billed from received PO lines (Epicor LineType R)
    NON_PO = "NON_PO"  # free expense lines coded to a GL account (Epicor LineType M)


class InvoiceType(StrEnum):
    """The three import types (design doc: "Invoice types the adapter imports").

    Decided only by ``model.invoice_type()``.
    """

    NON_PO = "NON_PO"
    NON_PO_TAX = "NON_PO_TAX"
    PO = "PO"


class TaxTreatment(StrEnum):
    """What a tax code stands for. Several codes can share one rate, so the treatment comes
    with the tax code the user confirms, never from the rate (design doc: tax scope)."""

    STANDARD = "STANDARD"  # e.g. 5% VAT
    ZERO_RATED = "ZERO_RATED"  # 0%, still reported on the VAT return
    EXEMPT = "EXEMPT"
    REVERSE_CHARGE = "REVERSE_CHARGE"  # out of scope for release 1: refused before import


class TaxMode(StrEnum):
    """How tax reaches the ERP (ADR 0001)."""

    MANUAL = "MANUAL"  # the adapter writes tax rows with the extracted amounts (release 1)
    CALCULATED = "CALCULATED"  # the ERP calculates tax from its own setup (planned)


class BatchAction(StrEnum):
    OPEN = "OPEN"  # use an existing, unlocked, unposted group
    CREATE = "CREATE"  # create the group with ``batch_id`` and ``apply_date``


class JobState(StrEnum):
    """Job states. The import part follows the design doc's adapter workflow."""

    CREATED = "CREATED"
    FILE_STORED = "FILE_STORED"
    EXTRACTING = "EXTRACTING"
    AI_EXTRACTING = "AI_EXTRACTING"
    VALIDATING = "VALIDATING"
    REVALIDATING = "REVALIDATING"
    NEEDS_ATTENTION = "NEEDS_ATTENTION"
    NEEDS_USER_INPUT = "NEEDS_USER_INPUT"
    DUPLICATE_CHECKING = "DUPLICATE_CHECKING"
    DUPLICATE_WARNING = "DUPLICATE_WARNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    IMPORTING = "IMPORTING"
    IMPORT_RECOVERY = "IMPORT_RECOVERY"
    IMPORTED = "IMPORTED"
    IMPORT_INCOMPLETE = "IMPORT_INCOMPLETE"  # saved in the ERP but not balanced; AP finishes it
    IMPORT_FAILED = "IMPORT_FAILED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


#: States a job never leaves.
TERMINAL_STATES: frozenset[JobState] = frozenset(
    {
        JobState.IMPORTED,
        JobState.IMPORT_INCOMPLETE,
        JobState.IMPORT_FAILED,
        JobState.REJECTED,
        JobState.CANCELLED,
    }
)


class ImportStatus(StrEnum):
    """Import progress as recorded on the invoice (``approval_and_import.import_status``)."""

    NOT_STARTED = "NOT_STARTED"
    SUBMITTED = "SUBMITTED"
    RETRIED = "RETRIED"
    IMPORTED = "IMPORTED"
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"
