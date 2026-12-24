"""Step 4: tax rows (APInvTax), manual for now.

Owner: Person B. Task #17 (feat/17-tax-writer).

Saving lines can make Epicor add APInvTax rows itself (from the supplier's tax setup or the
PO). So read ``ds.APInvTax`` first:
- a row equal to the approved tax -> keep it, add nothing;
- a row with other amounts, or a code nobody approved -> stop with ErpPartialWriteError.
  Without this check VAT can be written twice;
- an approved tax without a row -> add the manual row: ``GetNewAPInvTax`` -> ``ChangeTaxCode``
  -> ``ChangeTaxableAmt`` -> ``ChangeTaxAmt`` -> ``UpdateMaster``, with the user-confirmed code
  and the printed amount (0.00 for zero-rated and exempt).

``ChangeTaxAmt`` comes last: ``ChangeTaxableAmt`` calculates the tax again. ``ChangeRateCode`` is
not called: ``ChangeTaxCode`` sets the rate code, and step 0 (#5, finding 4) saw it double some
calculated fields.

Run it for every invoice, also without a tax code: a 0.00 row that Epicor added, or one that is
missing, does not show in the variance (step 0, finding 5).

Not proven in Epicor yet: a printed tax that differs from Epicor's calculation, several tax codes
on one invoice, and a supplier with a tax region.

``TaxMode.CALCULATED`` (Epicor calculates from the tax region) raises NotImplementedError.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from ap_core.enums import TaxMode
from ap_core.errors import (
    ApError,
    ErpAmbiguousError,
    ErpPartialWriteError,
    ErpRejectedError,
)
from ap_epicor.tableset import amount_is, ds_of, first, only, rows
from ap_epicor.writer.header import change_in_memory, partial_write, update_master

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice, TaxMapping
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset

TABLE = "APInvTax"


def check_tax(invoice: CanonicalAPInvoice, tax_mode: TaxMode) -> dict[str, TaxMapping]:
    """The approved tax by code; empty without tax. Makes no Epicor call.

    Call it before the header is written, so that a tax that can't be entered never leaves a
    half-written invoice. Raises ErpRejectedError listing every problem.
    """
    if tax_mode is not TaxMode.MANUAL:
        raise NotImplementedError(
            "#17 (Person B): calculated tax is planned; set EPICOR_TAX_MODE=MANUAL"
        )
    mappings = invoice.erp_resolution.tax_mappings
    codes = [m.tax_code.strip() for m in mappings]
    problems = [f"tax code {code} is used twice" for code, n in Counter(codes).items() if n > 1]
    if not all(codes):
        problems.append("a tax has no tax code")
    problems += [
        f"tax code {code} has no taxable amount"
        for code, mapping in zip(codes, mappings, strict=True)
        if mapping.taxable_amount <= 0
    ]
    if mappings and not (invoice.invoice_header.currency or "").strip():
        problems.append("the currency is missing")
    if problems:
        reason = "; ".join(problems)
        raise ErpRejectedError(
            f"tax cannot be entered: {reason}",
            user_message=f"The tax cannot be entered: {reason}.",
        )
    return dict(zip(codes, mappings, strict=True))


def _code(row: dict[str, Any]) -> str:
    return str(row.get("TaxCode") or "").strip()


def _check_rows(ds: Tableset, wanted: dict[str, TaxMapping], currency: str) -> set[str]:
    """The approved codes that Epicor has already; ErpRejectedError for any other tax row."""
    found: set[str] = set()
    for row in rows(ds, TABLE):
        code = _code(row)
        mapping = wanted.get(code)
        if mapping is None:
            raise ErpRejectedError(
                f"Epicor has tax code {code or '(empty)'}, which is not approved"
            )
        if code in found:
            raise ErpRejectedError(f"Epicor has tax code {code} twice")
        if not (
            amount_is(row, "DocTaxableAmt", mapping.taxable_amount, currency)
            and amount_is(row, "DocTaxAmt", mapping.tax_amount, currency)
        ):
            raise ErpRejectedError(
                f"Epicor has tax {row.get('DocTaxAmt')} on {row.get('DocTaxableAmt')} for tax code "
                f"{code}, but {mapping.tax_amount} on {mapping.taxable_amount} was approved"
            )
        found.add(code)
    return found


def check_saved_tax(ds: Tableset, wanted: dict[str, TaxMapping], currency: str) -> None:
    """ErpRejectedError unless the saved tax rows are exactly the approved ones."""
    missing = wanted.keys() - _check_rows(ds, wanted, currency)
    if missing:
        raise ErpRejectedError(f"Epicor did not save tax code {', '.join(sorted(missing))}")


async def _add_row(
    client: EpicorClient,
    ds: Tableset,
    code: str,
    mapping: TaxMapping,
    currency: str,
    *,
    correlation_id: str,
) -> Tableset:
    header = first(ds, "APInvHed")

    async def change(method: str, current: Tableset, **values: Any) -> Tableset:
        return ds_of(
            await change_in_memory(client, method, current, values, correlation_id=correlation_id)
        )

    ds = await change(
        "GetNewAPInvTax",
        ds,
        vendorNum=header["VendorNum"],
        invoiceNum=header["InvoiceNum"],
        taxCode="",
        rateCode="",
    )
    ds = await change("ChangeTaxCode", ds, ProposedTaxCode=code)
    # JSON has no Decimal: the floats exist only in the requests, never in a calculation.
    ds = await change("ChangeTaxableAmt", ds, ProposedTaxableAmt=float(mapping.taxable_amount))
    ds = await change("ChangeTaxAmt", ds, ProposedTaxAmt=float(mapping.tax_amount))

    # Until the save, the amounts are only in the screen fields (Scr*).
    row = only([r for r in rows(ds, TABLE) if r.get("RowMod") == "A"], "new tax row")
    if _code(row) != code or not str(row.get("RateCode") or "").strip():
        raise ErpRejectedError(f"Epicor did not accept tax code {code}, or it has no rate")
    if not (
        amount_is(row, "ScrDocTaxableAmt", mapping.taxable_amount, currency)
        and amount_is(row, "ScrDocTaxAmt", mapping.tax_amount, currency)
    ):
        raise ErpRejectedError(f"Epicor did not accept the approved amounts for tax code {code}")

    return await update_master(
        client, ds, str(header["GroupID"]), TABLE, correlation_id=correlation_id
    )


async def write_tax(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Make the invoice's tax rows match the approved tax; return the saved tableset.

    ``ds`` is the saved invoice with its lines. It is in Epicor already, so every definite
    failure is an ErpPartialWriteError; an unknown outcome stays ErpAmbiguousError.
    """
    try:
        wanted = check_tax(invoice, client.tax_mode)
        currency = (invoice.invoice_header.currency or "").strip()
        existing = _check_rows(ds, wanted, currency)
        for code, mapping in wanted.items():
            if code not in existing:
                ds = await _add_row(
                    client, ds, code, mapping, currency, correlation_id=correlation_id
                )
        check_saved_tax(ds, wanted, currency)
    except (ErpAmbiguousError, ErpPartialWriteError):
        raise
    except ApError as exc:
        raise partial_write(exc, invoice, "the tax", correlation_id=correlation_id) from exc
    return ds
