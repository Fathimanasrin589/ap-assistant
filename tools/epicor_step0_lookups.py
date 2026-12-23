"""Step 0 (task #4): call the Epicor lookups and save each answer as JSON (raw, not for git).

    uv run python tools/epicor_step0_lookups.py <out_dir> [--vendor-id SUP00001]

Uses the connection saved by tools/save_epicor_connection.py. Never prints or writes a
secret: each file holds only the request (method, path, query, body; no headers), the status
code and Epicor's answer. Raw answers can contain real data: keep <out_dir> outside the repo
and turn them into fixtures with tools/epicor_clean_step0.py.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
from typing import Any

import httpx

from ap_epicor.connection import KeyringConnectionStore

CONFIG_DIR = Path(__file__).resolve().parents[1] / "var" / "config"
VENDOR_SELECT = (
    "VendorNum,VendorID,Name,LegalName,TaxPayerID,TermsCode,CurrencyCode,"
    "TaxRegionCode,PayHold,Inactive"
)
INVOICE_SELECT = "GroupID,VendorNum,InvoiceNum,InvoiceDate,Posted,DocInvoiceAmt,CurrencyCode"
RECEIPT_SELECT = (
    "VendorNum,PackSlip,PackLine,PONum,POLine,PORelNum,PartNum,PartDescription,"
    "VendorQty,DocVendorUnitCost,CurrencyCode,ReceiptDate,Invoiced"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--vendor-id", default=None, help="VendorID to use (default: first)")
    args = parser.parse_args()
    out: Path = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    stored = KeyringConnectionStore(CONFIG_DIR).load()
    if stored is None:
        print("No saved connection: run tools/save_epicor_connection.py first.")
        return 1
    conn = stored.connection
    auth = base64.b64encode(f"{conn.username}:{conn.password.get_secret_value()}".encode())
    headers = {
        "X-API-Key": conn.api_key.get_secret_value(),
        "Authorization": f"Basic {auth.decode()}",
        "CallSettings": json.dumps({"Company": conn.company, "Plant": conn.plant}),
        "Accept": "application/json",
    }
    client = httpx.Client(base_url=conn.odata_base + "/", headers=headers, timeout=60)

    def lookup(
        name: str,
        method: str,
        path: str,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = client.request(method, path, params=query, json=body)
            status = response.status_code
            try:
                payload: Any = response.json()
            except ValueError:
                payload = response.text[:2000]
        except httpx.HTTPError as exc:
            status, payload = 0, f"{type(exc).__name__}: {exc}"
        record = {
            "request": {"method": method, "path": path, "query": query, "body": body},
            "status": status,
            "response": payload,
        }
        text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
        (out / f"{name}.json").write_text(text, encoding="utf-8")
        print(f"{name:<32} {status}")
        return record

    def value(record: dict[str, Any]) -> list[dict[str, Any]]:
        response = record["response"]
        return list(response.get("value", [])) if isinstance(response, dict) else []

    lookup(
        "01_companies",
        "POST",
        "Ice.Lib.BOReaderSvc/GetList",
        body={
            "serviceNamespace": "Ice:BO:Company",
            "whereClause": "",
            "columnList": "Company,Name",
        },
    )
    vendors = value(
        lookup(
            "02_vendors_list",
            "GET",
            "Erp.BO.VendorSvc/Vendors",
            {"$filter": "Inactive eq false", "$select": VENDOR_SELECT, "$top": "10"},
        )
    )
    if not vendors:
        print("No suppliers listed; stopping.")
        return 1
    if args.vendor_id:
        vendor = next((v for v in vendors if v.get("VendorID") == args.vendor_id), None)
        if vendor is None:
            print(f"VendorID {args.vendor_id} is not in the first 10 suppliers.")
            return 1
    else:
        vendor = vendors[0]
    vnum, vid = vendor["VendorNum"], vendor["VendorID"]
    print(f"(using VendorNum {vnum}, VendorID {vid})")

    lookup(
        "03_vendor_by_id",
        "GET",
        "Erp.BO.VendorSvc/Vendors",
        {"$filter": f"Inactive eq false and VendorID eq '{vid}'", "$select": VENDOR_SELECT},
    )
    lookup(
        "04_currencies",
        "GET",
        "Erp.BO.CurrencySvc/Currencies",
        {"$filter": "Inactive eq false", "$select": "CurrencyCode,CurrencyID,CurrDesc,BaseCurr"},
    )
    # Never GetByID / APInvGrps('LB','...'): reading a group that way locks it.
    lookup(
        "05_groups",
        "GET",
        "Erp.BO.APInvGrpSvc/APInvGrps",
        {
            "$select": "GroupID,ApplyDate,FiscalYear,FiscalPeriod,ActiveUserID,PostInProcess",
            "$orderby": "ApplyDate desc",
            "$top": "20",
        },
    )
    sample = value(
        lookup(
            "06a_invoices_sample",
            "GET",
            "Erp.BO.APInvoiceSvc/APInvoices",
            {"$select": INVOICE_SELECT, "$top": "5"},
        )
    )
    if sample:
        found = sample[0]
        lookup(
            "06b_duplicate_found",
            "GET",
            "Erp.BO.APInvoiceSvc/APInvoices",
            {
                "$filter": f"VendorNum eq {found['VendorNum']} "
                f"and InvoiceNum eq '{found['InvoiceNum']}'",
                "$select": INVOICE_SELECT,
            },
        )
    lookup(
        "06c_duplicate_not_found",
        "GET",
        "Erp.BO.APInvoiceSvc/APInvoices",
        {
            "$filter": f"VendorNum eq {vnum} and InvoiceNum eq 'NO-SUCH-INV-0001'",
            "$select": INVOICE_SELECT,
        },
    )
    lookup(
        "06d_validate_invoice_id",
        "POST",
        "Erp.BO.APInvoiceSvc/ValidateInvoiceID",
        body={"txtVendorID": vid, "txtInvoiceNum": "NO-SUCH-INV-0001"},
    )
    # No $orderby on receipts: Epicor answers HTTP 500 (AP guide 8.2).
    lookup(
        "07_receipts_uninvoiced",
        "GET",
        "Erp.BO.ReceiptSvc/RcvDtls",
        {
            "$filter": f"VendorNum eq {vnum} and Invoiced eq false",
            "$select": RECEIPT_SELECT,
            "$top": "25",
        },
    )
    lookup(
        "08_open_pos",
        "GET",
        "Erp.BO.POSvc/POes",
        {
            "$filter": f"VendorNum eq {vnum} and OpenOrder eq true and Approve eq true",
            "$select": "PONum,VendorNum,OrderDate,CurrencyCode",
            "$expand": "PODetails($select=PONUM,POLine,PartNum,LineDesc,OrderQty,DocUnitCost)",
            "$top": "10",
        },
    )
    lookup(
        "09_gl_expense_accounts",
        "GET",
        "Erp.BO.GLAcctDispSvc/GLAcctDisps",
        {
            "$filter": "Active eq true and COACode eq 'Main' and CatType eq 'I'",
            "$select": "GLAccount,GLAcctDisp1,AccountDesc,NormalBalance,CategoryDesc",
            "$top": "50",
        },
    )
    lookup(
        "10_gl_segments",
        "GET",
        "Erp.BO.COASegValuesSvc/COASegValues",
        {
            "$filter": "COACode eq 'Main' and ActiveFlag eq true "
            "and (SegmentNbr eq 2 or SegmentNbr eq 3)",
            "$select": "SegmentNbr,SegmentCode,SegmentName",
            "$top": "100",
        },
    )
    # No $select: every field, to see where the rate and the reverse-charge flag are.
    lookup("11_tax_codes", "GET", "Erp.BO.SalesTaxSvc/SalesTaxes", {"$top": "20"})
    lookup("12_doc_types", "GET", "Ice.BO.DocTypeSvc/DocTypes")
    client.close()
    print(f"Done: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
