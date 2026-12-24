"""Step 2: the invoice header (APInvHed).

Owner: Person B. Task #11 (feat/11-header-writer).

Sequence: ``GetNewAPInvHedInvoice`` -> ``ChangeVendorID`` -> ``ChangeInvoiceDate`` -> (only when
the currency differs: ``ChangeCurrencyMaster`` with ``ProposedCurrencyCode`` and
``vRateGrpCode``) -> ``ChangeInvoiceVendorAmt`` -> ``UpdateMaster``.

Set ``InvoiceNum`` directly on ``APInvHed[0]`` before ``UpdateMaster``:
``ChangeInvoiceNumber`` only renames a saved invoice.

Nothing is saved before ``UpdateMaster``, so an earlier failure is an ErpRejectedError (only an
answer without a tableset is ErpAmbiguousError, from ``tableset``: the lookup it causes is
harmless). Once it has saved the header, a definite failure is a partial write
(ErpPartialWriteError); an unknown outcome stays ErpAmbiguousError.

``ChangeCurrencyMaster`` follows the development guide and Epicor's API description, but step 0
(#5) did not record it: test one foreign-currency invoice before real use. The due date is the
one Epicor calculates from the supplier's terms, not the printed one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from ap_core.errors import (
    ApError,
    ErpAmbiguousError,
    ErpError,
    ErpPartialWriteError,
    ErpRejectedError,
)
from ap_core.money import amounts_equal
from ap_epicor.errors import UNKNOWN_OUTCOME_MESSAGE
from ap_epicor.tableset import ds_of, first

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset

log = logging.getLogger(__name__)

SERVICE = "Erp.BO.APInvoiceSvc"
TABLE = "APInvHed"
#: The texts UpdateMaster can answer with, beside the tableset.
_MESSAGE_KEYS = ("opMessage", "opMsgChkBankRef", "opChkRevMsg", "opDUAMsg")


@dataclass(frozen=True, slots=True)
class _Header:
    """What the header must say in Epicor. Every value comes from the approved invoice."""

    group_id: str
    vendor_num: str
    vendor_code: str
    invoice_number: str
    invoice_date: date
    apply_date: date
    currency: str  # ISO code, for the precision of the total
    currency_code: str  # Epicor's own code, e.g. "0" for USD
    total: Decimal


def _expected(invoice: CanonicalAPInvoice, *, correlation_id: str) -> _Header:
    """The header values, or ErpRejectedError naming what is missing. Nothing is guessed."""
    header, resolution = invoice.invoice_header, invoice.erp_resolution
    vendor = resolution.vendor
    try:
        invoice_date = date.fromisoformat(header.invoice_date or "")
    except ValueError:
        invoice_date = None

    group_id = (resolution.batch_id or "").strip()
    vendor_num = vendor.vendor_internal_id.strip() if vendor else ""
    vendor_code = vendor.vendor_code.strip() if vendor else ""
    number = (header.invoice_number or "").strip()
    currency = (header.currency or "").strip()
    currency_code = (resolution.currency_erp_code or "").strip()
    total, apply_date = header.total_amount, resolution.apply_date

    if (
        not (group_id and vendor_num and vendor_code and number and currency and currency_code)
        or invoice_date is None
        or apply_date is None
        or total is None
        or total <= 0
    ):
        values = {
            "AP group": group_id,
            "supplier": vendor_num and vendor_code,
            "invoice number": number,
            "invoice date": invoice_date,
            "apply date": apply_date,
            "currency": currency and currency_code,
            "total amount": total is not None and total > 0,
        }
        missing = ", ".join(name for name, value in values.items() if not value)
        raise ErpRejectedError(
            f"invoice header is incomplete: {missing}",
            user_message=f"The invoice was not entered. Missing or not valid: {missing}.",
            correlation_id=correlation_id,
        )
    return _Header(
        group_id=group_id,
        vendor_num=vendor_num,
        vendor_code=vendor_code,
        invoice_number=number,
        invoice_date=invoice_date,
        apply_date=apply_date,
        currency=currency,
        currency_code=currency_code,
        total=total,
    )


def _differences(row: dict[str, Any], want: _Header, *, total_field: str) -> list[str]:
    """The names of the values in Epicor's row that are not the approved ones."""

    def text(key: str) -> str:
        return str(row.get(key) if row.get(key) is not None else "").strip()

    amount = row.get(total_field)
    same = {
        "AP group": text("GroupID").casefold() == want.group_id.casefold(),
        "supplier": text("VendorNum") == want.vendor_num,
        "invoice number": text("InvoiceNum") == want.invoice_number,
        "invoice date": text("InvoiceDate")[:10] == want.invoice_date.isoformat(),
        "apply date": text("ApplyDate")[:10] == want.apply_date.isoformat(),
        "currency": text("CurrencyCode") == want.currency_code,
        "total amount": amount is not None
        and amounts_equal(Decimal(str(amount)), want.total, want.currency),
    }
    return [name for name, ok in same.items() if not ok]


def saved_header_differences(
    ds: Tableset, invoice: CanonicalAPInvoice, *, correlation_id: str
) -> list[str]:
    """The names of the values in the saved header that are not the approved ones."""
    want = _expected(invoice, correlation_id=correlation_id)
    return _differences(first(ds, TABLE), want, total_field="DocInvoiceVendorAmt")


def _epicor_date(value: date) -> str:
    return f"{value.isoformat()}T00:00:00"


def partial_write(
    exc: ApError, invoice: CanonicalAPInvoice, step: str, *, correlation_id: str
) -> ErpPartialWriteError:
    """A definite failure after the header was saved, as the partial write it is."""
    cause = exc if isinstance(exc, ErpError) else None
    group_id = (invoice.erp_resolution.batch_id or "").strip()
    number = (invoice.invoice_header.invoice_number or "").strip()
    return ErpPartialWriteError(
        f"{step} failed after the header was saved: {exc}",
        group_id=group_id,
        invoice_number=number,
        user_message=f"Invoice {number} was saved in group {group_id} but is not complete: "
        f"{step} failed. {exc.user_message.rstrip('.')}. Finish or delete it in AP Invoice "
        "Entry; do not enter it again.",
        erp_message=cause.erp_message if cause else None,
        correlation_id=correlation_id,
        http_status=cause.http_status if cause else None,
    )


async def change_in_memory(
    client: EpicorClient,
    method: str,
    ds: Tableset,
    values: dict[str, Any],
    *,
    correlation_id: str,
) -> dict[str, Any]:
    """Run an invoice method that only changes the tableset; it saves nothing in Epicor."""
    return await client.post(
        SERVICE, method, {**values, "ds": ds}, write=False, correlation_id=correlation_id
    )


async def update_master(
    client: EpicorClient, ds: Tableset, group_id: str, table: str, *, correlation_id: str
) -> Tableset:
    """Save the changed rows of one table and return the saved tableset.

    Raises ErpAmbiguousError when Epicor answers but does not say that the save ran.
    """
    answer = await client.post(
        SERVICE,
        "UpdateMaster",
        {
            "ds": ds,
            "cGroupID": group_id,
            "cTableName": table,
            "runChkCPay": True,
            "runChkBankRef": True,
            "runChkRevChrg": True,
            "suppressUserPrompts": True,
        },
        write=True,
        correlation_id=correlation_id,
    )
    saved = ds_of(answer)
    parameters = answer.get("parameters") or {}
    messages = {k: str(parameters[k]).strip() for k in _MESSAGE_KEYS if parameters.get(k)}
    if parameters.get("lUpdateRan") is not True or parameters.get("requiresUserInput"):
        raise ErpAmbiguousError(
            f"UpdateMaster ({table}) did not confirm the save",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
            erp_message="; ".join(messages.values()) or None,
            correlation_id=correlation_id,
        )
    if messages:
        # The names only: the texts can hold invoice data.
        log.warning(
            "UpdateMaster (%s) saved with messages in %s (correlation=%s)",
            table,
            sorted(messages),
            correlation_id,
        )
    return saved


async def write_header(
    client: EpicorClient,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Create and save the header in the invoice's group; return the saved tableset.

    Raises ErpRejectedError when a value is missing, or when Epicor refuses or changes one:
    nothing was saved. Raises ErpPartialWriteError when the saved header differs from the
    approved invoice. The variance is minus the total until the lines are added.
    """
    want = _expected(invoice, correlation_id=correlation_id)

    async def change(method: str, ds: Tableset, **values: Any) -> dict[str, Any]:
        return await change_in_memory(client, method, ds, values, correlation_id=correlation_id)

    def rejected(reason: str, erp_message: str | None = None) -> ErpRejectedError:
        return ErpRejectedError(
            f"invoice header not saved: {reason}",
            user_message=f"The invoice was not entered: {reason}."
            + (f" Epicor said: {erp_message}" if erp_message else ""),
            erp_message=erp_message,
            correlation_id=correlation_id,
        )

    ds = ds_of(await change("GetNewAPInvHedInvoice", {}, cGroupID=want.group_id))

    answer = await change(
        "ChangeVendorID", ds, ProposedVendorID=want.vendor_code, confirmCheck=False
    )
    warning = str((answer.get("parameters") or {}).get("confirmMsg") or "").strip()
    if warning:
        raise rejected("Epicor asks to confirm the supplier", warning)
    ds = ds_of(answer)
    first(ds, TABLE)["InvoiceNum"] = want.invoice_number  # a new row: it keeps RowMod "A"

    ds = ds_of(
        await change(
            "ChangeInvoiceDate",
            ds,
            ProposedInvoiceDate=_epicor_date(want.invoice_date),
            recalcAmts="",
        )
    )

    row = first(ds, TABLE)
    if str(row.get("CurrencyCode") or "").strip() != want.currency_code:
        rate_group = row.get("RateGrpCode")
        if not rate_group:
            raise rejected("Epicor gave no exchange rate group for the currency")
        ds = ds_of(
            await change(
                "ChangeCurrencyMaster",
                ds,
                ProposedCurrencyCode=want.currency_code,
                vRateGrpCode=rate_group,
            )
        )
        if not first(ds, TABLE).get("ExchangeRate"):
            raise rejected("Epicor has no exchange rate for the currency")

    # JSON has no Decimal: the float exists only in the request, never in a calculation.
    ds = ds_of(
        await change("ChangeInvoiceVendorAmt", ds, ProposedInvoiceVendorAmt=float(want.total))
    )

    # Until the save, the total is only in the screen field (Scr*).
    wrong = _differences(first(ds, TABLE), want, total_field="ScrDocInvoiceVendorAmt")
    if wrong:
        raise rejected(f"Epicor did not accept the {', '.join(wrong)}")

    saved = await update_master(client, ds, want.group_id, TABLE, correlation_id=correlation_id)

    wrong = _differences(first(saved, TABLE), want, total_field="DocInvoiceVendorAmt")
    if wrong:
        raise ErpPartialWriteError(
            f"Epicor saved the header with another {', '.join(wrong)}",
            group_id=want.group_id,
            invoice_number=want.invoice_number,
            correlation_id=correlation_id,
        )
    return saved
