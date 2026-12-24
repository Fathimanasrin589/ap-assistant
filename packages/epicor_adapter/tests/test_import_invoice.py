"""The complete import (task #19): every step 0 invoice, from the approved data to the final check.

Epicor's answers are the step 0 recordings, in our call order. Never calls Epicor.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ap_core.enums import BillingMode, ExtractorUsed, InvoiceType, TaxMode, TaxTreatment
from ap_core.errors import (
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpPartialWriteError,
    ErpRejectedError,
    PolicyViolation,
    UnsupportedInvoice,
)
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
    TaxMapping,
)
from ap_epicor.adapter import EpicorAdapter
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection, MemoryConnectionStore, StoredConnection

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
GL = "601090|80001|2005|LB"


@dataclass(frozen=True)
class Case:
    """One step 0 invoice: what was approved, and the recordings of our calls in order."""

    folder: str
    calls: tuple[int, ...]
    group: str
    number: str
    net: str
    kind: InvoiceType
    tax: tuple[str, str] | None = None  # code, amount
    receipt: ReceiptMatch | None = None

    def answers(self) -> list[tuple[str, dict[str, Any]]]:
        """(method, answer) of every recorded call."""
        found = []
        for number in self.calls:
            [path] = (FIXTURES / self.folder).glob(f"{number:02}_*.json")
            call = json.loads(path.read_text(encoding="utf-8"))
            method = call["request"]["path"].split("?")[0].rsplit("/", 1)[1]
            found.append((method, call["response"]))
        return found


def receipt(po: str, pack_slip: str, quantity: str) -> ReceiptMatch:
    return ReceiptMatch(
        po_number=po,
        po_line=1,
        po_release=1,
        pack_slip=pack_slip,
        pack_line=1,
        quantity=Decimal(quantity),
    )


# ChangeRateCode (13) was recorded, but the tax writer doesn't call it.
TAXED_CALLS = (*range(1, 13), 14, 15, 16, 17)
NON_PO = Case(
    "non_po", (*range(4, 13), 14, 17), "AGTEST02", "AGTEST-NP-001", "100", InvoiceType.NON_PO
)
NON_PO_TAX = Case(
    "non_po_tax",
    TAXED_CALLS,
    "AGTEST02",
    "AGTEST-TX-001",
    "100",
    InvoiceType.NON_PO_TAX,
    tax=("20", "5"),
)
NON_PO_ZERO = Case(
    "non_po_tax_zero",
    TAXED_CALLS,
    "AGTEST02",
    "AGTEST-ZR-001",
    "100",
    InvoiceType.NON_PO_TAX,
    tax=("24", "0"),
)
PO = Case(
    "po",
    (2, *range(9, 20)),
    "AGTEST05",
    "AGTEST-FN-PO-01",
    "10000",
    InvoiceType.PO,
    receipt=receipt("13", "13-1", "25"),
)
PO_TAX = Case(
    "po_tax",
    (2, *range(9, 25)),
    "AGTEST06",
    "AGTEST-FN-PT-01",
    "4000",
    InvoiceType.PO,
    tax=("20", "200"),
    receipt=receipt("9", "9", "20"),
)
CASES = [NON_PO, NON_PO_TAX, NON_PO_ZERO, PO, PO_TAX]


def approved(
    case: Case, *, header: dict[str, Any] | None = None, resolution: dict[str, Any] | None = None
) -> CanonicalAPInvoice:
    """The approved invoice behind a recording, with some values changed."""
    net, tax = Decimal(case.net), Decimal(case.tax[1]) if case.tax else Decimal(0)
    header_values: dict[str, Any] = {
        "invoice_number": case.number,
        "invoice_date": "2026-12-23",
        "currency": "AED",
        "total_amount": net + tax,
    }
    coding = (
        LineResolution(line_number=1, matched_receipts=[case.receipt])
        if case.receipt
        else LineResolution(line_number=1, gl_allocations=[GlAllocation(gl_account=GL, amount=net)])
    )
    resolution_values: dict[str, Any] = {
        "billing_mode": BillingMode.PO_RECEIPT if case.receipt else BillingMode.NON_PO,
        "vendor": ResolvedVendor(vendor_internal_id="1", vendor_code="SUP00001"),
        "currency_erp_code": "AED",
        "batch_id": case.group,
        "apply_date": date(2026, 12, 23),
        "lines": [coding],
        "tax_mappings": [
            TaxMapping(
                tax_code=case.tax[0],
                treatment=TaxTreatment.STANDARD if tax else TaxTreatment.ZERO_RATED,
                taxable_amount=net,
                tax_amount=tax,
            )
        ]
        if case.tax
        else [],
    }
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="a" * 64,
            extractor_used=next(iter(ExtractorUsed)),
            company="LB",
        ),
        invoice_header=InvoiceHeader(**(header_values | (header or {}))),
        invoice_lines=[
            InvoiceLine(line_number=1, description="Step 0 test line", line_total=net),
        ],
        erp_resolution=ErpResolution(**(resolution_values | (resolution or {}))),
    )


class FakeEpicor:
    """Gives the recorded answers in order; ``fail_at`` replaces the answer of one call."""

    def __init__(self, case: Case, *, fail_at: int | None = None, failure: Any = None) -> None:
        self.expected = [method for method, _ in case.answers()]
        self._answers: Iterator[Any] = iter([answer for _, answer in case.answers()])
        self.fail_at, self.failure = fail_at, failure
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = next(self._answers)
        if len(self.requests) - 1 == self.fail_at:
            if isinstance(self.failure, Exception):
                raise self.failure
            return httpx.Response(self.failure, json={"ErrorMessage": "Epicor says no."})
        return httpx.Response(200, json=answer)

    @property
    def methods(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[1] for r in self.requests]


CONNECTION = ErpConnection(
    base_url="https://epicor.example/server",
    company="OTHER",
    plant="MfgSys",
    username="testuser",
    api_key=SecretStr("k"),
    password=SecretStr("p"),
)


def adapter_for(epicor: FakeEpicor, *, tax_mode: TaxMode = TaxMode.MANUAL) -> EpicorAdapter:
    return EpicorAdapter(
        MemoryConnectionStore(StoredConnection(connection=CONNECTION)),
        EpicorSettings(tax_mode=tax_mode),
        transport=httpx.MockTransport(epicor),
    )


async def run(epicor: FakeEpicor, invoice: CanonicalAPInvoice, **options: Any) -> Any:
    return await adapter_for(epicor, **options).import_ap_invoice(invoice, correlation_id="job-1")


def header_save(epicor: FakeEpicor) -> int:
    """The position of the call that saves the header: from here on, the invoice exists."""
    return epicor.expected.index("UpdateMaster")


# ------------------------------------------------------------------ the whole import
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.folder)
async def test_every_step_0_invoice_is_imported_with_the_recorded_calls(case: Case) -> None:
    epicor = FakeEpicor(case)
    result = await run(epicor, approved(case))
    assert (result.batch_id, result.vendor_internal_id) == (case.group, "1")
    assert (result.invoice_number, result.invoice_type) == (case.number, case.kind)
    assert epicor.methods == epicor.expected  # every recorded call, once, in order


async def test_the_calls_use_the_invoices_company_and_the_imports_correlation_id() -> None:
    epicor = FakeEpicor(NON_PO)
    await run(epicor, approved(NON_PO))
    for request in epicor.requests:
        assert "/odata/LB/" in request.url.path
        assert json.loads(request.headers["CallSettings"])["Company"] == "LB"
        assert request.headers["X-Correlation-Id"] == "job-1"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.folder)
async def test_the_import_never_posts_deletes_or_touches_the_group(case: Case) -> None:
    epicor = FakeEpicor(case)
    await run(epicor, approved(case))
    assert not any("APInvGrpSvc" in r.url.path for r in epicor.requests)
    assert not any("Post" in m or "Delete" in m for m in epicor.methods)


# ------------------------------------------------------------------ refused before writing
@pytest.mark.parametrize(
    ("case", "changes", "error"),
    [
        (NON_PO, {"header": {"total_amount": Decimal("99")}}, ErpRejectedError),
        (NON_PO, {"header": {"discount_amount": Decimal("1")}}, UnsupportedInvoice),
        (NON_PO, {"resolution": {"lines": []}}, ErpRejectedError),
        (NON_PO, {"resolution": {"billing_mode": None}}, PolicyViolation),
        (NON_PO, {"resolution": {"batch_id": None}}, ErpRejectedError),
        (PO, {"resolution": {"lines": [LineResolution(line_number=1)]}}, ErpRejectedError),
        (
            PO,
            {"resolution": {"vendor": ResolvedVendor(vendor_internal_id="x", vendor_code="S")}},
            ErpRejectedError,
        ),
    ],
    ids=["total", "discount", "no coding", "no type", "no group", "no receipt", "supplier"],
)
async def test_a_problem_in_the_approved_data_sends_nothing(
    case: Case, changes: dict[str, Any], error: type[Exception]
) -> None:
    epicor = FakeEpicor(case)
    with pytest.raises(error) as caught:
        await run(epicor, approved(case, **changes))
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert epicor.requests == []


async def test_receipts_that_do_not_match_stop_after_one_read() -> None:
    epicor = FakeEpicor(PO)
    with pytest.raises(ErpRejectedError, match="not to the invoice net amount") as caught:
        await run(epicor, approved(PO, header={"total_amount": Decimal("9000")}))
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert [r.method for r in epicor.requests] == ["GET"]


async def test_calculated_tax_is_a_setup_error_and_sends_nothing() -> None:
    epicor = FakeEpicor(NON_PO_TAX)
    with pytest.raises(ErpConfigurationError, match="not built yet") as caught:
        await run(epicor, approved(NON_PO_TAX), tax_mode=TaxMode.CALCULATED)
    assert "EPICOR_TAX_MODE=MANUAL" in caught.value.user_message
    assert epicor.requests == []


# ------------------------------------------------------------------ a failure at every call
def every_call(case: Case) -> list[Any]:
    return [pytest.param(case, i, id=f"{case.folder}-{i}") for i in range(len(case.calls))]


@pytest.mark.parametrize(
    ("case", "position"), [p for case in (NON_PO_TAX, PO_TAX) for p in every_call(case)]
)
async def test_a_refusal_at_any_call_stops_there_and_says_what_exists(
    case: Case, position: int
) -> None:
    epicor = FakeEpicor(case, fail_at=position, failure=400)
    with pytest.raises((ErpRejectedError, ErpAmbiguousError)) as caught:
        await run(epicor, approved(case))
    assert len(epicor.requests) == position + 1  # nothing is sent after it, or twice

    if epicor.expected[position] == "GetByID":
        assert isinstance(caught.value, ErpAmbiguousError)  # saved, but can't be read back
    else:
        saved = position > header_save(epicor)
        assert isinstance(caught.value, ErpPartialWriteError) is saved


@pytest.mark.parametrize(
    ("case", "position"), [p for case in (NON_PO_TAX, PO_TAX) for p in every_call(case)]
)
async def test_a_timeout_at_any_call_is_unknown_only_when_something_may_be_saved(
    case: Case, position: int
) -> None:
    epicor = FakeEpicor(case, fail_at=position, failure=httpx.ReadTimeout("no answer"))
    with pytest.raises((ErpRejectedError, ErpAmbiguousError)) as caught:
        await run(epicor, approved(case))
    assert len(epicor.requests) == position + 1

    unclear = epicor.expected[position] in ("UpdateMaster", "InvokeInvoiceSelectedLines", "GetByID")
    assert isinstance(caught.value, ErpAmbiguousError) is unclear
    if not unclear:  # a call that saves nothing: we know what is in Epicor
        saved = position > header_save(epicor)
        assert isinstance(caught.value, ErpPartialWriteError) is saved


# ------------------------------------------------------------------ the connection
async def test_without_a_stored_connection_the_user_is_told_to_set_it_up() -> None:
    adapter = EpicorAdapter(MemoryConnectionStore(), EpicorSettings())
    with pytest.raises(ErpConfigurationError) as caught:
        await adapter.import_ap_invoice(approved(NON_PO), correlation_id="t")
    assert "connection is not set up" in caught.value.user_message
    with pytest.raises(ErpConfigurationError):
        await adapter.list_companies()
