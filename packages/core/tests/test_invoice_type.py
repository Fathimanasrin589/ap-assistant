"""invoice_type(): the tax-code rule from the design doc ("Tax scope for release 1")."""

from collections.abc import Callable

import pytest

from ap_core.enums import BillingMode, DocumentKind, InvoiceType, TaxTreatment
from ap_core.errors import PolicyViolation, UnsupportedInvoice
from ap_core.model import (
    CREDIT_NOTE_MESSAGE,
    REVERSE_CHARGE_MESSAGE,
    CanonicalAPInvoice,
    invoice_type,
)

Factory = Callable[..., CanonicalAPInvoice]


@pytest.mark.parametrize(
    ("billing_mode", "treatments", "expected"),
    [
        (BillingMode.NON_PO, (), InvoiceType.NON_PO),
        (BillingMode.NON_PO, (TaxTreatment.STANDARD,), InvoiceType.NON_PO_TAX),
        (BillingMode.NON_PO, (TaxTreatment.ZERO_RATED,), InvoiceType.NON_PO_TAX),
        (BillingMode.NON_PO, (TaxTreatment.EXEMPT,), InvoiceType.NON_PO_TAX),
        (BillingMode.PO_RECEIPT, (), InvoiceType.PO),
        (BillingMode.PO_RECEIPT, (TaxTreatment.STANDARD,), InvoiceType.PO),
    ],
)
def test_type_follows_billing_mode_and_tax_code(
    invoice_factory: Factory,
    billing_mode: BillingMode,
    treatments: tuple[TaxTreatment, ...],
    expected: InvoiceType,
) -> None:
    invoice = invoice_factory(billing_mode=billing_mode, tax_treatments=treatments)
    assert invoice_type(invoice) is expected


def test_zero_rated_is_a_tax_invoice_although_no_vat_is_printed(invoice_factory: Factory) -> None:
    invoice = invoice_factory(tax_treatments=(TaxTreatment.ZERO_RATED,))
    assert invoice.erp_resolution.tax_mappings[0].tax_amount == 0
    assert invoice_type(invoice) is InvoiceType.NON_PO_TAX


@pytest.mark.parametrize("billing_mode", [BillingMode.NON_PO, BillingMode.PO_RECEIPT])
def test_reverse_charge_is_refused(invoice_factory: Factory, billing_mode: BillingMode) -> None:
    invoice = invoice_factory(
        billing_mode=billing_mode, tax_treatments=(TaxTreatment.REVERSE_CHARGE,)
    )
    with pytest.raises(UnsupportedInvoice) as caught:
        invoice_type(invoice)
    assert caught.value.user_message == REVERSE_CHARGE_MESSAGE


def test_credit_note_is_refused_not_imported_as_an_invoice(invoice_factory: Factory) -> None:
    invoice = invoice_factory()
    invoice.invoice_header.document_kind = DocumentKind.CREDIT_NOTE
    with pytest.raises(UnsupportedInvoice) as caught:
        invoice_type(invoice)
    assert caught.value.user_message == CREDIT_NOTE_MESSAGE


def test_unresolved_billing_mode_is_never_guessed(invoice_factory: Factory) -> None:
    with pytest.raises(PolicyViolation):
        invoice_type(invoice_factory(billing_mode=None))
