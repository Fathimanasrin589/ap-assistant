"""Live, read-only Epicor lookups: L2 validation, UI dropdowns, the duplicate check.

Owner: Person A. Filled by tasks #8 (feat/8-lookups) and #13 (feat/13-duplicate-check):
no stubs are left in this module.

``EpicorAdapter`` (adapter.py, Person B) calls these functions one-to-one, so the lookups are
written here and adapter.py never changes for them.

The queries are the ones recorded in step 0 (task #4,
``tests/fixtures/epicor/lookups/README.md``). Rules from the AP guide §8 and from step 0:

- Vendors: filter ``Inactive eq false``; match TaxPayerID, VendorID, Name, LegalName.
  Suppliers on hold are returned (``on_hold``), so the validator can say why one can't be used.
- Groups: never ``GetByID`` a group, it locks it. Read the list and keep, in code, the groups
  with no ``ActiveUserID`` and no ``PostInProcess``.
- Receipts: ``RcvDtls`` with ``Received eq true and Invoiced eq false`` (only received lines can
  be billed, step0-po.md finding 1); no ``$orderby`` (HTTP 500), sorted in code.
- GL accounts: ``GLAcctDisps`` with ``CatType eq 'I'`` returns revenue accounts too (step 0
  finding 6): only ``NormalBalance == 'D'`` is kept, in code.
- Dimensions: segment 2 = Department, 3 = Product, COA ``Main``; the list is paged.
- Tax codes: all codes, as Epicor lists them. They carry no rate (step 0 finding 8), and
  which codes are purchase, zero-rated, exempt or reverse charge is a Finance setting for the
  resolver: the adapter never decides it.

Amounts: Epicor's JSON numbers arrive as floats from the client; each is turned into a
Decimal through its shortest text form (``Decimal(str(x))``), never used as a float.
Missing values stay ``None``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ap_core.enums import TargetErp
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
from ap_core.errors import ContractViolation

if TYPE_CHECKING:
    from ap_epicor.client import EpicorClient

COA_CODE = "Main"
#: Rows per page for lists that can be long (GL accounts, segment values).
PAGE_SIZE = 100
#: Safety stop for paged lists, so a wrong answer can't loop for ever.
MAX_ROWS = 5000

VENDOR_SELECT = (
    "VendorNum,VendorID,Name,LegalName,TaxPayerID,TermsCode,CurrencyCode,"
    "TaxRegionCode,PayHold,Inactive"
)
RECEIPT_SELECT = (
    "VendorNum,PackSlip,PackLine,PONum,POLine,PORelNum,PartNum,PartDescription,"
    "VendorQty,DocVendorUnitCost,CurrencyCode,ReceiptDate,Received,Invoiced"
)


# --------------------------------------------------------------------------- helpers
def _cid() -> str:
    """A fresh correlation id for one call (X-Correlation-Id)."""
    return uuid4().hex


def odata_string(value: str) -> str:
    """An OData string literal: single quotes, with an inner quote doubled (O'Brien)."""
    return "'" + value.replace("'", "''") + "'"


def _number(value: str, what: str) -> int:
    """An Epicor integer key (VendorNum, PONum) from our neutral string id. Never guessed."""
    text = value.strip()
    if not text.isdigit():
        raise ContractViolation(f"{what} must be a whole number, got {value!r}")
    return int(text)


def _text(row: dict[str, Any], key: str) -> str | None:
    """A field as stripped text; empty or missing is None (never "")."""
    value = row.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ContractViolation(f"expected a number, got {value!r}")
    return Decimal(str(value))


def _date(value: Any) -> date | None:
    """Epicor dates come as '2026-12-21T00:00:00Z' (or null)."""
    text = _text({"v": value}, "v")
    return date.fromisoformat(text[:10]) if text else None


def _rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    value = data.get("value")
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


async def _get_all(
    client: EpicorClient, service: str, path: str, params: dict[str, str]
) -> list[dict[str, Any]]:
    """Every row of a long list, page by page ($top/$skip), up to MAX_ROWS."""
    rows: list[dict[str, Any]] = []
    while len(rows) < MAX_ROWS:
        page = _rows(
            await client.get(
                service,
                path,
                params={**params, "$top": str(PAGE_SIZE), "$skip": str(len(rows))},
                correlation_id=_cid(),
            )
        )
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
    return rows


# --------------------------------------------------------------------------- lookups
async def list_companies(client: EpicorClient) -> Sequence[ErpCompany]:
    """Companies the API user can see (``Ice.Lib.BOReaderSvc/GetList`` on Ice:BO:Company)."""
    data = await client.post(
        "Ice.Lib.BOReaderSvc",
        "GetList",
        {"serviceNamespace": "Ice:BO:Company", "whereClause": "", "columnList": "Company,Name"},
        write=False,
        correlation_id=_cid(),
    )
    result = data.get("returnObj")
    listed = result.get("CompanyList") if isinstance(result, dict) else None
    companies = []
    for row in listed if isinstance(listed, list) else []:
        company = _text(row, "Company") if isinstance(row, dict) else None
        if company:
            companies.append(
                ErpCompany(target_erp=TargetErp.EPICOR, company=company, name=_text(row, "Name"))
            )
    return sorted(companies, key=lambda c: c.company)


async def get_currencies(client: EpicorClient, company: str) -> Sequence[ErpCurrency]:
    """``GET Erp.BO.CurrencySvc/Currencies``: ISO CurrencyID mapped to Epicor CurrencyCode.

    A currency without a 3-letter ISO code is left out: it can't be matched, so no invoice
    currency maps to it (never guessed).
    """
    data = await client.get(
        "Erp.BO.CurrencySvc",
        "Currencies",
        params={
            "$filter": "Inactive eq false",
            "$select": "CurrencyCode,CurrencyID,CurrDesc,BaseCurr",
        },
        correlation_id=_cid(),
    )
    currencies = []
    for row in _rows(data):
        iso = (_text(row, "CurrencyID") or "").upper()
        erp_code = _text(row, "CurrencyCode")
        if len(iso) == 3 and iso.isalpha() and erp_code:
            currencies.append(
                ErpCurrency(
                    iso_code=iso,
                    erp_code=erp_code,
                    description=_text(row, "CurrDesc"),
                    is_base=bool(row.get("BaseCurr")),
                )
            )
    return sorted(currencies, key=lambda c: c.iso_code)


def _vendor(row: dict[str, Any]) -> ErpVendor | None:
    number, code, name = row.get("VendorNum"), _text(row, "VendorID"), _text(row, "Name")
    if number is None or not code:
        return None
    return ErpVendor(
        vendor_internal_id=str(number),
        vendor_code=code,
        name=name or code,
        legal_name=_text(row, "LegalName"),
        tax_id=_text(row, "TaxPayerID"),
        terms_code=_text(row, "TermsCode"),
        currency_erp_code=_text(row, "CurrencyCode"),
        tax_region_code=_text(row, "TaxRegionCode"),
        on_hold=bool(row.get("PayHold")),
        inactive=bool(row.get("Inactive")),
    )


async def search_vendors(
    client: EpicorClient,
    company: str,
    *,
    tax_id: str | None = None,
    name_query: str | None = None,
    code: str | None = None,
    limit: int = 25,
) -> Sequence[ErpVendor]:
    """``GET Erp.BO.VendorSvc/Vendors``: active suppliers matching any of the given keys.

    With no key, the first active suppliers. A name matches Name or LegalName (contains).
    Suppliers on hold are included (``on_hold``).
    """
    keys = []
    if tax_id and tax_id.strip():
        keys.append(f"TaxPayerID eq {odata_string(tax_id.strip())}")
    if code and code.strip():
        keys.append(f"VendorID eq {odata_string(code.strip())}")
    if name_query and name_query.strip():
        literal = odata_string(name_query.strip())
        keys.append(f"contains(Name,{literal}) or contains(LegalName,{literal})")
    flt = "Inactive eq false" + (f" and ({' or '.join(keys)})" if keys else "")
    data = await client.get(
        "Erp.BO.VendorSvc",
        "Vendors",
        params={"$filter": flt, "$select": VENDOR_SELECT, "$top": str(max(1, limit))},
        correlation_id=_cid(),
    )
    return [v for v in (_vendor(r) for r in _rows(data)) if v is not None]


async def list_open_batches(
    client: EpicorClient, company: str, *, limit: int = 20
) -> Sequence[ErpBatch]:
    """``GET Erp.BO.APInvGrpSvc/APInvGrps``: unposted groups nobody has open, newest first.

    Read as a list (never GetByID, which locks a group); the open/locked filter runs in code
    because step 0 proved this query, not an OData filter on ActiveUserID.
    """
    data = await client.get(
        "Erp.BO.APInvGrpSvc",
        "APInvGrps",
        params={
            "$select": "GroupID,ApplyDate,FiscalYear,FiscalPeriod,ActiveUserID,PostInProcess",
            "$orderby": "ApplyDate desc",
            "$top": str(PAGE_SIZE),
        },
        correlation_id=_cid(),
    )
    batches = []
    for row in _rows(data):
        group = _text(row, "GroupID")
        if not group or _text(row, "ActiveUserID") or row.get("PostInProcess"):
            continue
        batches.append(
            ErpBatch(
                batch_id=group,
                apply_date=_date(row.get("ApplyDate")),
                fiscal_year=row.get("FiscalYear"),
                fiscal_period=row.get("FiscalPeriod"),
            )
        )
    return batches[: max(0, limit)]


async def list_open_pos(
    client: EpicorClient, company: str, vendor_internal_id: str
) -> Sequence[ErpPurchaseOrder]:
    """``GET Erp.BO.POSvc/POes``: the supplier's open, approved POs."""
    vendor_num = _number(vendor_internal_id, "vendor_internal_id")
    data = await client.get(
        "Erp.BO.POSvc",
        "POes",
        params={
            "$filter": f"VendorNum eq {vendor_num} and OpenOrder eq true and Approve eq true",
            "$select": "PONum,VendorNum,OrderDate,CurrencyCode",
            "$top": str(PAGE_SIZE),
        },
        correlation_id=_cid(),
    )
    orders = [
        ErpPurchaseOrder(
            po_number=str(row["PONum"]),
            vendor_internal_id=str(row.get("VendorNum", vendor_num)),
            order_date=_date(row.get("OrderDate")),
            currency_erp_code=_text(row, "CurrencyCode"),
        )
        for row in _rows(data)
        if row.get("PONum") is not None
    ]
    return sorted(orders, key=lambda o: int(o.po_number))


async def list_uninvoiced_receipts(
    client: EpicorClient,
    company: str,
    vendor_internal_id: str,
    po_number: str | None = None,
) -> Sequence[ErpReceiptLine]:
    """``GET Erp.BO.ReceiptSvc/RcvDtls`` (Received eq true and Invoiced eq false), sorted in code.

    Offers only what Epicor can bill. A receipt line that was entered but never received is
    not billable: GetAPUninvoicedReceipts leaves it out and GetAPUninvoicedReceiptLines refuses
    it ("Invalid Uninvoiced Receipt.") after the header is already saved
    (docs/epicor/step0-po.md, finding 1). So it is filtered out in Epicor and skipped here too.
    """
    vendor_num = _number(vendor_internal_id, "vendor_internal_id")
    flt = f"VendorNum eq {vendor_num} and Received eq true and Invoiced eq false"
    if po_number is not None:
        flt += f" and PONum eq {_number(po_number, 'po_number')}"
    # No $orderby: Epicor answers HTTP 500 for it on RcvDtls (AP guide 8.2).
    data = await client.get(
        "Erp.BO.ReceiptSvc",
        "RcvDtls",
        params={"$filter": flt, "$select": RECEIPT_SELECT, "$top": str(PAGE_SIZE)},
        correlation_id=_cid(),
    )
    receipts = []
    for row in _rows(data):
        if row.get("Received") is not True:
            continue  # never offer a receipt Epicor can't bill, even if the filter let it in
        quantity, unit_cost = _decimal(row.get("VendorQty")), _decimal(row.get("DocVendorUnitCost"))
        pack_slip = _text(row, "PackSlip")
        if row.get("PONum") is None or pack_slip is None or quantity is None or unit_cost is None:
            continue  # incomplete row: can't be billed, never filled in
        receipts.append(
            ErpReceiptLine(
                po_number=str(row["PONum"]),
                po_line=int(row["POLine"]),
                po_release=row.get("PORelNum"),
                pack_slip=pack_slip,
                pack_line=int(row["PackLine"]),
                part_number=_text(row, "PartNum"),
                description=_text(row, "PartDescription"),
                quantity=quantity,
                unit_cost=unit_cost,
                currency_erp_code=_text(row, "CurrencyCode"),
                receipt_date=_date(row.get("ReceiptDate")),
            )
        )
    return sorted(receipts, key=lambda r: (int(r.po_number), r.po_line, r.pack_slip, r.pack_line))


async def list_expense_gl_accounts(client: EpicorClient, company: str) -> Sequence[ErpGlAccount]:
    """``GET Erp.BO.GLAcctDispSvc/GLAcctDisps`` (CatType eq 'I'), expense accounts only.

    The filter also returns revenue accounts (step 0 finding 6): only NormalBalance 'D' is
    kept. ``GLAccount`` holds the natural account (e.g. '401101'); the full account with its
    department and product segments is built when a line is coded.
    """
    rows = await _get_all(
        client,
        "Erp.BO.GLAcctDispSvc",
        "GLAcctDisps",
        {
            "$filter": f"Active eq true and COACode eq {odata_string(COA_CODE)} and CatType eq 'I'",
            "$select": "GLAccount,GLAcctDisp1,AccountDesc,NormalBalance,CategoryDesc",
        },
    )
    accounts = []
    for row in rows:
        account = _text(row, "GLAccount")
        if account and _text(row, "NormalBalance") == "D":
            accounts.append(
                ErpGlAccount(
                    gl_account=account,
                    display=_text(row, "GLAcctDisp1") or account,
                    description=_text(row, "AccountDesc"),
                )
            )
    return accounts


async def list_dimension_values(
    client: EpicorClient, company: str, dimension_index: int
) -> Sequence[ErpDimensionValue]:
    """``GET Erp.BO.COASegValuesSvc/COASegValues`` for one COA segment, every page."""
    if dimension_index < 1:
        raise ContractViolation(f"dimension_index must be 1 or more, got {dimension_index}")
    rows = await _get_all(
        client,
        "Erp.BO.COASegValuesSvc",
        "COASegValues",
        {
            "$filter": f"COACode eq {odata_string(COA_CODE)} and ActiveFlag eq true "
            f"and SegmentNbr eq {dimension_index}",
            "$select": "SegmentNbr,SegmentCode,SegmentName",
        },
    )
    return [
        ErpDimensionValue(
            dimension_index=dimension_index, code=code, name=_text(row, "SegmentName")
        )
        for row in rows
        if (code := _text(row, "SegmentCode"))
    ]


async def list_tax_codes(client: EpicorClient, company: str) -> Sequence[ErpTaxCode]:
    """``GET Erp.BO.SalesTaxSvc/SalesTaxes``: every tax code as Epicor lists it.

    No rate: Epicor keeps it outside the code (step 0 finding 8), so ``rate_percent`` is None.
    Which codes are purchase codes, and which mean zero-rated, exempt or reverse charge, is
    a Finance setting for the resolver (code 90 is reverse charge although its
    EnableRevCharge flag is false).
    """
    data = await client.get(
        "Erp.BO.SalesTaxSvc",
        "SalesTaxes",
        params={"$select": "TaxCode,Description", "$top": str(PAGE_SIZE)},
        correlation_id=_cid(),
    )
    codes = [
        ErpTaxCode(tax_code=code, description=_text(row, "Description"))
        for row in _rows(data)
        if (code := _text(row, "TaxCode"))
    ]
    return sorted(codes, key=lambda t: (len(t.tax_code), t.tax_code))


async def list_doc_types(client: EpicorClient, company: str) -> Sequence[ErpDocType]:
    """``GET Ice.BO.DocTypeSvc/DocTypes``: attachment document types (none in LB yet).

    No $select: step 0 returned no rows, so the field names beyond DocTypeID and Description
    are not proven. A row flagged inactive is left out.
    """
    data = await client.get("Ice.BO.DocTypeSvc", "DocTypes", correlation_id=_cid())
    return [
        ErpDocType(doc_type_id=doc_type, description=_text(row, "Description"))
        for row in _rows(data)
        if (doc_type := _text(row, "DocTypeID"))
        and not (row.get("Inactive") or row.get("InActive"))
    ]


INVOICE_SELECT = "GroupID,VendorNum,InvoiceNum,Posted,DocInvoiceVariance"
LINE_SELECT = "InvoiceLine,DocVariance"


def _zero(value: Any) -> bool:
    """True only for a variance Epicor reports as exactly 0. Missing is never zero."""
    amount = _decimal(value)
    return amount is not None and amount == 0


async def find_duplicate_invoice(
    client: EpicorClient,
    company: str,
    vendor_internal_id: str,
    invoice_number: str,
) -> ImportedInvoiceRef | None:
    """The invoice with this supplier + number, posted or unposted, with its balanced flag.

    Used three times: the duplicate check (DUP-02), the pre-check right before writing, and
    safe recovery after an unknown outcome, where ``balanced`` tells IMPORTED from
    IMPORT_INCOMPLETE.

    1. ``GET Erp.BO.APInvoiceSvc/APInvoices`` filtered on VendorNum + InvoiceNum (proven in
       step 0: one row when found, none when not). It gives the group, the posted flag and
       the header variance ``DocInvoiceVariance``.
    2. When found, ``GET APInvDtls`` for the same invoice: each line's ``DocVariance``.
    3. ``balanced`` = the header and every line variance are exactly 0. A missing variance
       counts as not balanced (never guessed), and so does an invoice without lines.

    Only OData reads: never ``GetByID``, which can lock the invoice's group. Not
    ``ValidateInvoiceID`` either: Nandhana's step 0 (task #5) showed it answers HTTP 400 for
    an invoice that exists, which can't be told apart from a failed check. A failed lookup
    raises (an ErpError); it never answers "not found" when it doesn't know.

    The match is exact, as Epicor's own uniqueness check is: INV-0884 and INV0884 differ.
    Catching look-alikes (DUP-03) is the validator's job.
    """
    vendor_num = _number(vendor_internal_id, "vendor_internal_id")
    number = invoice_number.strip()
    if not number:
        raise ContractViolation("invoice_number must not be empty")
    key_filter = f"VendorNum eq {vendor_num} and InvoiceNum eq {odata_string(number)}"

    headers = _rows(
        await client.get(
            "Erp.BO.APInvoiceSvc",
            "APInvoices",
            params={"$filter": key_filter, "$select": INVOICE_SELECT},
            correlation_id=_cid(),
        )
    )
    if not headers:
        return None
    if len(headers) > 1:
        # (Company, VendorNum, InvoiceNum) is unique in Epicor: two rows mean the answer is
        # not what we think it is, so stop rather than pick one.
        raise ContractViolation(f"{len(headers)} invoices match vendor {vendor_num} / {number}")
    header = headers[0]

    lines = await _get_all(
        client,
        "Erp.BO.APInvoiceSvc",
        "APInvDtls",
        {"$filter": key_filter, "$select": LINE_SELECT},
    )
    balanced = (
        _zero(header.get("DocInvoiceVariance"))
        and bool(lines)
        and all(_zero(line.get("DocVariance")) for line in lines)
    )
    return ImportedInvoiceRef(
        batch_id=_text(header, "GroupID"),
        vendor_internal_id=str(header.get("VendorNum", vendor_num)),
        invoice_number=_text(header, "InvoiceNum") or number,
        posted=bool(header.get("Posted")),
        balanced=balanced,
    )
