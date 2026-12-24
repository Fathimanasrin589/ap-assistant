"""Write the sample invoices for ``POST /dev/import`` to ``samples/invoices/`` (task #21).

Run it from the repo root:  uv run python tools/make_invoice_samples.py

One finished ``CanonicalAPInvoice`` per import type, for the training company LB, supplier
``SUP00001`` (VendorNum 1), in the test group ``AGTEST07``. All values are synthetic test
values; the GL account, tax code and receipt come from the step 0 recordings
(docs/epicor/step0-non-po.md, step0-po.md). Before sending one:

- give it an invoice number never used before (the duplicate check refuses a repeat);
- for the PO samples, check the receipt is still billable with ``GET /erp/lookups/receipts``
  (``vendor_id=1``, ``po=119``): a pack slip can be billed only once, so ``po.json`` and
  ``po_tax.json`` share it, and only one of them can be imported.

``tests/test_samples.py`` checks that the files are valid and match this script.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from ap_core.enums import BatchAction, BillingMode, ExtractorUsed, TaxTreatment
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    GlAllocation,
    InvoiceHeader,
    InvoiceLine,
    JobContext,
    LineResolution,
    ReceiptMatch,
    ResolvedVendor,
    TaxLine,
    TaxMapping,
)

OUT = Path(__file__).resolve().parents[1] / "samples" / "invoices"
DAY = date(2026, 12, 24)
GROUP = "AGTEST07"
#: The expense GL account step 0 set on a non-PO line (department 80001, product 2005).
GL = "601090|80001|2005|LB"
#: Standard 5% VAT in LB (step 0: tax code 20, rate code 5).
VAT = "20"
#: A received, uninvoiced receipt of SUP00001 seen in step 0 (``--find``): 60 x 200.00.
RECEIPT = ReceiptMatch(
    po_number="119", po_line=1, pack_slip="234", pack_line=1, quantity=Decimal(60)
)
#: The dev endpoint gives every import its own job id; this one is only a placeholder.
JOB_ID = UUID(int=0)


def sample(
    number: str, *, po: bool, net: Decimal, tax: Decimal | None, line: InvoiceLine
) -> CanonicalAPInvoice:
    total = net + (tax or Decimal("0.00"))
    resolution_line = (
        LineResolution(line_number=1, matched_receipts=[RECEIPT])
        if po
        else LineResolution(line_number=1, gl_allocations=[GlAllocation(gl_account=GL, amount=net)])
    )
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=JOB_ID,
            file_name=f"{number}.pdf",
            file_fingerprint_sha256=hashlib.sha256(number.encode()).hexdigest(),
            extractor_used=ExtractorUsed.MANUAL_JSON,
            company="LB",
        ),
        invoice_header=InvoiceHeader(
            invoice_number=number,
            invoice_date=DAY.isoformat(),
            currency="AED",
            supplier_name="Test supplier SUP00001",
            po_number=RECEIPT.po_number if po else None,
            subtotal_amount=net,
            tax_amount=tax,
            total_amount=total,
        ),
        invoice_lines=[line],
        tax_lines=[TaxLine(rate_percent=Decimal(5), taxable_amount=net, tax_amount=tax)]
        if tax is not None
        else [],
        erp_resolution=ErpResolution(
            billing_mode=BillingMode.PO_RECEIPT if po else BillingMode.NON_PO,
            vendor=ResolvedVendor(vendor_internal_id="1", vendor_code="SUP00001"),
            currency_erp_code="AED",
            batch_action=BatchAction.CREATE,
            batch_id=GROUP,
            apply_date=DAY,
            lines=[resolution_line],
            tax_mappings=[
                TaxMapping(
                    tax_code=VAT,
                    treatment=TaxTreatment.STANDARD,
                    taxable_amount=net,
                    tax_amount=tax,
                )
            ]
            if tax is not None
            else [],
            doc_type_id="APINV",
        ),
    )


def samples() -> dict[str, CanonicalAPInvoice]:
    service = InvoiceLine(
        line_number=1,
        description="Test consulting service",
        quantity=Decimal(1),
        unit_price=Decimal("100.00"),
        line_total=Decimal("100.00"),
    )
    goods = InvoiceLine(
        line_number=1,
        description="Test goods, PO 119",
        quantity=RECEIPT.quantity,
        unit_price=Decimal("200.00"),
        line_total=Decimal("12000.00"),
    )
    return {
        "non_po": sample(
            "AGTEST-DEV-NP-001", po=False, net=Decimal("100.00"), tax=None, line=service
        ),
        "non_po_tax": sample(
            "AGTEST-DEV-TX-001", po=False, net=Decimal("100.00"), tax=Decimal("5.00"), line=service
        ),
        "po": sample("AGTEST-DEV-PO-001", po=True, net=Decimal("12000.00"), tax=None, line=goods),
        "po_tax": sample(
            "AGTEST-DEV-PT-001", po=True, net=Decimal("12000.00"), tax=Decimal("600.00"), line=goods
        ),
    }


def render(invoice: CanonicalAPInvoice) -> str:
    data: dict[str, Any] = invoice.model_dump(mode="json", exclude_defaults=False)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, invoice in samples().items():
        (OUT / f"{name}.json").write_text(render(invoice), encoding="utf-8")
        print(f"wrote samples/invoices/{name}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
