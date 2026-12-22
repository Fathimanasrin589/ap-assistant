"""Builders for synthetic invoices (no real supplier data)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from ap_core.enums import BillingMode, ExtractorUsed, TaxTreatment
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    InvoiceHeader,
    InvoiceLine,
    JobContext,
    TaxMapping,
)

JOB_ID = UUID("00000000-0000-4000-8000-000000000001")


def make_invoice(
    *,
    billing_mode: BillingMode | None = BillingMode.NON_PO,
    tax_treatments: tuple[TaxTreatment, ...] = (),
    tax_amount: str = "50.00",
) -> CanonicalAPInvoice:
    mappings = [
        TaxMapping(
            tax_code="20" if treatment is TaxTreatment.STANDARD else "ZR",
            treatment=treatment,
            taxable_amount=Decimal("1000.00"),
            tax_amount=Decimal(tax_amount if treatment is TaxTreatment.STANDARD else "0.00"),
        )
        for treatment in tax_treatments
    ]
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=JOB_ID,
            file_name="INV-2026-0884.pdf",
            file_fingerprint_sha256="0" * 64,
            extractor_used=ExtractorUsed.MANUAL_JSON,
            company="LB",
        ),
        invoice_header=InvoiceHeader(
            invoice_number="INV-2026-0884",
            invoice_date="2026-12-16",
            currency="AED",
            supplier_name="Synthetic Supplier LLC",
            subtotal_amount=Decimal("1000.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("1050.00"),
        ),
        invoice_lines=[
            InvoiceLine(
                line_number=1,
                description="Consulting, December",
                quantity=Decimal("1"),
                unit_price=Decimal("1000.00"),
                line_total=Decimal("1000.00"),
            )
        ],
        erp_resolution=ErpResolution(billing_mode=billing_mode, tax_mappings=mappings),
    )


@pytest.fixture
def invoice_factory() -> Callable[..., CanonicalAPInvoice]:
    def factory(**kwargs: Any) -> CanonicalAPInvoice:
        return make_invoice(**kwargs)

    return factory
