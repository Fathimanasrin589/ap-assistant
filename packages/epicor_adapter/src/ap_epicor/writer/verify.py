"""Step 5: verify the saved invoice with GetByID.

Owner: Person B. Task #18 (feat/18-verify).

An invoice counts as imported only when what Epicor stored is what the user approved:
- the header ``DocInvoiceVariance`` and every line ``DocVariance`` are 0.00;
- the header has the approved group, supplier, number, dates, currency and total;
- the tax rows are exactly the approved ones. This needs its own check: a missing 0.00 tax row
  does not show in the variance (step 0, finding 5);
- it is unposted.

The variances must be exactly 0, not 0 after rounding, as in ``lookups.find_duplicate_invoice``:
the safe import must get the same answer from both. A missing variance is never read as 0.

The lines' GL accounts, receipts and amounts are checked by the line writers when they save.

This only reads. It runs after the last write and before the group is unlocked: ``GetByID`` on an
invoice may lock its group.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from ap_core.errors import (
    ApError,
    ErpAmbiguousError,
    ErpError,
    ErpPartialWriteError,
    ErpRejectedError,
)
from ap_epicor.errors import UNKNOWN_OUTCOME_MESSAGE
from ap_epicor.tableset import ds_of, first, rows
from ap_epicor.writer.header import SERVICE, partial_write, saved_header_differences
from ap_epicor.writer.tax import check_saved_tax, check_tax

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset


def _variance_problem(value: Any, where: str) -> list[str]:
    """Nothing when the variance is exactly 0, otherwise what is wrong with it."""
    if value is None:
        return [f"Epicor gave no variance for {where}"]
    amount = Decimal(str(value))
    return [] if amount == 0 else [f"{where} has variance {amount:,}"]


def _variance_problems(ds: Tableset) -> list[str]:
    lines = rows(ds, "APInvDtl")
    problems = _variance_problem(first(ds, "APInvHed").get("DocInvoiceVariance"), "the invoice")
    if not lines:
        problems.append("the invoice has no lines")
    for line in lines:
        problems += _variance_problem(line.get("DocVariance"), f"line {line.get('InvoiceLine')}")
    return problems


async def _read(
    client: EpicorClient, invoice: CanonicalAPInvoice, *, correlation_id: str
) -> Tableset:
    vendor = invoice.erp_resolution.vendor
    number = (invoice.invoice_header.invoice_number or "").strip()
    if vendor is None or not vendor.vendor_internal_id.strip().isdigit() or not number:
        raise ErpRejectedError("the supplier or the invoice number is missing")
    try:
        answer = await client.post(
            SERVICE,
            "GetByID",
            {"vendorNum": int(vendor.vendor_internal_id), "invoiceNum": number},
            write=False,
            correlation_id=correlation_id,
        )
    except ErpError as exc:
        # The invoice is saved, so a failed read must not look like "nothing was entered".
        raise ErpAmbiguousError(
            f"the invoice was written, but could not be read back: {exc}",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
            erp_message=exc.erp_message,
            correlation_id=correlation_id,
            http_status=exc.http_status,
        ) from exc
    return ds_of(answer)


async def verify_invoice(
    client: EpicorClient, invoice: CanonicalAPInvoice, *, correlation_id: str
) -> Tableset:
    """Read the saved invoice back and compare it with the approved one; return its tableset.

    Raises ErpPartialWriteError listing every difference. Raises ErpAmbiguousError when the
    invoice can't be read: the safe import looks it up before deciding.
    """
    try:
        ds = await _read(client, invoice, correlation_id=correlation_id)
        problems = _variance_problems(ds)
        problems += [
            f"the {name} is not the approved one"
            for name in saved_header_differences(ds, invoice, correlation_id=correlation_id)
        ]
        if first(ds, "APInvHed").get("Posted") is not False:
            problems.append("Epicor does not show it as unposted")
        currency = (invoice.invoice_header.currency or "").strip()
        try:
            check_saved_tax(ds, check_tax(invoice, client.tax_mode), currency)
        except ErpRejectedError as exc:
            problems.append(exc.user_message.rstrip("."))
        if problems:
            raise ErpRejectedError("; ".join(problems))
    except (ErpAmbiguousError, ErpPartialWriteError):
        raise
    except ApError as exc:
        raise partial_write(exc, invoice, "the final check", correlation_id=correlation_id) from exc
    return ds
