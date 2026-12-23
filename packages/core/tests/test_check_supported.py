"""check_supported(): invoices release 1 can't import, found before anything is written."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import pytest

from ap_core.enums import BillingMode
from ap_core.errors import UnsupportedInvoice
from ap_core.model import (
    CanonicalAPInvoice,
    GlAllocation,
    LineResolution,
    check_supported,
    unsupported_reasons,
)

Factory = Callable[..., CanonicalAPInvoice]
GL = "601090|80001|2005|LB"


def with_line(
    invoice: CanonicalAPInvoice, quantity: str | None, price: str | None, total: str | None
) -> CanonicalAPInvoice:
    line = invoice.invoice_lines[0]
    line.quantity = None if quantity is None else Decimal(quantity)
    line.unit_price = None if price is None else Decimal(price)
    line.line_total = None if total is None else Decimal(total)
    return invoice


@pytest.mark.parametrize(
    ("quantity", "price", "total"),
    [
        ("4", "25.00", "100.00"),
        ("3", "33.3333", "100.00"),  # 99.9999: equal at the currency's precision
        (None, "25.00", "100.00"),
        ("4", None, "100.00"),
        (None, None, "100.00"),
        ("4", "25.00", None),
    ],
)
def test_consistent_or_missing_numbers_are_supported(
    invoice_factory: Factory, quantity: str | None, price: str | None, total: str | None
) -> None:
    invoice = with_line(invoice_factory(), quantity, price, total)
    assert unsupported_reasons(invoice) == []
    check_supported(invoice)


@pytest.mark.parametrize(("quantity", "price"), [("3", "33.33"), ("0", "100.00"), ("10", "100")])
def test_a_line_that_does_not_multiply_is_refused(
    invoice_factory: Factory, quantity: str, price: str
) -> None:
    invoice = with_line(invoice_factory(), quantity, price, "100.00")
    with pytest.raises(UnsupportedInvoice) as caught:
        check_supported(invoice)
    assert f"line 1: {quantity} x {price} is not the line total 100.00" in caught.value.user_message


def test_a_po_line_is_not_multiplied(invoice_factory: Factory) -> None:
    invoice = invoice_factory(billing_mode=BillingMode.PO_RECEIPT)
    assert unsupported_reasons(with_line(invoice, "3", "33.33", "100.00")) == []


def test_every_reason_is_given_at_once(invoice_factory: Factory) -> None:
    invoice = invoice_factory()
    invoice.invoice_header.discount_amount = Decimal("10.00")
    half = GlAllocation(gl_account=GL, amount=Decimal("500.00"))
    invoice.erp_resolution.lines = [LineResolution(line_number=1, gl_allocations=[half, half])]
    assert unsupported_reasons(invoice) == [
        "the invoice has a discount",
        "line 1 is split over several GL accounts",
    ]


def test_a_discount_is_refused_on_a_po_invoice_too(invoice_factory: Factory) -> None:
    invoice = invoice_factory(billing_mode=BillingMode.PO_RECEIPT)
    invoice.invoice_header.discount_amount = Decimal("10.00")
    with pytest.raises(UnsupportedInvoice, match="has a discount"):
        check_supported(invoice)


def test_a_zero_discount_is_no_discount(invoice_factory: Factory) -> None:
    invoice = invoice_factory()
    invoice.invoice_header.discount_amount = Decimal("0.00")
    check_supported(invoice)
