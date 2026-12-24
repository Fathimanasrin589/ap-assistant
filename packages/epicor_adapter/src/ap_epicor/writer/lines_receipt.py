"""Step 3b: PO receipt lines (LineType R), billed from received, uninvoiced PO receipts.

Owner: Person A. Task #16 (feat/16-receipt-lines). Proven in step 0 (#14,
docs/epicor/step0-po.md) for one pack slip with one line.

Three functions, in the order the adapter (#19) calls them:

1. ``check_receipt_lines(invoice)``: no Epicor call. Run it **before the header is written**.
   Refuses what release 1 can't bill: not a PO invoice, a line without matched receipts, receipts
   from more than one PO (Q-FIN-08), a receipt line matched twice, a total and tax that leave no
   net amount. It starts with ``check_supported`` (discounts etc.).
2. ``preflight_receipts(client, invoice)``: read only, also **before the header**. Every matched
   receipt line must still be offered by the receipt lookup (received, not invoiced), for its
   **whole** remaining quantity (partial billing waits for Q-FIN-08), and the receipts must add
   up to the invoice's net amount (total minus tax). So a mismatch is found before anything is
   written.
3. ``write_receipt_lines(client, ds, invoice)``: the step 0 sequence, after the header:

   ``GetAPUninvoicedReceipts`` (its own tableset, started as ``{}``) -> per pack slip
   ``GetAPUninvoicedReceiptLines`` -> mark the matched rows ``SelectLine = true``,
   ``RowMod = "U"`` -> ``SelectUninvoicedRcptLines`` -> check ``APSelectedRcptLines`` and
   ``APReceiptTotals.DocSelectedTotal`` -> ``InvokeInvoiceSelectedLines`` (this **saves** the
   lines; no UpdateMaster) -> ``GetByID`` -> exactly the matched lines, once each, at Epicor's
   receipt amounts.

Matching is by ``PackSlip`` + ``PackLine``. Epicor returns the first pack slip's lines twice
(``GetAPUninvoicedReceipts`` already loads them and ``GetAPUninvoicedReceiptLines`` adds them
again), so every copy of a matched row is marked; it still bills each line once (step 0,
finding 3). Epicor sets the GL (Purchase Accruals ``222005|||LB``): no GL is chosen here.

The header is saved before this step, so a definite failure is an ErpPartialWriteError. An
unknown outcome (timeout on the save, or no answer when reading the result back) stays
ErpAmbiguousError, so the safe import looks the invoice up first. Nothing is ever deleted.

Not proven in Epicor yet (Q-TEST-02): several lines, and several pack slips of one PO
(``isFirstReceipt`` is sent as true only for the first pack slip). The checks before the save and
the read-back afterwards stop the import if Epicor behaves differently.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from ap_core.enums import BillingMode
from ap_core.errors import (
    ApError,
    ErpAmbiguousError,
    ErpError,
    ErpPartialWriteError,
    ErpRejectedError,
)
from ap_core.model import check_supported
from ap_core.money import amounts_equal, format_amount, total
from ap_epicor import lookups
from ap_epicor.errors import UNKNOWN_OUTCOME_MESSAGE
from ap_epicor.tableset import ds_of, first, rows
from ap_epicor.writer.header import SERVICE, change_in_memory, partial_write

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset

log = logging.getLogger(__name__)

#: (pack slip, pack line): how a receipt line is matched.
ReceiptKey = tuple[str, int]


@dataclass(frozen=True, slots=True)
class ReceiptToBill:
    """One received PO line the invoice bills, as approved."""

    line_number: int  # the invoice line it belongs to
    po_number: int
    po_line: int
    po_release: int | None
    pack_slip: str
    pack_line: int
    quantity: Decimal

    @property
    def key(self) -> ReceiptKey:
        return (self.pack_slip, self.pack_line)

    @property
    def name(self) -> str:
        return f"pack slip {self.pack_slip} line {self.pack_line}"


def _decimal(value: Any) -> Decimal | None:
    """Epicor's JSON number as a Decimal through its text form; missing stays None."""
    return None if value is None else Decimal(str(value))


def _row_key(row: dict[str, Any]) -> ReceiptKey:
    """The (pack slip, pack line) of one of Epicor's receipt or invoice line rows."""
    line = row.get("PackLine")
    return (str(row.get("PackSlip")), int(line) if isinstance(line, int | float) else 0)


def _rejected(problems: list[str]) -> ErpRejectedError:
    reason = "; ".join(problems)
    return ErpRejectedError(
        f"receipt lines cannot be billed: {reason}",
        user_message=f"The PO receipt lines cannot be billed: {reason}.",
    )


def net_amount(invoice: CanonicalAPInvoice) -> Decimal | None:
    """The total minus the approved tax: what the receipts must add up to. None if unknown."""
    header = invoice.invoice_header
    if header.total_amount is None:
        return None
    return header.total_amount - total([t.tax_amount for t in invoice.erp_resolution.tax_mappings])


# --------------------------------------------------------------------------- 1. before the header
def check_receipt_lines(invoice: CanonicalAPInvoice) -> list[ReceiptToBill]:
    """The receipt lines to bill. Makes no Epicor call.

    Raises UnsupportedInvoice for what release 1 can't import, and ErpRejectedError listing
    every other problem.
    """
    check_supported(invoice)
    header, resolution = invoice.invoice_header, invoice.erp_resolution
    currency = (header.currency or "").strip()
    problems: list[str] = []

    if resolution.billing_mode is not BillingMode.PO_RECEIPT:
        problems.append("the invoice is not billed from PO receipts")
    numbers = [line.line_number for line in invoice.invoice_lines]
    if not numbers:
        problems.append("the invoice has no lines")
    if len(set(numbers)) != len(numbers):
        problems.append("two lines have the same number")
    if sorted(r.line_number for r in resolution.lines) != sorted(numbers):
        problems.append("the receipt matching does not match the invoice lines")

    receipts: list[ReceiptToBill] = []
    for coded in resolution.lines:
        if not coded.matched_receipts:
            problems.append(f"line {coded.line_number} has no matched receipt")
        for match in coded.matched_receipts:
            po = match.po_number.strip()
            if not po.isdigit():
                problems.append(f"line {coded.line_number} has a PO number that is not a number")
                continue
            if not match.pack_slip.strip():
                problems.append(f"line {coded.line_number} has a receipt without a pack slip")
                continue
            if match.quantity <= 0:
                problems.append(f"line {coded.line_number} bills no quantity")
                continue
            receipts.append(
                ReceiptToBill(
                    line_number=coded.line_number,
                    po_number=int(po),
                    po_line=match.po_line,
                    po_release=match.po_release,
                    pack_slip=match.pack_slip.strip(),
                    pack_line=match.pack_line,
                    quantity=match.quantity,
                )
            )

    pos = sorted({r.po_number for r in receipts})
    if len(pos) > 1:
        problems.append(
            f"it bills receipts from {len(pos)} POs ({', '.join(map(str, pos))}); "
            "release 1 bills one PO per invoice (Q-FIN-08)"
        )
    twice = sorted(key for key, n in Counter(r.key for r in receipts).items() if n > 1)
    for slip, line in twice:
        problems.append(f"pack slip {slip} line {line} is matched more than once")

    net = net_amount(invoice)
    if not currency:
        problems.append("the currency is missing")
    if net is None:
        problems.append("the total amount is missing")
    elif net <= 0:
        problems.append("the tax leaves no amount for the receipts")

    if problems:
        raise _rejected(problems)
    return receipts


async def preflight_receipts(
    client: EpicorClient, invoice: CanonicalAPInvoice, *, correlation_id: str
) -> list[ReceiptToBill]:
    """Read only: the matched receipts are still billable, whole, and add up to the net.

    Raises ErpRejectedError listing every problem; nothing is written either way.
    """
    receipts = check_receipt_lines(invoice)
    resolution = invoice.erp_resolution
    currency = (invoice.invoice_header.currency or "").strip()
    vendor_id = resolution.vendor.vendor_internal_id if resolution.vendor else ""
    offered = {
        (line.pack_slip, line.pack_line): line
        for line in await lookups.list_uninvoiced_receipts(
            client, invoice.job_context.company, vendor_id, str(receipts[0].po_number)
        )
    }
    log.debug("preflight_receipts: %d lines offered (correlation=%s)", len(offered), correlation_id)

    problems: list[str] = []
    amounts: list[Decimal] = []
    for receipt in receipts:
        line = offered.get(receipt.key)
        if line is None:
            problems.append(f"{receipt.name} is not offered for billing (not received, or billed)")
            continue
        if (int(line.po_number), line.po_line) != (receipt.po_number, receipt.po_line):
            problems.append(f"{receipt.name} belongs to PO {line.po_number} line {line.po_line}")
            continue
        if line.quantity != receipt.quantity:
            problems.append(
                f"{receipt.name} has {line.quantity} to bill, not {receipt.quantity}; "
                "only whole receipt lines are billed (Q-FIN-08)"
            )
            continue
        amounts.append(line.quantity * line.unit_cost)

    net = net_amount(invoice)
    if not problems and net is not None:
        receipts_total = total(amounts)
        if not amounts_equal(receipts_total, net, currency):
            problems.append(
                f"the receipts add up to {format_amount(receipts_total, currency)}, "
                f"not to the invoice net amount {format_amount(net, currency)}"
            )
    if problems:
        raise _rejected(problems)
    return receipts


# --------------------------------------------------------------------------- 3. after the header
async def write_receipt_lines(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Bill the matched receipt lines onto the invoice; return the saved tableset (GetByID).

    ``ds`` is the saved header's tableset. Every definite failure is an ErpPartialWriteError
    (the header is in Epicor already); an unknown outcome stays ErpAmbiguousError.
    """
    try:
        receipts = check_receipt_lines(invoice)
        return await _bill(client, ds, invoice, receipts, correlation_id=correlation_id)
    except (ErpAmbiguousError, ErpPartialWriteError):
        raise
    except ApError as exc:
        raise partial_write(
            exc, invoice, "the PO receipt lines", correlation_id=correlation_id
        ) from exc


async def _bill(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    receipts: list[ReceiptToBill],
    *,
    correlation_id: str,
) -> Tableset:
    header = first(ds, "APInvHed")
    vendor_num, invoice_num = header["VendorNum"], header["InvoiceNum"]
    po = receipts[0].po_number
    currency = (invoice.invoice_header.currency or "").strip()
    net = net_amount(invoice)
    assert net is not None  # check_receipt_lines refused it otherwise

    async def change(method: str, current: Tableset, **values: Any) -> Tableset:
        return ds_of(
            await change_in_memory(client, method, current, values, correlation_id=correlation_id)
        )

    # Epicor's billing list for the PO: its own tableset, started empty (step 0).
    rb = await change(
        "GetAPUninvoicedReceipts", {}, InVendorNum=vendor_num, InInvoiceNum=invoice_num, InPONum=po
    )
    purpoints = {
        str(r.get("PackSlip")): str(r.get("PurPoint") or "")
        for r in rows(rb, "APUninvoicedReceipts")
    }
    slips = list(dict.fromkeys(r.pack_slip for r in receipts))  # in the approved order
    not_offered = [slip for slip in slips if slip not in purpoints]
    if not_offered:
        raise ErpRejectedError(
            f"pack slips not offered for billing: {not_offered}",
            user_message=f"Epicor no longer offers pack slip {', '.join(not_offered)} for "
            "billing (not received, or billed meanwhile).",
        )

    expected: dict[ReceiptKey, Decimal] = {}
    for index, slip in enumerate(slips):
        purpoint = purpoints[slip]
        rb = await change(
            "GetAPUninvoicedReceiptLines",
            rb,
            VendorNum=vendor_num,
            PurPoint=purpoint,
            PackSlip=slip,
            isFirstReceipt=index == 0,
            InvoiceNum=invoice_num,
            InPONum=po,
        )
        for receipt in (r for r in receipts if r.pack_slip == slip):
            expected[receipt.key] = _mark(rows(rb, "APUninvoicedRcptLines"), receipt)
        rb = await change(
            "SelectUninvoicedRcptLines",
            rb,
            InVendorNum=vendor_num,
            InPurPoint=purpoint,
            InPONum=po,
            InPackSlip=slip,
            InDropShip=False,
            InvoiceNum=invoice_num,
            InGRNIClearing=False,
        )

    _check_selection(rb, receipts, expected, net, currency)

    # The save. An unclear answer is ambiguous (write=True): the safe import looks it up.
    answer = await client.post(
        SERVICE,
        "InvokeInvoiceSelectedLines",
        {"ds": rb},
        write=True,
        correlation_id=correlation_id,
    )
    ds_of(answer)  # no tableset: Epicor didn't say what it did -> ErpAmbiguousError
    if str((answer.get("parameters") or {}).get("opLOCMsg") or "").strip():
        log.warning(
            "InvokeInvoiceSelectedLines answered with a message (correlation=%s)", correlation_id
        )

    try:
        saved = ds_of(
            await client.post(
                SERVICE,
                "GetByID",
                {"vendorNum": vendor_num, "invoiceNum": invoice_num},
                write=False,
                correlation_id=correlation_id,
            )
        )
    except ErpError as exc:
        # The lines may be saved: only a lookup can tell (the safe import does it).
        raise ErpAmbiguousError(
            "receipt lines sent, but the invoice could not be read back",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
            correlation_id=correlation_id,
        ) from exc
    _check_billed(saved, expected, currency)
    return saved


def _mark(lines: list[dict[str, Any]], receipt: ReceiptToBill) -> Decimal:
    """Mark every copy of the matched row; return Epicor's amount for it."""
    copies = [
        row
        for row in lines
        if str(row.get("PackSlip")) == receipt.pack_slip
        and row.get("PackLine") == receipt.pack_line
    ]
    if not copies:
        raise ErpRejectedError(
            f"{receipt.name} not offered",
            user_message=f"Epicor does not offer {receipt.name} for billing.",
        )
    row = copies[0]
    if (row.get("PONum"), row.get("POLine")) != (receipt.po_number, receipt.po_line) or (
        receipt.po_release is not None and row.get("PORelNum") != receipt.po_release
    ):
        raise ErpRejectedError(
            f"{receipt.name} belongs to another PO line",
            user_message=f"{receipt.name.capitalize()} belongs to PO {row.get('PONum')} line "
            f"{row.get('POLine')}, not to the approved PO line.",
        )
    remaining = _decimal(row.get("SupplierUnInvcReceiptQty"))
    if remaining is None:
        remaining = _decimal(row.get("VendorQty"))
    if remaining != receipt.quantity:
        raise ErpRejectedError(
            f"{receipt.name}: partial quantity",
            user_message=f"{receipt.name.capitalize()} has {remaining} to bill, not "
            f"{receipt.quantity}; only whole receipt lines are billed (Q-FIN-08).",
        )
    amount = _decimal(row.get("DocLineAmount"))
    if amount is None or amount <= 0:
        raise ErpRejectedError(
            f"{receipt.name}: no amount",
            user_message=f"Epicor gives no amount for {receipt.name}.",
        )
    for copy_ in copies:
        copy_["SelectLine"] = True
        copy_["RowMod"] = "U"
    return amount


def _check_selection(
    rb: Tableset,
    receipts: list[ReceiptToBill],
    expected: dict[ReceiptKey, Decimal],
    net: Decimal,
    currency: str,
) -> None:
    """Before the save: Epicor selected exactly the matched lines, for the invoice's amount."""
    selected = rows(rb, "APSelectedRcptLines")
    keys = Counter(_row_key(r) for r in selected)
    if keys != Counter(expected.keys()):
        raise ErpRejectedError(
            "Epicor selected other receipt lines",
            user_message="Epicor selected other receipt lines than the approved ones.",
        )
    quantities = {_row_key(r): r.get("InvoiceQty") for r in selected}
    for receipt in receipts:
        if _decimal(quantities.get(receipt.key)) != receipt.quantity:
            raise ErpRejectedError(
                f"{receipt.name}: Epicor selected another quantity",
                user_message=f"Epicor would bill another quantity for {receipt.name}.",
            )

    selected_total = _decimal(first(rb, "APReceiptTotals").get("DocSelectedTotal"))
    if selected_total is None or not amounts_equal(selected_total, net, currency):
        shown = format_amount(selected_total, currency) if selected_total is not None else "nothing"
        raise ErpRejectedError(
            "the selected receipts do not add up to the invoice net amount",
            user_message=f"The selected receipts add up to {shown}, not to the invoice net "
            f"amount {format_amount(net, currency)}.",
        )


def _check_billed(saved: Tableset, expected: dict[ReceiptKey, Decimal], currency: str) -> None:
    """After the save: exactly the matched lines, each once, at Epicor's receipt amount."""
    lines = rows(saved, "APInvDtl")
    if any(r.get("LineType") != "R" for r in lines):
        raise ErpRejectedError(
            "the invoice holds lines that are not receipt lines",
            user_message="The invoice holds lines that are not PO receipt lines.",
        )
    billed = Counter(_row_key(r) for r in lines)
    if billed != Counter(expected.keys()):
        raise ErpRejectedError(
            f"billed {dict(billed)}, expected {sorted(expected)}",
            user_message="Epicor billed other receipt lines than the approved ones.",
        )
    for row in lines:
        key = _row_key(row)
        amount = _decimal(row.get("DocExtCost"))
        if amount is None or not amounts_equal(amount, expected[key], currency):
            raise ErpRejectedError(
                f"pack slip {key[0]} line {key[1]} saved with another amount",
                user_message=f"Epicor saved pack slip {key[0]} line {key[1]} with another amount.",
            )
