"""Step 0 for task #20: attach a test PDF to a test invoice and record every call (not for git).

    uv run python tools/epicor_step0_attach.py <out_dir> --invoice AGTEST-FN-PO-01 [--write]

Without ``--write`` it only reads: it shows the invoice, its group and its attachments, and
changes nothing. With ``--write`` it attaches a tiny **synthetic** PDF (made here; never a real
invoice) the way the AP guide describes, and Epicor's REST Help confirms the parameters:

1. ``Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage`` (docTypeID, parentTable, fileName,
   data = the file as base64, metadata) -> ``returnObj``: Epicor's reference to the stored file;
2. ``Erp.BO.APInvoiceSvc/GetByID`` -> ``GetNewAPInvHedAttch`` (ds, vendorNum, invoiceNum);
3. on the new ``APInvHedAttch`` row: ``FileName`` = the reference, ``DocTypeID``, ``DrawDesc``;
4. ``Update`` (ds), then ``GetByID`` again to read the saved attachment row;
5. if the group is now locked to us, ``UnlockGroup`` (the import always unlocks).

Every call is saved to ``<out_dir>/NN_<Method>.json``; clean them into fixtures with
tools/epicor_clean_step0_calls.py. Raw answers can contain real data and the server's file
path: keep <out_dir> outside the repo. Never prints or writes a secret.

Guards: company LB only, an unposted invoice numbered ``AGTEST-*``, a document type that exists.
A call is sent once and never retried. The attachment stays on the test invoice until the
invoice is deleted (Q-EPI-07).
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
INVOICES = "Erp.BO.APInvoiceSvc"
GROUPS = "Erp.BO.APInvGrpSvc"
ATTACHMENTS = "Ice.BO.AttachmentSvc"
DESCRIPTION = "AP Assist step 0 test attachment"


class StopError(Exception):
    """Epicor refused a call, or the answer is not what the next step needs."""


def test_pdf() -> bytes:
    """A minimal, valid one-page PDF with a synthetic text line. No real data."""
    text = b"BT /F1 18 Tf 72 720 Td (AP Assistant step 0 test attachment) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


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
    parameters = answer.get("parameters")
    ds = parameters.get("ds") if isinstance(parameters, dict) else None
    if ds is None:
        ds = answer.get("returnObj")
    if not isinstance(ds, dict):
        raise StopError(f"{label}: the answer holds no tableset (keys: {sorted(answer)})")
    return ds


def attachments(ds: dict[str, Any]) -> list[dict[str, Any]]:
    return list(ds.get("APInvHedAttch") or [])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--invoice", required=True, help="an unposted test invoice, AGTEST-*")
    parser.add_argument("--vendor-id", default="SUP00001")
    parser.add_argument("--doc-type", default="APINV")
    parser.add_argument("--write", action="store_true", help="really attach the test PDF")
    args = parser.parse_args()
    invoice: str = args.invoice
    if not invoice.startswith("AGTEST-"):
        print("Use a test invoice numbered AGTEST-*.")
        return 1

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
        # ------------------------------------------------------------ reads (always)
        vendors = rec.call(
            "GET",
            "Erp.BO.VendorSvc/Vendors",
            query={"$filter": f"VendorID eq '{args.vendor_id}'", "$select": "VendorNum,VendorID"},
            name="Vendors",
        ).get("value", [])
        if len(vendors) != 1:
            raise StopError(f"supplier {args.vendor_id} not found")
        vnum = int(vendors[0]["VendorNum"])

        found = rec.call(
            "GET",
            f"{INVOICES}/APInvoices",
            query={
                "$filter": f"VendorNum eq {vnum} and InvoiceNum eq '{invoice}'",
                "$select": "GroupID,InvoiceNum,Posted",
            },
            name="APInvoices_check",
        ).get("value", [])
        if len(found) != 1:
            raise StopError(f"invoice {invoice} not found for {args.vendor_id}")
        if found[0].get("Posted"):
            raise StopError(f"invoice {invoice} is posted: use an unposted test invoice")
        group = str(found[0]["GroupID"])

        doc_types = rec.call(
            "GET",
            "Ice.BO.DocTypeSvc/DocTypes",
            query={
                "$filter": f"DocTypeID eq '{args.doc_type}'",
                "$select": "DocTypeID,Description",
            },
            name="DocTypes_check",
        ).get("value", [])
        if not doc_types:
            raise StopError(f"document type {args.doc_type} does not exist in LB")

        ds = ds_of(
            rec.call(
                "POST", f"{INVOICES}/GetByID", body={"vendorNum": vnum, "invoiceNum": invoice}
            ),
            "GetByID",
        )
        before = attachments(ds)
        print()
        print(f"Invoice {invoice} (supplier {args.vendor_id}) in group {group}, unposted")
        print(f"  attachments now: {len(before)}; document type {args.doc_type} exists")
        pdf = test_pdf()
        file_name = f"{invoice}-step0-test.pdf"
        print(f"  would attach {file_name} ({len(pdf)} bytes, synthetic)")
        if not args.write:
            print("\nRead only: nothing was written. Add --write to attach the test PDF.")
            return 0
        print()

        # ------------------------------------------------------------ writes
        try:
            uploaded = rec.call(
                "POST",
                f"{ATTACHMENTS}/UploadFileToDocTypeStorage",
                body={
                    "docTypeID": args.doc_type,
                    "parentTable": "APInvHed",
                    "fileName": file_name,
                    "data": base64.b64encode(pdf).decode(),
                    "metadata": {},
                },
            )
            reference = uploaded.get("returnObj")
            if not isinstance(reference, str) or not reference.strip():
                raise StopError(f"the upload gave no file reference: {sorted(uploaded)}")
            print(f"  Epicor stored the file; reference has {len(reference)} characters")

            ds = ds_of(
                rec.call(
                    "POST",
                    f"{INVOICES}/GetNewAPInvHedAttch",
                    body={"ds": ds, "vendorNum": vnum, "invoiceNum": invoice},
                ),
                "GetNewAPInvHedAttch",
            )
            new = [r for r in attachments(ds) if r.get("RowMod") == "A"]
            if len(new) != 1:
                raise StopError(f"expected one new attachment row, Epicor has {len(new)}")
            new[0].update(
                {"FileName": reference, "DocTypeID": args.doc_type, "DrawDesc": DESCRIPTION}
            )
            rec.call("POST", f"{INVOICES}/Update", body={"ds": ds})

            saved = ds_of(
                rec.call(
                    "POST",
                    f"{INVOICES}/GetByID",
                    body={"vendorNum": vnum, "invoiceNum": invoice},
                    name="GetByID_final",
                ),
                "GetByID",
            )
            after = attachments(saved)
            print()
            print(f"Attachments on {invoice}: {len(before)} before, {len(after)} after")
            for row in after:
                print(
                    f"  #{row.get('DrawingSeq')} type {row.get('DocTypeID')} "
                    f"desc {row.get('DrawDesc')!r} ref {row.get('XFileRefNum')}"
                )
        finally:
            locks = rec.call(
                "GET",
                f"{GROUPS}/APInvGrps",
                query={"$filter": f"GroupID eq '{group}'", "$select": "GroupID,ActiveUserID"},
                name="APInvGrps_after",
            ).get("value", [])
            holder = str(locks[0].get("ActiveUserID") or "") if locks else ""
            if holder and holder.casefold() == conn.username.casefold():
                print(f"  group {group} is locked to us: unlocking")
                rec.call("POST", f"{GROUPS}/UnlockGroup", body={"InGroupID": group})
            elif holder:
                print(f"  group {group} is held by another user: left alone")
        print(f"\nDone. The calls are in {out}.")
        return 0
    except StopError as exc:
        print(f"\nStopped: {exc}")
        print(f"The calls so far are in {out}.")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
