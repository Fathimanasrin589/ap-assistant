"""The final check of a written invoice (task #18), on the step 0 recordings. Never calls Epicor."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ap_core.enums import ExtractorUsed, TaxTreatment
from ap_core.errors import ErpAmbiguousError, ErpPartialWriteError
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    InvoiceHeader,
    JobContext,
    ResolvedVendor,
    TaxMapping,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.verify import verify_invoice

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
STANDARD = ("20", "100.00", "5.00")
ZERO = ("24", "100.00", "0.00")
PO_TAX = ("20", "4000.00", "200.00")

NON_PO = ("non_po/17_GetByID", "AGTEST02", "AGTEST-NP-001", "100.00", None)
NON_PO_TAX = ("non_po_tax/17_GetByID", "AGTEST02", "AGTEST-TX-001", "105.00", STANDARD)
NON_PO_ZERO = ("non_po_tax_zero/17_GetByID", "AGTEST02", "AGTEST-ZR-001", "100.00", ZERO)
PO = ("po/19_GetByID_final", "AGTEST05", "AGTEST-FN-PO-01", "10000.00", None)
PO_WITH_TAX = ("po_tax/24_GetByID_final", "AGTEST06", "AGTEST-FN-PT-01", "4200.00", PO_TAX)
#: The same invoice before its tax row was added: variance -200.00.
PO_BEFORE_TAX = ("po_tax/18_GetByID", *PO_WITH_TAX[1:])

Case = tuple[str, str, str, str, tuple[str, str, str] | None]


def recorded(case: Case) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{case[0]}.json").read_text(encoding="utf-8"))
    return data


def approved(case: Case, *, vendor: str = "1") -> CanonicalAPInvoice:
    """The approved invoice behind a recording."""
    _, group, number, total, tax = case
    mappings = []
    if tax:
        code, taxable, amount = tax
        mappings.append(
            TaxMapping(
                tax_code=code,
                treatment=TaxTreatment.STANDARD if Decimal(amount) else TaxTreatment.ZERO_RATED,
                taxable_amount=Decimal(taxable),
                tax_amount=Decimal(amount),
            )
        )
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="a" * 64,
            extractor_used=next(iter(ExtractorUsed)),
            company="LB",
        ),
        invoice_header=InvoiceHeader(
            invoice_number=number,
            invoice_date="2026-12-23",
            currency="AED",
            total_amount=Decimal(total),
        ),
        erp_resolution=ErpResolution(
            vendor=ResolvedVendor(vendor_internal_id=vendor, vendor_code="SUP00001"),
            currency_erp_code="AED",
            batch_id=group,
            apply_date=date(2026, 12, 23),
            tax_mappings=mappings,
        ),
    )


async def verify(
    case: Case,
    *,
    answer: Any = None,
    changes: dict[str, dict[str, Any]] | None = None,
    without: tuple[str, ...] = (),
    vendor: str = "1",
) -> list[httpx.Request]:
    """Verify a recording, with fields changed or tables emptied; return the requests sent."""
    response = recorded(case)["response"]
    for table, fields in (changes or {}).items():
        response["returnObj"][table][0].update(fields)
    for table in without:
        response["returnObj"][table] = []
    requests: list[httpx.Request] = []

    def epicor(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, json={"ErrorMessage": "refused"})
        return httpx.Response(200, json=response if answer is None else answer)

    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    client = EpicorClient(connection, EpicorSettings(), transport=httpx.MockTransport(epicor))
    ds = await verify_invoice(client, approved(case, vendor=vendor), correlation_id="t")
    assert ds == response["returnObj"]
    return requests


# ------------------------------------------------------------------ accepted
@pytest.mark.parametrize(
    "case", [NON_PO, NON_PO_TAX, NON_PO_ZERO, PO, PO_WITH_TAX], ids=lambda c: c[0]
)
async def test_every_finished_step_0_invoice_passes_with_one_read(case: Case) -> None:
    requests = await verify(case)
    assert [r.url.path.rsplit("/", 1)[1] for r in requests] == ["GetByID"]
    assert json.loads(requests[0].content) == recorded(case)["request"]["body"]


# ------------------------------------------------------------------ refused
async def test_the_recorded_invoice_without_its_tax_row_is_incomplete() -> None:
    with pytest.raises(ErpPartialWriteError) as caught:
        await verify(PO_BEFORE_TAX)
    error = caught.value
    assert (error.group_id, error.invoice_number) == ("AGTEST06", "AGTEST-FN-PT-01")
    assert "the invoice has variance -200.0" in error.user_message
    assert "Epicor did not save tax code 20" in error.user_message
    assert "do not enter it again" in error.user_message


async def test_a_missing_zero_tax_row_is_found_although_the_variance_is_zero() -> None:
    with pytest.raises(ErpPartialWriteError) as caught:
        await verify(NON_PO_ZERO, without=("APInvTax",))
    assert "Epicor did not save tax code 24" in caught.value.user_message
    assert "variance" not in caught.value.user_message


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"APInvHed": {"DocInvoiceVariance": 0.01}}, "the invoice has variance 0.01"),
        ({"APInvHed": {"DocInvoiceVariance": 0.001}}, "the invoice has variance 0.001"),
        ({"APInvHed": {"DocInvoiceVariance": None}}, "Epicor gave no variance for the invoice"),
        ({"APInvDtl": {"DocVariance": -5}}, "line 1 has variance -5"),
        ({"APInvDtl": {"DocVariance": None}}, "Epicor gave no variance for line 1"),
        ({"APInvHed": {"DocInvoiceVendorAmt": 106.0}}, "the total amount is not the approved one"),
        ({"APInvHed": {"GroupID": "OTHER"}}, "the AP group is not the approved one"),
        ({"APInvHed": {"Posted": True}}, "Epicor does not show it as unposted"),
        ({"APInvHed": {"Posted": None}}, "Epicor does not show it as unposted"),
        ({"APInvTax": {"DocTaxAmt": 5.01}}, "Epicor has tax 5.01 on 100.0"),
        ({"APInvTax": {"TaxCode": "25"}}, "tax code 25, which is not approved"),
    ],
)
async def test_any_difference_is_an_incomplete_invoice(
    changes: dict[str, dict[str, Any]], text: str
) -> None:
    with pytest.raises(ErpPartialWriteError) as caught:
        await verify(NON_PO_TAX, changes=changes)
    assert text in caught.value.user_message


async def test_an_invoice_without_lines_is_incomplete() -> None:
    with pytest.raises(ErpPartialWriteError, match="the invoice has no lines"):
        await verify(NON_PO, without=("APInvDtl",))


async def test_a_tax_row_nobody_approved_is_incomplete() -> None:
    untaxed: Case = (*NON_PO_ZERO[:4], None)
    with pytest.raises(ErpPartialWriteError, match="tax code 24, which is not approved"):
        await verify(untaxed)


async def test_every_difference_is_reported() -> None:
    changes = {"APInvHed": {"DocInvoiceVariance": 5, "Posted": True}, "APInvTax": {"DocTaxAmt": 0}}
    with pytest.raises(ErpPartialWriteError) as caught:
        await verify(NON_PO_TAX, changes=changes)
    for text in ("variance 5", "unposted", "Epicor has tax 0 on"):
        assert text in caught.value.user_message


async def test_an_invoice_without_a_supplier_number_is_not_read() -> None:
    with pytest.raises(ErpPartialWriteError, match="supplier or the invoice number is missing"):
        await verify(NON_PO, vendor="")


# ------------------------------------------------------------------ no clear answer
@pytest.mark.parametrize(
    "answer",
    [400, 401, 500, httpx.ReadTimeout("no answer"), httpx.ConnectError("down"), {"x": 1}],
    ids=["400", "401", "500", "timeout", "connect", "no tableset"],
)
async def test_an_invoice_that_cannot_be_read_back_is_an_unknown_outcome(answer: Any) -> None:
    with pytest.raises(ErpAmbiguousError):
        await verify(NON_PO, answer=answer)
