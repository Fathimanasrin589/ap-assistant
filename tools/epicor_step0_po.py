"""Step 0 (task #14): record a PO invoice, with or without tax, in Epicor (raw, not for git).

    uv run python tools/epicor_step0_po.py <out_dir> --group AGTEST03 --invoice AGTEST-PO-001
        --po 11 --pack-slip 11-1 --apply-date 2026-12-23
        [--tax-code 20 --tax-amount 250.00] [--write]

Without ``--write`` it only reads: it shows the uninvoiced receipt lines of the pack slip and
the invoice it would enter, and changes nothing. With ``--write`` it creates the group and one
**unposted** invoice that bills the pack slip, adds the tax row when ``--tax-code`` is given,
checks the variance and always unlocks the group (AP guide 8.4, ``PO Receipt Billing``).

Every call is saved to ``<out_dir>/NN_<Method>.json`` (the request without headers, the status
and Epicor's answer). Raw answers can contain real data: keep <out_dir> outside the repo and
turn them into fixtures with tools/epicor_clean_step0_calls.py. Never prints or writes a secret.

Guards: company LB only, group ``AGTEST*``, invoice ``AGTEST-*``, a group and an invoice that
don't exist yet. A call is sent once and never retried: after a timeout, look in AP Invoice
Entry before running again. The invoice stays in Epicor until the admin deletes it.
"""

from __future__ import annotations

import argparse
import base64
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import httpx

from ap_epicor.connection import KeyringConnectionStore

CONFIG_DIR = Path(__file__).resolve().parents[1] / "var" / "config"
INVOICES = "Erp.BO.APInvoiceSvc"
GROUPS = "Erp.BO.APInvGrpSvc"
RECEIPT_SELECT = (
    "VendorNum,PurPoint,PackSlip,PackLine,PONum,POLine,PORelNum,PartNum,PartDescription,"
    "VendorQty,PUM,SupplierUnInvcReceiptQty,DocVendorUnitCost,CurrencyCode,ReceiptDate,Received,"
    "Invoiced"
)
CENT = Decimal("0.01")


class StopError(Exception):
    """Epicor refused a call, or the answer is not what the next step needs."""


class Recorder:
    """Sends each call once and saves it as NN_<Method>.json."""

    def __init__(self, client: httpx.Client, out: Path) -> None:
        self.client = client
        self.out = out
        self.count = 0

    def call(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        self.count += 1
        label = name or path.rsplit("/", 1)[-1]
        file = self.out / f"{self.count:02d}_{label}.json"
        try:
            response = self.client.request(method, path, params=query, json=body)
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
        file.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{file.name:<44} {status}")
        if status == 0:
            raise StopError(f"{label}: no answer ({payload}). Look in AP Invoice Entry first.")
        if not 200 <= status < 300:
            message = payload.get("ErrorMessage") if isinstance(payload, dict) else payload
            raise StopError(f"{label}: HTTP {status}: {message}")
        if not isinstance(payload, dict):
            raise StopError(f"{label}: HTTP {status} without a JSON object")
        return payload


def ds_of(answer: dict[str, Any], label: str) -> dict[str, Any]:
    """The tableset in ``parameters.ds`` or ``returnObj``."""
    parameters = answer.get("parameters")
    ds = parameters.get("ds") if isinstance(parameters, dict) else None
    if ds is None:
        ds = answer.get("returnObj")
    if not isinstance(ds, dict):
        raise StopError(f"{label}: the answer holds no tableset (keys: {sorted(answer)})")
    return ds


def first(ds: dict[str, Any], table: str) -> dict[str, Any]:
    found = ds.get(table) or []
    if not found:
        raise StopError(f"no {table} row in the tableset (tables: {sorted(ds)})")
    row: dict[str, Any] = found[0]
    return row


def money(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0)).quantize(CENT, ROUND_HALF_UP)


def epicor_date(value: date) -> str:
    return f"{value.isoformat()}T00:00:00"


def key(row: dict[str, Any]) -> str:
    return f"{row.get('PackSlip')}/{row.get('PackLine')}"


def billable_slips(answer: dict[str, Any]) -> list[str]:
    """The pack slips in Epicor's billing list (``APUninvoicedReceipts``)."""
    rows = ds_of(answer, "GetAPUninvoicedReceipts").get("APUninvoicedReceipts") or []
    return sorted({str(r.get("PackSlip")) for r in rows})


def find_received(rec: Recorder) -> int:
    """List received, uninvoiced receipt lines of every supplier: numbers only, no names."""
    found = rec.call(
        "GET",
        "Erp.BO.ReceiptSvc/RcvDtls",
        query={
            "$filter": "Received eq true and Invoiced eq false",
            "$select": "VendorNum,PONum,PackSlip,PackLine,VendorQty,DocVendorUnitCost,"
            "CurrencyCode,ReceiptDate",
            "$top": "50",
        },
        name="RcvDtls_received",
    ).get("value", [])
    numbers = sorted({int(r["VendorNum"]) for r in found})
    codes: dict[int, str] = {}
    if numbers:
        vendors = rec.call(
            "GET",
            "Erp.BO.VendorSvc/Vendors",
            query={
                "$filter": " or ".join(f"VendorNum eq {n}" for n in numbers),
                "$select": "VendorNum,VendorID",
            },
            name="Vendors_received",
        ).get("value", [])
        codes = {int(v["VendorNum"]): str(v["VendorID"]) for v in vendors}
    print(f"\n{len(found)} received, uninvoiced receipt lines (first 50):")
    for r in found:
        print(
            f"  {codes.get(int(r['VendorNum']), r['VendorNum']):<10} PO {r.get('PONum'):<6} "
            f"slip {r.get('PackSlip')}/{r.get('PackLine')}  qty {r.get('VendorQty')} x "
            f"{r.get('DocVendorUnitCost')} {r.get('CurrencyCode')}  received "
            f"{str(r.get('ReceiptDate'))[:10]}"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--vendor-id", default="SUP00001")
    parser.add_argument("--find", action="store_true", help="only list billable receipts")
    parser.add_argument("--group", help="new group, AGTEST*")
    parser.add_argument("--invoice", help="new invoice number, AGTEST-*")
    parser.add_argument("--po", type=int)
    parser.add_argument("--pack-slip")
    parser.add_argument("--tax-code", default=None)
    parser.add_argument("--tax-amount", default=None, type=Decimal, help="the printed VAT")
    parser.add_argument("--apply-date", help="YYYY-MM-DD, an open period")
    parser.add_argument("--write", action="store_true", help="really enter the invoice")
    args = parser.parse_args()

    if not args.find and None in (
        args.group,
        args.invoice,
        args.po,
        args.pack_slip,
        args.apply_date,
    ):
        print("Give --group, --invoice, --po, --pack-slip and --apply-date (or use --find).")
        return 1
    group, invoice, pack_slip = (args.group or "").upper(), args.invoice or "", args.pack_slip
    if not args.find and (not group.startswith("AGTEST") or not invoice.startswith("AGTEST-")):
        print("Use a test group AGTEST* and a test invoice number AGTEST-*.")
        return 1
    if (args.tax_code is None) != (args.tax_amount is None):
        print("Give --tax-code and --tax-amount together (the tax is never calculated here).")
        return 1
    apply_date = date.fromisoformat(args.apply_date) if args.apply_date else None

    stored = KeyringConnectionStore(CONFIG_DIR).load()
    if stored is None:
        print("No saved connection: run tools/save_epicor_connection.py first.")
        return 1
    conn = stored.connection
    if conn.company != "LB":
        print(f"The saved connection is for company {conn.company}; step 0 runs on LB only.")
        return 1
    out: Path = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    auth = base64.b64encode(f"{conn.username}:{conn.password.get_secret_value()}".encode())
    headers = {
        "X-API-Key": conn.api_key.get_secret_value(),
        "Authorization": f"Basic {auth.decode()}",
        "CallSettings": json.dumps({"Company": conn.company, "Plant": conn.plant}),
        "Accept": "application/json",
    }
    client = httpx.Client(base_url=conn.odata_base + "/", headers=headers, timeout=60)
    rec = Recorder(client, out)

    try:
        if args.find:
            return find_received(rec)
        assert apply_date is not None
        # ------------------------------------------------------------ reads (always)
        vendors = rec.call(
            "GET",
            "Erp.BO.VendorSvc/Vendors",
            query={
                "$filter": f"VendorID eq '{args.vendor_id}'",
                "$select": "VendorNum,VendorID,Name,CurrencyCode,TaxRegionCode",
            },
            name="Vendors",
        ).get("value", [])
        if len(vendors) != 1:
            raise StopError(f"supplier {args.vendor_id} not found")
        vnum = int(vendors[0]["VendorNum"])

        receipts = rec.call(
            "GET",
            "Erp.BO.ReceiptSvc/RcvDtls",
            query={
                "$filter": f"VendorNum eq {vnum} and PONum eq {args.po} and Invoiced eq false",
                "$select": RECEIPT_SELECT,
                "$top": "100",
            },
            name="RcvDtls_before",
        ).get("value", [])
        lines = [r for r in receipts if r.get("PackSlip") == pack_slip]
        if not lines:
            raise StopError(f"no uninvoiced receipt lines for PO {args.po} pack slip {pack_slip}")
        if not all(r.get("Received") for r in lines):
            raise StopError(
                f"pack slip {pack_slip} is not received in Receipt Entry, so it can't be billed "
                "(find one with --find)"
            )
        net = sum((money(r["VendorQty"]) * money(r["DocVendorUnitCost"]) for r in lines), Decimal())
        net = net.quantize(CENT, ROUND_HALF_UP)
        tax = args.tax_amount.quantize(CENT) if args.tax_amount is not None else Decimal("0.00")
        total = net + tax

        existing = rec.call(
            "GET",
            f"{INVOICES}/APInvoices",
            query={
                "$filter": f"VendorNum eq {vnum} and InvoiceNum eq '{invoice}'",
                "$select": "GroupID,InvoiceNum,Posted",
            },
            name="APInvoices_check",
        ).get("value", [])
        groups = rec.call(
            "GET",
            f"{GROUPS}/APInvGrps",
            query={"$filter": f"GroupID eq '{group}'", "$select": "GroupID,ActiveUserID"},
            name="APInvGrps_check",
        ).get("value", [])

        print()
        print(f"Supplier {args.vendor_id} (VendorNum {vnum}), PO {args.po}, pack slip {pack_slip}")
        for r in lines:
            print(
                f"  line {r.get('PackLine')}: {r.get('PartNum')} "
                f"qty {r.get('VendorQty')} x {r.get('DocVendorUnitCost')} {r.get('CurrencyCode')}"
            )
        print(f"Invoice {invoice} in group {group}, apply date {apply_date}")
        print(f"  net {net}  tax {tax} (code {args.tax_code or '-'})  total {total}")
        if existing:
            raise StopError(f"invoice {invoice} already exists: pick another number")
        if groups:
            raise StopError(f"group {group} already exists: pick another group")
        # Epicor's own billing list. A Get that saves nothing; the invoice doesn't exist yet.
        try:
            billable = billable_slips(
                rec.call(
                    "POST",
                    f"{INVOICES}/GetAPUninvoicedReceipts",
                    body={
                        "ds": {},
                        "InVendorNum": vnum,
                        "InInvoiceNum": invoice,
                        "InPONum": args.po,
                    },
                    name="GetAPUninvoicedReceipts_check",
                )
            )
        except StopError as exc:
            print(f"  (Epicor's billing list could not be read before the header: {exc})")
        else:
            print(f"  Epicor's billing list for PO {args.po}: {', '.join(billable) or '(empty)'}")
            if pack_slip not in billable:
                raise StopError(f"Epicor does not offer pack slip {pack_slip} for billing")
        if not args.write:
            print("\nRead only: nothing was written. Add --write to enter the invoice.")
            return 0
        print()

        # ------------------------------------------------------------ writes
        created = False
        try:
            ds = ds_of(rec.call("POST", f"{GROUPS}/GetNewAPInvGrp", body={"ds": {}}), "group")
            first(ds, "APInvGrp")["GroupID"] = group
            ds = ds_of(
                rec.call(
                    "POST",
                    f"{GROUPS}/OnChangeofApplyDate",
                    body={"ds": ds, "GroupID": group, "NewApplyDate": epicor_date(apply_date)},
                ),
                "apply date",
            )
            created = True  # from here the group may exist and be locked to us
            rec.call("POST", f"{GROUPS}/Update", body={"ds": ds})

            # Header: the same calls as the non-PO invoices (task #5).
            def change(method: str, ds: dict[str, Any], **values: Any) -> dict[str, Any]:
                return ds_of(
                    rec.call("POST", f"{INVOICES}/{method}", body={"ds": ds, **values}), method
                )

            def update_master(ds: dict[str, Any], table: str) -> dict[str, Any]:
                answer = rec.call(
                    "POST",
                    f"{INVOICES}/UpdateMaster",
                    body={
                        "ds": ds,
                        "cGroupID": group,
                        "cTableName": table,
                        "runChkCPay": True,
                        "runChkBankRef": True,
                        "runChkRevChrg": True,
                        "suppressUserPrompts": True,
                    },
                )
                if (answer.get("parameters") or {}).get("lUpdateRan") is not True:
                    raise StopError(f"UpdateMaster ({table}) did not confirm the save")
                return ds_of(answer, "UpdateMaster")

            ds = change("GetNewAPInvHedInvoice", {}, cGroupID=group)
            ds = change("ChangeVendorID", ds, ProposedVendorID=args.vendor_id, confirmCheck=False)
            head = first(ds, "APInvHed")
            head["InvoiceNum"] = invoice
            head["Description"] = "AP Assist step 0 test (PO)"
            ds = change(
                "ChangeInvoiceDate",
                ds,
                ProposedInvoiceDate=epicor_date(apply_date),
                recalcAmts="",
            )
            ds = change("ChangeInvoiceVendorAmt", ds, ProposedInvoiceVendorAmt=float(total))
            update_master(ds, "APInvHed")

            # Receipt billing: its own tableset, started empty (AP guide 8.4).
            rb = change(
                "GetAPUninvoicedReceipts",
                {},
                InVendorNum=vnum,
                InInvoiceNum=invoice,
                InPONum=args.po,
            )
            if pack_slip not in billable_slips({"parameters": {"ds": rb}}):
                raise StopError(f"Epicor does not offer pack slip {pack_slip} for billing")
            rb = change(
                "GetAPUninvoicedReceiptLines",
                rb,
                VendorNum=vnum,
                PurPoint="",
                PackSlip=pack_slip,
                isFirstReceipt=True,
                InvoiceNum=invoice,
                InPONum=args.po,
            )
            selectable = [
                (table, row)
                for table, table_rows in rb.items()
                if isinstance(table_rows, list)
                for row in table_rows
                if isinstance(row, dict) and "SelectLine" in row
            ]
            picked = [row for _, row in selectable if row.get("PackSlip") == pack_slip]
            print(f"  selectable rows: {len(selectable)} in {sorted({t for t, _ in selectable})}")
            if not picked:
                raise StopError(f"no selectable row for pack slip {pack_slip}")
            for row in picked:
                row["SelectLine"] = True
                row["RowMod"] = "U"
            rb = change(
                "SelectUninvoicedRcptLines",
                rb,
                InVendorNum=vnum,
                InPurPoint="",
                InPONum=args.po,
                InPackSlip=pack_slip,
                InDropShip=False,
                InvoiceNum=invoice,
                InGRNIClearing=False,
            )
            rec.call("POST", f"{INVOICES}/InvokeInvoiceSelectedLines", body={"ds": rb})

            ds = ds_of(
                rec.call(
                    "POST", f"{INVOICES}/GetByID", body={"vendorNum": vnum, "invoiceNum": invoice}
                ),
                "GetByID",
            )

            if args.tax_code is not None:
                ds = change(
                    "GetNewAPInvTax",
                    ds,
                    vendorNum=vnum,
                    invoiceNum=invoice,
                    taxCode="",
                    rateCode="",
                )
                ds = change("ChangeTaxCode", ds, ProposedTaxCode=args.tax_code)
                ds = change("ChangeTaxableAmt", ds, ProposedTaxableAmt=float(net))
                ds = change("ChangeTaxAmt", ds, ProposedTaxAmt=float(tax))
                update_master(ds, "APInvTax")

            ds = ds_of(
                rec.call(
                    "POST",
                    f"{INVOICES}/GetByID",
                    body={"vendorNum": vnum, "invoiceNum": invoice},
                    name="GetByID_final",
                ),
                "GetByID",
            )
            head = first(ds, "APInvHed")
            print()
            print(f"Header variance {head.get('DocInvoiceVariance')}, posted {head.get('Posted')}")
            for line in ds.get("APInvDtl") or []:
                print(
                    f"  line {line.get('InvoiceLine')} type {line.get('LineType')} "
                    f"PO {line.get('PONum')} slip {line.get('PackSlip')}/{line.get('PackLine')} "
                    f"amount {line.get('DocExtCost')} variance {line.get('DocVariance')}"
                )
            for row in ds.get("APInvTax") or []:
                print(f"  tax {row.get('TaxCode')} {row.get('DocTaxAmt')}")
        finally:
            if created:
                try:
                    rec.call("POST", f"{GROUPS}/UnlockGroup", body={"InGroupID": group})
                except StopError as exc:  # never hide the first error
                    print(f"WARNING: unlock failed, unlock {group} in AP Invoice Entry: {exc}")

        rec.call(
            "GET",
            f"{GROUPS}/APInvGrps",
            query={"$filter": f"GroupID eq '{group}'", "$select": "GroupID,ActiveUserID"},
            name="APInvGrps_after",
        )
        after = rec.call(
            "GET",
            "Erp.BO.ReceiptSvc/RcvDtls",
            query={
                "$filter": f"VendorNum eq {vnum} and PONum eq {args.po} and Invoiced eq false",
                "$select": RECEIPT_SELECT,
                "$top": "100",
            },
            name="RcvDtls_after",
        ).get("value", [])

        # Do our receipt lookup (RcvDtls) and Epicor's receipt billing agree? (needed by #16)
        compare = {
            "rcvdtls_before": sorted(key(r) for r in receipts),
            "billing_selectable": sorted(key(r) for _, r in selectable),
            "billed": sorted(key(r) for r in picked),
            "rcvdtls_after": sorted(key(r) for r in after),
        }
        (out / "compare.json").write_text(json.dumps(compare, indent=2) + "\n", encoding="utf-8")
        print(f"\nReceipt comparison saved to {out / 'compare.json'}:")
        for name, keys in compare.items():
            print(f"  {name:<20} {', '.join(keys) or '(none)'}")
        print(f"\nDone. The invoice {invoice} stays unposted in group {group}.")
        return 0
    except StopError as exc:
        print(f"\nStopped: {exc}")
        print(f"The calls so far are in {out}.")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
