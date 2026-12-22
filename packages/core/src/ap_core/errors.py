"""Error taxonomy.

Data-quality problems in an invoice are NOT exceptions: they are validator findings.
Exceptions are for contract violations, illegal workflow moves, policy breaches and ERP
failures. Copied from recon-assistant's ``recon_core.errors`` and extended for AP invoices.
"""

from __future__ import annotations


class ApError(Exception):
    """Base for every error raised by ap-assistant code."""

    #: Short, stable code for APIs and logs, e.g. "ILLEGAL_TRANSITION".
    code = "AP_ERROR"

    def __init__(self, message: str, *, user_message: str | None = None) -> None:
        super().__init__(message)
        #: Text that is safe and useful to show a finance user.
        self.user_message = user_message or message


class ContractViolation(ApError):
    """Input does not match a contract (e.g. the extractor returned an unknown field)."""

    code = "CONTRACT_VIOLATION"


class NotFoundError(ApError):
    code = "NOT_FOUND"


class ConcurrencyConflict(ApError):
    """Optimistic-lock failure: the job changed since it was read."""

    code = "CONCURRENCY_CONFLICT"


class IllegalTransition(ApError):
    """The requested event is not allowed from the job's current state, or a guard blocked it."""

    code = "ILLEGAL_TRANSITION"


class PolicyViolation(ApError):
    """A business control blocked the action (e.g. an Epicor choice is not resolved yet)."""

    code = "POLICY_VIOLATION"


class UnsupportedInvoice(PolicyViolation):
    """The invoice is of a kind release 1 does not import (e.g. reverse charge).

    The user message tells the user to enter it manually in the ERP.
    """

    code = "UNSUPPORTED_INVOICE"


class ImportInFlight(ApError):
    """Another job is already importing the same supplier + invoice number."""

    code = "IMPORT_IN_FLIGHT"


# --------------------------------------------------------------------------- ERP
class ErpError(ApError):
    """Base for ERP adapter failures. Carries the raw ERP message for the audit trail."""

    code = "ERP_ERROR"

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        erp_message: str | None = None,
        correlation_id: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message, user_message=user_message)
        self.erp_message = erp_message
        self.correlation_id = correlation_id
        self.http_status = http_status


class ErpRejectedError(ErpError):
    """Definitive refusal (4xx / business error). The ERP did NOT import. Never retried."""

    code = "ERP_REJECTED"


class ErpPartialWriteError(ErpRejectedError):
    """The invoice header was saved, then a later step failed or the variance is not 0.00.

    The invoice exists in the ERP, unposted and unbalanced. The job goes to
    IMPORT_INCOMPLETE (not IMPORT_FAILED), is never retried, and the adapter never deletes
    the invoice. Callers must catch this class before ``ErpRejectedError``.
    """

    code = "ERP_PARTIAL_WRITE"

    def __init__(
        self,
        message: str,
        *,
        group_id: str,
        invoice_number: str,
        user_message: str | None = None,
        erp_message: str | None = None,
        correlation_id: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(
            message,
            user_message=user_message
            or (
                f"Invoice {invoice_number} was saved in group {group_id} but is not complete. "
                "Finish or delete it in AP Invoice Entry; do not enter it again."
            ),
            erp_message=erp_message,
            correlation_id=correlation_id,
            http_status=http_status,
        )
        self.group_id = group_id
        self.invoice_number = invoice_number


class ErpAmbiguousError(ErpError):
    """Outcome unknown (timeout, 5xx, dropped connection). Look the invoice up before any
    retry; never retry blindly."""

    code = "ERP_OUTCOME_UNKNOWN"


class ErpConfigurationError(ErpError):
    """The ERP side is not configured as required (login, access scope, document type...)."""

    code = "ERP_CONFIGURATION"
