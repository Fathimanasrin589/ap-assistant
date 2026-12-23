"""Step 3a: non-PO lines (LineType M), each coded to an expense GL.

Owner: Person B. Task #12 (feat/12-misc-lines-gl).

Per line: ``GetNewAPInvDtlMiscellaneous`` -> ``ChangeVendorQty`` -> ``ChangeUnitCost`` ->
``UpdateMaster``. Then override the default GL:
- don't call ``GetNewAPInvExp``: UpdateMaster already created the first distribution, and a
  second one causes a negative line variance;
- update **both** ``APInvExp`` and ``APInvExpTGLC`` with ``RowMod = "U"``, then UpdateMaster.

The GL account, Department and Product come from ``erp_resolution``; never chosen here.

``check_misc_lines`` finds what this writer can't enter. Call it before the header is written,
so that such an invoice never leaves a half-written one in Epicor. It starts with
``ap_core.model.check_supported``: discounts, GL splits and lines that don't multiply.

When the quantity or unit price is missing, the line is entered as quantity 1 at the printed
line total: the amount is never adjusted.

Step 0 (#5) recorded one line per invoice. Several lines follow the same calls, but test one such
invoice in Epicor before real use.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from ap_core.errors import (
    ApError,
    ErpAmbiguousError,
    ErpError,
    ErpPartialWriteError,
    ErpRejectedError,
)
from ap_core.model import check_supported
from ap_core.money import amounts_equal, format_amount, total
from ap_epicor.tableset import ds_of, first, mark_updated, rows
from ap_epicor.writer.header import change_in_memory, update_master

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset

#: Segments of a GL account in COA "Main": account, department, product, company.
GL_SEGMENTS = 4


@dataclass(frozen=True, slots=True)
class MiscLine:
    """One line, ready to enter. Quantity x unit cost is the printed line total."""

    line_number: int  # as printed; Epicor numbers its own lines
    description: str
    quantity: Decimal
    unit_cost: Decimal
    amount: Decimal
    gl_account: str  # stored form, e.g. "601090|80001|2005|LB"


def _quantity_and_cost(
    quantity: Decimal | None, unit_price: Decimal | None, amount: Decimal
) -> tuple[Decimal, Decimal]:
    if quantity is not None and unit_price is not None:
        return quantity, unit_price  # check_supported proved that they give the amount
    return Decimal(1), amount


def check_misc_lines(invoice: CanonicalAPInvoice) -> list[MiscLine]:
    """The lines to enter. Makes no Epicor call.

    Raises UnsupportedInvoice for what release 1 can't import, and ErpRejectedError listing
    what is missing or doesn't add up.
    """
    check_supported(invoice)
    header, resolution = invoice.invoice_header, invoice.erp_resolution
    currency = (header.currency or "").strip()
    problems: list[str] = []
    lines: list[MiscLine] = []

    numbers = [line.line_number for line in invoice.invoice_lines]
    if not numbers:
        problems.append("the invoice has no lines")
    if len(set(numbers)) != len(numbers):
        problems.append("two lines have the same number")
    if sorted(r.line_number for r in resolution.lines) != sorted(numbers):
        problems.append("the GL coding does not match the invoice lines")

    coding = {r.line_number: r for r in resolution.lines}
    for line in invoice.invoice_lines:
        name = f"line {line.line_number}"
        description = (line.description or "").strip()
        amount = line.line_total
        coded = coding.get(line.line_number)
        allocations = coded.gl_allocations if coded else []

        if not description:
            problems.append(f"{name} has no description")
        if amount is None or amount <= 0:
            problems.append(f"{name} has no amount")
        if not allocations:
            problems.append(f"{name} has no GL account")
        if not description or amount is None or amount <= 0 or len(allocations) != 1:
            continue

        allocation = allocations[0]
        segments = allocation.gl_account.split("|")
        if len(segments) != GL_SEGMENTS or not segments[0].strip():
            problems.append(f"{name} has a GL account that is not complete")
        if allocation.amount != amount:
            problems.append(f"{name} has another amount than its GL allocation")
        quantity, unit_cost = _quantity_and_cost(line.quantity, line.unit_price, amount)
        lines.append(
            MiscLine(
                line_number=line.line_number,
                description=description,
                quantity=quantity,
                unit_cost=unit_cost,
                amount=amount,
                gl_account=allocation.gl_account,
            )
        )

    if not currency:
        problems.append("the currency is missing")
    elif header.total_amount is None:
        problems.append("the total amount is missing")
    elif not problems:
        entered = total(
            [*(line.amount for line in lines), *(t.tax_amount for t in resolution.tax_mappings)]
        )
        if not amounts_equal(entered, header.total_amount, currency):
            problems.append(
                f"lines and tax add up to {format_amount(entered, currency)}, "
                f"not to the invoice total {format_amount(header.total_amount, currency)}"
            )

    if problems:
        reason = "; ".join(problems)
        raise ErpRejectedError(
            f"invoice lines cannot be entered: {reason}",
            user_message=f"The invoice lines cannot be entered: {reason}.",
        )
    return lines


def _amount_is(row: dict[str, Any], field: str, amount: Decimal, currency: str) -> bool:
    value = row.get(field)
    return value is not None and amounts_equal(Decimal(str(value)), amount, currency)


def _only(found: list[dict[str, Any]], what: str) -> dict[str, Any]:
    """The single row, or ErpRejectedError: with more than one, choosing would be a guess."""
    if len(found) != 1:
        raise ErpRejectedError(f"expected one {what}, Epicor has {len(found)}")
    return found[0]


def _gl_rows(ds: Tableset, invoice_line: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """The GL distribution of a line, in the two tables that hold it."""
    expenses = [r for r in rows(ds, "APInvExp") if r.get("InvoiceLine") == invoice_line]
    controls = [
        r
        for r in rows(ds, "APInvExpTGLC")
        if r.get("InvoiceLine") == invoice_line and r.get("RelatedToFile") == "APInvExp"
    ]
    return _only(expenses, "GL distribution"), _only(controls, "GL control row")


async def _write_line(
    client: EpicorClient, ds: Tableset, line: MiscLine, currency: str, *, correlation_id: str
) -> Tableset:
    header = first(ds, "APInvHed")
    group_id = str(header["GroupID"])

    async def change(method: str, current: Tableset, **values: Any) -> Tableset:
        return ds_of(
            await change_in_memory(client, method, current, values, correlation_id=correlation_id)
        )

    def new_row(current: Tableset) -> dict[str, Any]:
        return _only([r for r in rows(current, "APInvDtl") if r.get("RowMod") == "A"], "new line")

    ds = await change(
        "GetNewAPInvDtlMiscellaneous",
        ds,
        iVendorNum=header["VendorNum"],
        cInvoiceNum=header["InvoiceNum"],
    )
    new_row(ds)["Description"] = line.description
    # JSON has no Decimal: the floats exist only in the requests, never in a calculation.
    ds = await change("ChangeVendorQty", ds, ProposedVendorQty=float(line.quantity))
    ds = await change("ChangeUnitCost", ds, ProposedUnitCost=float(line.unit_cost))

    # Until the save, the line amount is only in the screen field (Scr*).
    row = new_row(ds)
    if not _amount_is(row, "ScrDocExtCost", line.amount, currency):
        raise ErpRejectedError("Epicor calculated another line amount")
    invoice_line = row["InvoiceLine"]

    ds = await update_master(client, ds, group_id, "APInvDtl", correlation_id=correlation_id)
    row = _only([r for r in rows(ds, "APInvDtl") if r.get("InvoiceLine") == invoice_line], "line")
    if not _amount_is(row, "DocExtCost", line.amount, currency):
        raise ErpRejectedError("Epicor saved another line amount")

    expense, control = _gl_rows(ds, invoice_line)
    if not _amount_is(expense, "DocExpAmt", line.amount, currency):
        raise ErpRejectedError("Epicor saved another GL amount")
    segments = line.gl_account.split("|")
    display = "-".join(segments)
    mark_updated(expense, GLAccount=line.gl_account, ExpDispGLAcct=display)
    mark_updated(
        control,
        GLAccount=line.gl_account,
        GLAccountGLShortAcct=display,
        GLAccountGLAcctDisp=display,
        **{f"SegValue{i}": value for i, value in enumerate(segments, start=1)},
    )

    ds = await update_master(client, ds, group_id, "APInvExp", correlation_id=correlation_id)
    if any(r.get("GLAccount") != line.gl_account for r in _gl_rows(ds, invoice_line)):
        raise ErpRejectedError("Epicor did not save the approved GL account")
    return ds


async def write_misc_lines(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Add every miscellaneous line with its GL allocation; return the saved tableset.

    ``ds`` is the saved header's tableset. The header is in Epicor already, so every definite
    failure is an ErpPartialWriteError; an unknown outcome stays ErpAmbiguousError.
    """
    where = "the lines"
    try:
        lines = check_misc_lines(invoice)
        currency = (invoice.invoice_header.currency or "").strip()
        for line in lines:
            where = f"line {line.line_number}"
            ds = await _write_line(client, ds, line, currency, correlation_id=correlation_id)
    except (ErpAmbiguousError, ErpPartialWriteError):
        raise
    except ApError as exc:
        cause = exc if isinstance(exc, ErpError) else None
        group_id = (invoice.erp_resolution.batch_id or "").strip()
        number = (invoice.invoice_header.invoice_number or "").strip()
        raise ErpPartialWriteError(
            f"{where} failed after the header was saved: {exc}",
            group_id=group_id,
            invoice_number=number,
            user_message=f"Invoice {number} was saved in group {group_id} but is not complete: "
            f"{where} failed. {exc.user_message.rstrip('.')}. Finish or delete it in AP Invoice "
            "Entry; do not enter it again.",
            erp_message=cause.erp_message if cause else None,
            correlation_id=correlation_id,
            http_status=cause.http_status if cause else None,
        ) from exc
    return ds
