"""The sample invoices for ``POST /dev/import`` (samples/invoices/, task #21)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from ap_core.enums import InvoiceType
from ap_core.model import CanonicalAPInvoice, check_supported, invoice_type

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "samples" / "invoices"
EXPECTED = {
    "non_po": InvoiceType.NON_PO,
    "non_po_tax": InvoiceType.NON_PO_TAX,
    "po": InvoiceType.PO,
    "po_tax": InvoiceType.PO,
}


def generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_invoice_samples", ROOT / "tools" / "make_invoice_samples.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_there_is_one_sample_per_import_type() -> None:
    assert {p.stem for p in SAMPLES.glob("*.json")} == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_sample_is_a_finished_invoice_release_1_can_import(name: str) -> None:
    invoice = CanonicalAPInvoice.model_validate_json((SAMPLES / f"{name}.json").read_bytes())
    assert invoice_type(invoice) is EXPECTED[name]
    check_supported(invoice)  # raises for a discount, a GL split or qty x price != total
    header, resolution = invoice.invoice_header, invoice.erp_resolution
    assert invoice.job_context.company == "LB"
    assert (header.invoice_number or "").startswith("AGTEST-")  # test numbers only
    assert (resolution.batch_id or "").startswith("AGTEST")  # test groups only (Q-FIN-09)
    assert resolution.vendor is not None
    assert resolution.apply_date is not None
    assert header.total_amount == (header.subtotal_amount or 0) + (header.tax_amount or 0)
    assert sum(m.tax_amount for m in resolution.tax_mappings) == (header.tax_amount or 0)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_files_match_the_generator(name: str) -> None:
    """Run tools/make_invoice_samples.py after changing it or the contract."""
    module = generator()
    expected = module.render(module.samples()[name])
    assert (SAMPLES / f"{name}.json").read_text(encoding="utf-8") == expected
